# 语音 B（应用内录音 + 转写）详细实现方案

- 日期：2026-12-09（v2，2026-12-09 修订）
- 对应 task：`T60`（前端）+ `B04`（后端）
- 状态：**PROPOSAL v2 / 待 Jeffery review，未动代码**
- 前置：`T01` 真机验证（等服务部署打包）、`T43` 排期决策
- 定位：语音 A（系统听写）的**全量覆盖补位**，不是替代

---

## v1 → v2 变更说明

| 项 | v1 | v2 | 原因 |
|---|---|---|---|
| **ASR 模型** | `paraformer-v2`（0.00008 元/秒） | **`qwen3-asr-flash`**（0.00022 元/秒） | **v1 的模型与「不落盘」物理互斥**：paraformer-v2 只收 `file_urls`（HTTP/OSS URL），不收音频流；官方文档明写「临时 URL 请勿用于生产环境」「文件上传凭证接口限流 100 QPS 且不支持扩容，请勿用于生产环境」。qwen3-asr-flash 支持 **Base64 Data URI**、**同步返回**，是唯一真正满足「不落盘」的官方路径 |
| 路线 B 否掉的理由 | 绑在 `react-native-iap` 付费链路上 | 更正为「密钥进客户端 = 必然泄露」本身 | 论证不严谨：付费链路是用户付你钱、密钥泄露是别人花你钱，两者不冲突。真正理由是 IPA 解包 + 内存 dump 是常规操作 |
| 防刷量 | 只靠配额第四池 | **配额 + 每分钟频率限制 + 强制鉴权** | 配额是「日总量熔断」，防不住单用户一分钟打 100 次；路线 A 的真实攻击面不是密钥被劫持，是**伪造用户刷 ASR 账单** |
| 同意第 3 处 | 「POST 白名单必须同步，否则 API 拒收」 | **不用改** | `consent_service.py:68` 校验的是 `CONSENT_PURPOSES`（`consent.py:31` 从枚举自动派生），没有独立白名单 |
| 同意校验函数 | 未指定 | **新写 `require_voice_consent` 查台账** | 不能复用 `require_ai_consent`（`user_service.py:276-286` 读 `user.ai_consent` 布尔位），而 `voice_processing` 登记为 `None`，没有布尔位可读 |
| 配额实现 | 「新增第四池按时长计」 | **需新写 sum 查询 + 必须预占** | 三池全是 `func.count()` 数行数（`generation_run_repository.py:22-47`），`AiGenerationRun` **无音频时长字段**；且转写是长耗时操作，空窗比情绪分析更长，不预占会被并发刷穿 |
| 配额数值 | free 120s / pro 900s | free **180s** / pro 900s / pro_plus **1800s** | 单价涨 2.75 倍后成本仍可忽略（180s ≈ 0.04 元），约束是体验不是成本 |
| 后处理 | 三条保守约束 | 追加 **`enable_itn=false`** | ITN 会把「一百二十三」改写成「123」，与「纠错权交给用户」冲突 |
| 不落盘的表述 | 「内存转发后立即丢弃」 | **「不落持久存储；OS 临时文件进程退出即消失」** | FastAPI `UploadFile` 用 `SpooledTemporaryFile`，**超 1MB 自动溢写磁盘**。严格意义的纯内存中转需绕过 `UploadFile` 自解析 `request.stream()`，代价与风险都不小。文档不写做不到的话 |
| 「不落盘」收益 | 撤回同意无需删音频 | **仅在 qwen3-asr-flash 路线成立**；若改回 paraformer-v2 + OSS，此收益消失 | 这是选型的连带后果，不是独立优点 |

---


## 0. 先纠正 v3 文档的两处错误技术假设

v3 §P2 写「依赖：新增 `expo-av` + ASR 服务」。**核代码后发现两处错：**

### 错误 1 · `expo-av` 在 Expo SDK 58 已废弃，不能用

- 本项目 `frontend/package.json`：`expo 58.1.1` / `react-native 0.88.1`
- `expo-av` 已被 `expo-audio` 取代（Expo 官方迁移指南：从 `Audio.Recording.createAsync` → `useAudioRecorder` / `AudioModule.requestRecordingPermissionsAsync`）
- API 形态完全不同，不是换个 import 的事：

| 能力 | `expo-av`（旧） | `expo-audio`（SDK 58） |
|---|---|---|
| 录音对象 | `new Audio.Recording()` + `createAsync(preset)` | `useAudioRecorder(RecordingPresets.HIGH_QUALITY)` |
| 权限 | `Audio.requestPermissionsAsync()` | `AudioModule.requestRecordingPermissionsAsync()` |
| 音频模式 | `Audio.setAudioModeAsync({ allowsRecordingIOS })` | `setAudioModeAsync({ allowsRecording: true })` |
| 停止取 URI | `stopAndUnloadAsync()` → `getURI()` | `recorder.stop()` → `recorder.uri` |
| 生命周期 | 手动 `unloadAsync` | Hook 自动清理 |

- **配置方式也变了**：`expo-audio` 需要在 `app.json` 的 `plugins` 里注册（`microphonePermission` + `recordAudioAndroid`），不是 `expo-av` 时代的 `infoPlist` 手写。
- 当前 `app.json` 的 `plugins` 只有 4 项（`react-native-iap` / `expo-apple-authentication` / `expo-notifications` / `withCocoaPodsMirror`），**没有任何音频插件**；`ios.infoPlist` 只有 `UIBackgroundModes: remote-notification`，**无 `NSMicrophoneUsageDescription`**；`android.permissions` 未配置。

### 错误 2 · 「+ ASR 服务」低估了后端缺口

后端**完全没有**音频相关能力，核了四处：

| 缺口 | 位置 | 现状 |
|---|---|---|
| 无上传端点 | `backend/routers/*.py` | 全仓 `grep UploadFile\|multipart` **零命中** |
| 无转写能力 | `backend/ai/` | `grep whisper\|asr\|transcri\|paraformer` 只命中 `mq/config.py` 的注释文字，**无实现** |
| 无音频存储 | — | 无对象存储配置（`supabase_url` 存在但未用于音频） |
| 无音频同意项 | `backend/models/consent.py:16-22` | `ConsentPurpose` 六个枚举里**没有语音相关项** |

**所以 B04 不是「接一个 ASR」，是「建一条上传 + 转写 + 同意 + 配额 + 存储」的完整链路。**

---

## 1. 方案选型：三条路，先拍板

### 路线对比

