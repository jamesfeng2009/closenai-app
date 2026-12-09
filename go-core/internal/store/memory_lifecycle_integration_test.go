package store

import (
	"context"
	"fmt"
	"testing"
	"time"
)

func TestMemoryLifecycleWritesAndRevisionOrderingOnRealSchema(t *testing.T) {
	pool := poolForTest(t)
	pg := NewPG(pool)
	ctx := context.Background()
	stamp := time.Now().UnixNano()
	userID := fmt.Sprintf("go-life-%d", stamp)
	otherUser := userID + "-other"
	memoryID := fmt.Sprintf("go-mem-%d", stamp)
	t.Cleanup(func() {
		_, _ = pool.Exec(ctx, `DELETE FROM source_event_outbox WHERE user_id=$1`, userID)
		_, _ = pool.Exec(ctx, `DELETE FROM memory_audit_events WHERE user_id=$1`, userID)
		_, _ = pool.Exec(ctx, `DELETE FROM source_lifecycle_state WHERE user_id=$1`, userID)
		_, _ = pool.Exec(ctx, `DELETE FROM memories WHERE user_id=$1`, userID)
	})
	_, err := pool.Exec(ctx, `INSERT INTO memories
		(id,user_id,content,category,status,source,conviction_score,drift_score,
		 deleted,inject_enabled,revision,scope_type,created_at,updated_at)
		VALUES ($1,$2,'go lifecycle','preference','current','self',0.8,0,
		        false,true,1,'global',now(),now())`, memoryID, userID)
	if err != nil {
		t.Fatalf("seed memory: %v", err)
	}

	row, found, err := pg.ChangeMemoryInjection(ctx, memoryID, userID, false, "trace", "req")
	if err != nil || !found {
		t.Fatalf("disable: found=%v err=%v", found, err)
	}
	if row.Revision != 2 || row.InjectEnabled {
		t.Fatalf("disable row revision=%d inject=%v", row.Revision, row.InjectEnabled)
	}
	again, found, err := pg.ChangeMemoryInjection(ctx, memoryID, userID, false, "trace", "req")
	if err != nil || !found || again.Revision != 2 {
		t.Fatalf("idempotent disable: row=%+v found=%v err=%v", again, found, err)
	}
	_, found, err = pg.ChangeMemoryInjection(ctx, memoryID, otherUser, true, "trace", "req")
	if err != nil || found {
		t.Fatalf("cross-user update found=%v err=%v", found, err)
	}
	archived, found, err := pg.ChangeMemoryArchived(ctx, memoryID, userID, true, "trace", "req")
	if err != nil || !found || archived.Revision != 3 || archived.ArchivedAt.IsZero() {
		t.Fatalf("archive row=%+v found=%v err=%v", archived, found, err)
	}

	from := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	to := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)
	validity, found, err := pg.ChangeMemoryValidity(
		ctx, memoryID, userID, &from, &to, "work", "project-1", "trace", "req",
	)
	if err != nil || !found || validity.Revision != 4 || validity.ScopeType != "work" || !validity.HasValidTo {
		t.Fatalf("validity row=%+v found=%v err=%v", validity, found, err)
	}
	_, found, err = pg.ChangeMemoryValidity(
		ctx, memoryID, userID, &from, &to, "work", "project-1", "trace", "req",
	)
	if err != nil || !found || validity.Revision != 4 {
		t.Fatalf("idempotent validity found=%v err=%v", found, err)
	}

	var audits, events int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM memory_audit_events
		WHERE user_id=$1 AND memory_id=$2`, userID, memoryID).Scan(&audits); err != nil {
		t.Fatal(err)
	}
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM source_event_outbox
		WHERE user_id=$1 AND source_id=$2 AND memory_revision IS NOT NULL`, userID, memoryID).Scan(&events); err != nil {
		t.Fatal(err)
	}
	if audits != 3 || events != 3 {
		t.Fatalf("audits=%d events=%d, want 3 each (no-op/cross-user must not write)", audits, events)
	}
	var outboxOperation string
	if err := pool.QueryRow(ctx, `SELECT operation FROM source_event_outbox
		WHERE user_id=$1 AND source_id=$2 AND memory_revision=4`, userID, memoryID).Scan(&outboxOperation); err != nil {
		t.Fatal(err)
	}
	if outboxOperation != "validity_changed" {
		t.Fatalf("outbox operation=%q, want validity_changed", outboxOperation)
	}

	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	canonical := &canonicalTx{tx: tx}
	changed, err := canonical.UpsertSourceLifecycleRevision(ctx, userID, "memories", memoryID, 4, "validity_changed", false)
	if err != nil || !changed {
		_ = tx.Rollback(ctx)
		t.Fatalf("revision 3 insert changed=%v err=%v", changed, err)
	}
	changed, err = canonical.UpsertSourceLifecycleRevision(ctx, userID, "memories", memoryID, 2, "inject_disabled", true)
	if err != nil || changed {
		_ = tx.Rollback(ctx)
		t.Fatalf("stale revision changed=%v err=%v, want no-op", changed, err)
	}
	changed, err = canonical.UpsertSourceLifecycleRevision(ctx, userID, "memories", memoryID, 4, "validity_changed", false)
	if err != nil || changed {
		_ = tx.Rollback(ctx)
		t.Fatalf("duplicate revision changed=%v err=%v, want no-op", changed, err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	var revision int64
	var operation string
	if err := pool.QueryRow(ctx, `SELECT revision,operation FROM source_lifecycle_state
		WHERE user_id=$1 AND source_id=$2`, userID, memoryID).Scan(&revision, &operation); err != nil {
		t.Fatal(err)
	}
	if revision != 4 || operation != "validity_changed" {
		t.Fatalf("state revision=%d operation=%s", revision, operation)
	}
}
