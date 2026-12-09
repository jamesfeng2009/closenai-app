package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/apierr"
	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
	"github.com/jamesfeng2009/closenai-app/go-core/internal/store"
)

// memoryUsageBody and memoryArchiveBody deliberately accept exactly the Python
// fields. Unknown fields follow the existing Python model's ignore behaviour.
type memoryUsageBody struct {
	InjectEnabled *bool `json:"inject_enabled"`
}

type memoryArchiveBody struct {
	Archived *bool `json:"archived"`
}

func (s *Server) handleMemoryUsage(w http.ResponseWriter, r *http.Request) {
	userID, apiErr := s.middleware.RequireBearer(r)
	if apiErr != nil {
		writeJSONError(w, r, apiErr)
		return
	}
	if s.batch6 == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	if s.batch6.Gate.Delegate(w, r, cutoverMemories, userID) {
		return
	}
	store, ok := s.batch6.Memories.(interface {
		ChangeMemoryInjection(ctx context.Context, memoryID, userID string, enabled bool, traceID, requestID string) (domain.MemoryRow, bool, error)
	})
	if !ok {
		// A read-only fake/legacy store must not silently acknowledge a write. The
		// normal production PG store implements this; tests can explicitly opt in.
		writeDBError(w, r, errors.New("memory store does not support lifecycle writes"))
		return
	}
	var body memoryUsageBody
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&body); err != nil || body.InjectEnabled == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeInvalidParams, "inject_enabled: Field required"))
		return
	}
	rc := fromContext(r.Context())
	row, found, err := store.ChangeMemoryInjection(
		r.Context(), r.PathValue("memory_id"), userID, *body.InjectEnabled, rc.traceID, "",
	)
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	if !found {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	encoded, err := memoryResponseValue(row).json()
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	WriteSuccess(w, json.RawMessage(encoded), rc.traceID, rc.userID)
}

func (s *Server) handleMemoryArchive(w http.ResponseWriter, r *http.Request) {
	userID, apiErr := s.middleware.RequireBearer(r)
	if apiErr != nil {
		writeJSONError(w, r, apiErr)
		return
	}
	if s.batch6 == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	if s.batch6.Gate.Delegate(w, r, cutoverMemories, userID) {
		return
	}
	store, ok := s.batch6.Memories.(interface {
		ChangeMemoryArchived(ctx context.Context, memoryID, userID string, archived bool, traceID, requestID string) (domain.MemoryRow, bool, error)
	})
	if !ok {
		writeDBError(w, r, errors.New("memory store does not support lifecycle writes"))
		return
	}
	var body memoryArchiveBody
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&body); err != nil || body.Archived == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeInvalidParams, "archived: Field required"))
		return
	}
	rc := fromContext(r.Context())
	row, found, err := store.ChangeMemoryArchived(
		r.Context(), r.PathValue("memory_id"), userID, *body.Archived, rc.traceID, "",
	)
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	if !found {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	encoded, err := memoryResponseValue(row).json()
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	WriteSuccess(w, json.RawMessage(encoded), rc.traceID, rc.userID)
}

type memoryValidityBody struct {
	ValidFrom *time.Time `json:"valid_from"`
	ValidTo   *time.Time `json:"valid_to"`
	ScopeType string     `json:"scope_type"`
	ScopeID   *string    `json:"scope_id"`
}

func (s *Server) handleMemoryValidity(w http.ResponseWriter, r *http.Request) {
	userID, apiErr := s.middleware.RequireBearer(r)
	if apiErr != nil {
		writeJSONError(w, r, apiErr)
		return
	}
	if s.batch6 == nil {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	if s.batch6.Gate.Delegate(w, r, cutoverMemories, userID) {
		return
	}
	storeWriter, ok := s.batch6.Memories.(interface {
		ChangeMemoryValidity(context.Context, string, string, *time.Time, *time.Time, string, string, string, string) (domain.MemoryRow, bool, error)
	})
	if !ok {
		writeJSONError(w, r, apierr.New(apierr.CodeInternalError, "memory store does not support validity"))
		return
	}
	var body memoryValidityBody
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(&body); err != nil {
		writeJSONError(w, r, apierr.New(apierr.CodeInvalidParams, "invalid JSON body"))
		return
	}
	if body.ScopeType == "" {
		body.ScopeType = "global"
	}
	validScopes := map[string]bool{"global": true, "relationship": true, "work": true, "health": true, "goal": true, "other": true}
	if !validScopes[body.ScopeType] || (body.ValidFrom != nil && body.ValidTo != nil && !body.ValidTo.After(*body.ValidFrom)) {
		writeJSONError(w, r, apierr.New(apierr.CodeBadRequest, "invalid validity range or scope"))
		return
	}
	scopeID := ""
	if body.ScopeID != nil {
		scopeID = *body.ScopeID
	}
	rc := fromContext(r.Context())
	row, found, err := storeWriter.ChangeMemoryValidity(
		r.Context(), r.PathValue("memory_id"), userID,
		body.ValidFrom, body.ValidTo, body.ScopeType, scopeID, rc.traceID, "",
	)
	if errors.Is(err, store.ErrMemoryRevisionConflict) {
		writeJSONError(w, r, apierr.New(apierr.CodeConflict, "memory was updated; reload and retry"))
		return
	}
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	if !found {
		writeJSONError(w, r, apierr.New(apierr.CodeMemoryNotFound, memoryNotFoundMessage))
		return
	}
	encoded, err := memoryResponseValue(row).json()
	if err != nil {
		writeDBError(w, r, err)
		return
	}
	WriteSuccess(w, json.RawMessage(encoded), rc.traceID, rc.userID)
}