| 维度 | **A · 服务端转写（推荐）** | B · 客户端直连 ASR | C · 端侧离线转写 |
|---|---|---|---|
| 音频上传 | 必须（临时） | 必须（到第三方） | 不需要 |
| ASR 成本 | 后端承担，可控 | 客户端直付，密钥下发风险 | 零 |
| 密钥安全 | ✅ 密钥留后端 | ❌ ASR 密钥要进客户端 | ✅ |
| 隐私链路 | 音频经我方服务器（可立即删除） | 音频直送第三方 | ✅ 最强 |
| 离线可用 | ❌ | ❌ | ✅ |
| 实现复杂度 | 中 | 低 | 高（模型体积、包大小） |
| 中英混排 | 后端可做后处理校正 | 难 | 难 |

**推荐 A。** 决定性理由是**密钥安全**：B 路线要求把 ASR 密钥下发到客户端，而 IPA 解包 + 内存 dump 是常规操作，**密钥进客户端等于必然泄露**——不是「可能被提取」。C 路线（端侧模型）在 RN 上要引入 whisper.cpp 类原生库，包体积 + 首次下载模型的问题在当前阶段不值得。

> **更正 v1 的论证**：v1 把 B 的风险绑在「本项目已有 `react-native-iap` 付费链路」上，这个因果不成立——付费链路是用户付我们钱，密钥泄露是别人花我们钱，两者不冲突。真正的理由就是上面那句：**密钥进客户端 = 必然泄露**。

### 路线 A 的真实攻击面：不是密钥被劫持，是刷量

前端零密钥已核实（`grep "sk-\|api_key\|DASHSCOPE" frontend/src` 零命中），所以「抓包拿密钥」「逆向 IPA 提取密钥」这两个攻击面**在路线 A 下不存在**。真实风险是第三种：

**任何注册用户都能调 `/voice/transcribe`，ASR 成本落我们头上。**

所以防线是三层的，缺一不可：

| 防线 | 作用 | 缺了会怎样 |
|---|---|---|
| **强制鉴权**（`get_current_user`） | 防未登录刷量 | 匿名可打接口，成本无上限 |
| **配额第四池 + 时长计** | 日总量熔断 | 单账号可打满日额度 |
| **每分钟频率限制**（建议 6 次/分/用户） | 防单账号瞬时并发 | 配额是日总量，**防不住一分钟打 100 次** |

第三层是 v1 缺的。qwen3-asr-flash 的 RPM 限流是 100（阿里云侧，按账号），我方也必须自己限——正常说话是串行的，6 次/分钟远够。

### ASR 模型选型：**「不落盘」是选型的硬约束**

v1 选 `paraformer-v2`，**核官方文档后发现它与 V4「音频永不落盘」物理互斥。**

阿里云 `paraformer-recorded-speech-recognition-restful-api` 对 `file_urls` 的原文：

> `file_urls` array[string] **是** 待识别文件 URL 列表，支持 HTTP/HTTPS 协议，**单次请求仅支持 1 个 URL**
> **重要**：若录音文件存储在阿里云 OSS，使用 RESTful API 方式支持使用以 `oss://` 为前缀的临时 URL。**重要：临时 URL 有效期 48 小时，过期后无法使用，请勿用于生产环境。**；**文件上传凭证接口限流为 100 QPS 且不支持扩容，请勿用于生产环境、高并发及压测场景。**；**生产环境建议使用阿里云 OSS 等稳定存储。**

结论：**paraformer-v2 只收 URL，不收音频流。** 用它就必须先把音频放到公网可达处——要么我方 OSS（= 落盘，且后端零 OSS 依赖：`requirements.txt` 无 `oss2`/`boto3`，`config.py` 只有未用于音频的 `supabase_url`），要么 DashScope 临时凭证接口（官方明说生产环境勿用）。**「内存转发后丢弃」在 paraformer-v2 上做不到。** 且它是异步两段式（提交任务 → 轮询 `task_id`），不是同步返回。

| 出路 | 模型 | 能否不落盘 | 代价 |
|---|---|---|---|
| **① 换模型（推荐）** | **`qwen3-asr-flash`** | ✅ **真能做** | 单价 0.00022 元/秒，比 paraformer-v2 贵 2.75 倍；同步返回、支持 Base64 |
| ② 保留 + 引 OSS | `paraformer-v2` | ❌ 落盘 | 引 OSS SDK + bucket + 生命周期规则 + 撤回同意删音频；放弃「不落盘」及其全部收益 |
| ③ 保留 + 临时凭证 | `paraformer-v2` | ❌ 落第三方 | 官方明说生产环境勿用、100 QPS 不可扩容。**不该选** |

**① 的关键依据**（阿里云 `qwen-asr-api-reference` 原文）：

> `input_audio.data` 支持公网可访问的音频文件 URL 和 **Base64 Data URI**，不支持直接传入本地文件绝对路径。本地音频文件需先读取并编码为 Data URI。

同步调用、Base64 直塞请求体、音频完全不落任何持久存储——**这是唯一真正满足 V4 的官方路径。**

### 模型参数对比（路线 A 内部）

| 模型 | 价格 | 形态 | 适配度 |
|---|---|---|---|
| **`qwen3-asr-flash`** | 0.00022 元/秒（华北2） | 同步 · Base64/URL | ✅ **推荐**：同步返回、Base64 直塞、10MB / 5min 上限够用、多语种+方言 |
| `paraformer-v2` | 0.00008 元/秒 | 异步 · 仅 URL | ❌ 与「不落盘」互斥 |
| `paraformer-realtime-v2` | 0.00024 元/秒 | WebSocket 实时 | 实时性好但贵，且本场景录完再转即可 |
| `fun-asr` 系列 | 约 0.34 元/小时 | 端到端大模型 | 噪声/方言更强，但单价近 8 倍 |

**成本量级**：90 秒录音 `qwen3-asr-flash` ≈ 0.0198 元，`paraformer-v2` ≈ 0.0072 元。**单次差 0.013 元，日均 100 次约 1.3 元。** 用 2.75 倍单价换掉「OSS 引入 + 异步轮询 + 撤回删除难题」，我认为值。

**限制必须按 Base64 后算**：官方要求编码后 ≤ 10MB，原始音频约需 ≤ 7.5MB。90 秒 16kHz 单声道 m4a 通常 1–2MB，安全余量充足。

> ⚠️ **两处必须动手前复核**：
> 1. **价格与下线公告**——阿里云有明确的模型下线周期；`qwen3-asr-flash` 存在稳定别名与日期快照（`-2025-09-08`）并存的情况，不要把快照 ID 写死进请求构造器。
> 2. **`qwen3-asr-flash` 的 Base64 路径我没有实测过**——只在文档层面核实。**B04-2 的第一步就该是拿一段真音频跑冒烟**（编码体积 + 识别质量 + 中英混排表现），这是唯一能证伪的环节。

