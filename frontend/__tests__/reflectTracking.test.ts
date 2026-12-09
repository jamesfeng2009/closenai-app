/**
 * T20/T21 埋点契约：属性必须真的落进 SQLite，而不是「track 被调用过」就算数。
 *
 * 假绿场景：调用点写了 opener_source / latency_ms 这类白名单外的键，
 * sanitize() 静默丢弃，事件入队但属性全空——断言 track 被调用仍会通过。
 * 所以这里 spy 的是仓储 enqueue（真实经过 sanitize），再从内存 SQLite 读回属性。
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
import { REFLECT_TRACKING_KEYS, reflectOpenedProperties } from '../src/services/reflectTracking';

jest.mock('../src/services/api', () => ({ postAnalyticsBatch: jest.fn() }));

let db: SqliteDb;
let repo: AnalyticsEventsRepository;
let enqueueSpy: jest.SpyInstance;

function propsOf(event: string): Record<string, unknown> | null {
  const row = db.getFirstSync<{ props_json: string | null }>(
    'SELECT props_json FROM analytics_events WHERE event = ? ORDER BY id DESC LIMIT 1',
    [event],
  );
  return row?.props_json ? JSON.parse(row.props_json) : null;
}

beforeEach(() => {
  db = createTestDb();
  repo = new AnalyticsEventsRepository(db);
  setAnalyticsConsentAllowed(true);
  enqueueSpy = jest.spyOn(analyticsEventsRepo, 'enqueue')
    .mockImplementation((event, props, occurredAt) => repo.enqueue(event, props, occurredAt));
});

afterEach(() => {
  enqueueSpy.mockRestore();
  setAnalyticsConsentAllowed(true);
  db.closeSync();
});

describe('T20 映射表机械校验（不靠人眼对白名单）', () => {
  it('六个事件的所有属性键都在 ALLOWED_PROPERTY_KEYS 内', () => {
    const bad: string[] = [];
    for (const [event, keys] of Object.entries(REFLECT_TRACKING_KEYS)) {
      for (const key of keys) {
        if (!ALLOWED_PROPERTY_KEYS.has(key)) bad.push(`${event}.${key}`);
      }
    }
    expect(bad).toEqual([]);
  });

  it('映射表不引入内容类属性（反思文本 / 情绪值绝不入埋点）', () => {
    const allKeys = Object.values(REFLECT_TRACKING_KEYS).flat();
    const contentKeys = ['content', 'text', 'reflection_text', 'mood', 'mood_emoji', 'message'];
    expect(allKeys.filter((k) => contentKeys.includes(k))).toEqual([]);
  });

  it('reflect_opened 构造器的键与映射表声明一致（两处不能各写各的）', () => {
    const props = reflectOpenedProperties({
      source: 'proactive', outcome: 'pending', opener: null,
    });
    expect(Object.keys(props).sort()).toEqual([...REFLECT_TRACKING_KEYS.reflect_opened].sort());
  });
});

describe('真实落库：属性非空才算埋点成功', () => {
  it('reflect_opened 的 feature/source/result 真进了 SQLite，不是空属性事件', () => {
    track('reflect_opened', reflectOpenedProperties({
      source: 'proactive', outcome: 'pending', opener: null,
    }));
    const props = propsOf('reflect_opened');
    expect(props).not.toBeNull();
    expect(props).toMatchObject({
      feature: 'reflect_opener',
      source: 'proactive',
      result: 'pending',
    });
    expect(repo.listPending()).toHaveLength(1);
  });

  it('断网场景：track 只入本地队列，不依赖网络（flush 是另一条链路）', () => {
    track('reflect_opened', reflectOpenedProperties({
      source: 'placeholder', outcome: 'skipped', opener: null,
    }));
    expect(repo.listPending()).toHaveLength(1);
    expect(propsOf('reflect_opened')?.source).toBe('placeholder');
  });

  it('analytics_consent 关闭时 reflect_opened 不入队', () => {
    setAnalyticsConsentAllowed(false);
    track('reflect_opened', reflectOpenedProperties({
      source: 'proactive', outcome: 'pending', opener: null,
    }));
    expect(repo.listPending()).toHaveLength(0);
    expect(propsOf('reflect_opened')).toBeNull();
  });
});

describe('对照实验：证明上面的断言对白名单回归敏感', () => {
  it('白名单外的键会被 sanitize 静默丢弃（v3 原属性名的真实下场）', () => {
    track('contrast_probe', {
      feature: 'reflect_opener',
      opener_source: 'proactive',   // v3 原属性名，不在白名单
      latency_ms: 1200,             // v3 原属性名，不在白名单
      source: 'proactive',          // 路线 A 映射后的合法键
    });
    const props = propsOf('contrast_probe');
    expect(props).toMatchObject({ feature: 'reflect_opener', source: 'proactive' });
    expect(props).not.toHaveProperty('opener_source');
    expect(props).not.toHaveProperty('latency_ms');
  });

  it('若映射表被人改成白名单外键，机械校验会立刻变红', () => {
    // 不改生产代码，直接验证校验逻辑本身能识别坏键：
    const fakeMap = { ...REFLECT_TRACKING_KEYS, reflect_opened: ['opener_source'] };
    const bad = Object.entries(fakeMap)
      .flatMap(([event, keys]) => keys.filter((k) => !ALLOWED_PROPERTY_KEYS.has(k))
        .map((k) => `${event}.${k}`));
    expect(bad).toEqual(['reflect_opened.opener_source']);
  });
});
