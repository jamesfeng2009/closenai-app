#!/usr/bin/env bash
# Run ClosenAI's native XCUITest and preserve real screenshot/geometry evidence.
# Usage:
#   scripts/ios_ui_test.sh --device <simulator-udid> [--clean-derived-data] [--test <method>]
set -euo pipefail

DEVICE=""
CLEAN_DERIVED=0
TEST_FILTER=""
ARCHIVE_ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --device) DEVICE="${2:-}"; shift 2 ;;
    --clean-derived-data) CLEAN_DERIVED=1; shift ;;
    --test) TEST_FILTER="${2:-}"; shift 2 ;;
    --archive-only) ARCHIVE_ONLY="${2:-}"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 64 ;;
  esac
done
if [[ -z "$DEVICE" && -z "$ARCHIVE_ONLY" ]]; then
  echo "Usage: $0 --device <simulator-udid> [--clean-derived-data] [--test <method>]" >&2
  echo "       $0 --archive-only <run-dir> [--test <method>]" >&2
  exit 64
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
EVIDENCE_ROOT="${IOS_UI_EVIDENCE_ROOT:-$ROOT/artifacts/ios-ui}"
RUN_ID="${IOS_UI_RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
RUN_DIR="$EVIDENCE_ROOT/runs/$RUN_ID"
DERIVED_DATA="${IOS_UI_DERIVED_DATA:-/tmp/closenai-ios-ui/DerivedData}"
if [[ -n "$ARCHIVE_ONLY" ]]; then
  RUN_DIR="$ARCHIVE_ONLY"
fi
XCRESULT="$RUN_DIR/ClosenAI.xcresult"
mkdir -p "$RUN_DIR"

if [[ -z "$ARCHIVE_ONLY" && ! -d ios/ClosenAI.xcworkspace ]]; then
  echo "Missing ios/ClosenAI.xcworkspace. Run: npx expo prebuild --platform ios, then pod install in ios/." >&2
  exit 66
fi
BUILD_EXIT=0
if [[ -z "$ARCHIVE_ONLY" ]]; then
  mkdir -p ios/ClosenAIUITests
  cp native/ClosenAIUITests/ClosenAIUITests.swift ios/ClosenAIUITests/ClosenAIUITests.swift

  if [[ "$CLEAN_DERIVED" == "1" ]]; then
    rm -rf "$DERIVED_DATA"
  fi

  # Fixed status bar makes screenshots comparable. These are simulator-only hooks.
  xcrun simctl bootstatus "$DEVICE" -b >/dev/null
  xcrun simctl status_bar "$DEVICE" override \
    --time 9:41 --dataNetwork wifi --wifiMode active --wifiBars 3 \
    --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100

  COMMIT="$(git -C "$ROOT/.." rev-parse HEAD)"
  DIRTY="$(git -C "$ROOT/.." diff --quiet -- frontend 2>/dev/null && echo 0 || echo 1)"
  {
    echo "run_id=$RUN_ID"
    echo "date_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "commit=$COMMIT"
    echo "frontend_dirty=$DIRTY"
    echo "untracked_frontend_files=$(git -C "$ROOT/.." ls-files --others --exclude-standard -- frontend | wc -l | tr -d ' ')"
    echo "device_udid=$DEVICE"
    xcrun simctl list devices | grep "$DEVICE" || true
    xcrun simctl list runtimes | grep 'iOS 27.2' || true
    xcodebuild -version
    echo "node=$(node --version)"
    echo "python=$(python3 --version 2>&1)"
    shasum -a 256 native/ClosenAIUITests/ClosenAIUITests.swift
  } > "$RUN_DIR/environment.txt"
  git -C "$ROOT/.." diff -- frontend \
    ':(exclude)**/.env' ':(exclude)**/.env.*' ':(exclude)**/secrets*' \
    > "$RUN_DIR/frontend.diff" || true

  TEST_ARGS=()
  if [[ -n "$TEST_FILTER" ]]; then
    TEST_ARGS=(-only-testing:"ClosenAIUITests/ClosenAIUITests/$TEST_FILTER")
  fi

  # Expo and RN each skip Debug bundling by default; both overrides are required.
  # Remove outputs because incremental Xcode builds may not rerun the JS bundle phase.
  rm -f "$DERIVED_DATA/Build/Products/Debug-iphonesimulator/main.jsbundle" \
        "$DERIVED_DATA/Build/Products/Debug-iphonesimulator/ClosenAI.app/main.jsbundle"

  set +e
  xcodebuild test \
    -workspace ios/ClosenAI.xcworkspace \
    -scheme ClosenAI \
    -configuration Debug \
    -destination "platform=iOS Simulator,id=$DEVICE" \
    -derivedDataPath "$DERIVED_DATA" \
    -resultBundlePath "$XCRESULT" \
    CODE_SIGN_IDENTITY=- CODE_SIGNING_REQUIRED=NO \
    CLOSENAI_UI_TEST_BUNDLING=1 FORCE_BUNDLING=1 \
    "${TEST_ARGS[@]}" > "$RUN_DIR/xcodebuild.log" 2>&1
  BUILD_EXIT=$?
  set -e

  BUILT_BUNDLE="$DERIVED_DATA/Build/Products/Debug-iphonesimulator/ClosenAI.app/main.jsbundle"
  APP_CONTAINER="$(xcrun simctl get_app_container "$DEVICE" com.closenai.app app 2>/dev/null || true)"
  INSTALLED_BUNDLE="$APP_CONTAINER/main.jsbundle"
  if [[ -f "$BUILT_BUNDLE" && -f "$INSTALLED_BUNDLE" ]]; then
    BUILT_HASH="$(shasum -a 256 "$BUILT_BUNDLE" | cut -d' ' -f1)"
    INSTALLED_HASH="$(shasum -a 256 "$INSTALLED_BUNDLE" | cut -d' ' -f1)"
    echo "jsbundle_sha256=$BUILT_HASH" >> "$RUN_DIR/environment.txt"
    echo "installed_jsbundle_sha256=$INSTALLED_HASH" >> "$RUN_DIR/environment.txt"
    if [[ "$BUILT_HASH" != "$INSTALLED_HASH" ]]; then
      echo "Installed JS bundle does not match built bundle" >&2
      BUILD_EXIT=1
    fi
  elif [[ "$BUILD_EXIT" == "0" ]]; then
    echo "Missing built or installed JS bundle for hash verification" >&2
    BUILD_EXIT=1
  fi
