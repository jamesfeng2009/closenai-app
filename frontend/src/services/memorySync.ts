import type { Memory } from '../types';

export interface MemoryChange {
  id: string;
  revision: number;
  updated_at: string;
  deleted: boolean;
  memory: Memory | null;
}

export interface MemoryChangePage {
  items: MemoryChange[];
  next_cursor: string | null;
  has_more: boolean;
  full_refresh_required: boolean;
}

export interface MemorySyncState {
  userId: string;
  cursor: string | null;
  memories: Memory[];
}

/**
 * Merge an incremental page for exactly one account. A response from a previous
 * account must be dropped by the caller and is rejected here as a second guard.
 * Tombstones remove content from the active local list; they never delete the
 * server row and never erase another account's cache.
 */
export function mergeMemoryChanges(
  state: MemorySyncState,
  userId: string,
  page: MemoryChangePage,
): MemorySyncState {
  if (state.userId !== userId) {
    return { userId, cursor: null, memories: [] };
  }
  const byId = new Map(state.memories.map((memory) => [memory.id, memory]));
  for (const change of page.items) {
    const previous = byId.get(change.id);
    // Revision ordering protects against an out-of-order HTTP response. Missing
    // revision on old local rows is treated as 1, not as infinity.
    const previousRevision = previous?.revision ?? 1;
    if (previous && change.revision < previousRevision) continue;
    if (change.deleted || !change.memory) {
      byId.delete(change.id);
    } else {
      byId.set(change.id, change.memory);
    }
  }
  return {
    userId,
    cursor: page.next_cursor ?? state.cursor,
    memories: Array.from(byId.values()),
  };
}

/** Project a change page into the Memories screen's current list semantics. */
export function applyMemoryChangesToList(
  current: Memory[],
  page: MemoryChangePage,
  showArchived: boolean,
): Memory[] {
  const state: MemorySyncState = { userId: 'screen', cursor: null, memories: current };
  const merged = mergeMemoryChanges(state, 'screen', page).memories;
  return merged.filter((memory) => (
    memory.status === 'current'
    && (showArchived || !memory.archived_at)
  ));
}

export function resetMemorySyncForAccountSwitch(
  previousUserId: string | null | undefined,
  nextUserId: string,
): MemorySyncState {
  return { userId: nextUserId, cursor: null, memories: [] };
}

/** A failed incremental fetch must not be represented as an empty server state. */
export function keepMemoryStateOnFailure(state: MemorySyncState): MemorySyncState {
  return { ...state };
}
