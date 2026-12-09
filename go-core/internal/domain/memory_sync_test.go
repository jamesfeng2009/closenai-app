package domain

import (
	"encoding/base64"
	"testing"
	"time"
)

func TestMemoryCursorMatchesPythonShapeAndRejectsTampering(t *testing.T) {
	at := time.Date(2026, 12, 8, 1, 2, 3, 0, time.UTC)
	encoded := EncodeMemoryCursor(at, "mem-1")
	raw, err := base64.RawURLEncoding.DecodeString(encoded)
	if err != nil {
		t.Fatal(err)
	}
	wantJSON := `{"v":1,"t":"2026-12-08T01:02:03+00:00","id":"mem-1"}`
	if string(raw) != wantJSON {
		t.Fatalf("cursor JSON=%s, want %s", raw, wantJSON)
	}
	gotAt, gotID, err := DecodeMemoryCursor(encoded)
	if err != nil || !gotAt.Equal(at) || gotID != "mem-1" {
		t.Fatalf("roundtrip at=%s id=%s err=%v", gotAt, gotID, err)
	}
	for _, bad := range []string{"", "not-base64", base64.RawURLEncoding.EncodeToString([]byte(`{"v":2,"t":"2026-12-08T01:02:03+00:00","id":"x"}`))} {
		if _, _, err := DecodeMemoryCursor(bad); err == nil && bad != "" {
			t.Fatalf("bad cursor accepted: %s", bad)
		}
	}

	// Produced by backend.services.memory_sync.encode_cursor for the same
	// timestamp/id. Cursor strings are opaque, but both languages must decode
	// each other's persisted value across a Python→Go cutover.
	pythonCursor := "eyJ2IjoxLCJ0IjoiMjAyNi0xMi0wOFQwMTowMjowMy40NTYwMDArMDA6MDAiLCJpZCI6Im1lbS0xIn0"
	pythonAt, pythonID, err := DecodeMemoryCursor(pythonCursor)
	if err != nil || pythonID != "mem-1" || pythonAt.Nanosecond() != 456000000 {
		t.Fatalf("Python cursor rejected: at=%s id=%s err=%v", pythonAt, pythonID, err)
	}
	if _, _, err := DecodeMemoryCursor(pythonCursor + "="); err != nil {
		t.Fatalf("padded Python-style cursor rejected: %v", err)
	}
}