fi

python3 - "$RUN_DIR" "$XCRESULT" "$BUILD_EXIT" "$([[ -n "$ARCHIVE_ONLY" ]] && echo 1 || echo 0)" "$([[ -n "$TEST_FILTER" ]] && echo 1 || echo 0)" <<'PY'
from pathlib import Path
import json
import re
import shutil
import subprocess
import sys

run = Path(sys.argv[1])
result = Path(sys.argv[2])
build_exit = int(sys.argv[3])
archive_only = sys.argv[4] == "1"
single_test = sys.argv[5] == "1"
log = (run / "xcodebuild.log").read_text(errors="replace")
executed = [(int(count), int(failures)) for count, failures in re.findall(
    r"Executed (\d+) tests?, with (\d+) failures?", log)]
# The final repetition is the overall suite; use the last executed count.
test_count = executed[-1][0] if executed else 0
failure_count = executed[-1][1] if executed else -1
summary = {
    "xcresult": str(result),
    "archiveOnly": archive_only,
    "xcodebuildExitCode": None if archive_only else build_exit,
    "executedTests": test_count,
    "failures": failure_count,
    "attachments": [],
}
if result.exists():
    proc = subprocess.run([
        "xcrun", "xcresulttool", "export", "attachments",
        "--path", str(result), "--output-path", str(run / "attachments"),
    ], capture_output=True, text=True)
    summary["exportExitCode"] = proc.returncode
    summary["exportStderr"] = proc.stderr[-4000:]
    manifest = run / "attachments" / "manifest.json"
    if manifest.exists():
        try:
            data = json.loads(manifest.read_text())
            for group in data:
                for attachment in group.get("attachments", []):
                    name = attachment.get("suggestedHumanReadableName", "")
                    if not name.startswith(("onboarding-", "demo-")):
                        continue
                    source = manifest.parent / attachment["exportedFileName"]
                    if not source.exists():
                        summary.setdefault("missingSources", []).append(str(source))
                        continue
                    logical = name.split("_0_")[0]
                    suffix = Path(attachment["exportedFileName"]).suffix
                    destination = run / "screenshots" / logical
                    if not destination.suffix and suffix:
                        destination = destination.with_suffix(suffix)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, destination)
                    summary["attachments"].append({
                        "name": destination.name,
                        "path": str(destination),
                        "test": group.get("testIdentifier"),
                        "bytes": destination.stat().st_size,
                    })
        except Exception as exc:
            summary["manifestError"] = str(exc)

(run / "run-summary.json").write_text(
    json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
for line in log.splitlines():
    if "Test Case" in line or "error:" in line or "TEST SUCCEEDED" in line or "TEST FAILED" in line:
        print(line[:1600])
print(f"executed_tests={test_count} failures={failure_count} attachments={len(summary['attachments'])}")
required = {
    "onboarding-01-first-launch.png",
    "onboarding-01-second-launch.png",
    "onboarding-01-geometry.json",
    "demo-01-top.png",
    "demo-02-scrolled.png",
    "demo-01-geometry.json",
}
actual_names = {item["name"] for item in summary["attachments"]}
missing = [] if single_test else sorted(required - actual_names)
if missing:
    summary["missingRequiredAttachments"] = missing
    (run / "run-summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print("missing_required_attachments=" + ",".join(missing))
if build_exit != 0 or test_count == 0 or failure_count != 0 or missing or summary.get("manifestError"):
    raise SystemExit(1)
PY
VERIFY_EXIT=$?

if [[ "$VERIFY_EXIT" == "0" && -f "$RUN_DIR/screenshots/onboarding-01-first-launch.png" && -f "$RUN_DIR/screenshots/onboarding-01-second-launch.png" ]]; then
  python3 scripts/ios_visual_diff.py \
    "$RUN_DIR/screenshots/onboarding-01-first-launch.png" \
    "$RUN_DIR/screenshots/onboarding-01-second-launch.png" \
    --output-dir "$RUN_DIR/diffs/onboarding-repeat" --threshold 0 \
    > "$RUN_DIR/onboarding-repeat-diff.log"
  REPORT="$RUN_DIR/diffs/onboarding-repeat/report.json"
  if [[ ! -f "$REPORT" ]] || ! python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); assert r["status"]=="compared" and r["thresholdPassed"] is True' "$REPORT"; then
    echo "Onboarding repeat screenshot diff failed; see $REPORT" >&2
    VERIFY_EXIT=1
  fi
fi

echo "evidence=$RUN_DIR"
exit "$VERIFY_EXIT"
