/**
 * Q8b–Q8e 的纯逻辑闸：远端上下文、服务端 assistant id 回读、
 * 本地缓存合并、两个独立折叠区，以及记忆开关/来源状态更新。
 * 这里不渲染 RN 屏；接线（按钮、API 路径、文案）由 q8Wiring.test.ts 看守。
 */
import {
  applyAssistantContext,
  mapChatHistoryItem,
  mergeChatMessages,
  readAssistantContext,
  toggleExpanded,
  type ChatMessage,
} from '../src/services/chatHistory';
import {
  memoryInjectEnabled,
  memorySourceState,
  replaceMemoryById,
} from '../src/services/memoryUsage';
jest.mock('react-native', () => ({
  Platform: { select: (opts: Record<string, string>) => opts.default },
}));
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => null),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true,
  default: {
    getItem: jest.fn(async () => null),
    setItem: jest.fn(async () => undefined),
    removeItem: jest.fn(async () => undefined),
    clear: jest.fn(async () => undefined),
  },
}));
jest.mock('expo-localization', () => ({ getLocales: () => [{ languageCode: 'en', regionCode: 'US' }] }));
jest.mock('../src/i18n', () => ({
  __esModule: true,
  default: { language: 'en', t: (key: string) => key },
}));
jest.mock('@sentry/react-native', () => ({
  init: jest.fn(),
  captureException: jest.fn(),
  flush: jest.fn(() => Promise.resolve(true)),
}));

import { setMemoryInjectEnabled, streamChat } from '../src/services/api';
import type { ChatHistoryItem, Memory, MemoryRef } from '../src/types';

const ref = (id: string): MemoryRef => ({
  memory_id: id,
  excerpt: `excerpt-${id}`,
  created_at: '2026-12-01T00:00:00Z',
});

function historyItem(overrides: Partial<ChatHistoryItem> = {}): ChatHistoryItem {
  return {
    id: 'server-a1',
    role: 'ai',
    content: 'reply',
    created_at: '2026-12-07T00:00:00Z',
    context_memories: [ref('m1')],
    ...overrides,
  };
}

function message(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 'ai-local-1',
    role: 'ai',
    content: 'reply',
    created_at: '2026-12-07T00:00:00Z',
    ...overrides,
  };
}

function memory(overrides: Partial<Memory> = {}): Memory {
  return {
    id: 'm1',
    user_id: 'u1',
    content: 'likes tea',
    category: 'preference',
    status: 'current',
    source: 'self',
    conviction: 0.8,
    created_at: '2026-12-01T00:00:00Z',
    ...overrides,
  };
}

describe('Q8b 远端历史的 NULL / [] / 非空三态', () => {
  it('NULL 与旧后端缺字段都映射为 null（无法得知，不伪造空注入）', () => {
    expect(mapChatHistoryItem(historyItem({ context_memories: null })).contextMemories).toBeNull();
    const missing = historyItem();
    delete (missing as Partial<ChatHistoryItem>).context_memories;
    expect(mapChatHistoryItem(missing).contextMemories).toBeNull();
  });

  it('[] 保留为空数组；非空集合逐字保留，且不与 memory_refs 合并', () => {
    expect(mapChatHistoryItem(historyItem({ context_memories: [] })).contextMemories).toEqual([]);
    const mapped = mapChatHistoryItem(historyItem({
      context_memories: [ref('m1'), ref('m2')],
      memory_refs: [ref('quoted')],
    }));
    expect(mapped.contextMemories?.map((m) => m.memory_id)).toEqual(['m1', 'm2']);
    expect(mapped.memoryRefs?.map((m) => m.memory_id)).toEqual(['quoted']);
  });
});

describe('Q8b 本地缓存合并不得抹掉已经回读到的远端来源', () => {
  it('本地行没有 contextMemories 时保留上一轮页面状态', () => {
    const previous = [message({ contextMemories: [ref('m1')] })];
    const local = [message()];
    const merged = mergeChatMessages([], local, previous);
    expect(merged[0].contextMemories).toEqual([ref('m1')]);
  });

  it('远端 NULL/[] 都是权威结果，只有本地缓存缺列才保留已知来源', () => {
    const previous = [message({ assistantMessageId: 'server-a1', contextMemories: [ref('m1')] })];
    const remoteNull = [message({ assistantMessageId: 'server-a1', contextMemories: null })];
    expect(mergeChatMessages(remoteNull, [], previous)[0].contextMemories).toBeNull();

    const remoteEmpty = [message({ assistantMessageId: 'server-a1', contextMemories: [] })];
    expect(mergeChatMessages(remoteEmpty, [], previous)[0].contextMemories).toEqual([]);
  });

  it('没有历史来源时 [] 仍是 []；新的非空远端集合可以更新旧快照', () => {
    expect(mergeChatMessages([message({ contextMemories: [] })], [], [])[0].contextMemories).toEqual([]);
    const previous = [message({ contextMemories: [ref('old')] })];
    const remote = [message({ contextMemories: [ref('new')] })];
    expect(mergeChatMessages(remote, [], previous)[0].contextMemories?.[0].memory_id).toBe('new');
  });
});

