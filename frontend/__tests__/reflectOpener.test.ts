/**
 * T10 开场识别单测：五态 + 三种边界 + 「远端行 → 映射 → 识别」端到端。
 *
 * 防假绿重点：最后一个 describe 故意不手工构造 ChatMessage，
 * 而是走真实 mapChatHistoryItem。若有人删掉 message_type 透传，
 * 纯函数测试照样全绿，只有这条会红——它锁的正是那 5 行透传。
 */
import { mapChatHistoryItem } from '../src/services/chatHistory';
import {
  findTodayOpener,
  resolveOpenerState,
  type OpenerMessage,
  type OpenerSource,
  type ProactiveOutcome,
} from '../src/services/reflectOpener';
import type { ChatHistoryItem } from '../src/types';

const NOW = new Date(2026, 11, 9, 16, 0, 0);
/** 用本地时间构造再转 ISO，toLocalDate 转回本地日后仍与 NOW 同日（不依赖 jest TZ）。 */
const iso = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();

const proactive = (day = 9, hour = 8, id = 'p1'): OpenerMessage => ({
  id, role: 'ai', content: '嗨，今天过得怎么样？', created_at: iso(day, hour), message_type: 'proactive',
});
const userMsg = (day = 9, hour = 10, id = 'u1'): OpenerMessage => ({
  id, role: 'user', content: '还行', created_at: iso(day, hour), message_type: 'reply',
});

describe('findTodayOpener：三条判据', () => {
  it('当天 proactive 且其后无用户消息 → 识别（含已读未回复）', () => {
    expect(findTodayOpener([proactive()], NOW)).toEqual(proactive());
  });

  it('其后有用户消息（已回复/已另起话题）→ 不识别', () => {
    expect(findTodayOpener([proactive(), userMsg()], NOW)).toBeNull();
  });

  it('跨日 proactive → 不识别（前端按本地日判断，无 expires_at 字段）', () => {
    expect(findTodayOpener([proactive(8, 20)], NOW)).toBeNull();
  });

  it('message_type 非 proactive → 不识别（普通 AI 回复不冒充开场）', () => {
    const reply: OpenerMessage = { ...proactive(), message_type: 'reply' };
    expect(findTodayOpener([reply], NOW)).toBeNull();
  });

  it('message_type 缺失 → 不识别（对应透传漏改；宁可不识别，不靠内容猜）', () => {
    const noType: OpenerMessage = { ...proactive(), message_type: null };
    expect(findTodayOpener([noType], NOW)).toBeNull();
  });

  it('created_at 缺失 → 不识别（无法证明是今天）', () => {
    const noDate: OpenerMessage = { ...proactive(), created_at: undefined };
    expect(findTodayOpener([noDate], NOW)).toBeNull();
  });

  it('历史脏数据出现多条当日 proactive → 取最新一条', () => {
    const older = proactive(9, 7, 'p-old');
    const newer = proactive(9, 9, 'p-new');
    expect(findTodayOpener([older, newer], NOW)?.id).toBe('p-new');
  });
});

describe('resolveOpenerState：五态与优先级', () => {
  const cases: Array<{
    name: string;
    params: Parameters<typeof resolveOpenerState>[0];
    source: OpenerSource;
    outcome: ProactiveOutcome;
  }> = [
    {
      name: 'proactive 未回答 → proactive/pending',
      params: { messages: [proactive()] },
      source: 'proactive', outcome: 'pending',
    },
    {
      name: '当天有 proactive 但已回答 → none/answered（覆盖率仍算「有」）',
      params: { messages: [proactive(), userMsg()] },
      source: 'none', outcome: 'answered',
    },
    {
      name: '无 proactive + 已有草稿 → draft/skipped',
      params: { messages: [{ id: 'd1', role: 'ai', content: '草稿', isDraft: true }] },
      source: 'draft', outcome: 'skipped',
    },
    {
      name: '无 proactive + 提示库已就绪 → library/skipped',
      params: { messages: [], hasLibraryPrompt: true },
      source: 'library', outcome: 'skipped',
    },
    {
      name: '全都无 → placeholder/skipped（静态占位，非 AI 生成）',
      params: { messages: [] },
      source: 'placeholder', outcome: 'skipped',
    },
    {
      name: '显式关掉占位 → none/skipped',
      params: { messages: [], placeholderEnabled: false },
      source: 'none', outcome: 'skipped',
    },
  ];

  it.each(cases)('$name', ({ params, source, outcome }) => {
    const state = resolveOpenerState({ ...params, now: NOW });
    expect(state.source).toBe(source);
    expect(state.outcome).toBe(outcome);
  });

  it('优先级 proactive > draft：两者同时存在时草稿不抢开场', () => {
    const state = resolveOpenerState({
      messages: [{ id: 'd1', role: 'ai', content: '草稿', isDraft: true }, proactive(9, 9, 'p1')],
      now: NOW,
    });
    expect(state.source).toBe('proactive');
    expect(state.opener?.id).toBe('p1');
  });

  it('opener 只在 proactive 态非空（整条显示，不拆 discovery_desc）', () => {
    expect(resolveOpenerState({ messages: [proactive()], now: NOW }).opener?.content)
      .toBe('嗨，今天过得怎么样？');
    expect(resolveOpenerState({ messages: [], now: NOW }).opener).toBeNull();
  });
});

describe('透传端到端：远端行 → mapChatHistoryItem → findTodayOpener', () => {
  const remoteRow: ChatHistoryItem = {
    id: 'srv-proactive-1',
    role: 'ai',
    content: '嗨，想接着聊聊「散步」吗？',
    message_type: 'proactive',
    created_at: iso(9, 8),
  };

  it('映射后保留 message_type，识别函数据此认出今日开场', () => {
    const mapped = mapChatHistoryItem(remoteRow);
    expect(mapped.message_type).toBe('proactive');
    expect(findTodayOpener([mapped], NOW)?.id).toBe('srv-proactive-1');
  });

  it('映射后用户消息带 client_message_id 且不伪造成 proactive', () => {
    const mapped = mapChatHistoryItem({
      id: 'srv-user-1', role: 'user', content: '好', created_at: iso(9, 10),
      client_message_id: 'u-local-1', message_type: 'reply',
    });
    expect(mapped.id).toBe('u-local-1');
    expect(mapped.message_type).toBe('reply');
    expect(findTodayOpener([mapped], NOW)).toBeNull();
  });

  it('旧后端行没有 message_type 时不识别，也不把内容当问句猜', () => {
    const { message_type: _ignored, ...legacy } = remoteRow;
    const mapped = mapChatHistoryItem(legacy as ChatHistoryItem);
    expect(mapped.message_type).toBeNull();
    expect(findTodayOpener([mapped], NOW)).toBeNull();
  });
});