---


## 2. 整体架构

```
┌─ 前端 ────────────────────────────────────────────┐
│                                                    │
│  长按输入框 → 请求麦克风权限（首次）               │
│      ↓                                             │
│  VoiceRecorder（expo-audio）                       │
│      ↓ 录音中：波形/计时 UI                        │
│  松手 → recorder.stop() → cache 目录临时文件       │
│      ↓                                             │
│  POST /voice/transcribe（multipart 上传）          │
│      ↓ 同步返回（qwen3-asr-flash，无轮询）         │
│  转写文本 → 填入输入框（**可编辑**）               │
│      ↓                                             │
│  用户确认 → 走现有 /chat/stream（零改动）          │
│      ↓                                             │
│  立即删除本地音频文件                              │
└────────────────────────────────────────────────────┘
              ↓ 音频只做内存中转（见 §4.7 的限定）
┌─ 后端 ────────────────────────────────────────────┐
│  0. 鉴权：get_current_user（强制，防匿名刷量）     │
│  1. 频率限制：6 次/分/用户                         │
│  2. 同意校验：voice_processing 台账有效？          │
│  3. 配额校验：语音独立池（**预占**预估时长）       │
│  4. 大小/时长/格式校验（魔数，不信 Content-Type）   │
│  5. 读进内存 → Base64 → 调 qwen3-asr-flash        │
│  6. 后处理（保守）+ 按实际时长落痕 + release 预占  │
│  7. 返回文本；**音频不落任何持久存储**             │
└────────────────────────────────────────────────────┘
```

**核心设计原则：音频不落任何持久存储。** 转写完即丢弃，只保留转写文本。

理由：音频含嗓音、语气、背景声，是可定位用户的生物特征级数据；`consent.py` 的台账设计说明项目对同意链路是认真的，音频存储会带来「撤回同意时要不要删音频」的新问题——**不存就没有这个问题**。

**⚠️ 但必须如实说明承诺边界（v1 写「内存转发后立即丢弃」是做不到的）：**

- **前端**：录音只能录到文件（`expo-audio` 无法录到内存），所以**客户端必然有临时文件**。能保证的是：写在 `cacheDirectory`（非 Documents，不进 iCloud/iTunes 备份）+ 用完立即删。
- **后端**：FastAPI `UploadFile` 底层是 `SpooledTemporaryFile`，**超过 1MB 自动溢写到磁盘临时文件**。90 秒 m4a 约 1–2MB，**会触发溢写**。要做到严格纯内存，需绕过 `UploadFile` 自解析 `request.stream()`——代价与出错风险都不小。

**因此文档承诺的是**：「不落任何持久存储；OS 临时文件在进程退出/请求结束后消失，用户与第三方均不可访问」。这在合规上站得住（临时文件不是「保存」），隐私文案写「录音只用于转写，不会保存」也成立——但**不要在对外材料里写「纯内存转发」**。

**这个承诺仅在 `qwen3-asr-flash` 路线下成立。** 若改回 paraformer-v2 + OSS，音频会落到 OSS 桶，「撤回同意无需删音频」这个收益直接消失（见 §1）。

---


## 3. 前端实现（T60）

### 3.1 依赖与配置

```bash
cd frontend && npx expo install expo-audio
```

`app.json` 增量（**注意 `plugins` 数组要加项，不是改 `infoPlist`**）：

```json
{
  "expo": {
    "plugins": [
      "react-native-iap",
      "expo-apple-authentication",
      "expo-notifications",
      ["./plugins/withCocoaPodsMirror.js"],
      ["expo-audio", {
        "microphonePermission": "ClosenAI 需要麦克风权限，把你说的话转成文字。录音只用于转写，不会保存。",
        "recordAudioAndroid": true
      }]
    ]
  }
}
```

- **文案必须说清「不保存」**——这是隐私承诺，写进 `NSMicrophoneUsageDescription` 会被 App Store 审核看到
- iOS 需 `NSMicrophoneUsageDescription`（由插件注入）；Android 需 `RECORD_AUDIO`（`recordAudioAndroid: true`）
- ⚠️ **本机 iOS 原生构建有已知网络 blocker**（见项目记忆）：加原生依赖后 `pod install` 需在 Jeffery 自己的终端跑，agent 会话里会卡在 `prepare_command` 的批量删除钩子上

### 3.2 录音服务（新增 `frontend/src/services/voiceRecorder.ts`）

```ts
import { AudioModule, RecordingPresets, setAudioModeAsync } from 'expo-audio';

// 录音时长上限：90 秒。理由见 §3.5
export const MAX_RECORD_MS = 90_000;
// 低于此时长视为误触，不上传
export const MIN_RECORD_MS = 800;

export type VoiceError =
  | 'permission_denied'      // 用户拒绝或系统限制
  | 'too_short'              // 误触
  | 'too_long'               // 超时长上限
  | 'transcribe_failed'      // 网络/ASR 失败
  | 'consent_required';      // 未同意语音处理

/** 申请录音权限 + 切音频模式。返回是否可用。 */
export async function ensureRecordingReady(): Promise<boolean> {
  const status = await AudioModule.requestRecordingPermissionsAsync();
  if (!status.granted) return false;
  await setAudioModeAsync({
    allowsRecording: true,
    playsInSilentMode: true,
  });
  return true;
}
```

**录音组件**（`frontend/src/components/VoiceInputButton.tsx`）用 `useAudioRecorder` Hook，状态机四态：`idle` / `recording` / `transcribing` / `error`。

**触发方式**：**长按 = 听写**（v3 已记录，避开与双击指令冲突）。

**必须处理的边界**：

| 场景 | 处理 |
|---|---|
| 权限被拒 | 不反复弹窗，给一句引导去设置 |
| 屏幕使用时间限制麦克风 | 同上，`canAskAgain === false` 时直接引导设置 |
| 录音中被来电打断 | `useAudioRecorderState` 的 `isRecording` 变化时清理临时文件 |
| App 切后台 | 停止录音并清理，不后台续录 |
| 录音 < 800ms | 视为误触，静默取消，不上传不报错 |
| 录音达 90s | 自动停止并继续转写（不是报错） |
| 转写失败 | 提示「没听清，再试一次」，**不丢已录内容**（音频文件保留到用户重试或放弃） |
| 用户取消 | 立即删文件 |

### 3.3 上传与转写（新增 `frontend/src/services/voiceTranscribe.ts`）

