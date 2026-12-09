package inbound

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"strings"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
)

const (
	SourceLifecycleRoutingKey        = "source.lifecycle_changed"
	SourceLifecycleMessageType       = "source_lifecycle_changed"
	EntryApplyMemoryLifecycle  Entry = "ApplyMemoryLifecycle"
)

type sourceLifecycleBody struct {
	SchemaVersion string `json:"schemaVersion"`
	UserID        string `json:"userId"`
	SourceTable   string `json:"sourceTable"`
	SourceID      string `json:"sourceId"`
	Operation     string `json:"operation"`
	Revision      int64  `json:"revision"`
}

func decodeSourceLifecycle(d Delivery, userID string) (Call, *domain.PermanentRejection) {
	if bad := rejectForeignIdentity(d.Body, sourceDeletedUserIDKey); bad != nil {
		return nil, bad
	}
	var body sourceLifecycleBody
	dec := json.NewDecoder(bytes.NewReader(d.Body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&body); err != nil {
		return nil, reject(ReasonNotJSON, fmt.Sprintf("source.lifecycle_changed body invalid: %v", err))
	}
	if bad := checkBodyVersion(d, body.SchemaVersion); bad != nil {
		return nil, bad
	}
	if got := strings.TrimSpace(body.UserID); got == "" || got != userID {
		return nil, reject(ReasonSourceUserIDMismatch, "lifecycle userId must match x-user-id")
	}
	if body.SourceTable != "memories" || strings.TrimSpace(body.SourceID) == "" || body.Revision <= 0 {
		return nil, reject(ReasonPayloadInvalid, "lifecycle requires memories/sourceId/positive revision")
	}
	switch body.Operation {
	case "created", "corrected", "inject_enabled", "inject_disabled",
		"archived", "unarchived", "validity_changed", "restored":
	default:
		return nil, reject(ReasonPayloadInvalid, "unsupported lifecycle operation")
	}
	ev := domain.MemoryLifecycleEvent{
		UserID: userID, SourceTable: body.SourceTable, SourceID: body.SourceID,
		Operation: body.Operation, Revision: body.Revision,
	}
	return func(ctx context.Context, _ domain.Store, dm Domain) error {
		lifecycle, ok := dm.(interface {
			ApplyMemoryLifecycle(context.Context, domain.MemoryLifecycleEvent) (bool, error)
		})
		if !ok {
			return domain.PermanentRejection{Code: ReasonPayloadInvalid, Detail: "domain does not support lifecycle projection"}
		}
		changed, err := lifecycle.ApplyMemoryLifecycle(ctx, ev)
		if err != nil {
			return err
		}
		// Only a newer correction runs dependent invalidation. Duplicate and stale
		// deliveries return before this point, so they cannot withdraw claims twice.
		if changed && ev.Operation == "corrected" {
			_, err = dm.InvalidateSource(ctx, domain.SourcePointer{
				UserID: userID, SourceTable: ev.SourceTable, SourceID: ev.SourceID,
			})
		}
		return err
	}, nil
}
