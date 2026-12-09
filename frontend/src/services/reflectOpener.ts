/**
 * 反思入口「今日开场」识别（T10）。
 *
 * 边界（D3 拍板）：proactive 已经在对话流里渲染了，本模块只给它一个可判定的身份。
 * 不插入消息、不读接口、不调 AI、不过安全闸（内容在生成/落库时已过闸）。
 * 断网可用：全部判据只依赖传入的 messages 与 now。
 */
import { toLocalDate } from '../utils/datetime';

/** 识别所需的最小消息形状；ChatMessage 天然兼容（便于纯测，不拉进 RN 依赖）。 */
export interface OpenerMessage {
  id: string;
  role: 'user' | 'ai';
  content: string;
  created_at?: string;
  message_type?: string | null;
  isDraft?: boolean;
  isOpener?: boolean;
}

/** 开场五态，与 T20 埋点映射的 source 同枚举。 */
export type OpenerSource = 'proactive' | 'draft' | 'library' | 'placeholder' | 'none';

/** 当天 proactive 的处置结果，与 T20 埋点映射的 result 同枚举。 */
export type ProactiveOutcome = 'pending' | 'answered' | 'skipped';

export interface OpenerState {
  source: OpenerSource;
  outcome: ProactiveOutcome;
  /** 仅 source=proactive 时非空；整条显示，不拆 opener 与 discovery_desc。 */
  opener: OpenerMessage | null;
}

/**
 * 从已有 messages 里识别「今天的开场」。
 *
 * 三条判据缺一不可：
 * 1. message_type === 'proactive'——旧行/本地缓存缺该列时无法识别，不靠内容猜；
 * 2. created_at 的本地日为今天——不加 expires_at 字段，「过期」是展示属性不是数据属性；
 * 3. 其后没有任何用户消息——已回复或已另起话题，问题即作废。
 *
 * 倒序取最新一条：一天一条是铁律；若历史脏数据出现多条，以最新为准。
 */
export function findTodayOpener(
  messages: ReadonlyArray<OpenerMessage>,
  now: Date | string = new Date(),
): OpenerMessage | null {
  const today = toLocalDate(now);
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (m.role !== 'ai' || m.message_type !== 'proactive') continue;
    // 缺 created_at 就无法证明是「今天」——宁可不识别，也不把历史消息当今日开场。
    if (!m.created_at || toLocalDate(m.created_at) !== today) continue;
    if (messages.slice(i + 1).some((later) => later.role === 'user')) return null;
    return m;
  }
  return null;
}

/**
 * 五态判定 + 当天 proactive 处置结果，一次给出埋点需要的 source/result 两个维度。
 *
 * 优先级：proactive > draft > library > placeholder > none。
 * 降级一律不用 AI 生成（PRD P0-F01 §4「宁可不发也不发泛泛问候」）。
 */
export function resolveOpenerState(params: {
  messages: ReadonlyArray<OpenerMessage>;
  now?: Date | string;
  /** 默认从 messages 里的 isDraft 推导；T12 改草稿逻辑后可显式覆盖。 */
  hasDraft?: boolean;
  /** T12 接入提示库后由调用方传入；本 task 不读提示库，默认 false。 */
  hasLibraryPrompt?: boolean;
  /** 是否允许静态占位兜底；关掉后无前置内容时返回 none。 */
  placeholderEnabled?: boolean;
}): OpenerState {
  const now = params.now ?? new Date();
  const opener = findTodayOpener(params.messages, now);
  if (opener) return { source: 'proactive', outcome: 'pending', opener };

  // 当天有 proactive 但已被回复/另起话题：呈现态空缺，但覆盖率必须算「有」。
  // 这一维是 T03 回答率/无视率的分母来源，只看 source 会把它误算成「当天没有」。
  const today = toLocalDate(now);
  const hadProactiveToday = params.messages.some(
    (m) => m.role === 'ai' && m.message_type === 'proactive'
      && !!m.created_at && toLocalDate(m.created_at) === today,
  );
  if (hadProactiveToday) return { source: 'none', outcome: 'answered', opener: null };

  if (params.hasDraft ?? params.messages.some((m) => m.isDraft)) {
    return { source: 'draft', outcome: 'skipped', opener: null };
  }
  if (params.hasLibraryPrompt) {
    return { source: 'library', outcome: 'skipped', opener: null };
  }
  if (params.placeholderEnabled === false) {
    return { source: 'none', outcome: 'skipped', opener: null };
  }
  return { source: 'placeholder', outcome: 'skipped', opener: null };
}
