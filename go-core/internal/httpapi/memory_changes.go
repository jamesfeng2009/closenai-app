package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/apierr"
	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
	"github.com/jamesfeng2009/closenai-app/go-core/internal/store"
)

type memoryChangesReader interface {
	ListMemoryChanges(context.Context, string, string, int) (store.MemoryChangePage, error)
}

type memoryChangeJSON struct {
	ID        string          `json:"id"`
	Revision  int             `json:"revision"`
	UpdatedAt string          `json:"updated_at"`
	Deleted   bool            `json:"deleted"`
	Memory    json.RawMessage `json:"memory"`
}

func (s *Server) handleMemoryChanges(w http.ResponseWriter, r *http.Request) {
	userID, apiErr := s.middleware.RequireBearer(r)
	if apiErr != nil {
		writeJSONError(w, r, apiErr)
		return
	}
	if s.batch6 == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeInternalError, "memory store unavailable"))
		return
	}
	if s.batch6.Gate.Delegate(w, r, cutoverMemories, userID) {
		return
	}
	reader, ok := s.batch6.Memories.(memoryChangesReader)
	if !ok {
		writeJSONError(w, r, apierr.New(apierr.CodeInternalError, "memory changes unsupported"))
		return
	}
	limit := 100
	if raw := r.URL.Query().Get("limit"); raw != "" {
		parsed, err := strconv.Atoi(raw)
		if err != nil || parsed < 1 || parsed > 200 {
			writeJSONError(w, r, apierr.New(apierr.CodeInvalidParams, "limit must be 1..200"))
			return
		}
		limit = parsed
	}
	cursor := r.URL.Query().Get("cursor")
	if len(cursor) > 512 {
		writeJSONError(w, r, apierr.New(apierr.CodeBadRequest, "cursor too long"))
		return
	}
	page, err := reader.ListMemoryChanges(r.Context(), userID, cursor, limit)
	if errors.Is(err, domain.ErrInvalidMemoryCursor) {
		writeJSONError(w, r, apierr.New(apierr.CodeBadRequest, "invalid memory sync cursor"))
		return
	}
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	items := make([]memoryChangeJSON, 0, len(page.Items))
	for _, item := range page.Items {
		wire := memoryChangeJSON{
			ID: item.ID, Revision: item.Revision,
			UpdatedAt: pyISO(item.UpdatedAt), Deleted: item.Deleted,
		}
		if item.Deleted {
			wire.Memory = nil
		} else {
			encoded, err := memoryResponseValue(item.Memory).json()
			if err != nil {
				writeDBError(w, r, err)
				return
			}
			wire.Memory = json.RawMessage(encoded)
		}
		items = append(items, wire)
	}
	data, err := json.Marshal(struct {
		Items               []memoryChangeJSON `json:"items"`
		NextCursor          *string            `json:"next_cursor"`
		HasMore             bool               `json:"has_more"`
		FullRefreshRequired bool               `json:"full_refresh_required"`
	}{items, page.NextCursor, page.HasMore, false})
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	rc := fromContext(r.Context())
	WriteSuccess(w, json.RawMessage(data), rc.traceID, rc.userID)
}
