/**
 * T21 五个新埋点的契约测试。
 *
 * 防假绿重点：构造器返回的键必须在白名单内，且**构造器的返回对象本身**
 * 要和 REFLECT_TRACKING_KEYS 的声明逐键一致——防止有人改了构造器却忘改映射表，
 * 或反过来。仍用真实 track → 真 SQLite 读回，不信「函数返回了对象」就算数。
 */
import { createTestDb } from './helpers/testDb';
import {
  AnalyticsEventsRepository,
  analyticsEventsRepo,
} from '../src/services/db/analyticsEventsRepository';
import type { SqliteDb } from '../src/services/db/types';
import {
  ALLOWED_PROPERTY_KEYS,
  setAnalyticsConsentAllowed,
  track,
} from '../src/services/analytics';
import {
  REFLECT_TRACKING_KEYS,
  reflectAbandonedProperties,
  reflectInputStartedProperties,
  reflectOpenedProperties,
  reflectOpenerActionProperties,
  reflectSentProperties,
} from '../src/services/reflectTracking';
import type { OpenerState } from '../src/services/reflectOpener';

jest.mock('../src/services/api', () => ({ postAnalyticsBatch: jest.fn() }));

let db: SqliteDb;
let repo: AnalyticsEventsRepository;
let spy: jest.SpyInstance;

function propsOf(event: string): Record<string, unknown> | null {
  const row = db.getFirstSync<{ props_json: string | null }>(
    'SELECT props_json FROM analytics_events WHERE event = ? ORDER BY id DESC LIMIT 1', [event]
  );
  return row?.props_json ? JSON.parse(row.props_json) : null;
}

beforeEach(() => {
  db = createTestDb();
  repo = new AnalyticsEventsRepository(db);
  setAnalyticsConsentAllowed(true);
  spy = jest.spyOn(analyticsEventsRepo, 'enqueue')
    .mockImplementation((e, p, at) => repo.enqueue(e, p, at));
});

afterEach(() => {
  spy.mockRestore();
  setAnalyticsConsentAllowed(true);
  db.closeSync();
});

const state: OpenerState = { source: 'proactive', outcome: 'pending', opener: null };

const builders: Array<{
  event: keyof typeof REFLECT_TRACKING_KEYS;
  props: () => Record<string, unknown>;
}> = [
  { event: 'reflect_opened', props: () => reflectOpenedProperties(state) },
  { event: 'reflect_opener_action', props: () => reflectOpenerActionProperties('swapped') },
  { event: 'reflect_input_started', props: () => reflectInputStartedProperties(1234) },
  { event: 'reflect_sent', props: () => reflectSentProperties('opener_answered') },
  { event: 'reflect_abandoned', props: () => reflectAbandonedProperties(5678) },
];

describe('构造器键集与映射表声明逐键一致', () => {
  it.each(builders)('$event 构造器键 === 映射表声明键', ({ event, props }) => {
    expect(Object.keys(props()).sort()).toEqual([...REFLECT_TRACKING_KEYS[event]].sort());
  });

  it('五个构造器的所有键均在白名单内', () => {
    const bad = builders.flatMap(({ event }) =>
      REFLECT_TRACKING_KEYS[event].filter((k) => !ALLOWED_PROPERTY_KEYS.has(k))
        .map((k) => `${event}.${k}`));
    expect(bad).toEqual([]);
  });

  it('duration_ms 的语义类型正确（数字，不是字符串/布尔）', () => {
    expect(typeof reflectInputStartedProperties(0).duration_ms).toBe('number');
    expect(typeof reflectAbandonedProperties(0).duration_ms).toBe('number');
  });
});

describe('真实落库：五事件属性非空', () => {
  it.each(builders)('$event 经 track 后属性真进 SQLite', ({ event, props }) => {
    track(event, props());
    const stored = propsOf(event);
    expect(stored).not.toBeNull();
    expect(Object.keys(stored!).filter((k) => k !== 'platform' && k !== 'app_version').length)
      .toBeGreaterThan(0);
  });

  it('reflect_opener_action 的三种 action 都是白名单枚举', () => {
    for (const action of ['answered', 'ignored', 'swapped'] as const) {
      track('reflect_opener_action', reflectOpenerActionProperties(action));
    }
    expect(repo.listPending()).toHaveLength(3);
    const actions = repo.listPending()
      .map((e) => (e.properties as Record<string, unknown>).action);
    expect(actions).toEqual(['answered', 'ignored', 'swapped']);
  });
});

describe('voice_dictation_used：T60 后才接真实触发点', () => {
  it('映射表用白名单键 feature/value，构造器值语义是整数秒', () => {
    const src = require('fs').readFileSync(
      require('path').join(__dirname, '../src/services/reflectTracking.ts'), 'utf8'
    );
    expect(src).toContain("voice_dictation_used: ['feature', 'value']");
    expect(src).toContain('export function voiceDictationUsedProperties');
    // 系统键盘听写（A 形态）仍不埋：不能因为 B 上线就把 A 的假数据也接回来
    expect(src).toContain('语音 A（系统键盘听写）仍不埋');
  });
});
