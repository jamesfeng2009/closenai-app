/**
 * T10/T02 接线闸：纯函数对了不等于接进页面了。
 *
 * 这里用源码结构断言（与 chatOfflineWiring.test.ts 同风格），锁四件事：
 * 1. message_type 真的从远端行透传进 ChatMessage；
 * 2. loadInitial 真的调用 resolveOpenerState，且用的是合并后的最终 msgs；
 * 3. 埋点在草稿生成之后、最终 setMessages 之前（draft 态不能漏报）；
 * 4. 埋点属性由映射表构造器产出，不能在调用点内联另写一份（否则契约测试管不到）。
 */
import fs from 'fs';
import path from 'path';

const ROOT = path.join(__dirname, '..');
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

function block(src: string, signature: string): string {
  const start = src.indexOf(signature);
  expect(start).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = src.indexOf('{', start); i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    else if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('花括号没配平');
}

const chatHistory = read('src/services/chatHistory.ts');
const screen = read('src/screens/ReflectScreen.tsx');
const opener = read('src/services/reflectOpener.ts');
const tracking = read('src/services/reflectTracking.ts');
const analytics = read('src/services/analytics.ts');
const load = block(screen, 'const loadInitial = React.useCallback');

describe('T10 透传', () => {
  it('ChatMessage 接口带 message_type，旧行缺字段时为 null/undefined', () => {
    const type = block(chatHistory, 'export interface ChatMessage');
    expect(type).toMatch(/message_type\?: string \| null/);
  });

  it('mapChatHistoryItem 把 h.message_type 透传进 ChatMessage', () => {
    expect(block(chatHistory, 'export function mapChatHistoryItem'))
      .toMatch(/message_type:\s*h\.message_type/);
  });
});

describe('T10 识别模块边界', () => {
  it('只做本地判定：不发请求、不调 AI、不碰安全闸', () => {
    expect(opener).not.toMatch(/\bfetch\(/);
    expect(opener).not.toMatch(/generateReflectionDraft\s*\(/);
    expect(opener).not.toMatch(/filter_template|safety_service/);
    expect(opener).toContain("import { toLocalDate } from '../utils/datetime'");
  });

  it('两个判据都在：message_type 与本地日', () => {
    expect(opener).toContain("m.message_type !== 'proactive'");
    expect(opener).toContain('toLocalDate(m.created_at)');
  });
});

describe('T02 页面接线', () => {
  it('loadInitial 调用 resolveOpenerState，且传的是合并后的最终 msgs', () => {
    expect(load).toContain('resolveOpenerState({ messages: msgs })');
  });

  it('埋点在草稿生成之后、最终 setMessages 之前（draft 态才不会漏报）', () => {
    const draftAt = load.indexOf('generateReflectionDraft()');
    const trackAt = load.indexOf("track('reflect_opened'");
    const setAt = load.lastIndexOf('setMessages(msgs)');
    expect(draftAt).toBeGreaterThanOrEqual(0);
    expect(trackAt).toBeGreaterThan(draftAt);
    expect(setAt).toBeGreaterThan(trackAt);
  });

  it('埋点属性走映射表构造器，不在调用点内联另写一份', () => {
    expect(load).toContain("track('reflect_opened', reflectOpenedProperties(openerState))");
    expect(load).not.toMatch(/track\('reflect_opened',\s*\{/);
    expect(tracking).toContain('export function reflectOpenedProperties');
  });

  it('白名单集合已 export，契约测试读的是同一份而不是复制表', () => {
    expect(analytics).toContain('export const ALLOWED_PROPERTY_KEYS');
  });

  it('T02 最小实现不加 UI：开场标识/轻选项仍留给 T11', () => {
    expect(load).not.toContain('isOpener');
    expect(load).not.toContain('换一条');
  });
});
