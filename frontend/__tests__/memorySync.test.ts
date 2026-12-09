import {
  applyMemoryChangesToList,
  mergeMemoryChanges,
  MemoryChangePage,
  resetMemorySyncForAccountSwitch,
} from '../src/services/memorySync';
import type { Memory } from '../src/types';

const memory = (id: string, revision: number): Memory => ({
  id,
  user_id: 'u1',
  content: `memory ${id}`,
  category: 'factual',
  status: 'current',
  source: 'self',
  conviction: 0.5,
  created_at: '2026-12-07T00:00:00Z',
  revision,
});

const page = (items: MemoryChangePage['items'], cursor: string | null = 'next'): MemoryChangePage => ({
  items,
  next_cursor: cursor,
  has_more: false,
  full_refresh_required: false,
});

describe('memory incremental sync', () => {
  it('applies updates and tombstones without treating an empty page as deletion', () => {
    const initial = { userId: 'u1', cursor: 'c0', memories: [memory('a', 1), memory('b', 2)] };
    const next = mergeMemoryChanges(initial, 'u1', page([
      { id: 'a', revision: 2, updated_at: '2026-12-07T01:00:00Z', deleted: false, memory: memory('a', 2) },
      { id: 'b', revision: 3, updated_at: '2026-12-07T02:00:00Z', deleted: true, memory: null },
    ]));
    expect(next.memories.map((m) => m.id)).toEqual(['a']);
    expect(next.memories[0].revision).toBe(2);
    expect(next.cursor).toBe('next');

    const empty = mergeMemoryChanges(next, 'u1', page([], null));
    expect(empty.memories).toHaveLength(1);
    expect(empty.cursor).toBe('next');
  });

  it('does not let an out-of-order older response overwrite a newer row', () => {
    const initial = { userId: 'u1', cursor: 'c1', memories: [memory('a', 5)] };
    const next = mergeMemoryChanges(initial, 'u1', page([
      { id: 'a', revision: 4, updated_at: '2026-12-06T00:00:00Z', deleted: false, memory: memory('a', 4) },
    ]));
    expect(next.memories[0].revision).toBe(5);
  });

  it('projects archived/status changes according to the active list filter', () => {
    const archived = { ...memory('a', 2), archived_at: '2026-12-08T00:00:00Z' };
    const current = [memory('a', 1), memory('b', 1)];
    const hidden = applyMemoryChangesToList(current, page([
      { id: 'a', revision: 2, updated_at: '2026-12-08T00:00:00Z', deleted: false, memory: archived },
    ]), false);
    expect(hidden.map((item) => item.id)).toEqual(['b']);
    const shown = applyMemoryChangesToList(current, page([
      { id: 'a', revision: 2, updated_at: '2026-12-08T00:00:00Z', deleted: false, memory: archived },
    ]), true);
    expect(shown.map((item) => item.id)).toEqual(['a', 'b']);
    const restored = applyMemoryChangesToList([archived, memory('b', 1)], page([
      { id: 'a', revision: 3, updated_at: '2026-12-08T01:00:00Z', deleted: false, memory: memory('a', 3) },
    ]), false);
    expect(restored.map((item) => item.id)).toEqual(['a', 'b']);
  });

  it('drops all memory state on account switch and rejects a response for another user', () => {
    const switched = resetMemorySyncForAccountSwitch('u1', 'u2');
    expect(switched).toEqual({ userId: 'u2', cursor: null, memories: [] });
    const rejected = mergeMemoryChanges(
      { userId: 'u2', cursor: 'secret-u2-cursor', memories: [] },
      'u1',
      page([{ id: 'a', revision: 1, updated_at: 'x', deleted: false, memory: memory('a', 1) }]),
    );
    expect(rejected.memories).toEqual([]);
    expect(rejected.cursor).toBeNull();
  });
});
