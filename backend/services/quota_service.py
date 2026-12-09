"""
每日配额统一判定（唯一事实源，P1-F02 四层体系差异化权益）。

双口径（PRD P1-F02 §2 Free 层）：
1. 对话轮数：chat/stream 的 user 消息数，免费 10 轮/天（free_daily_chat_rounds）
2. LLM 消耗统一池：主动消息 + 情绪签到解读（含同日重签的重复解读）
   + 反思草稿，免费 5 条/天（free_daily_messages）

tier 语义：free 受上述每日上限约束；pro / pro_plus 走高限（≈不限，
保留上限仅作异常调用的成本熔断，见 config 注释）。

调用点说明（双口径独立，B2 修复）：
- 对话入口（chat/stream）走 is_chat_quota_exceeded（仅对话轮数口径），
  统一池耗尽不再阻断对话。
- 签到/反思入口（mood_service / reflection_service）走
  is_proactive_quota_exceeded（仅统一池口径）。
- cron 主动消息走 is_proactive_quota_exceeded（纯统一池口径）。
- 主页配额展示走 daily_usage（统一池口径，对应"5 条主动消息额度"）。
- is_daily_quota_exceeded 保留为「任一池耗尽」的合集判定，仅用于兼容历史
  调用方；新代码应按入口类型选择 is_chat_quota_exceeded /
  is_proactive_quota_exceeded。

第三个池（KG-28，方案 §6.2.4）：三层次情绪分析走 is_mood_analysis_quota_exceeded，
事实源不是消息表而是 ai_generation_runs 的 purpose——它既不吃统一池也不吃对话轮数。
理由写在 config 的 free_daily_mood_analyses 注释里，一句话版：深潜一次烧掉的 token
相当于好几条主动消息，混在一个池里会让「今天还能不能收到主动消息」变成分析的副产品。
"""
import math

from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.core import redis as redis_client
from backend.core.time_utils import local_day_start_utc
from backend.models.user import User
from backend.repositories import (
    chat_repository,
    generation_run_repository,
    mood_repository,
)

FREE_TIER = "free"

# tier → 每日上限映射（free 之外为成本熔断高限）
_UNIFIED_LIMITS = {
    "pro": "pro_daily_messages",
    "pro_plus": "pro_plus_daily_messages",
}
_CHAT_ROUND_LIMITS = {
    "pro": "pro_daily_chat_rounds",
    "pro_plus": "pro_plus_daily_chat_rounds",
}
_MOOD_ANALYSIS_LIMITS = {
    "pro": "pro_daily_mood_analyses",
    "pro_plus": "pro_plus_daily_mood_analyses",
}

# 在途预占的存活时间（秒）。DB 里「已用」只在生成留痕落库后才涨，一次分析从
# 通过配额到留痕落库之间有一个空窗；同一空窗里的并发请求会读到同一个 used，
# 于是都能通过（P2 #17，免费档 1 次/天会被放成 N 次）。
# 键只活在请求进行中，正常路径 release 立即清零，TTL 只是进程崩溃时的兜底。
MOOD_ANALYSIS_INFLIGHT_TTL = 180

# 语音 B / B04：第四池按时长（秒）预占，空窗比情绪分析更长（上传 + ASR 最长 30s）。
VOICE_TRANSCRIBE_INFLIGHT_TTL = 180
VOICE_TRANSCRIBE_PURPOSE = "services.voice.transcribe"
_VOICE_LIMITS = {
    "pro": "pro_daily_voice_seconds",
    "pro_plus": "pro_plus_daily_voice_seconds",
}

# KG-28 三档分析在 ai_generation_runs 里的 purpose（必须与
# backend/services/mood_analysis_service.py 传给 llm.complete 的 purpose 逐字相同；
# 两边不一致的后果是配额永远数不到，免费档变成不限）。
MOOD_ANALYSIS_PURPOSES = (
    "services.mood_analysis.light",
    "services.mood_analysis.explore",
    "services.mood_analysis.deep",
)
# error 那次用户没拿到任何产出，不扣额度；fallback（产出被闸门丢弃后降级）
# 仍然是一次真实消耗，扣。
_MOOD_ANALYSIS_COUNTED_STATUSES = ("ok", "fallback")

# 统一池只数「签到行」会漏掉两类真实消耗：
# 1. 同一本地日重复签到走更新（一日一行），但每次带备注的签到都会再调一次
#    `_interpret`，行数不涨、LLM 照烧；
# 2. 反思草稿（reflection_service）根本不落签到表，此前完全免费。
# 因此统一池除消息/签到行外，还要按 purpose 数 ai_generation_runs：签到看
# max(行数, 解读调用数) 避免同一件事被算两次；反思草稿直接累加。
# purpose 必须与各服务传给 llm.complete 的逐字相同（写岔＝免费档不限次）。
MOOD_INTERPRETATION_PURPOSE = "services.mood.interpretation"
MOOD_DEEP_INTERPRETATION_PURPOSE = "services.mood.deep_interpretation"
MOOD_INTERPRETATION_PURPOSES = (
    MOOD_INTERPRETATION_PURPOSE,
    MOOD_DEEP_INTERPRETATION_PURPOSE,
)
REFLECTION_DRAFT_PURPOSE = "services.reflection.draft"
REFLECTION_DRAFT_PURPOSES = (REFLECTION_DRAFT_PURPOSE,)


