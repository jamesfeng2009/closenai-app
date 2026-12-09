/**
 * 聊天历史的纯映射/合并逻辑（Q8b）。
 *
 * 服务端 `context_memories` 与 `memory_refs` 语义不同：前者是本轮进入 prompt
 * 的记忆，后者是正文逐字引用依据。这里原样保留两列，也不把本地 SQLite 没有
 * 的来源伪造成空数组。
 */
import type { ChatHistoryItem, MemoryRef } from '../types';

export interface ChatMessage {
  id: string;
  role: 'user' | 'ai';
  content: string;
  isDraft?: boolean;
  /** 今日开场标识（T11）：由 resolveOpenerState 派生，与 isDraft 同屏互斥。 */
  isOpener?: boolean;
  draftSaved?: boolean;
  created_at?: string;
  /** 服务端 chat_messages.message_type（proactive/reply/mood_checkin/...）。
   *  识别「今日开场」全靠这一列；旧行/本地缓存可能缺，缺即无法识别，不猜。 */
  message_type?: string | null;
  relatedMemoryIds?: string[] | null;
  memoryRefs?: MemoryRef[];
  /** null＝旧行无法得知；[]＝本轮没有注入；undefined＝本地缓存没有该字段。 */
  contextMemories?: MemoryRef[] | null;
  /** done 回传的服务端行 id；绝不能用本地 ai-* 占位 id 代替。 */
  assistantMessageId?: string | null;
}

export function mapChatHistoryItem(h: ChatHistoryItem): ChatMessage {
  return {
    // 用户消息沿用 client_message_id，与本地 outbox/缓存认成同一行；
    // AI 消息没有客户端 id，展示 id 就是服务端 id。
    id: h.client_message_id || h.id,
    role: h.role,
    content: h.content,
    created_at: h.created_at,
    message_type: h.message_type ?? null,
    memoryRefs: h.memory_refs ?? [],
    // 旧后端/旧行缺字段与显式 null 都表示「无法得知」，不是「没有参考」。
    contextMemories: h.context_memories ?? null,
    assistantMessageId: h.role === 'ai' ? h.id : null,
  };
}

/**
 * 合并时保留此前已经回读到的非空来源。增量同步与本地缓存都没有这一列，
 * 它们携带的 undefined/null/[] 不能把页面状态里的来源抹掉。
 */
function preserveKnownContext(
  incoming: ChatMessage,
  previous: ChatMessage | undefined,
  fromLocalCache: boolean,
): ChatMessage {
  const assistantMessageId = incoming.assistantMessageId ?? previous?.assistantMessageId ?? null;
  const hasPrevious = !!previous?.contextMemories?.length;
  // 本地 SQLite 没有来源列：undefined/null/[] 都只是「没缓存」，不能抹掉页面已知来源。
  // 远端响应（含 NULL/[]）是权威结果：NULL＝无法得知、[]＝无可见参考，都应隐藏入口。
  const shouldPreserve = fromLocalCache && hasPrevious;
  const contextMemories = shouldPreserve ? previous!.contextMemories : incoming.contextMemories;
  if (assistantMessageId === (incoming.assistantMessageId ?? null)
    && contextMemories === incoming.contextMemories) return incoming;
  return { ...incoming, assistantMessageId, contextMemories };
}

/** 本地与远端按 id 合并；previous 是当前页面消息，只用于保留可回读来源。 */
export function mergeChatMessages(
  remote: ChatMessage[],
  local: ChatMessage[],
  previous: ChatMessage[] = [],
): ChatMessage[] {
  const previousById = new Map(previous.map((m) => [m.id, m]));
  const map = new Map<string, ChatMessage>();
  local.forEach((m) => map.set(m.id, preserveKnownContext(m, previousById.get(m.id), true)));
  remote.forEach((m) => {
    const before = map.get(m.id) ?? previousById.get(m.id);
    map.set(m.id, preserveKnownContext(m, before, false));
  });
  return Array.from(map.values());
}

export type ExpandedState = Record<string, boolean>;

/** 原话依据与本次参考各用一张表，即使消息 id 相同也不会互相串开。 */
export function toggleExpanded(state: ExpandedState, messageId: string): ExpandedState {
  return { ...state, [messageId]: !state[messageId] };
}

/**
 * done 后按服务端 assistant id 回读最近历史。任何缺失、失败、超时都返回
 * undefined：调用方静默隐藏入口，不阻断聊天。NULL/[] 原样返回 null/[]。
 */
export async function readAssistantContext(
  assistantMessageId: string | null | undefined,
  loadHistory: () => Promise<ChatHistoryItem[]>,
  timeoutMs = 4000,
): Promise<MemoryRef[] | null | undefined> {
  if (!assistantMessageId || assistantMessageId.startsWith('ai-')) return undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<undefined>((resolve) => {
      timer = setTimeout(() => resolve(undefined), timeoutMs);
    });
    const history = await Promise.race([loadHistory(), timeout]);
    if (!history) return undefined;
    const row = history.find((h) => h.id === assistantMessageId && h.role === 'ai');
    if (!row) return undefined;
    return row.context_memories ?? null;
  } catch {
    return undefined;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/** 回读成功后只更新目标气泡；找不到本地占位行时不改动任何消息。 */
export function applyAssistantContext(
  messages: ChatMessage[],
  localMessageId: string,
  assistantMessageId: string,
  contextMemories: MemoryRef[] | null,
): ChatMessage[] {
  if (!messages.some((m) => m.id === localMessageId)) return messages;
  return messages.map((m) => m.id === localMessageId
    ? { ...m, assistantMessageId, contextMemories }
    : m);
}
