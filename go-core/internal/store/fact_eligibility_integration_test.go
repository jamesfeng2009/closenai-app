package store

import (
	"context"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgtype"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/store/canonicaldb"
)

func TestListInjectableFactsTemporalAndScopeEligibilityOnRealSchema(t *testing.T) {
	pool := poolForTest(t)
	q := canonicaldb.New(pool)
	userID := newID()
	t.Cleanup(func() { cleanupCanonical(t, pool, userID) })
	c := plantChain(t, q, userID)
	ctx := context.Background()
	from := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	to := time.Date(2026, 12, 31, 0, 0, 0, 0, time.UTC)
	at := func(value time.Time) pgtype.Timestamptz {
		return pgtype.Timestamptz{Time: value, Valid: true}
	}
	setScope := func(scope string) {
		t.Helper()
		if _, err := pool.Exec(ctx, `UPDATE personal_facts
			SET valid_from=$2, valid_to=$3, scope_type=$4 WHERE id=$1 AND user_id=$5`,
			c.factID, from, to, scope, userID); err != nil {
			t.Fatal(err)
		}
	}
	list := func(value time.Time, scope string) ([]canonicaldb.ListInjectableFactsRow, error) {
		return q.ListInjectableFacts(ctx, canonicaldb.ListInjectableFactsParams{
			UserID: userID, PersonalModelID: c.modelID, At: at(value), ScopeType: scope,
		})
	}

	setScope("global")
	for _, tc := range []struct {
		name string
		at   time.Time
		want int
	}{
		{"before valid_from", from.Add(-time.Second), 0},
		{"valid_from is inclusive", from, 1},
		{"inside interval", to.Add(-time.Second), 1},
		{"valid_to is exclusive", to, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			rows, err := list(tc.at, "")
			if err != nil || len(rows) != tc.want {
				t.Fatalf("rows=%d want=%d err=%v", len(rows), tc.want, err)
			}
		})
	}

	setScope("work")
	if rows, err := list(from.Add(time.Hour), ""); err != nil || len(rows) != 0 {
		t.Fatalf("general chat leaked work fact: rows=%d err=%v", len(rows), err)
	}
	if rows, err := list(from.Add(time.Hour), "health"); err != nil || len(rows) != 0 {
		t.Fatalf("health chat leaked work fact: rows=%d err=%v", len(rows), err)
	}
	rows, err := list(from.Add(time.Hour), "work")
	if err != nil || len(rows) != 1 || rows[0].ScopeType != "work" {
		t.Fatalf("explicit work scope rows=%+v err=%v", rows, err)
	}

	if _, err := pool.Exec(ctx, `UPDATE personal_facts
		SET valid_from=NULL, valid_to=NULL WHERE id=$1 AND user_id=$2`, c.factID, userID); err != nil {
		t.Fatal(err)
	}
	rows, err = list(time.Date(2035, 1, 1, 0, 0, 0, 0, time.UTC), "work")
	if err != nil || len(rows) != 1 {
		t.Fatalf("NULL validity must remain unknown and eligible: rows=%d err=%v", len(rows), err)
	}
}
