package store

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
	"github.com/jamesfeng2009/closenai-app/go-core/internal/idgen"
)

var ErrMemoryRevisionConflict = errors.New("memory revision conflict")

// MemoryLifecycleStore implements the Go-cutover write side. It writes the same
// legacy row, audit and outbox tables as Python, but never publishes directly:
// the Python transactional outbox publisher owns broker retries.
type MemoryLifecycleStore interface {
	ChangeMemoryInjection(ctx context.Context, memoryID, userID string, enabled bool, traceID, requestID string) (domain.MemoryRow, bool, error)
	ChangeMemoryArchived(ctx context.Context, memoryID, userID string, archived bool, traceID, requestID string) (domain.MemoryRow, bool, error)
}

var ErrMemoryLifecycleConflict = errors.New("memory lifecycle revision conflict")

const memoryLifecycleSelect = `SELECT ` + memoryResponseColumns + ` FROM memories WHERE id=$1 AND user_id=$2 AND deleted=false`

func (p *PG) ChangeMemoryInjection(ctx context.Context, memoryID, userID string, enabled bool, traceID, requestID string) (domain.MemoryRow, bool, error) {
	operation := "inject_disabled"
	if enabled {
		operation = "inject_enabled"
	}
	// The predicate makes a repeated request a no-op instead of burning a revision.
	// A missing row and another user's row both return found=false at the handler.
	filter := "inject_enabled IS DISTINCT FROM $3"
	return p.changeMemoryLifecycle(ctx, memoryID, userID, operation, filter, enabled, traceID, requestID)
}

// ChangeMemoryValidity replaces temporal/scope eligibility. Python schema
// semantics are full replacement: omitted timestamps clear them and omitted
// scope_type resets to global. No evidence is deleted or invalidated.
func (p *PG) ChangeMemoryValidity(
	ctx context.Context, memoryID, userID string,
	validFrom, validTo *time.Time, scopeType, scopeID string,
	traceID, requestID string,
) (domain.MemoryRow, bool, error) {
	tx, err := p.pool.Begin(ctx)
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	defer func() { _ = tx.Rollback(ctx) }()
	// Serialize competing validity edits just like injection/archive. Without
	// the row lock two requests can both read revision N; the loser then hits
	// its optimistic revision predicate and returns a spurious 409 instead of
	// either idempotently accepting the same replacement or applying the next
	// sequential change.
	before, err := scanMemoryRows(tx.QueryRow(ctx, memoryLifecycleSelect+" FOR UPDATE", memoryID, userID), false)
	if errors.Is(err, pgx.ErrNoRows) {
		return domain.MemoryRow{}, false, nil
	}
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	scopeIDValue := any(nil)
	if scopeID != "" {
		scopeIDValue = scopeID
	}
	same := before.HasValidFrom == (validFrom != nil) &&
		(!before.HasValidFrom || validFrom == nil || before.ValidFrom.Equal(*validFrom)) &&
		before.HasValidTo == (validTo != nil) &&
		(!before.HasValidTo || validTo == nil || before.ValidTo.Equal(*validTo)) &&
		before.ScopeType == scopeType && before.ScopeID == scopeID &&
		before.HasScopeID == (scopeID != "")
	if same {
		if err := tx.Commit(ctx); err != nil {
			return domain.MemoryRow{}, false, err
		}
		return before, true, nil
	}
	now := time.Now().UTC()
	nextRevision := before.Revision + 1
	tag, err := tx.Exec(ctx, `UPDATE memories SET
		valid_from=$3, valid_to=$4, scope_type=$5, scope_id=$6,
		revision=revision+1, updated_at=$7
		WHERE id=$1 AND user_id=$2 AND deleted=FALSE AND revision=$8`,
		memoryID, userID, validFrom, validTo, scopeType, scopeIDValue, now, before.Revision)
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	if tag.RowsAffected() != 1 {
		return domain.MemoryRow{}, false, ErrMemoryRevisionConflict
	}
	if _, err := tx.Exec(ctx, `INSERT INTO memory_audit_events
		(id,user_id,memory_id,operation,operation_source,reason,from_revision,to_revision,
		 related_memory_id,trace_id,request_id,created_at)
		VALUES ($1,$2,$3,'validity_changed','explicit_user',NULL,$4,$5,NULL,$6,$7,$8)`,
		idgen.New(), userID, memoryID, before.Revision, nextRevision, traceID, requestID, now); err != nil {
		return domain.MemoryRow{}, false, err
	}
	if _, err := tx.Exec(ctx, `INSERT INTO source_event_outbox
		(message_id,user_id,source_table,source_id,trace_id,status,attempt_count,
		 available_at,created_at,updated_at,operation,memory_revision)
		VALUES ($1,$2,'memories',$3,$4,'pending',0,$5,$5,$5,'validity_changed',$6)
		ON CONFLICT (message_id) DO NOTHING`,
		fmt.Sprintf("memsrc-%s-r%d", memoryID, nextRevision), userID, memoryID,
		traceID, now, nextRevision); err != nil {
		return domain.MemoryRow{}, false, err
	}
	row, err := scanMemoryRows(tx.QueryRow(ctx, memoryLifecycleSelect, memoryID, userID), false)
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	if err := tx.Commit(ctx); err != nil {
		return domain.MemoryRow{}, false, err
	}
	return row, true, nil
}

