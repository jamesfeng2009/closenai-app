/**
 * Q8a/Q8d 契约与 Q8b–Q8f 接线闸。
 * 纯行为在 q8MemoryContext.test.ts；这里防止 UI 漏接、走错端点或重新引入本地 ID 匹配。
 */
import fs from 'fs';
import path from 'path';
import resources from '../src/i18n/locales';

const ROOT = path.join(__dirname, '..');
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const reflect = read('src/screens/ReflectScreen.tsx');
const memories = read('src/screens/MemoriesScreen.tsx');
const api = read('src/services/api.ts');
const types = read('src/types/index.ts');

function block(src: string, signature: string): string {
  const start = src.indexOf(signature);
  expect(start).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = src.indexOf('{', start); i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('unbalanced block');
}

type Tree = Record<string, unknown>;
function flatten(obj: Tree, prefix = ''): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(obj)) {
    const full = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === 'object') Object.assign(out, flatten(value as Tree, full));
    else out[full] = String(value);
  }
  return out;
}

describe('Q8a 冻结字段只做追加，请求契约不变', () => {
  it('ChatHistoryItem.context_memories 可空，SSE done id 可空；ChatStreamRequest 不上传 history', () => {
    expect(block(types, 'export interface ChatHistoryItem')).toContain('context_memories?: MemoryRef[] | null');
    expect(block(types, 'export interface ChatDonePayload')).toContain('assistant_message_id?: string | null');
    expect(block(types, 'export interface SSEEvent')).toContain('extends ChatDonePayload');
    const request = block(types, 'export interface ChatStreamRequest');
    expect(request).not.toContain('history');
    expect(request).toContain('client_message_id?: string');
  });

  it('MemoryResponse 新字段与废弃 regressed 口径一致', () => {
    const memoryType = block(types, 'export interface Memory ');
    for (const field of [
      'inject_enabled?: boolean | null',
      'source_message_id?: string | null',
      'source_excerpt?: string | null',
      'occurred_at?: string | null',
      'archived_at?: string | null',
      'regressed?: boolean',
    ]) expect(memoryType).toContain(field);
    expect(memoryType).toContain('已废弃：服务端恒 false');
  });
});

describe('Q8b Reflect 只把服务端落库结果作为最终参考', () => {
  it('done 接收 assistant id，并以它回读最近 20 条历史', () => {
    const done = block(reflect, '(done) =>');
    expect(done).toContain('done?.assistant_message_id ?? null');
    expect(done).toContain("readAssistantContext(assistantMessageId, () => getChatHistory(20))");
    expect(done).toContain('applyAssistantContext(');
    expect(done).toContain('if (contextMemories === undefined) return;');
  });

  it('memory_context 没有被接成最终展示数据源', () => {
    expect(reflect).not.toContain('onMemoryContext');
    expect(reflect).not.toContain('memory_context');
  });

  it('两套折叠状态、独立文案和管理入口都在', () => {
    expect(reflect).toContain('const [refsExpanded');
    expect(reflect).toContain('const [contextExpanded');
    expect(reflect).toContain("t('reflect.memoryRefs'");
    expect(reflect).toContain("t('reflect.contextMemories'");
    expect(reflect).toContain("t('reflect.contextMemoriesHint')");
    expect(reflect).toContain("t('reflect.manageMemory')");
    expect(reflect.match(/toggleExpanded\(prev, msg\.id\)/g)).toHaveLength(2);
  });

  it('管理入口复用 Memories 路由和 initialMemoryId，不新增页面路由', () => {
    const open = block(reflect, 'const openMemoryForManagement');
    expect(open).toContain('if (!requireAuth()) return;');
    expect(open).toContain("navigation.navigate('Memories', { initialMemoryId: memoryId })");
    expect(read('App.tsx')).toContain('Memories: { initialMemoryId?: string } | undefined');
  });

  it('没有 SQLite 迁移或 history 请求字段', () => {
    expect(reflect).not.toMatch(/ALTER TABLE|CREATE TABLE|context_memories\s+TEXT/);
    expect(api).not.toMatch(/history:\s*ChatHistoryItem|messages:\s*ChatHistoryItem/);
  });
});

