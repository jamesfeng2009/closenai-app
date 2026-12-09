#!/usr/bin/env bash
# 语音 B（T60/B04）变异验证：防假绿的最后一道闸。
#
# 用法：bash scripts/verify-voice-mutations.sh
#
# 原理：在 mktemp 临时副本上故意改坏关键实现点，逐个跑对应测试。
# 测试若仍绿 = 断言没锁住真实行为，脚本以非零码退出。不改工作区任何文件。
# 覆盖前端 5 项 + 后端 7 项。

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT

mkdir -p "$WORK/frontend"
cp -R "$ROOT/frontend/src" "$WORK/frontend/src"
cp -R "$ROOT/frontend/__tests__" "$WORK/frontend/__tests__"
cp "$ROOT/frontend/jest.config.js" "$ROOT/frontend/tsconfig.json" \
   "$ROOT/frontend/app.json" "$ROOT/frontend/package.json" "$WORK/frontend/"
cp "$ROOT/pyproject.toml" "$WORK/"  # asyncio_mode=auto 在这里
ln -s "$ROOT/frontend/node_modules" "$WORK/frontend/node_modules"
# 只拷需要的后端源码与用例：整目录 cp 会碰到无关测试文件，在某些沙箱下被读裁决拦住。
mkdir -p "$WORK/backend/tests"
for item in __init__.py config.py database.py main.py ai core models repositories services routers content gen data; do
  cp -R "$ROOT/backend/$item" "$WORK/backend/"
done
cp "$ROOT/backend/tests/conftest.py" \
   "$ROOT/backend/tests/test_voice_consent.py" \
   "$ROOT/backend/tests/test_voice_asr.py" \
   "$ROOT/backend/tests/test_voice_quota.py" \
   "$ROOT/backend/tests/test_voice_processing.py" \
   "$ROOT/backend/tests/test_voice_endpoint.py" \
   "$WORK/backend/tests/"

fail=0

mutate() {
  local file="$1" from="$2" to="$3"
  python3 - "$WORK/$file" "$from" "$to" <<'PY'
import sys
p, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
s = open(p, encoding='utf-8').read()
if old not in s:
    raise SystemExit(f'变异锚点未找到: {old!r}')
open(p, 'w', encoding='utf-8').write(s.replace(old, new, 1))
PY
}

run_case() {
  local name="$1" kind="$2" file="$3" from="$4" to="$5" pattern="$6"
  cp "$ROOT/$file" "$WORK/$file"
  mutate "$file" "$from" "$to" || {
    echo "ERROR $name — 变异锚点失效，先修脚本"
    fail=1
    return
  }
  local code
  if [ "$kind" = "fe" ]; then
    (cd "$WORK/frontend" && npx jest --watchman=false --runInBand "$pattern") > "$WORK/out.log" 2>&1
    code=$?
  else
    (cd "$WORK" && PYTHONPATH="$WORK" "$ROOT/.venv/bin/python" -m pytest $pattern -q) > "$WORK/out.log" 2>&1
    code=$?
  fi
  if [ "$code" -eq 0 ]; then
    echo "FAIL $name — 变异后测试仍绿（假绿！）"
    fail=1
  else
    echo "PASS $name — 变异被测试捕获"
    grep -E '✕|●|FAILED|AssertionError' "$WORK/out.log" | head -2 | sed 's/^/       /'
  fi
  cp "$ROOT/$file" "$WORK/$file"
}

echo "== 基线：未变异时两组测试必须全绿 =="
(cd "$WORK/frontend" && npx jest --watchman=false --runInBand \
  __tests__/voiceApi.test.ts \
  __tests__/voiceRecorder.test.ts \
  __tests__/voiceWiring.test.ts \
  __tests__/reflectTrackingV2.test.ts \
  __tests__/i18nLocales.test.ts) > "$WORK/base-fe.log" 2>&1
if [ $? -ne 0 ]; then
  echo "前端基线不绿，先修测试："
  tail -40 "$WORK/base-fe.log"
  exit 1
