package domain

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"time"
)

// MemorySyncCursor is the wire cursor shared with Python:
// base64url(JSON {v:1,t:<ISO8601>,id:<memory id>}). The pair is required
// because revision is per-memory, not a user-wide monotonic sequence.
type MemorySyncCursor struct {
	V  int    `json:"v"`
	T  string `json:"t"`
	ID string `json:"id"`
}

var ErrInvalidMemoryCursor = errors.New("invalid memory sync cursor")

func EncodeMemoryCursor(at time.Time, id string) string {
	at = at.UTC()
	// Python's datetime.fromisoformat accepts Z, but use the same explicit
	// +00:00 spelling as the Python encoder for stable cross-language fixtures.
	stamp := at.Format("2006-01-02T15:04:05+00:00")
	if at.Nanosecond() != 0 {
		stamp = at.Format("2006-01-02T15:04:05.000000+00:00")
	}
	raw, _ := json.Marshal(MemorySyncCursor{V: 1, T: stamp, ID: id})
	return base64.RawURLEncoding.EncodeToString(raw)
}

func DecodeMemoryCursor(encoded string) (time.Time, string, error) {
	raw, err := base64.RawURLEncoding.DecodeString(encoded)
	if err != nil {
		// Python's urlsafe_b64decode tolerates padded cursors; accept both
		// forms so a cutover does not turn a manually persisted cursor into 400.
		raw, err = base64.URLEncoding.DecodeString(encoded)
		if err != nil {
			return time.Time{}, "", ErrInvalidMemoryCursor
		}
	}
	var cursor MemorySyncCursor
	if err := json.Unmarshal(raw, &cursor); err != nil || cursor.V != 1 || cursor.ID == "" {
		return time.Time{}, "", ErrInvalidMemoryCursor
	}
	at, err := time.Parse(time.RFC3339Nano, cursor.T)
	if err != nil {
		return time.Time{}, "", ErrInvalidMemoryCursor
	}
	return at.UTC(), cursor.ID, nil
}