describe('Q8c/Q8d/Q8e Memories 操作与来源', () => {
  it('usage 封装走 PATCH /memories/{id}/usage，请求体只有 inject_enabled', () => {
    const body = block(api, 'export async function setMemoryInjectEnabled');
    expect(body).toContain("request<Memory>(`/memories/${encodeURIComponent(memoryId)}/usage`");
    expect(body).toContain("method: 'PATCH'");
    expect(body).toContain('JSON.stringify({ inject_enabled: injectEnabled })');
  });

  it('Switch 不做乐观更新，成功后同步 detail/list/search，失败提示', () => {
    const handler = block(memories, 'const onUsageChange');
    expect(handler).toContain('usageSavingRef.current');
    expect(handler).toContain('await setMemoryInjectEnabled(memoryId, enabled)');
    expect(handler).toContain('setDetail');
    expect(handler).toContain('replaceMemoryById(current, updated)');
    expect(handler).toContain("errorMessage(e, 'errors.saveFailed')");
    expect(memories).toContain('testID="memoryInjectSwitch"');
    expect(memories).toContain('value={memoryInjectEnabled(detail)}');
    expect(memories).toContain('disabled={usageSavingId === detail.id}');
  });

  it('纠正仍走 /memories/version，且不发送 revert；新版本回读，旧历史不改写', () => {
    const handler = block(memories, 'const onChange');
    expect(handler).toContain('await versionMemory({ memoryId: detail.id, newContent })');
    expect(handler).not.toContain('transitionType');
    expect(handler).toContain('const newMemoryId = result.memory_id');
    expect(handler).toContain('setDetail(await getMemory(newMemoryId))');
    expect(reflect).not.toContain('transition_type');
    expect(reflect).not.toContain("'revert'");
  });

  it('initialMemoryId 通过 getMemory 回读，失败静默，且只消费一次', () => {
    const open = block(memories, 'const openInitialMemory');
    expect(open).toContain('handledInitialIdRef.current = memoryId');
    expect(open).toContain('await getMemory(memoryId)');
    expect(open.indexOf('await load()')).toBeLessThan(open.indexOf('await getMemory(memoryId)'));
    expect(open).toContain('setDetail(item)');
    expect(open).toContain('catch {');
    expect(open).toContain('setDetail(null)');
    expect(memories).toContain('route?.params?.initialMemoryId');
  });

  it('Q10 归档/恢复走独立 PATCH，非乐观更新并提供归档列表入口', () => {
    const body = block(api, 'export async function setMemoryArchived');
    expect(body).toContain("request<Memory>(`/memories/${encodeURIComponent(memoryId)}/archive`");
    expect(body).toContain('JSON.stringify({ archived })');
    const handler = block(memories, 'const onArchiveChange');
    expect(handler).toContain('await setMemoryArchived(memoryId, archived)');
    expect(handler).toContain('setDetail');
    expect(handler).toContain('replaceMemoryById(current, updated)');
    expect(handler).toContain("errorMessage(e, 'errors.saveFailed')");
    expect(memories).toContain('testID="memoryArchiveButton"');
    expect(memories).toContain('testID="memoryArchivedFilter"');
    expect(block(api, 'export async function listMemories')).toContain('include_archived=true');
  });

  it('来源只展示 source_excerpt，不拿 content 冒充；无来源/已删除有不同文案', () => {
    expect(memories).toContain("memorySourceState(detail) === 'available'");
    expect(memories).toContain('{detail.source_excerpt}');
    expect(memories).toContain("t('memories.sourceOriginal')");
    expect(memories).toContain("t('memories.sourceOccurredAt'");
    expect(memories).toContain("memorySourceState(detail) === 'unavailable'");
    expect(memories).toContain("t('memories.sourceUnavailable')");
    expect(memories).toContain("memorySourceState(detail) === 'early'");
    expect(memories).toContain("t('memories.sourceEarly')");
  });
});

describe('Q8f 新文案在 15 语言齐全且占位符一致', () => {
  const keys = [
    'memories.correctTitle',
    'memories.correctHint',
    'memories.correctSubmit',
    'memories.injectTitle',
    'memories.injectHint',
    'memories.sourceOriginal',
    'memories.sourceOccurredAt',
    'memories.sourceUnavailable',
    'memories.sourceEarly',
    'memories.archiveAction',
    'memories.restoreAction',
    'memories.showArchived',
    'memories.hideArchived',
    'memories.archivedBadge',
    'reflect.contextMemories',
    'reflect.contextMemoriesHint',
    'reflect.manageMemory',
  ];

  it.each(Object.keys(resources))('%s：Q8 新键都有值，date/n/arrow 占位符保留', (locale) => {
    const flat = flatten((resources as any)[locale].translation as Tree);
    for (const key of keys) expect(flat[key]).toBeTruthy();
    expect(flat['memories.sourceOccurredAt']).toContain('{{date}}');
    expect(flat['reflect.contextMemories']).toContain('{{n}}');
    expect(flat['reflect.contextMemories']).toContain('{{arrow}}');
  });

  it('屏幕上的 Q8 memories/reflect 静态 key 都在英文表中', () => {
    const en = flatten((resources as any).en.translation as Tree);
    for (const src of [memories, reflect]) {
      const used = [...src.matchAll(/t\('((?:memories|reflect)\.[A-Za-z.]+)'/g)].map((m) => m[1]);
      for (const key of used) expect(en[key]).toBeTruthy();
    }
  });
});
