#!/usr/bin/env bash
# T10/T02 变异验证（防假绿的最后一道闸）
#
# 用法：bash frontend/scripts/verify-opener-mutations.sh
#
# 原理：在临时副本上故意改坏四个关键实现点，逐个跑对应测试。
# 测试若仍绿 = 假绿（断言没锁住真实行为），脚本以非零码退出。
# 不改工作区任何文件——所有变异都发生在 mktemp 副本里。

set -uo pipefail

FE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT

cp -R "$FE_DIR/src" "$WORK/src"
cp -R "$FE_DIR/__tests__" "$WORK/__tests__"
cp "$FE_DIR/jest.config.js" "$FE_DIR/tsconfig.json" "$WORK/"
ln -s "$FE_DIR/node_modules" "$WORK/node_modules"

fail=0

run_case() {
  local name="$1" file="$2" from="$3" to="$4" pattern="$5"

  cp "$FE_DIR/$file" "$WORK/$file"
  python3 - "$WORK/$file" "$from" "$to" <<'PY'
import sys
p, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
s = open(p, encoding='utf-8').read()
if old not in s:
    raise SystemExit(f'变异锚点未找到: {old!r}')
open(p, 'w', encoding='utf-8').write(s.replace(old, new, 1))
PY
  if [ $? -ne 0 ]; then
    echo "ERROR $name — 变异锚点失效，先修脚本"
    fail=1
    return
  fi

  (cd "$WORK" && npx jest --watchman=false --runInBand "$pattern") > "$WORK/out.log" 2>&1
  local code=$?
  if [ "$code" -eq 0 ]; then
    echo "FAIL $name — 变异后测试仍绿（假绿！）"
    fail=1
  else
    echo "PASS $name — 变异被测试捕获"
    grep -E '✕|●' "$WORK/out.log" | head -3 | sed 's/^/       /'
  fi

  cp "$FE_DIR/$file" "$WORK/$file"
}

echo "== 基线：未变异时三组测试必须全绿 =="
(cd "$WORK" && npx jest --watchman=false --runInBand \
  __tests__/reflectOpener.test.ts \
  __tests__/reflectTracking.test.ts \
  __tests__/reflectOpenerWiring.test.ts \
  __tests__/reflectOpenerPresentation.test.ts \
  __tests__/reflectTrackingV2.test.ts \
  __tests__/reflectOpenerV2Wiring.test.ts) > "$WORK/base.log" 2>&1
if [ $? -ne 0 ]; then
  echo "基线不绿，先修测试："
  tail -40 "$WORK/base.log"
  exit 1
fi
echo "基线 OK"
echo

run_case \
  "删掉 message_type 透传" \
  "src/services/chatHistory.ts" \
  "    message_type: h.message_type ?? null," \
  "" \
  "__tests__/reflectOpener.test.ts"

run_case \
  "去掉跨日判据" \
  "src/services/reflectOpener.ts" \
  "    if (!m.created_at || toLocalDate(m.created_at) !== today) continue;" \
  "    if (!m.created_at) continue;" \
  "__tests__/reflectOpener.test.ts"

run_case \
  "映射表改用白名单外键" \
  "src/services/reflectTracking.ts" \
  "  reflect_opened: ['feature', 'source', 'result']," \
  "  reflect_opened: ['opener_source']," \
  "__tests__/reflectTracking.test.ts"

run_case \
  "埋点绕过映射表内联属性" \
  "src/screens/ReflectScreen.tsx" \
  "track('reflect_opened', reflectOpenedProperties(openerState));" \
  "track('reflect_opened', { feature: 'reflect_opener' });" \
  "__tests__/reflectOpenerWiring.test.ts"

# ---- v2 新增（T11/T12/T13/T21）----

run_case \
  "互斥失效：有开场时不清草稿标记" \
  "src/services/reflectOpenerPresentation.ts" \
  "    if (openerId && m.isDraft) return { ...m, isDraft: false };" \
  "    if (false && m.isDraft) return { ...m, isDraft: false };" \
  "__tests__/reflectOpenerPresentation.test.ts"

run_case \
  "派生状态退化：showOptions 恒真（不追问第二次失效）" \
  "src/services/reflectOpenerPresentation.ts" \
  "    showOptions: !params.resolved," \
  "    showOptions: true," \
  "__tests__/reflectOpenerPresentation.test.ts"

run_case \
  "危机场景失效：不再按 messages 重算开场态" \
  "src/screens/ReflectScreen.tsx" \
  "      messages, now: new Date(), resolved: openerResolved, freeTalk," \
  "      messages: [], now: new Date(), resolved: openerResolved, freeTalk," \
  "__tests__/reflectOpenerV2Wiring.test.ts"

run_case \
  "三个轻选项少一个" \
  "src/screens/ReflectScreen.tsx" \
  "            onPress={() => onOpenerChoice('stop')}" \
  "            onPress={() => onOpenerChoice('noop')}" \
  "__tests__/reflectOpenerV2Wiring.test.ts"

run_case \
  "T21 埋点漏接：reflect_sent 不打了" \
  "src/screens/ReflectScreen.tsx" \
  "track('reflect_sent', reflectSentProperties(answeredOpener ? 'opener_answered' : 'free_text'));" \
  "// removed" \
  "__tests__/reflectOpenerV2Wiring.test.ts"

run_case \
  "i18n 某语言漏一个键" \
  "src/i18n/locales/de.ts" \
  '    "openerBadge": "Heutige Frage",' \
  "    // removed" \
  "__tests__/i18nLocales.test.ts"

echo
if [ "$fail" -eq 0 ]; then
  echo "结论：10/10 变异均被捕获，这组测试没有假绿。"
else
  echo "结论：有变异存活，测试存在假绿，必须补断言。"
  exit 1
fi
