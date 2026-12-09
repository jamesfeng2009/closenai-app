/**
 * T11/T12/T13 呈现逻辑单测。
 *
 * 防假绿重点：
 * - 开场态是派生状态——用户发言（含危机 fallback 回复）后自动作废，
 *   这里用「其后加一条 user 消息」直接验证，不靠任何布尔标记。
 * - 互斥是硬约束：isOpener 与 isDraft 不得同屏为真。
 * - 三个轻选项只在开场挂着、用户未处理时出现；选过后不追问第二次。
 */
import {
  buildOpenerUiState,
  canShowOpenerChoice,
  reconcileOpenerFlags,
  resolvePlaceholder,
  type OpenerUiState,
} from '../src/services/reflectOpenerPresentation';
import type { OpenerMessage } from '../src/services/reflectOpener';

const iso = (day: number, hour: number) => new Date(2026, 11, day, hour).toISOString();
const NOW = new Date(2026, 11, 9, 16, 0, 0);
const opener: OpenerMessage = {
  id: 'p1', role: 'ai', content: '嗨，今天过得怎么样？',
  created_at: iso(9, 8), message_type: 'proactive',
};
const reply: OpenerMessage = {
  id: 'u1', role: 'user', content: '还行', created_at: iso(9, 10), message_type: 'reply',
};

describe('reconcileOpenerFlags：同屏最多一条开场', () => {
  it('有开场 → 该条 isOpener=true，且清掉它的草稿标记', () => {
    const marked = reconcileOpenerFlags([{ ...opener, isDraft: true }], 'p1');
    expect(marked[0].isOpener).toBe(true);
    expect(marked[0].isDraft).toBe(false);
  });

  it('有开场时清掉其他气泡的草稿标记（isDraft 与 isOpener 互斥）', () => {
    const draft: OpenerMessage = { id: 'd1', role: 'ai', content: '草稿', isDraft: true };
    const marked = reconcileOpenerFlags([opener, draft], 'p1');
    expect(marked.filter((m) => m.isDraft || m.isOpener)).toHaveLength(1);
    expect(marked[1].isDraft).toBe(false);
  });

  it('无开场时保留草稿标记（降级态不被误清）', () => {
    const draft: OpenerMessage = { id: 'd1', role: 'ai', content: '草稿', isDraft: true };
    expect(reconcileOpenerFlags([draft], null)[0].isDraft).toBe(true);
  });

  it('清掉残留的 isOpener：换日/已回答后不留下一条孤立开场', () => {
    const stale: OpenerMessage = { ...opener, isOpener: true };
    expect(reconcileOpenerFlags([stale], null)[0].isOpener).toBe(false);
  });
});

describe('buildOpenerUiState：派生状态', () => {
  it('当天 opener 未回答 → 显示标识 + 三个选项', () => {
    const s = buildOpenerUiState({ messages: [opener], now: NOW, resolved: false, freeTalk: false });
    expect(s).toEqual({
      openerId: 'p1', showOptions: true, freeTalk: false, source: 'proactive',
    });
    expect(canShowOpenerChoice(s)).toBe(true);
  });

  it('用户回答后 → 自动作废（不需要任何布尔标记）', () => {
    const s = buildOpenerUiState({
      messages: [opener, reply], now: NOW, resolved: false, freeTalk: false,
    });
    expect(s.openerId).toBeNull();
    expect(canShowOpenerChoice(s)).toBe(false);
  });

  it('T13 危机场景：危机内容走 fallback 后同样会追加用户消息 → 开场作废', () => {
    // 危机没有单独的 SSE code，用户那条消息本身就把开场顶掉；这是派生状态的好处。
    const crisisReply: OpenerMessage = { ...reply, id: 'crisis-u', content: '我不想活了' };
    const s = buildOpenerUiState({
      messages: [opener, crisisReply], now: NOW, resolved: false, freeTalk: false,
    });
    expect(canShowOpenerChoice(s)).toBe(false);
  });

  it('选过轻选项但还没发消息 → 不追问第二次', () => {
    const s = buildOpenerUiState({ messages: [opener], now: NOW, resolved: true, freeTalk: false });
    expect(s.openerId).toBe('p1');
    expect(s.showOptions).toBe(false);
    expect(canShowOpenerChoice(s)).toBe(false);
  });

  it('跨日 opener → 不当作今日开场', () => {
    const stale = { ...opener, created_at: iso(8, 20) };
    expect(canShowOpenerChoice(buildOpenerUiState({
      messages: [stale], now: NOW, resolved: false, freeTalk: false,
    }))).toBe(false);
  });
});

describe('resolvePlaceholder：随便说说', () => {
  it('默认用基础 placeholder', () => {
    expect(resolvePlaceholder(false, '输入消息...', '想到什么写什么')).toBe('输入消息...');
  });
  it('自由说话模式盖掉基础文案', () => {
    expect(resolvePlaceholder(true, '输入消息...', '想到什么写什么')).toBe('想到什么写什么');
  });
});
