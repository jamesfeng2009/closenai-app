package store

import (
	"context"
	"fmt"
)

// UpsertSourceLifecycleRevision provides compare-and-swap ordering. A duplicate
// or older revision is a successful no-op for at-least-once delivery; the caller
// distinguishes changed=false and must not run dependent propagation again.
func (t *canonicalTx) UpsertSourceLifecycleRevision(
	ctx context.Context, userID, sourceTable, sourceID string,
	revision int64, operation string, eligible bool,
) (bool, error) {
	tag, err := t.tx.Exec(ctx, `
		INSERT INTO source_lifecycle_state
			(user_id, source_table, source_id, revision, operation,
			 retrieval_eligible, validity_eligible, occurred_at, updated_at)
		VALUES ($1,$2,$3,$4,$5,$6,true,now(),now())
		ON CONFLICT (user_id, source_table, source_id) DO UPDATE
		SET revision=EXCLUDED.revision,
		    operation=EXCLUDED.operation,
		    retrieval_eligible=EXCLUDED.retrieval_eligible,
		    updated_at=now()
		WHERE EXCLUDED.revision > source_lifecycle_state.revision`,
		userID, sourceTable, sourceID, revision, operation, eligible)
	if err != nil {
		return false, fmt.Errorf("upsert source lifecycle revision: %w", err)
	}
	return tag.RowsAffected() == 1, nil
}
