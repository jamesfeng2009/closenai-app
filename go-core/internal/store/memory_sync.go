package store

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
)

type MemoryChangeRow struct {
	ID        string
	Memory    domain.MemoryRow
	Deleted   bool
	Revision  int
	UpdatedAt time.Time
}

type MemoryChangePage struct {
	Items      []MemoryChangeRow
	NextCursor *string
	HasMore    bool
}

// ListMemoryChanges returns all rows, including soft-deleted tombstones, in
// (updated_at,id) order. It intentionally does not filter status/archive/scope:
// incremental sync must propagate lifecycle changes to existing devices.
func (p *PG) ListMemoryChanges(
	ctx context.Context, userID, cursor string, limit int,
) (MemoryChangePage, error) {
	if limit <= 0 || limit > 100 {
		limit = 50
	}
	if cursor == "latest" {
		var at time.Time
		var id string
		err := p.pool.QueryRow(ctx, `SELECT updated_at,id FROM memories
			WHERE user_id=$1 ORDER BY updated_at DESC,id DESC LIMIT 1`, userID).Scan(&at, &id)
		if errors.Is(err, pgx.ErrNoRows) {
			return MemoryChangePage{Items: []MemoryChangeRow{}}, nil
		}
		if err != nil {
			return MemoryChangePage{}, err
		}
		encoded := domain.EncodeMemoryCursor(at, id)
		return MemoryChangePage{Items: []MemoryChangeRow{}, NextCursor: &encoded}, nil
	}

	var afterAt time.Time
	var afterID string
	var err error
	if cursor != "" {
		afterAt, afterID, err = domain.DecodeMemoryCursor(cursor)
		if err != nil {
			return MemoryChangePage{}, err
		}
	}

	query := `SELECT id,deleted,revision,updated_at FROM memories WHERE user_id=$1`
	args := []any{userID}
	if cursor != "" {
		query += ` AND (updated_at > $2 OR (updated_at = $2 AND id > $3))`
		args = append(args, afterAt, afterID)
	}
	query += ` ORDER BY updated_at ASC,id ASC LIMIT ` + strconv.Itoa(limit+1)
	rows, err := p.pool.Query(ctx, query, args...)
	if err != nil {
		return MemoryChangePage{}, err
	}
	defer rows.Close()
	type pointer struct {
		id        string
		deleted   bool
		revision  int
		updatedAt time.Time
	}
	var pointers []pointer
	for rows.Next() {
		var item pointer
		if err := rows.Scan(&item.id, &item.deleted, &item.revision, &item.updatedAt); err != nil {
			return MemoryChangePage{}, err
		}
		pointers = append(pointers, item)
	}
	if err := rows.Err(); err != nil {
		return MemoryChangePage{}, err
	}
	hasMore := len(pointers) > limit
	if hasMore {
		pointers = pointers[:limit]
	}
	page := MemoryChangePage{Items: make([]MemoryChangeRow, 0, len(pointers)), HasMore: hasMore}
	for _, ptr := range pointers {
		change := MemoryChangeRow{
			ID: ptr.id, Deleted: ptr.deleted, Revision: ptr.revision, UpdatedAt: ptr.updatedAt,
		}
		if !ptr.deleted {
			row, err := scanMemoryRows(p.pool.QueryRow(ctx, memoryLifecycleSelect, ptr.id, userID), false)
			if err != nil {
				return MemoryChangePage{}, err
			}
			change.Memory = row
		}
		page.Items = append(page.Items, change)
	}
	if len(pointers) > 0 {
		last := pointers[len(pointers)-1]
		encoded := domain.EncodeMemoryCursor(last.updatedAt, last.id)
		page.NextCursor = &encoded
	} else if cursor != "" {
		page.NextCursor = &cursor
	}
	return page, nil
}