```ts
export async function transcribeAudio(uri: string, durationMs: number): Promise<string> {
  const form = new FormData();
  form.append('audio', { uri, name: 'voice.m4a', type: 'audio/m4a' } as any);
  form.append('duration_ms', String(durationMs));
  const res = await request<{ text: string }>('/voice/transcribe', {
    method: 'POST',
    body: form,
  });
  return res.text;
}
```

**⚠️ 已核实：`request()` 必须改，否则 FormData 一定失败。**

`frontend/src/services/api.ts:195-210` 的 `getHeaders()` **硬编码** `Content-Type: application/json`：

```ts
const headers: Record<string, string> = {
  'Content-Type': 'application/json',   // ← 硬编码
  'X-Language': ...,
  'X-Client-Platform': ...,
  'X-Trace-Id': ...,
};
```

而 `:267-273` 的 `request()` 无条件合并这个 header：

```ts
fetch(`${API_BASE}${path}`, {
  ...fetchOptions,
  headers: { ...getHeaders(), ...(fetchOptions.headers ?? {}) },
});
```

**后果**：给 FormData 请求带上 `Content-Type: application/json` 会让服务端拿不到 multipart boundary，**请求必挂**。且 `request()` 本身**没有** `body instanceof FormData` 的分支。

**改法（最小侵入，不影响现有 30+ 个 JSON 调用点）**：

```ts
// getHeaders() 增加一个开关，或在 request() 里判断
const isFormData = typeof FormData !== 'undefined' && fetchOptions.body instanceof FormData;
headers: {
  ...getHeaders(isFormData),   // isFormData 时不写 Content-Type，让 fetch 自动带 boundary
  ...(fetchOptions.headers ?? {}),
}
```

`getHeaders()` 里仅跳过 `Content-Type` 一行，`X-Language` / `X-Client-Platform` / `X-Trace-Id` / `Authorization` 全部保留——**这几个 header 一个都不能丢**（trace id 有服务端消毒闸，language 决定文案）。

> 这条修正了 v3 与本方案初稿「`request()` 可能支持 FormData」的含糊说法：**它不支持，且不改必挂。**

### 3.4 转写结果进输入框（关键设计）

**转写文本必须让用户可编辑，不能直接发送。** 三条理由：

1. **ASR 必然有错**。中英混排术语、人名、口语化表达都是高错区（v3 已记录「模型倾向按音近字纠正」）。直接发送等于把错误固化进记忆层。
2. **符合「不要马上转写成文字，先把东西赶出脑子」的实践**——但产品上要让用户看到并确认自己的话。
3. **保留编辑权 = 保留控制感**。用户可以只留一半，也可以全删重写。

流程：转写完成 → 文本填入 `input` state（复用现有 `value`/`onChangeText` 受控输入框）→ 用户确认 → 走现有发送链路（`ReflectScreen.tsx:328-342`，**零改动**）。

### 3.5 关键参数与理由

| 参数 | 取值 | 理由 |
|---|---|---|
| 最大录音时长 | 90 秒 | 超过后 `content` 4000 字上限（`schemas.py:22`）会溢出；90s 语音约 300–450 字，留足余量 |
| 最小时长 | 800ms | 长按误触过滤 |
| 单文件大小上限 | **5 MB** | **Base64 后约 6.7MB，低于 `qwen3-asr-flash` 的 10MB 上限**（官方按编码后计），留足余量 |
| 音频格式 | m4a（AAC） | iOS/Android 原生默认，体积小，无需转码 |
| 采样率 | 16kHz 单声道 | ASR 不需要高保真；降采样减少上传体积与耗时 |
| 并发 | 单条 | 用户说话是串行的，不做并发录音 |
| 临时文件 | `FileSystem.cacheDirectory` | 系统可回收；非 Documents 目录，**不进 iCloud/iTunes 备份**；转写完成后立即 `deleteAsync` |
| 频率限制 | **6 次/分钟/用户**（后端执行） | 配额是日总量熔断，**防不住单账号一分钟打 100 次**（v1 缺这条） |

### 3.6 隐私实现（前端侧）

- 临时文件写在 cache 目录，转写成功后**立即删除**（不等 GC）
- 取消/失败/离开页面时清理（`useEffect` 卸载钩子）
- **转写失败时不立刻删**——否则用户重录一遍白说。规则：保留到用户重试或离开页面，**但绝不超过当前会话**
- **音频内容绝不进埋点**——`track()` 白名单（`analytics.ts:22-42`）本身不含内容字段，`voice_dictation_used` 只上报 `value`（时长）
- 不进本地 SQLite（现有 schema 无音频表，也不要加）

**⚠️ 如实说明**：`expo-audio` 只能录到文件，**客户端必然产生临时文件**。「不落盘」在前端的准确含义是「不落持久存储 + 用完即删」，隐私文案写「录音只用于转写，不会保存」成立，但不要写「纯内存」。


### 3.7 与现有链路的衔接

| 衔接点 | 现状 | 是否改动 |
|---|---|---|
| 输入框 | `ReflectScreen.tsx:852-861` 受控 multiline | **零改动**，转写文本走 `setInput` |
| 发送 | `ReflectScreen.tsx:328-342` | **零改动** |
| 草稿/清空判断 | 依赖 `value`/`onChangeText` | **零改动** |
| 离线补投 | `chatOutboxRepository.ts:4-5` `ChatOutboxMessageType = 'reply' \| 'mood_checkin'` | **零改动**（转写后就是普通 `reply`） |
| 同意检查 | `chat.py:72` `require_ai_consent` | 语音需**独立**同意项（见 §4.4） |
| 配额 | `quota_service.py` 三池 | 语音转写**独立第四池 + 预占**（见 §4.5） |
| 频率限制 | 无 | **新增**（6 次/分/用户） |

**重要：语音 B 不碰发送链路。** 转写只是「帮你把话打进输入框」，之后的一切走现有路径。这把改动面和回归风险压到最小。

---

## 4. 后端实现（B04）

### 4.1 缺口与对应工作

| 缺口 | 工作项 | 规模 |
|---|---|---|
| 无上传端点 | `POST /voice/transcribe`（multipart） | 新增 router |
| 无转写能力 | `backend/ai/asr.py` `qwen3-asr-flash` Base64 客户端 | 新增模块 |
| 无音频存储 | **不做**（转写完即丢弃，不落持久存储） | 零 |
| 无语音同意项 | `ConsentPurpose` 加枚举 + `require_voice_consent` + `CONSENT_TEXT_VERSION` v2 | 改模型（**无迁移**：台账是既有表，加枚举不改 schema） |
| 无频率限制 | 每用户 6 次/分钟 | 新增（防刷量第三层） |
| 配额无时长口径 | `sum_meta_int_since` + 第四池 + 预占 | 改仓储 + 改服务 |

### 4.2 端点设计

