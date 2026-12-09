/**
 * T11/T12/T13 · 开场呈现的纯判定（不依赖 RN，可在 node jest 里测）。
 *
 * 关键设计：开场态是**派生状态**，不是存进 state 的布尔值。
 * 每次 messages 变化都从 `findTodayOpener` 重算——用户一旦发言（包括危机内容走
 * fallback 回复后追加的用户气泡），开场自然作废，不需要前端去猜「危机命中」。
 * 这比存一个 `isOpenerShown` 布尔更健壮：漏清一处就会追问第二次。
 *
 * 唯一需要单独记的状态是「用户已经处理过这个开场」——选过轻选项后用户还没发消息，
 * 开场仍挂在流里，靠它挡住不追问第二次。
 */
import {
  findTodayOpener,
  type OpenerMessage,
  type OpenerSource,
} from './reflectOpener';

export type OpenerChoice = 'swap' | 'free_talk' | 'stop';

export interface OpenerUiState {
  /** 被标记为今日开场的气泡 id；null＝本屏没有开场。 */
  openerId: string | null;
  /** 是否渲染三个轻选项。 */
  showOptions: boolean;
  /** 输入框是否切到「随便说说」placeholder。 */
  freeTalk: boolean;
  /** 埋点 source（与开场身份同源，不在 UI 里另算一份）。 */
  source: OpenerSource;
}

/**
 * 只让「当天 proactive 且其后无用户消息」那条带 isOpener，
 * 且 isDraft 与 isOpener 同屏互斥（D2 硬约束）。
 * 无开场时保留原有草稿标记。
 */
export function reconcileOpenerFlags<T extends OpenerMessage>(
  messages: readonly T[],
  openerId: string | null,
): T[] {
  return messages.map((m) => {
    if (m.id === openerId) return { ...m, isOpener: true, isDraft: false };
    // 有开场时清掉其他气泡的草稿标记：同屏最多一条开场。
    if (openerId && m.isDraft) return { ...m, isDraft: false };
    return m.isOpener ? { ...m, isOpener: false } : m;
  });
}

/** 由当前 messages + 用户是否已处理开场，算出全部呈现判据。 */
export function buildOpenerUiState(params: {
  messages: readonly OpenerMessage[];
  now?: Date | string;
  /** 用户选过轻选项后置 true；用户发言不必置位（findTodayOpener 自然作废）。 */
  resolved: boolean;
  /** 是否处于「随便说说」模式。 */
  freeTalk: boolean;
}): OpenerUiState {
  const opener = findTodayOpener(params.messages, params.now ?? new Date());
  if (!opener) {
    return { openerId: null, showOptions: false, freeTalk: params.freeTalk, source: 'none' };
  }
  return {
    openerId: opener.id,
    // 用户已回答（其后有消息）时 findTodayOpener 已返回 null；这里只剩「选过轻选项」这一档。
    showOptions: !params.resolved,
    freeTalk: params.freeTalk,
    source: 'proactive',
  };
}

/** placeholder 选择：自由说话模式盖掉基础文案，其余情况原样。 */
export function resolvePlaceholder(
  freeTalk: boolean,
  basePlaceholder: string,
  freeTalkPlaceholder: string,
): string {
  return freeTalk ? freeTalkPlaceholder : basePlaceholder;
}

/**
 * 三个轻选项是否可用：只在开场仍挂着、用户未处理过时有效。
 * 单独成函数是为了让 T13「不追问第二次」与「危机后不渲染」有可机械判定的入口。
 */
export function canShowOpenerChoice(state: OpenerUiState): boolean {
  return !!state.openerId && state.source === 'proactive' && state.showOptions;
}
