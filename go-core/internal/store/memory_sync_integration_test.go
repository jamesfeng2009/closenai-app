package store

import (
	"context"
	"fmt"
	"testing"
	"time"
)

func TestListMemoryChangesCursorTombstoneAndLatestOnRealSchema(t *testing.T) {
	pool := poolForTest(t)
	pg := NewPG(pool)
	ctx := context.Background()
	stamp := time.Now().UnixNano()
	userID := fmt.Sprintf("go-sync-%d", stamp)
	otherUser := userID + "-other"
	t.Cleanup(func() {
		_, _ = pool.Exec(ctx, `DELETE FROM memories WHERE user_id=$1 OR user_id=$2`, userID, otherUser)
	})
	base := time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)
	ids := []string{fmt.Sprintf("go-sync-a-%d", stamp), fmt.Sprintf("go-sync-b-%d", stamp), fmt.Sprintf("go-sync-c-%d", stamp)}
	for i, id := range ids {
		_, err := pool.Exec(ctx, `INSERT INTO memories
			(id,user_id,content,category,status,source,conviction_score,drift_score,
			 deleted,inject_enabled,revision,scope_type,created_at,updated_at)
			VALUES ($1,$2,$3,'preference','current','self',0.8,0,
			        $4,true,$5,'global',$6,$6)`,
			id, userID, "content-"+id, i == 2, i+1, base.Add(time.Duration(i)*time.Second))
		if err != nil {
			t.Fatalf("seed %d: %v", i, err)
		}
	}
	otherID := ids[0] + "-other"
	if _, err := pool.Exec(ctx, `INSERT INTO memories
		(id,user_id,content,category,status,source,conviction_score,drift_score,
		 deleted,inject_enabled,revision,scope_type,created_at,updated_at)
		VALUES ($1,$2,'other','preference','current','self',0.8,0,false,true,1,'global',$3,$3)`,
		otherID, otherUser, base); err != nil {
		t.Fatal(err)
	}

	first, err := pg.ListMemoryChanges(ctx, userID, "", 2)
	if err != nil || len(first.Items) != 2 || !first.HasMore || first.NextCursor == nil {
		t.Fatalf("first page items=%d hasMore=%v cursor=%v err=%v", len(first.Items), first.HasMore, first.NextCursor, err)
	}
	if first.Items[0].ID != ids[0] || first.Items[0].Deleted || first.Items[0].Memory.Content == "" {
		t.Fatalf("unexpected first item: %+v", first.Items[0])
	}
	second, err := pg.ListMemoryChanges(ctx, userID, *first.NextCursor, 2)
	if err != nil || len(second.Items) != 1 || second.HasMore || second.NextCursor == nil {
		t.Fatalf("second page items=%d hasMore=%v err=%v", len(second.Items), second.HasMore, err)
	}
	if item := second.Items[0]; !item.Deleted || item.Memory.Content != "" || item.ID != ids[2] || item.Revision != 3 {
		t.Fatalf("tombstone leaked body or wrong shape: %+v", item)
	}
	empty, err := pg.ListMemoryChanges(ctx, userID, *second.NextCursor, 2)
	if err != nil || len(empty.Items) != 0 || empty.NextCursor == nil || *empty.NextCursor != *second.NextCursor {
		t.Fatalf("empty delta must echo cursor: %+v err=%v", empty, err)
	}
	latest, err := pg.ListMemoryChanges(ctx, userID, "latest", 2)
	if err != nil || len(latest.Items) != 0 || latest.NextCursor == nil {
		t.Fatalf("latest anchor: %+v err=%v", latest, err)
	}
	afterLatest, err := pg.ListMemoryChanges(ctx, userID, *latest.NextCursor, 2)
	if err != nil || len(afterLatest.Items) != 0 {
		t.Fatalf("latest must exclude pre-existing rows: %+v err=%v", afterLatest, err)
	}
	if _, err := pg.ListMemoryChanges(ctx, userID, "tampered", 2); err == nil {
		t.Fatal("invalid cursor accepted")
	}
}
