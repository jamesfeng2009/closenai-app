/** 记忆注入开关与来源展示的纯状态规则（Q8c/Q8e）。 */
import type { Memory } from '../types';

/** 旧响应没有 inject_enabled 时按默认 true 处理。 */
export function memoryInjectEnabled(memory: Pick<Memory, 'inject_enabled'>): boolean {
  return memory.inject_enabled !== false;
}

/** PATCH 返回最新行后，同步列表/搜索结果中的同一 ID；未知 ID 不新增行。 */
export function replaceMemoryById<T extends { id: string }>(items: T[], updated: T): T[] {
  if (!items.some((item) => item.id === updated.id)) return items;
  return items.map((item) => (item.id === updated.id ? updated : item));
}

export type MemorySourceState = 'available' | 'unavailable' | 'early';

/**
 * available＝有原话可展示；unavailable＝曾有来源但原话已删除/不可见；
 * early＝早期手工或迁移记录，从来没有来源字段。不得用 memory.content 冒充原话。
 */
export function memorySourceState(
  memory: Pick<Memory, 'source_message_id' | 'source_excerpt'>,
): MemorySourceState {
  if (memory.source_excerpt?.trim()) return 'available';
  if (memory.source_message_id || memory.source_excerpt != null) return 'unavailable';
  return 'early';
}