```python
# backend/routers/voice.py（新增）
@router.post("/voice/transcribe")
async def transcribe(
    request: Request,
    audio: UploadFile = File(...),
    duration_ms: int = Form(...),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user),          # 强制鉴权：防匿名刷量
    language: str = Depends(get_request_language),
):
    """语音转写。音频转写完即丢弃，不落任何持久存储。

    校验顺序（任一失败即返回，不消耗 ASR 成本）：
    0. 鉴权（Depends 已完成）
    1. 频率限制：每用户 6 次/分钟
    2. 同意：voice_processing 台账有效（require_voice_consent）
    3. 配额：语音独立池未耗尽，并**预占**预估时长
    4. 格式/大小/时长：魔数 + 白名单 + 硬上限
    5. 读进内存 → Base64 → 调 qwen3-asr-flash（同步）
    6. 后处理 → 按**实际**时长落痕 → release 预占
    """
```

**校验顺序刻意如此**——频率、同意、配额都在调 ASR 之前，省钱也省得明白。

**⚠️ `finally` 必须 release 预占**，否则额度泄漏到 TTL（照 `quota_service.py:212-216` 的 `release_mood_analysis` 写法）。

### 4.3 ASR 客户端（新增 `backend/ai/asr.py`）

- 用 `httpx` 直连 DashScope `qwen3-asr-flash`，**不走 `backend/ai/llm.py`**——llm.py 是 chat/embedding 的统一入口，ASR 是另一种模态，混进去会污染那张 `MODEL_CONSTRAINTS` 能力表
- **但要遵守项目约定**：provider 配置从 `settings` 读，不硬编码 key
- **Base64 Data URI 形态**：`data:audio/m4a;base64,{b64}` 塞进 `messages[].content[].input_audio.data`
- **`asr_options.enable_itn = false` 必须显式设置**——ITN 会把「一百二十三」改写成「123」，与 §4.6「纠错权交给用户」冲突
- **不要把日期快照模型 ID 写死**（`qwen3-asr-flash` 存在稳定别名与 `-2025-09-08` 快照并存的情况），用稳定别名 + 配置项可覆盖
- 失败不抛异常到用户：超时/ASR 错误统一返回 5xx 让前端提示「没听清」，并 `logger.warning` 留痕
- 超时：上传 + 转写 30s 上限
- **`logger` 只记时长与错误码，不记音频内容或转写文本**（与 `analytics_service` 口径一致）

**B04-2 的第一步必须是冒烟实测**（v1 缺这一条）：拿一段真音频（建议 30s 中文 + 30s 中英混排），验证三件事——① Base64 编码后体积与 10MB 上限的余量；② 识别质量；③ 中英混排术语是否被音近字改写。**文档层面核实过不等于能跑通，这是唯一能证伪的环节。**

### 4.4 同意链路（**这是最容易漏且最难补的一块**）

`backend/models/consent.py:19-27` 的 `ConsentPurpose` 是**六项枚举**，注释写明：

> `purpose` 的取值集合只有 `ConsentPurpose` 这一处定义（`test_consent_purposes.py` 按它逐值对账 API 与代码里的字面量）。新增用途必须同时：加枚举值、写进 POST 白名单、在 `PURPOSE_LINKED_FLAGS` 里登记对应的布尔位（没有布尔位就留空）。

**⚠️ 已核实两点与 v1 说法不同：**

1. **`test_consent_purposes.py:37-44` 有硬编码基线**（独立证人），加枚举不改基线必红：

```python
# Baseline §14.2 点名的六种用途（测试里硬写一份＝独立证人：枚举单方面增删会在这里红）
BASELINE_PURPOSES = {
    "core_service", "ai_processing", "proactive_push",
    "analytics", "data_export", "model_training",
}
```

该测试断言四件事（docstring 原文）：① 单一来源（代码里 purpose 形状字面量必须是枚举成员，typo 如 `ai_procesing` 会红）；② **每个枚举都有 API 可写**（逐值 `POST /user/consents` 并回读台账行，是「正向证人」不是「搜不到字符串就算过」）；③ **双写不脱钩**（旧端点/新端点/设置 PATCH 三条写路径都要留台账）；④ **注销删得净**（`user_consents` 进 `PURGE_TARGETS`）。

2. **「POST 白名单」这条不用改**（v1 说错了）。`consent_service.py:68` 校验的是 `purpose not in CONSENT_PURPOSES`，而 `CONSENT_PURPOSES`（`consent.py:31`）是 `tuple(p.value for p in ConsentPurpose)` —— **从枚举自动派生，没有独立白名单要同步**。

**所以加 `voice_processing` 实际要动五处：**

| 步骤 | 位置 | 说明 |
|---|---|---|
| 1. 加枚举 | `consent.py:19-27` | `VOICE_PROCESSING = "voice_processing"` |
| 2. 登记布尔位 | `consent.py:37-44` `PURPOSE_LINKED_FLAGS` | **`None`**——语音同意是独立开关，不复用 `ai_consent` |
| 3. 文案版本 | `consent.py:34` `CONSENT_TEXT_VERSION` | **`"v1"` → `"v2"`**（新增用途即文案变更，用户需重新表态） |
| 4. **测试基线** | `test_consent_purposes.py:37-44` `BASELINE_PURPOSES` | **加 `voice_processing`，否则测试必红** |
| 5. 注销清理 | `PURGE_TARGETS` | 确认 `user_consents` 已在其中（测试④会验） |

#### 校验函数必须新写，不能复用 `require_ai_consent`

`user_service.py:276-286` 的 `require_ai_consent` 读的是 `user.ai_consent` **布尔位**。而 `voice_processing` 在第 2 步登记为 `None`——**没有布尔位可读**，所以必须查台账：

```python
# backend/services/consent_service.py 新增
async def require_voice_consent(self, db: AsyncSession, user_id: str) -> None:
    """校验语音处理同意；未同意抛 403。

    走台账而非 users 布尔位——voice_processing 在 PURPOSE_LINKED_FLAGS 里登记为
    None，没有兼容布尔位可读；这也是它与 ai_consent 语义独立的实现层体现。
    """
    row = await consent_repository.get(
        db, user_id, ConsentPurpose.VOICE_PROCESSING.value, CONSENT_TEXT_VERSION
    )
    if row is None or row.granted_at is None or row.revoked_at is not None:
        raise AppException(ErrorCode.VOICE_CONSENT_REQUIRED, "...")
```

**两个坑：**