class QuotaService:
    """每日配额判定（额度与计数口径均以本模块为准）。"""

    def unified_limit(self, tier: str) -> int:
        """统一池（主动消息 + 签到解读 + 反思草稿）每日上限。"""
        key = _UNIFIED_LIMITS.get(tier)
        return getattr(settings, key) if key else settings.free_daily_messages

    def _chat_round_limit(self, tier: str) -> int:
        """对话轮数每日上限。"""
        key = _CHAT_ROUND_LIMITS.get(tier)
        return getattr(settings, key) if key else settings.free_daily_chat_rounds

    async def daily_usage(self, db: AsyncSession, user: User) -> int:
        """统一池已用量：主动消息 + 签到解读 + 反思草稿（不含对话轮数）。

        签到取 max(签到行数, 解读留痕数)：同日重签只有一行，但每次带备注的签到
        都会真实调用一次 LLM；两口径取大值既不漏计，也不把一次签到算两次。
        反思草稿没有签到行可数，按 purpose 直接累加。
        """
        day_start = local_day_start_utc(user.timezone)
        proactive_used = await chat_repository.count_today(
            db, user.id, role="assistant", message_type="proactive", start=day_start
        )
        mood_rows = await mood_repository.count_since(db, user.id, day_start)
        mood_runs = await generation_run_repository.count_since(
            db, user.id, day_start, MOOD_INTERPRETATION_PURPOSES
        )
        reflection_runs = await generation_run_repository.count_since(
            db, user.id, day_start, REFLECTION_DRAFT_PURPOSES
        )
        return proactive_used + max(mood_rows, mood_runs) + reflection_runs

    async def chat_rounds_today(self, db: AsyncSession, user: User) -> int:
        """对话轮数口径：用户本地今日 chat/stream 的 user 消息数。"""
        day_start = local_day_start_utc(user.timezone)
        return await chat_repository.count_today(
            db, user.id, role="user", start=day_start
        )

    async def is_chat_quota_exceeded(self, db: AsyncSession, user: User) -> bool:
        """对话入口配额判定（chat/stream）：仅对话轮数口径。

        统一池（主动消息 + 签到解读）耗尽不阻断对话——对话入口只受
        chat_rounds_today >= chat_round_limit 约束（B2 修复）。
        """
        return await self.chat_rounds_today(db, user) >= self._chat_round_limit(user.tier)

    async def is_proactive_quota_exceeded(self, db: AsyncSession, user: User) -> bool:
        """统一池（主动消息 / 签到解读 / 反思草稿）是否已耗尽。

        签到/反思入口配额判定；cron 主动消息也走此口径。
        """
        return await self.daily_usage(db, user) >= self.unified_limit(user.tier)

    async def is_daily_quota_exceeded(self, db: AsyncSession, user: User) -> bool:
        """[已弃用，新代码按入口选择 is_chat_quota_exceeded /
        is_proactive_quota_exceeded] 合集判定：任一池耗尽即返回 True。

        历史调用方（chat / mood / reflection）共用此函数导致统一池耗尽时
        对话入口也被阻断（B2 缺陷）。保留仅为兼容，行为不变。
        """
        if await self.chat_rounds_today(db, user) >= self._chat_round_limit(user.tier):
            return True
        return await self.is_proactive_quota_exceeded(db, user)

    def _mood_analysis_limit(self, tier: str) -> int:
        """KG-28 三层次分析每日上限。"""
        key = _MOOD_ANALYSIS_LIMITS.get(tier)
        return getattr(settings, key) if key else settings.free_daily_mood_analyses

    async def mood_analysis_used_today(self, db: AsyncSession, user: User) -> int:
        """KG-28 分析已用量：用户本地今日在 ai_generation_runs 里的分析调用条数。

        计数窗口用 `local_day_start_utc(user.timezone)`，与另外两个池同一口径——
        三个池若各按不同日历切法统计，主页就会出现「还有额度」和「已用完」同时成立。
        """
        day_start = local_day_start_utc(user.timezone)
        return await generation_run_repository.count_since(
            db,
            user.id,
            day_start,
            MOOD_ANALYSIS_PURPOSES,
            statuses=_MOOD_ANALYSIS_COUNTED_STATUSES,
        )

    async def is_mood_analysis_quota_exceeded(self, db: AsyncSession, user: User) -> bool:
        """KG-28 分析入口配额判定（独立池，与统一池/对话轮数互不影响）。"""
        return await self.mood_analysis_used_today(db, user) >= self._mood_analysis_limit(
            user.tier
        )

    def _mood_analysis_inflight_key(self, user_id: str) -> str:
        return f"quota:mood_analysis:inflight:{user_id}"

    async def reserve_mood_analysis(self, db: AsyncSession, user: User) -> bool:
        """分析前的原子预占：成功返回 True，调用方必须在 finally 里 release。

        判定用 `used + inflight`：used 是 DB 里已落痕的条数，inflight 是「已通过、
        还没落痕」的并发请求数。先自增再判定，超额立刻归还——顺序反过来就还是
        先查后写的空窗。Redis 故障时放行（fail-open），退回仅按 DB 计数：
        配额是成本熔断，不是安全边界，Redis 挂掉不该让整个分析入口不可用。
        """
        used = await self.mood_analysis_used_today(db, user)
        limit = self._mood_analysis_limit(user.tier)
        if used >= limit:
            return False
        inflight = await redis_client.incr_with_ttl(
            self._mood_analysis_inflight_key(user.id),
            MOOD_ANALYSIS_INFLIGHT_TTL,
            fail_open=True,
        )
        if inflight == 0:
            return True
        if used + inflight > limit:
            await redis_client.decr_floor_zero(
                self._mood_analysis_inflight_key(user.id), fail_open=True
            )
            return False
        return True

    async def release_mood_analysis(self, user: User) -> None:
        """归还预占。正常路径与异常路径都要调（finally），否则额度泄漏到 TTL。"""
        await redis_client.decr_floor_zero(
            self._mood_analysis_inflight_key(user.id), fail_open=True
        )

    def _voice_limit(self, tier: str) -> int:
        """语音转写每日秒数上限（第四池，独立于另外三池）。"""
        key = _VOICE_LIMITS.get(tier)
        return getattr(settings, key) if key else settings.free_daily_voice_seconds

    async def voice_seconds_today(self, db: AsyncSession, user: User) -> int:
        """语音已用秒数：本地今日 voice.transcribe 留痕 meta.audio_seconds 之和。

        口径与另外三池一致用 local_day_start_utc(user.timezone)——四个池若各按不同
        日历切法统计，界面会出现「还有额度」和「已用完」同时成立。
        """
        day_start = local_day_start_utc(user.timezone)
        return await generation_run_repository.sum_meta_int_since(
            db,
            user.id,
            day_start,
            (VOICE_TRANSCRIBE_PURPOSE,),
            "audio_seconds",
        )

    async def is_voice_quota_exceeded(self, db: AsyncSession, user: User) -> bool:
        return await self.voice_seconds_today(db, user) >= self._voice_limit(user.tier)

    def _voice_inflight_key(self, user_id: str) -> str:
        return f"quota:voice:inflight:{user_id}"

    async def reserve_voice_seconds(
        self, db: AsyncSession, user: User, seconds: int
    ) -> bool:
        """ASR 前原子预占秒数：True=放行（调用方必须 finally release），False=超额。

        与 reserve_mood_analysis 同构：先自增再判定 used + inflight，超额立刻归还。
        Redis 故障 fail-open——配额是成本熔断不是安全边界，日总量仍由 DB 兜底。
        """
        estimate = max(1, math.ceil(seconds))
        used = await self.voice_seconds_today(db, user)
        limit = self._voice_limit(user.tier)
        if used >= limit:
            return False
        inflight = await redis_client.incr_by_with_ttl(
            self._voice_inflight_key(user.id),
            estimate,
            VOICE_TRANSCRIBE_INFLIGHT_TTL,
            fail_open=True,
        )
        if inflight == 0:
            return True
        if used + inflight > limit:
            await redis_client.decr_by_floor_zero(
                self._voice_inflight_key(user.id), estimate, fail_open=True
            )
            return False
        return True

    async def release_voice_seconds(self, user: User, seconds: int) -> None:
        """归还预占（正常与异常路径都调）；Redis fail-open 下静默跳过。"""
        await redis_client.decr_by_floor_zero(
            self._voice_inflight_key(user.id), max(1, math.ceil(seconds)), fail_open=True
        )

    async def mood_analysis_quota(self, db: AsyncSession, user: User) -> dict:
        """给响应的 quota 块：{used, limit}。

        由**调用后**读取才有意义（本次调用的留痕行已由 record_run 独立提交），
        所以响应里的 used 含这一次——用户看到的「今天用了 1 次」是他刚点的那次。
        """
        return {
            "used": await self.mood_analysis_used_today(db, user),
            "limit": self._mood_analysis_limit(user.tier),
        }


quota_service = QuotaService()
