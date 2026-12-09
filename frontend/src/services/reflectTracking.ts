/**
 * T20 埋点映射表定稿（D1 路线 A：复用白名单现有键，后端与 Go 侧零改动）。
 *
 * 为什么把映射写成代码而不是留在文档表格里：文档表测不了。写成常量后，
 * 契约测试能逐键对着 analytics.ts 的 ALLOWED_PROPERTY_KEYS 机械校验——
 * 白名单外键会被 sanitize() 静默丢弃，事件入队但属性全空，是本项目埋点的头号假绿。
 *
 * 新增/改名事件属性时，只改这里，测试会立刻告诉你有没有越出白名单。
 */
import type { OpenerState } from './reflectOpener';

/** 六个事件各自允许的属性键（值由各接入点按 T20 语义填）。 */
export const REFLECT_TRACKING_KEYS = {
  reflect_opened: ['feature', 'source', 'result'],
  // 路线 A 的代价：source/section/duration_ms 是跨事件复用的键，
  // 每个事件都带 feature='reflect_opener' 做语义区分，否则归因时会混。
  reflect_opener_action: ['feature', 'action'],
  reflect_input_started: ['feature', 'duration_ms'],
  reflect_sent: ['feature', 'section'],
  reflect_abandoned: ['feature', 'duration_ms'],
  // T60 语音 B：应用内录音有真实触发点，不再是 A 形态的假数据。
  voice_dictation_used: ['feature', 'value'],
} as const;

export type ReflectTrackingEvent = keyof typeof REFLECT_TRACKING_KEYS;

/**
 * reflect_opened 属性构造器：source/result 来自同一次五态判定。
 * 不在这里重新算 opener——重算会用不同快照，导致埋点与呈现态对不上。
 */
export function reflectOpenedProperties(state: OpenerState): Record<string, unknown> {
  return {
    feature: 'reflect_opener',
    source: state.source,
    result: state.outcome,
  };
}

/** 开场轻选项：answered / ignored / swapped。 */
export function reflectOpenerActionProperties(action: 'answered' | 'ignored' | 'swapped') {
  return { feature: 'reflect_opener', action };
}

/** 首次输入耗时（毫秒）：从进入反思屏到第一次敲字。 */
export function reflectInputStartedProperties(durationMs: number) {
  return { feature: 'reflect_opener', duration_ms: durationMs };
}

/** 发送来源：接着开场写 / 自由文本 / 情绪签到。 */
export function reflectSentProperties(section: 'opener_answered' | 'free_text' | 'emoji') {
  return { feature: 'reflect_opener', section };
}

/** 未发送离开：停留时长。 */
export function reflectAbandonedProperties(durationMs: number) {
  return { feature: 'reflect_opener', duration_ms: durationMs };
}

/**
 * T60 语音 B：应用内录音成功后上报一次，value = 录音时长（秒）。
 * 语音 A（系统键盘听写）仍不埋——OS 层事件 app 收不到，接了就是永远为 0 的假数据。
 */
export function voiceDictationUsedProperties(durationMs: number) {
  return { feature: 'reflect_opener', value: Math.max(0, Math.round(durationMs / 1000)) };
}