- **`version` 必须与 `CONSENT_TEXT_VERSION` 逐字一致。** 台账按 `(user_id, purpose, version)` 唯一（`consent.py:71-75`）。升到 `v2` 后，只在 `v1` 表过态的用户**查 `v2` 会查不到 → 判为未同意**。这正是「文案改了要重新表态」的设计意图，但**前端必须能正确引导重新同意**，否则会变成「以前能用语音，现在突然不能用了」。
- **⚠️ 未核实：`ErrorCode` 里有没有可用的错误码。** 需新增 `VOICE_CONSENT_REQUIRED`，并确认前端有对应错误处理分支（`AI_CONSENT_REQUIRED` 应有先例可参照）。**动手前要查 `backend/core/errors.py` 与前端错误码映射。**

#### 为什么不复用 `ai_consent`

- 现有 `ai_consent` 的语义是「AI 处理个人数据」，`AIConsentModal` 的文案也是这个口径
- 语音是**另一类数据**（声纹生物特征级），把两者捆一起意味着：用户想用文字对话就得同意语音处理——这是**过度索取**，合规上站不住
- 独立开关让「不授权语音也能正常打字用产品」，这也符合语音 B「补位而非必需」的定位

#### 撤回同意的语义

撤回 → 台账写 `revoked_at`（`consent_repository.py:62-66`）→ 后续 `/voice/transcribe` 403。

**因为音频不落持久存储，没有「删音频」这一步**——这是 §2 最大的收益。**若改回 paraformer-v2 + OSS，此收益消失，撤回时还得多做一步 OSS 清理。**

### 4.5 配额（独立第四池）

`backend/services/quota_service.py` 现有三池，**事实源全是「数行数」**：

| 池 | 判定函数 | 事实源 |
|---|---|---|
| 对话轮数 | `is_chat_quota_exceeded` | `chat_repository.count_today(role="user")` |
| 统一池 | `is_proactive_quota_exceeded` | `count_today(proactive)` + `mood_repository.count_since` + `generation_run_repository.count_since(purposes)` |
| 情绪分析 | `is_mood_analysis_quota_exceeded` | `generation_run_repository.count_since(MOOD_ANALYSIS_PURPOSES, statuses=("ok","fallback"))` |

**语音转写不能挤进任何一个**：
- 进对话池 → 用户说话会挤掉打字对话额度，荒谬
- 进统一池 → 挤掉主动消息，AI 开场会因用户说话而静默
- 进情绪池 → 语义无关

#### ⚠️ 第四池不能照抄前三池：需要新的计数口径

`generation_run_repository.count_since`（`:22-47`）返回 `func.count()`，**只数条数**。而 `AiGenerationRun`（`backend/models/generation_run.py:28-64`）有 `input_chars` / `output_chars` / `prompt_tokens` / `latency_ms` / `meta`，**但没有「音频时长」字段**。

按时长计费有两条路：

| 路子 | 做法 | 代价 |
|---|---|---|
| **A · 用 `meta` JSON 存时长 + 新写 sum 查询（推荐）** | 转写成功后 `record_run(purpose="services.voice.transcribe", meta=json.dumps({"audio_seconds": 42}))`，配额查 `SUM((meta->>'audio_seconds')::int)` | 不改 schema、不加迁移；但要写新的 repository 方法（`count_since` 只能 count） |
| B · 加 `audio_seconds` 列 | `ai_generation_runs` 新增 `Integer` 列 | 要迁移；`test_canonical_schema.py` 会对账列名，**要连带改测试** |

**倾向 A。** `meta` 本来就是为「附加信息」留的（模型注释原文：「附加信息（JSON 字符串：embed 的 texts 条数与维度等）」），音频时长正是这类信息；不加列就不用碰 `test_canonical_schema.py` 的对账。

**⚠️ A 的代价照说**：`meta` 是 `Text` 存 JSON 字符串，按 `meta->>'audio_seconds'` 求和需要 `jsonb` 转换，且 `ix_ai_generation_runs_purpose_created`（`generation_run.py:62`）**帮不上这个查询**——它只能筛 purpose + created_at，sum 那一列要回表。数据量小无所谓，**日均转写上到万级应改成 B。** 现在按 A 起步，留「量上来再迁移」的触发点。

#### 具体实现

```python
# backend/config.py 新增
free_daily_voice_seconds: int = 180        # 免费每日语音时长
pro_daily_voice_seconds: int = 900
pro_plus_daily_voice_seconds: int = 1800

# backend/services/quota_service.py 新增第四池
VOICE_TRANSCRIBE_PURPOSE = "services.voice.transcribe"

async def voice_seconds_today(self, db, user) -> int:
    """语音已用时长（秒）：用户本地今日 voice.transcribe 留痕里的 audio_seconds 之和。

    口径与另外三池一致用 local_day_start_utc(user.timezone)——四个池若各按不同
    日历切法统计，界面会出现「还有额度」和「已用完」同时成立（照 mood_analysis
    池 :162-167 的同款理由）。
    """
    day_start = local_day_start_utc(user.timezone)
    return await generation_run_repository.sum_meta_int_since(
        db, user.id, day_start, (VOICE_TRANSCRIBE_PURPOSE,), "audio_seconds"
    )

async def is_voice_quota_exceeded(self, db, user) -> bool:
    return await self.voice_seconds_today(db, user) >= self._voice_limit(user.tier)
```

#### 必须预占，不能只做事后计数

情绪分析池有 `reserve_mood_analysis` / `release_mood_analysis`（`:186-216`），注释写明原因：

> DB 里「已用」只在生成留痕落库后才涨，一次分析从通过配额到留痕落库之间有一个空窗；同一空窗里的并发请求会读到同一个 used，于是都能通过（P2 #17，免费档 1 次/天会被放成 N 次）

**语音转写的空窗比情绪分析更长**（上传 + ASR 30s 上限），必须预占：按前端传的 `duration_ms` **预估**时长预占 → ASR 返回后按**实际**时长落痕 → `finally` 里 release 调整差值。

**这一条是核代码后补的，v1 没有。** 不加的话免费档 180 秒可能被并发刷成 N 倍。

#### 额度数值

| tier | 每日秒数 | 依据 |
|---|---|---|
| free | 180 s | 够试 3–5 次 |
| pro | 900 s | 15 分钟 |
| pro_plus | 1800 s | 30 分钟 |

按 `qwen3-asr-flash` 单价，free 档 180s ≈ 0.04 元/用户/天。**成本不是约束，体验才是**——免费档给到这个量级不会被刷爆。

> 数值仍是拍的。**建议先按此上线，看两周实际用量再调**——和 T03 的「先测基线再定阈值」同一原则。

### 4.6 后处理（v3 记录的三个坑 + 一条新增）

转写文本进输入框前做**轻量**后处理，**四条硬约束**：

