package domain

import (
	"context"
	"errors"
	"fmt"
)

// MemoryLifecycleEvent is a revision-scoped management operation from the legacy
// memory authority. It intentionally excludes content and confidence: V3's
// admission gates remain the only authority for facts/patterns/insights.
type MemoryLifecycleEvent struct {
	UserID      string
	SourceTable string
	SourceID    string
	Operation   string
	Revision    int64
}

var ErrStaleLifecycleRevision = errors.New("stale memory lifecycle revision")
var ErrLifecycleProjectionUnsupported = errors.New("lifecycle projection store unsupported")

type LifecycleRevisionStore interface {
	UpsertSourceLifecycleRevision(ctx context.Context, userID, sourceTable, sourceID string, revision int64, operation string, eligible bool) (bool, error)
}

// ApplyMemoryLifecycle records ordering/eligibility. disable/archive/validity do
// not withdraw evidence: users can stop a memory entering future chat context
// without asserting that its historical fact is false. corrected is handled by
// the caller through the existing invalidation propagator after this commit.
func (s *Service) ApplyMemoryLifecycle(ctx context.Context, ev MemoryLifecycleEvent) (changed bool, err error) {
	if ev.UserID == "" || ev.SourceID == "" || ev.SourceTable != "memories" || ev.Revision <= 0 {
		return false, fmt.Errorf("invalid memory lifecycle event")
	}
	switch ev.Operation {
	case "created", "corrected", "inject_enabled", "inject_disabled",
		"archived", "unarchived", "validity_changed", "restored":
	default:
		return false, fmt.Errorf("unsupported memory lifecycle operation %q", ev.Operation)
	}
	eligible := ev.Operation != "inject_disabled" && ev.Operation != "archived"
	err = s.db.InTx(ctx, func(ctx context.Context, st Store) error {
		revisionStore, ok := st.(LifecycleRevisionStore)
		if !ok {
			return ErrLifecycleProjectionUnsupported
		}
		changed, err = revisionStore.UpsertSourceLifecycleRevision(
			ctx, ev.UserID, ev.SourceTable, ev.SourceID, ev.Revision, ev.Operation, eligible,
		)
		return err
	})
	return changed, err
}
