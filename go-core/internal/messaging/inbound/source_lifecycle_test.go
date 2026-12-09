package inbound

import (
	"context"
	"strings"
	"testing"

	"github.com/jamesfeng2009/closenai-app/go-core/internal/domain"
)

type lifecycleDomain struct {
	*fakeDomain
	events      []domain.MemoryLifecycleEvent
	changed     bool
	corrections int
}

func (d *lifecycleDomain) ApplyMemoryLifecycle(_ context.Context, ev domain.MemoryLifecycleEvent) (bool, error) {
	d.events = append(d.events, ev)
	return d.changed, nil
}

func (d *lifecycleDomain) InvalidateSource(ctx context.Context, p domain.SourcePointer) (domain.SourceInvalidation, error) {
	d.corrections++
	return d.fakeDomain.InvalidateSource(ctx, p)
}

func lifecycleDelivery(body string) Delivery {
	d := eventDeliveryFor(body)
	d.RoutingKey = SourceLifecycleRoutingKey
	d.MessageType = SourceLifecycleMessageType
	return d
}

const goodLifecycleBody = `{"schemaVersion":"1","userId":"user-1","sourceTable":"memories",` +
	`"sourceId":"mem-9","operation":"inject_disabled","revision":7}`

func TestLifecycleDecodeAndNoDeletePropagationForDisable(t *testing.T) {
	call, bad := DecodeEvent(lifecycleDelivery(goodLifecycleBody), DefaultMaxBodyBytes)
	if bad != nil {
		t.Fatalf("valid lifecycle rejected: %+v", bad)
	}
	dm := &lifecycleDomain{fakeDomain: newFakeDomain(), changed: true}
	if err := call(context.Background(), &fakeInboxStore{}, dm); err != nil {
		t.Fatal(err)
	}
	if len(dm.events) != 1 || dm.events[0].Revision != 7 || dm.events[0].Operation != "inject_disabled" {
		t.Fatalf("unexpected lifecycle events: %+v", dm.events)
	}
	if dm.corrections != 0 || len(dm.sources) != 0 {
		t.Fatalf("disable must not invalidate evidence: corrections=%d sources=%+v", dm.corrections, dm.sources)
	}
}

func TestLifecycleCorrectedRunsInvalidationOnlyForNewRevision(t *testing.T) {
	body := strings.Replace(goodLifecycleBody, `"inject_disabled"`, `"corrected"`, 1)
	call, bad := DecodeEvent(lifecycleDelivery(body), DefaultMaxBodyBytes)
	if bad != nil {
		t.Fatal(bad)
	}
	dm := &lifecycleDomain{fakeDomain: newFakeDomain(), changed: true}
	if err := call(context.Background(), &fakeInboxStore{}, dm); err != nil {
		t.Fatal(err)
	}
	if dm.corrections != 1 {
		t.Fatalf("new correction invalidations=%d, want 1", dm.corrections)
	}

	dmStale := &lifecycleDomain{fakeDomain: newFakeDomain(), changed: false}
	if err := call(context.Background(), &fakeInboxStore{}, dmStale); err != nil {
		t.Fatal(err)
	}
	if dmStale.corrections != 0 {
		t.Fatalf("stale/duplicate revision ran invalidation %d times", dmStale.corrections)
	}
}

func TestLifecycleRejectsForeignIdentityUnknownOperationAndMissingRevision(t *testing.T) {
	for name, mutate := range map[string]func(string) string{
		"foreign user":  func(s string) string { return strings.Replace(s, `"user-1"`, `"attacker"`, 1) },
		"bad operation": func(s string) string { return strings.Replace(s, `"inject_disabled"`, `"deleted"`, 1) },
		"zero revision": func(s string) string { return strings.Replace(s, `"revision":7`, `"revision":0`, 1) },
		"unknown field": func(s string) string { return strings.TrimSuffix(s, "}") + `,"content":"secret"}` },
	} {
		t.Run(name, func(t *testing.T) {
			_, bad := DecodeEvent(lifecycleDelivery(mutate(goodLifecycleBody)), DefaultMaxBodyBytes)
			if bad == nil {
				t.Fatal("invalid lifecycle accepted")
			}
		})
	}
}