1. **语气词删除不能误删承担逻辑功能的词**。「嗯」在「嗯，我觉得也是」里是填充词，在「嗯？」里是疑问。**保守做法：只删连续重复的语气词（嗯嗯嗯 → 嗯），不删单次出现的**。
2. **中英混排术语原样保留**。模型倾向按音近字「纠正」（`ClosenAI` → `close night`）。**做法：不做字符级纠错**，把纠错权交给用户（§3.4 已保证可编辑）。
3. **不改动专有名词**。
4. **新增：`asr_options.enable_itn = false` 必须显式设置**。ITN（逆文本标准化）会把「一百二十三」改写成「123」——这是替用户改写表达形式，与「纠错权交给用户」直接冲突。

**为什么后处理要这么保守**：转写文本进的是**记忆层**，一次错误纠正会被长期记住（项目记忆里已有多次「记忆写入错误」的教训）。宁可让用户自己改，也不要自作聪明。

### 4.7 数据留存与删除

| 数据 | 留存 | 理由 |
|---|---|---|
| 原始音频 | **不落任何持久存储**（转写完即丢弃；OS 临时文件随进程/请求结束消失） | 声纹级数据，不存就没有撤回删除问题 |
| 转写文本 | 走现有消息链路（用户确认后才发） | 与打字输入同等对待 |
| 转写失败日志 | 只记时长/错误码，**不记内容** | 与 `analytics_service` 的口径一致 |
| 配额留痕 | `ai_generation_runs.meta` 存 `audio_seconds` | 配额计数需要；**不含音频、不含文本** |

**撤回同意时**：无需删音频（没存）。**这是「不落持久存储」最大的收益——把一个未来的合规难题直接消掉。**

**⚠️ 承诺边界（见 §2）**：前端必有 cache 临时文件、后端 `UploadFile` 超 1MB 会溢写磁盘临时文件。对外承诺是「不会保存」，不是「纯内存转发」。

**⚠️ 前提**：此收益仅在 `qwen3-asr-flash` 路线成立。改回 paraformer-v2 + OSS 则音频落桶，撤回时需清理 OSS。


---

## 5. 改动面清单

### 前端

| 文件 | 改动 | 性质 |
|---|---|---|
| `frontend/package.json` | + `expo-audio` | 新增依赖 |
| `frontend/app.json` | `plugins` 加 `expo-audio` 配置 | 配置 |
| `frontend/src/services/voiceRecorder.ts` | 新增（~100 行） | 新增 |
| `frontend/src/services/voiceTranscribe.ts` | 新增（~60 行） | 新增 |
| `frontend/src/components/VoiceInputButton.tsx` | 新增（~180 行） | 新增 |
| `frontend/src/screens/ReflectScreen.tsx` | 挂按钮 + 转写结果 `setInput`（~20 行） | 小改 |
| `frontend/src/services/api.ts` | **`getHeaders()` 跳过 `Content-Type`（已核实必改）** | 改 |
| `frontend/src/i18n/locales/*.ts` | 15 语言 × 5–8 键 | 文案 |
| `frontend/__tests__/voiceInput*.test.ts` | 新增 | 测试 |

### 后端

| 文件 | 改动 | 性质 |
|---|---|---|
| `backend/routers/voice.py` | 新增（~150 行：校验链 + 频率限制 + 预占 + 落痕） | 新增 |
| `backend/ai/asr.py` | 新增（~120 行：`qwen3-asr-flash` Base64 客户端） | 新增 |
| `backend/models/consent.py` | + 枚举 + `PURPOSE_LINKED_FLAGS` + `CONSENT_TEXT_VERSION` v1→v2 | 改模型 |
| `backend/services/consent_service.py` | + `require_voice_consent`（查台账） | 改服务 |
| `backend/repositories/consent_repository.py` | 确认 `get` 可用（已有） | 核查 |
| `backend/repositories/generation_run_repository.py` | + `sum_meta_int_since`（**`count_since` 只能 count，不够用**） | 改仓储 |
| `backend/services/quota_service.py` | + 第四池 + **预占/release**（照 `reserve_mood_analysis` 写法） | 改服务 |
| `backend/core/errors.py` | + `VOICE_CONSENT_REQUIRED`（**待确认是否需新增**） | 改 |
| `backend/config.py` | + ASR 配置 + 三档语音配额 | 配置 |
| `backend/main.py` | 注册 router | 小改 |
| `backend/tests/test_voice_*.py` | 新增（含预占并发测试） | 测试 |
| `backend/tests/test_consent_purposes.py` | **必改**：`BASELINE_PURPOSES` 加 `voice_processing`（`:37-44` 硬编码独立证人） | 测试 |

**无 schema 迁移**——已核实两点：① 配额走 `meta` JSON 不加列，避开 `test_canonical_schema.py` 的列名对账；② `user_consents.purpose` 是 `VARCHAR(32)`（`a1c3e5f7b9d1_add_user_consents.py:35`），**不是 PG ENUM**，加枚举值不需要 `ALTER TYPE` 或任何迁移。

**⚠️ 依赖已核实**：`httpx[http2]` 已在 `requirements.txt`，无需新增 HTTP 客户端；**无 OSS/S3 SDK**（这也是不选 paraformer-v2 + OSS 的一条实际成本）。

### 明确不改

- 不改 `backend/ai/llm.py`（ASR 是另一模态，不污染 chat/embedding 入口与 `MODEL_CONSTRAINTS` 表）
- 不改 `backend/routers/chat.py` 的发送链路
- 不改 `chatOutboxRepository.ts` 的 `ChatOutboxMessageType`
- 不加音频存储表、不引 OSS/S3
- 不保留原始音频（C 形态，隐私最重）
- 不加 `ai_generation_runs` 列（配额走 `meta`，避开 schema 对账测试）

---

## 6. 风险与应对