describe('Q8b done 后只按服务端 assistant id 回读', () => {
  it('缺少 id 或本地 ai-* 占位 id 时不发请求', async () => {
    const loader = jest.fn(async () => [historyItem()]);
    await expect(readAssistantContext(null, loader)).resolves.toBeUndefined();
    await expect(readAssistantContext('ai-1700000000000', loader)).resolves.toBeUndefined();
    expect(loader).not.toHaveBeenCalled();
  });

  it('只匹配服务端 h.id，不用 client_message_id 或本地占位 id 代替', async () => {
    const history = [historyItem({ id: 'server-a1', client_message_id: 'u-local' })];
    await expect(readAssistantContext('u-local', async () => history)).resolves.toBeUndefined();
    await expect(readAssistantContext('server-a1', async () => history)).resolves.toEqual([ref('m1')]);
  });

  it('找不到消息、非 assistant 行、请求失败、超时都静默降级为 undefined', async () => {
    const history = [historyItem({ id: 'server-a1' })];
    await expect(readAssistantContext('missing', async () => history)).resolves.toBeUndefined();
    await expect(readAssistantContext('server-a1', async () => [historyItem({ role: 'user' })])).resolves.toBeUndefined();
    await expect(readAssistantContext('server-a1', async () => { throw new Error('network'); })).resolves.toBeUndefined();
    await expect(readAssistantContext(
      'server-a1',
      () => new Promise<ChatHistoryItem[]>(() => {}),
      10,
    )).resolves.toBeUndefined();
  });

  it('找到旧行 NULL 与本轮 [] 时分别返回 null / []，由 UI 隐藏入口', async () => {
    await expect(readAssistantContext(
      'server-a1',
      async () => [historyItem({ context_memories: null })],
    )).resolves.toBeNull();
    await expect(readAssistantContext(
      'server-a1',
      async () => [historyItem({ context_memories: [] })],
    )).resolves.toEqual([]);
  });

  it('只更新对应的本地气泡，不串到相邻消息，并记录服务端 assistant id', () => {
    const messages = [
      message({ id: 'ai-local-1' }),
      message({ id: 'ai-local-2', content: 'second' }),
    ];
    const updated = applyAssistantContext(messages, 'ai-local-1', 'server-a1', [ref('m1')]);
    expect(updated[0].assistantMessageId).toBe('server-a1');
    expect(updated[0].contextMemories).toEqual([ref('m1')]);
    expect(updated[1]).toBe(messages[1]);
    expect(applyAssistantContext(messages, 'missing', 'server-a1', [ref('m1')])).toBe(messages);
  });
});

describe('Q8b 原话依据与本次参考使用独立折叠状态', () => {
  it('同一个消息 id 在两张状态表里互不影响', () => {
    const refs = toggleExpanded({}, 'm1');
    const context: Record<string, boolean> = {};
    expect(refs.m1).toBe(true);
    expect(context.m1).toBeUndefined();

    const collapsedRefs = toggleExpanded(refs, 'm1');
    const expandedContext = toggleExpanded(context, 'm1');
    expect(collapsedRefs.m1).toBe(false);
    expect(expandedContext.m1).toBe(true);
    expect(collapsedRefs).not.toBe(expandedContext);
  });
});

describe('Q8c/Q8e 记忆开关与来源展示', () => {
  it('inject_enabled 缺省按 true 兼容旧响应；显式 false 才停用', () => {
    expect(memoryInjectEnabled(memory())).toBe(true);
    expect(memoryInjectEnabled(memory({ inject_enabled: true }))).toBe(true);
    expect(memoryInjectEnabled(memory({ inject_enabled: false }))).toBe(false);
  });

  it('PATCH 最新响应按 id 同步列表/搜索结果，不改其他行', () => {
    const all = [memory(), memory({ id: 'm2', content: 'other' })];
    const updated = memory({ inject_enabled: false, content: 'updated' });
    const next = replaceMemoryById(all, updated);
    expect(next[0]).toBe(updated);
    expect(next[1]).toBe(all[1]);
    expect(replaceMemoryById(all, memory({ id: 'unknown' }))).toBe(all);
  });

  it('有原话=available；id 还在但原文空=deleted/unavailable；两个来源字段都空=early', () => {
    expect(memorySourceState(memory({
      source_message_id: 'chat-1',
      source_excerpt: 'I said this',
      occurred_at: '2026-12-01T00:00:00Z',
    }))).toBe('available');
    expect(memorySourceState(memory({ source_message_id: 'chat-1', source_excerpt: null }))).toBe('unavailable');
    expect(memorySourceState(memory({ source_message_id: null, source_excerpt: null }))).toBe('early');
  });
});

describe('Q8a/Q8c API 行为', () => {
  it('SSE done 把 assistant_message_id 原样交给 onDone，缺省为 null', () => {
    class FakeXHR {
      responseText = '';
      status = 200;
      timeout = 0;
      onprogress: (() => void) | null = null;
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      ontimeout: (() => void) | null = null;
      open() {}
      setRequestHeader() {}
      send() {}
      abort() {}
    }
    let instance: FakeXHR | undefined;
    (globalThis as Record<string, unknown>).XMLHttpRequest = class extends FakeXHR {
      constructor() {
        super();
        instance = this;
      }
    };
    const onDone = jest.fn();
    streamChat({ content: 'hi', message_type: 'reply' }, () => {}, onDone, () => {});
    instance!.responseText = 'data: {"type":"done","assistant_message_id":"server-a1"}\n';
    instance!.onprogress?.();
    expect(onDone).toHaveBeenCalledWith({ assistant_message_id: 'server-a1' });
  });

  it('setMemoryInjectEnabled 发 PATCH 并返回信封里的最新 MemoryResponse', async () => {
    const updated = memory({ inject_enabled: false });
    const fetchMock = jest.fn(async (_url: string, _init?: RequestInit) => ({
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => ({ code: 200, message: 'ok', data: updated }),
    }));
    (globalThis as Record<string, unknown>).fetch = fetchMock;
    await expect(setMemoryInjectEnabled('m 1', false)).resolves.toBe(updated);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain('/memories/m%201/usage');
    expect(init.method).toBe('PATCH');
    expect(init.body).toBe(JSON.stringify({ inject_enabled: false }));
  });
});