func (p *PG) ChangeMemoryArchived(ctx context.Context, memoryID, userID string, archived bool, traceID, requestID string) (domain.MemoryRow, bool, error) {
	operation := "unarchived"
	if archived {
		operation = "archived"
	}
	// $3 is the desired archived_at (NULL to restore). The predicate compares the
	// current timestamp state so repeated requests do not burn another revision.
	filter := "archived_at IS NOT NULL"
	if archived {
		filter = "archived_at IS NULL"
	} else {
		filter = "archived_at IS NOT NULL"
	}
	return p.changeMemoryLifecycle(ctx, memoryID, userID, operation, filter, archived, traceID, requestID)
}

func (p *PG) changeMemoryLifecycle(
	ctx context.Context, memoryID, userID, operation, filter string,
	desired any, traceID, requestID string,
) (domain.MemoryRow, bool, error) {
	tx, err := p.pool.Begin(ctx)
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var beforeRevision int
	err = tx.QueryRow(ctx,
		`SELECT revision FROM memories WHERE id=$1 AND user_id=$2 AND deleted=false FOR UPDATE`,
		memoryID, userID,
	).Scan(&beforeRevision)
	if errors.Is(err, pgx.ErrNoRows) {
		return domain.MemoryRow{}, false, nil
	}
	if err != nil {
		return domain.MemoryRow{}, false, err
	}

	now := time.Now().UTC()
	nextRevision := beforeRevision + 1
	var tag pgconn.CommandTag
	if operation == "archived" || operation == "unarchived" {
		archivedAt := any(nil)
		if desired.(bool) {
			archivedAt = now
		}
		tag, err = tx.Exec(ctx, fmt.Sprintf(`UPDATE memories
			SET archived_at=$3, revision=revision+1, updated_at=$4
			WHERE id=$1 AND user_id=$2 AND deleted=false AND %s`, filter),
			memoryID, userID, archivedAt, now)
	} else {
		tag, err = tx.Exec(ctx, fmt.Sprintf(`UPDATE memories
			SET inject_enabled=$3, revision=revision+1, updated_at=$4
			WHERE id=$1 AND user_id=$2 AND deleted=false AND %s`, filter),
			memoryID, userID, desired, now)
	}
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	if tag.RowsAffected() == 0 {
		// Idempotent replay: return current row without a second audit/outbox row.
		row, getErr := scanMemoryRows(tx.QueryRow(ctx, memoryLifecycleSelect, memoryID, userID), false)
		if getErr != nil {
			return domain.MemoryRow{}, false, getErr
		}
		if err := tx.Commit(ctx); err != nil {
			return domain.MemoryRow{}, false, err
		}
		return row, true, nil
	}

	auditID := idgen.New()
	if _, err := tx.Exec(ctx, `INSERT INTO memory_audit_events
		(id,user_id,memory_id,operation,operation_source,reason,from_revision,to_revision,
		 related_memory_id,trace_id,request_id,created_at)
		VALUES ($1,$2,$3,$4,'explicit_user',NULL,$5,$6,NULL,$7,$8,$9)`,
		auditID, userID, memoryID, operation, beforeRevision, nextRevision,
		traceID, requestID, now); err != nil {
		return domain.MemoryRow{}, false, err
	}
	messageID := fmt.Sprintf("memsrc-%s-r%d", memoryID, nextRevision)
	if _, err := tx.Exec(ctx, `INSERT INTO source_event_outbox
		(message_id,user_id,source_table,source_id,trace_id,status,attempt_count,
		 available_at,created_at,updated_at,operation,memory_revision)
		VALUES ($1,$2,'memories',$3,$4,'pending',0,$5,$5,$5,$6,$7)
		ON CONFLICT (message_id) DO NOTHING`,
		messageID, userID, memoryID, traceID, now, operation, nextRevision); err != nil {
		return domain.MemoryRow{}, false, err
	}
	row, err := scanMemoryRows(tx.QueryRow(ctx, memoryLifecycleSelect, memoryID, userID), false)
	if err != nil {
		return domain.MemoryRow{}, false, err
	}
	if err := tx.Commit(ctx); err != nil {
		return domain.MemoryRow{}, false, err
	}
	return row, true, nil
}