| 风险 | 等级 | 应对 |
|---|---|---|
| **ASR 账单被刷** | 高 | 三层防线：强制鉴权 + 配额第四池（预占）+ 6 次/分频率限制。**路线 A 的真实攻击面不是密钥被劫持，是伪造用户刷量** |
| **`qwen3-asr-flash` Base64 路径未实测** | 高 | **B04-2 第一步就是真音频冒烟**（体积余量 / 识别质量 / 中英混排）。文档核实 ≠ 能跑通 |
| **同意链路漏改五处** | 高 | `test_consent_purposes.py` 有硬编码基线（`:37-44`），漏改必红——靠闸门抓，但会拖期 |
| **`CONSENT_TEXT_VERSION` 升 v2 后老用户被判未同意** | 高 | 台账按 `(user_id, purpose, version)` 唯一；前端必须能引导重新同意，否则「以前能用现在不能用」 |
| **`ErrorCode` 无可用错误码 / 前端无对应分支** | 中 | **未核实**，动手前查 `backend/core/errors.py` 与前端错误码映射 |
| **`getHeaders()` 硬编码 JSON 破坏 multipart** | 高 | **已核实必改**（`api.ts:195-210`）；只跳 `Content-Type`，其余 header 保留 |
| **「不落盘」在实现层悄悄失效** | 中 | FastAPI `UploadFile` 超 1MB 溢写磁盘；前端 cache 临时文件。**文档承诺已改为「不落持久存储」，不写「纯内存」** |
| 配额 `meta` JSON sum 查询无索引支撑 | 中 | `ix_..._purpose_created` 只能筛 purpose+created_at，sum 回表。**日均上万次应改为加列（路线 B）** |
| 本机 iOS 构建网络 blocker | 中 | 加原生依赖后 `pod install` 需 Jeffery 自己终端跑（agent 会话会卡在 `prepare_command` 钩子） |
| ASR 准确率（中英混排/口音） | 中 | 转写结果可编辑（§3.4）；后处理保守 + `enable_itn=false`（§4.6） |
| 阿里云模型下线 / 快照 ID 变化 | 中 | 用稳定别名不写死快照；**动手前复核价格与下线公告** |
| 录音被打断（来电/切后台） | 低 | 状态机清理临时文件 |
| 包体积增加 | 低 | `expo-audio` 是原生模块，无大资源 |

---

## 7. 落地顺序（建议拆 6 个子 task）

| 子 task | 内容 | 依赖 |
|---|---|---|
| **B04-0** | **真音频冒烟**：拿 30s 中文 + 30s 中英混排跑 `qwen3-asr-flash` Base64，验体积余量 / 识别质量 / 术语改写 | — |
| **B04-1** | 同意枚举 + `CONSENT_TEXT_VERSION` v2 + `require_voice_consent` + `test_consent_purposes` 同步 | — |
| **T60-1** | 依赖 + `app.json` 配置 + 权限链路 | — |
| **T60-2** | 录音组件（状态机 + 边界 + 临时文件清理） | T60-1 |
| **B04-2** | ASR 客户端 + 端点 + 频率限制 + 配额第四池（预占） | B04-0 B04-1 |
| **T60-3** | 上传转写 + 填输入框 + 可编辑 | T60-2 B04-2 |
| **T60-4** | i18n 15 语言 + 单测 | T60-3 |

**B04-0 与 B04-1 可以立刻开始**（都不依赖真机、不依赖前端）：

- **B04-0 是本方案唯一能证伪的环节**——若 Base64 路径跑不通或质量不行，选型要回退，整个 §1 都要重写。**它应该排在最前面。**
- **B04-1 是风险最高的一块**（同意链路漏改会被闸门抓但会拖期）。

---

## 8. 拍板状态

### 8.1 已落定（2026-12-09）

| # | 问题 | 结论 |
|---|---|---|
| **V1** | 路线 A/B/C | ✅ **A 服务端转写**。B 的否决理由更正为「密钥进客户端 = 必然泄露」（IPA 解包 + 内存 dump 是常规操作），不再绑 IAP |
| **V2** | ASR 模型 | ✅ **`qwen3-asr-flash`**（0.00022 元/秒）。**注意：v1 拍的 `paraformer-v2` 已被推翻**——它只收 `file_urls`（HTTP/OSS URL），与 V4「不落盘」物理互斥；官方文档明写临时 URL 与上传凭证接口「请勿用于生产环境」 |
| **V3** | 语音同意独立 | ✅ **独立**。`PURPOSE_LINKED_FLAGS` 登记 `None`；校验走**新写的 `require_voice_consent` 查台账**，不复用读布尔位的 `require_ai_consent` |
| **V4** | 音频是否落盘 | ✅ **不落任何持久存储**。承诺边界如实调整为「OS 临时文件随进程/请求结束消失」，不写「纯内存转发」 |
| **V5** | 配额口径 | ✅ **独立第四池按时长计**。走 `meta` JSON + 新写 sum 查询（不加列）；**必须预占**（转写空窗比情绪分析更长） |
| **V6** | 转写是否直接发送 | ✅ **不直接发**，填入输入框可编辑 |
| **V7** | 语音 B 排期 | ✅ 可提前；**B04-0（冒烟）与 B04-1（同意链路）现在就能开工** |
| **V8** | 后处理 | ✅ 保守三条 + **`enable_itn=false`** |
| **V9** | 防刷量 | ✅ **新增**（v1 缺）：强制鉴权 + 6 次/分频率限制，与配额构成三层防线 |

### 8.2 仍需确认

1. **`ErrorCode` 是否需新增 `VOICE_CONSENT_REQUIRED`**、前端有无对应错误分支——我没查
2. **B04-0 冒烟结果**——决定 §1 选型是否成立
3. **价格与模型下线公告复核**——动手前必做；不要把日期快照模型 ID 写死

---

## 9. 一句话总结

语音 B 的技术核心不是录音（`expo-audio` 一天能接完），是**选型约束 + 同意链路 + 配额 + 不落盘**这四条。v1 把它写成「新增 `expo-av` + ASR 服务」低估了四件事：

1. **`expo-av` 在 SDK 58 已废弃**，API 形态完全不同（`Audio.Recording` → `useAudioRecorder`），且要改 `app.json` 的 `plugins` 而非 `infoPlist`
2. **后端是零音频能力**——无上传端点、无转写实现、无存储、无语音同意项
3. **两处「已核实必改」**：`api.ts:195-210` 的 `getHeaders()` 硬编码 `Content-Type: application/json` 会破坏 multipart boundary；`test_consent_purposes.py:37-44` 有硬编码的 `BASELINE_PURPOSES` 独立证人，加枚举不改基线必红
4. **v1 选的 `paraformer-v2` 与「不落盘」物理互斥**——它只收 URL 不收音频流。这是核官方文档才发现的，直接推翻了选型

**v2 的三个新发现**：① 「不落盘」逼着模型换成 `qwen3-asr-flash`（唯一支持 Base64 直塞的官方路径），单价贵 2.75 倍但日均成本仍可忽略；② 路线 A 的真实攻击面不是密钥被劫持而是**刷量**，所以频率限制是必需项不是可选项；③ 配额第四池不能照抄前三池——三池全是 `func.count()` 数行数，而 `AiGenerationRun` 没有音频时长字段，且转写的长空窗**必须预占**否则被并发刷穿。

真正的方案难度在 **B04-0**（唯一能证伪选型的环节）和 **B04-1**（五个必须同步改的同意登记点）。