fi
(cd "$WORK" && PYTHONPATH="$WORK" "$ROOT/.venv/bin/python" -m pytest \
  backend/tests/test_voice_consent.py backend/tests/test_voice_asr.py \
  backend/tests/test_voice_quota.py backend/tests/test_voice_processing.py \
  backend/tests/test_voice_endpoint.py -q) > "$WORK/base-be.log" 2>&1
if [ $? -ne 0 ]; then
  echo "后端基线不绿，先修测试："
  tail -40 "$WORK/base-be.log"
  exit 1
fi
echo "基线 OK"
echo

run_case "前端：FormData 仍写死 Content-Type" fe \
  "frontend/src/services/api.ts" \
  "    ...(isFormData ? {} : { 'Content-Type': 'application/json' })," \
  "    'Content-Type': 'application/json'," \
  "__tests__/voiceApi.test.ts"

run_case "前端：ReflectScreen 没挂录音按钮" fe \
  "frontend/src/screens/ReflectScreen.tsx" \
  "        <VoiceInputButton onTranscript={onVoiceTranscript} disabled={isStreaming} />" \
  "" \
  "__tests__/voiceWiring.test.ts"

run_case "前端：录音埋点没接 track" fe \
  "frontend/src/screens/ReflectScreen.tsx" \
  "    track('voice_dictation_used', voiceDictationUsedProperties(durationMs));" \
  "" \
  "__tests__/voiceWiring.test.ts"

run_case "前端：合并转写文本总加空格" fe \
  "frontend/src/services/voiceRecorder.ts" \
  "  const separator = /[A-Za-z0-9]/.test(left) && /[A-Za-z0-9]/.test(right) ? ' ' : '';" \
  "  const separator = ' ';" \
  "__tests__/voiceRecorder.test.ts"

run_case "前端：某一语言漏 voiceHold 键" fe \
  "frontend/src/i18n/locales/de.ts" \
  '    "voiceHold": "Zum Sprechen gedrückt halten",' \
  "" \
  "__tests__/i18nLocales.test.ts"

run_case "后端：enable_itn 被改成 true" be \
  "backend/ai/asr.py" \
  '        "asr_options": {"enable_itn": False},' \
  '        "asr_options": {"enable_itn": True},' \
  "backend/tests/test_voice_asr.py"

run_case "后端：同意闸门被删" be \
  "backend/routers/voice.py" \
  "    await consent_service.require_voice_consent(db, user_id)" \
  "    pass  # mutated" \
  "backend/tests/test_voice_endpoint.py"

run_case "后端：配额预占被绕过" be \
  "backend/routers/voice.py" \
  "    reserved = await quota_service.reserve_voice_seconds(db, user, estimate)" \
  "    reserved = True  # mutated" \
  "backend/tests/test_voice_endpoint.py"

run_case "后端：finally 漏 release" be \
  "backend/routers/voice.py" \
  "            await quota_service.release_voice_seconds(user, estimate)" \
  "            pass  # mutated" \
  "backend/tests/test_voice_endpoint.py"

run_case "后端：频率限制被删" be \
  "backend/routers/voice.py" \
  "    if hits > settings.voice_transcribe_per_minute:" \
  "    if False:" \
  "backend/tests/test_voice_endpoint.py"

run_case "后端：后处理误删单次语气词" be \
  "backend/services/voice_processing.py" \
  "            out = out.replace(repeated, filler)" \
  "            out = out.replace(filler, '')" \
  "backend/tests/test_voice_processing.py"

run_case "后端：魔数校验退化成相信 Content-Type" be \
  "backend/services/voice_processing.py" \
  "    if len(data) >= 12 and data[4:8] == b\"ftyp\":" \
  "    if True:" \
  "backend/tests/test_voice_processing.py"

echo
if [ "$fail" -eq 0 ]; then
  echo "结论：12/12 变异均被捕获，这组测试没有假绿。"
else
  echo "结论：有变异存活，测试存在假绿，必须补断言。"
  exit 1
fi
