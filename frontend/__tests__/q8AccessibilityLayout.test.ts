/**
 * Q8f / Task 11：iOS 无障碍、键盘/安全区与多尺寸布局闸。
 *
 * 仓库未安装 RNTL，沿用 q8Wiring/responsiveLayout 的做法：
 * 1) 状态与尺寸计算是可直接执行的纯函数；
 * 2) JSX/StyleSheet 用结构断言守住 role/label/state、滚动到达与字体约束。
 * 这里不验证 VoiceOver 焦点、真实键盘避让或像素表现，这些仍需真机人工矩阵。
 */
import fs from 'fs';
import path from 'path';
import resources from '../src/i18n/locales';
import { toggleExpanded } from '../src/services/chatHistory';
import {
  CONTROL_FONT_SCALE_CAP,
  actionAccessibilityState,
  resolveDetailModalMaxHeight,
  shouldStackAccessoryRow,
} from '../src/components/accessibilityLayout';

const ROOT = path.join(__dirname, '..');
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const memories = read('src/screens/MemoriesScreen.tsx');
const reflect = read('src/screens/ReflectScreen.tsx');

function functionBlock(src: string, signature: string): string {
  const start = src.indexOf(signature);
  expect(start).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = src.indexOf('{', start); i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('unbalanced block');
}

function modalScrollBody(src: string): string {
  const modalStart = src.indexOf('<Modal visible={!!detail}');
  const modalEnd = src.indexOf('</Modal>', modalStart);
  expect(modalStart).toBeGreaterThanOrEqual(0);
  expect(modalEnd).toBeGreaterThan(modalStart);
  const modal = src.slice(modalStart, modalEnd);
  const scrollStart = modal.indexOf('<ScrollView');
  const scrollEnd = modal.indexOf('</ScrollView>', scrollStart);
  expect(scrollStart).toBeGreaterThanOrEqual(0);
  expect(scrollEnd).toBeGreaterThan(scrollStart);
  return modal.slice(scrollStart, scrollEnd);
}

describe('Q8f 纯函数：pending 状态与多尺寸布局', () => {
  it('忙碌一定同时 disabled；非忙碌时保留调用方的 disabled 原因', () => {
    expect(actionAccessibilityState(false)).toEqual({ busy: false, disabled: false });
    expect(actionAccessibilityState(false, true)).toEqual({ busy: false, disabled: true });
    expect(actionAccessibilityState(true)).toEqual({ busy: true, disabled: true });
    expect(actionAccessibilityState(true, false)).toEqual({ busy: true, disabled: true });
  });

  it('窄屏或大字体把“正文 + 开关/操作”改为纵向，避免固定控件挤掉正文', () => {
    expect(shouldStackAccessoryRow(320, 1)).toBe(true);
    expect(shouldStackAccessoryRow(359, 1)).toBe(true);
    expect(shouldStackAccessoryRow(390, 1)).toBe(false);
    expect(shouldStackAccessoryRow(390, 1.29)).toBe(false);
    expect(shouldStackAccessoryRow(390, 1.3)).toBe(true);
    expect(shouldStackAccessoryRow(0, 1)).toBe(true);
    expect(shouldStackAccessoryRow(390, Number.NaN)).toBe(false);
  });

  it('详情 Modal 高度扣除上下安全区，且永不返回负高度', () => {
    expect(resolveDetailModalMaxHeight(812, 47, 34)).toBe(699);
    expect(resolveDetailModalMaxHeight(568, 20, 0)).toBe(516);
    expect(resolveDetailModalMaxHeight(320, 200, 200)).toBe(0);
    expect(resolveDetailModalMaxHeight(-1, 0, 0)).toBe(0);
  });

  it('关键按钮只设合理的最大倍率，不全局关闭字体缩放', () => {
    expect(CONTROL_FONT_SCALE_CAP).toBeGreaterThanOrEqual(1.4);
    expect(CONTROL_FONT_SCALE_CAP).toBeLessThanOrEqual(2);
    for (const src of [memories, reflect]) expect(src).not.toContain('allowFontScaling={false}');
  });
});

describe('Memories：新增控件的 role/label/state 与游客闸', () => {
  it('Switch 明确报告 checked/disabled/busy，并保留非乐观更新的 disabled 条件', () => {
    expect(memories).toContain('accessibilityRole="switch"');
    expect(memories).toContain('value={memoryInjectEnabled(detail)}');
    expect(memories).toContain('checked: memoryInjectEnabled(detail)');
    expect(memories).toContain('...actionAccessibilityState(usageSavingId === detail.id)');
    expect(memories).toContain('disabled={usageSavingId === detail.id}');
    expect(memories).toContain('accessibilityLabel={t(\'memories.injectTitle\')}');
  });

  it('搜索、新增、纠正、归档都有名称与 pending/disabled 状态', () => {
    expect(memories).toContain('accessibilityLabel={searching ? t(\'memories.checking\') : t(\'memories.searchSubmit\')}');
    expect(memories).toContain('actionAccessibilityState(searching, !searchQuery.trim())');
    expect(memories).toContain('accessibilityLabel={saving ? t(\'memories.checking\') : t(\'memories.addSubmit\')}');
    expect(memories).toContain('actionAccessibilityState(saving, !draft.trim())');
    expect(memories).toContain('accessibilityLabel={t(\'memories.correctSubmit\')}');
    expect(memories).toContain('actionAccessibilityState(versioning, !change.trim())');
    expect(memories).toContain('...actionAccessibilityState(archiveSaving, !!usageSavingId)');
    expect(memories).toContain('disabled={archiveSaving || !!usageSavingId}');
  });

  it('归档筛选是带 checked 的开关，类别有 selected，删除与关闭有可访问名称', () => {
    expect(memories).toMatch(/testID="memoryArchivedFilter"[\s\S]{0,260}accessibilityRole="switch"/);
    expect(memories).toContain('checked: showArchived');
    expect(memories).toContain('accessibilityState={{ selected: c === draftCategory }}');
    expect(memories).toContain('accessibilityLabel={t(`memories.category.${c}`)}');
    expect(memories).toContain('accessibilityLabel={t(\'memories.deleteTitle\')}');
    expect(memories).toContain('accessibilityLabel={t(\'common.close\')}');
  });

  it('删除确认把取消设为 preferred，破坏性操作不抢默认焦点', () => {
    const onDelete = functionBlock(memories, 'const onDelete');
    const cancel = onDelete.indexOf("style: 'cancel'");
    const preferred = onDelete.indexOf('isPreferred: true');
    const destructive = onDelete.indexOf("style: 'destructive'");
    expect(cancel).toBeGreaterThanOrEqual(0);
    expect(preferred).toBeGreaterThan(cancel);
    expect(preferred).toBeLessThan(destructive);
  });

  it('游客的搜索/新增/删除/开关/归档仍先过 requireAuth，没有被无障碍 disabled 吞掉', () => {
    for (const signature of [
      'const onSearch',
      'const onAdd',
      'const onDelete',
      'const onUsageChange',
      'const onArchiveChange',
    ]) {
      expect(functionBlock(memories, signature)).toContain('if (!requireAuth()) return;');
    }
  });

  it('失败时保留旧开关值并提示；检索失败不会伪装成空结果', () => {
    const usage = functionBlock(memories, 'const onUsageChange');
    expect(usage).toContain('catch (e)');
    expect(usage).toContain("Alert.alert(t('common.error')");
    expect(usage).not.toContain('setDetail((current) => current?.id === memoryId ? { ...current, inject_enabled: enabled }');
    const search = functionBlock(memories, 'const onSearch');
    expect(search).toContain('setSearchResults([])');
    expect(search).toContain("setSearchError(e instanceof ApiError ? e.message : t('common.loadFailed'))");
    expect(memories).toContain('searchError || t(\'memories.searchEmpty\')');
  });
});

describe('Memories 详情 Modal：安全区、键盘与长内容滚动', () => {
  const body = modalScrollBody(memories);

  it('Modal 内四边安全区 + iOS padding 键盘避让，不沿用聊天页的 90 offset', () => {
    const modalStart = memories.indexOf('<Modal visible={!!detail}');
    const modal = memories.slice(modalStart, memories.indexOf('</Modal>', modalStart));
    expect(modal).toContain('SafeAreaView');
    expect(modal).toContain("edges={['top', 'right', 'bottom', 'left']}");
    expect(modal).toContain("behavior={Platform.OS === 'ios' ? 'padding' : undefined}");
    expect(modal).toContain('keyboardVerticalOffset={0}');
    expect(modal).toContain('accessibilityViewIsModal');
    expect(modal).toContain('onAccessibilityEscape={closeDetail}');
  });

  it('原文、来源原话、纠正输入、提交/归档/分享/关闭全部在同一个可滚动容器内', () => {
    for (const needle of [
      '{detail.content}',
      '{detail.source_excerpt}',
      't(\'memories.changedPlaceholder\')',
      't(\'memories.correctSubmit\')',
      'testID="memoryArchiveButton"',
      't(\'share.quoteEntry\')',
      't(\'common.close\')',
    ]) expect(body).toContain(needle);
    expect(memories).toContain('keyboardShouldPersistTaps="handled"');
  });

  it('长原文不设置 numberOfLines/固定高度，弹层高度由安全区计算', () => {
    expect(memories).toContain('<Text style={styles.modalText}>{detail.content}</Text>');
    expect(memories).toContain('<Text style={styles.sourceExcerpt}>{detail.source_excerpt}</Text>');
    expect(memories).toContain('maxHeight: modalMaxHeight');
    expect(memories).not.toContain("maxHeight: '82%'");
    expect(memories).toContain('resolveDetailModalMaxHeight(windowHeight, insets.top, insets.bottom)');
  });

  it('搜索行和注入行在窄屏/大字体下纵向排列，关键按钮文字有合理倍率上限', () => {
    expect(memories).toContain('shouldStackAccessoryRow(contentWidth, fontScale)');
    expect(memories).toContain('styles.searchRowStacked');
    expect(memories).toContain('styles.injectRowStacked');
    expect(memories.match(/maxFontSizeMultiplier=\{CONTROL_FONT_SCALE_CAP\}/g)?.length ?? 0)
      .toBeGreaterThanOrEqual(4);
  });
});

describe('Reflect：记忆依据、草稿与输入操作状态完整', () => {
  it('展开/收起是确定性的纯状态更新，重复点击回到原值且不串状态表', () => {
    const collapsed = toggleExpanded({}, 'm1');
    const expanded = toggleExpanded(collapsed, 'm1');
    expect(collapsed.m1).toBe(true);
    expect(expanded.m1).toBe(false);
    expect(toggleExpanded(expanded, 'm2').m1).toBe(false);
  });

  it('两套折叠入口保留 expanded；管理入口先过游客闸', () => {
    expect(reflect).toContain('accessibilityState={{ expanded: !!refsExpanded[msg.id] }}');
    expect(reflect).toContain('accessibilityState={{ expanded: !!contextExpanded[msg.id] }}');
    expect(reflect.match(/toggleExpanded\(prev, msg\.id\)/g)).toHaveLength(2);
    expect(functionBlock(reflect, 'const openMemoryForManagement')).toContain('if (!requireAuth()) return;');
    expect(reflect).toContain('accessibilityLabel={t(\'reflect.manageMemory\')}');
  });

  it('草稿保存与提示库保存报告 busy/disabled，发送有名称和状态', () => {
    expect(reflect).toContain('accessibilityLabel={t(\'reflect.saveDraft\')}');
    expect(reflect).toContain('actionAccessibilityState(savingId === msg.id)');
    expect(reflect).toContain('disabled={savingId === msg.id}');
    expect(reflect).toContain('actionAccessibilityState(promptSaving)');
    expect(reflect).toContain('accessibilityLabel={t(\'reflect.send\')}');
    expect(reflect).toContain('actionAccessibilityState(isStreaming)');
    // 输入框的无障碍名称必须与可见 placeholder 同源（自由说话模式下两者一起变，
    // 不能出现「看见 A、读屏念 B」）。旧断言写死 t('reflect.placeholder') 已不适用。
    expect(reflect).toContain('placeholder={inputPlaceholder}');
    expect(reflect).toContain('accessibilityLabel={inputPlaceholder}');
  });

  it('表情按钮有每个情绪的可访问名称，忙碌状态不再只有 disabled', () => {
    expect(reflect).toContain('accessibilityRole="button"');
    expect(reflect).toContain('t(`reflect.moodOption.${MOOD_OPTION_KEYS[emoji]}`)');
    expect(reflect).toContain('...actionAccessibilityState(moodCheckingIn)');
  });

  it('游客的聊天、签到、草稿和提示库保存仍走 requireAuth', () => {
    for (const signature of [
      'const sendMessage',
      'const quickMoodCheckin',
      'const onSaveDraft',
      'const onSaveFromPrompt',
    ]) {
      expect(functionBlock(reflect, signature)).toContain('if (!requireAuth()) return;');
    }
  });

  it('选中的提示标题允许换行，不被单行截断；聊天既有 90 offset 不变', () => {
    expect(reflect).toContain('<Text style={styles.promptActiveText}>');
    expect(reflect).not.toContain('<Text style={styles.promptActiveText} numberOfLines={1}>');
    expect(reflect).toContain('keyboardVerticalOffset={90}');
    expect(reflect).toContain('styles.contextMemoryRowStacked');
  });
});

describe('Q8f 新增无障碍文案在 15 语言齐全', () => {
  const locales = Object.keys(resources);
  const moodKeys = ['happy', 'calm', 'anxious', 'sad', 'angry', 'tired'];

  it.each(locales)('%s：发送与六种情绪名称均非空', (locale) => {
    const translation = (resources as any)[locale].translation;
    expect(translation.reflect.send).toBeTruthy();
    for (const key of moodKeys) expect(translation.reflect.moodOption[key]).toBeTruthy();
  });
});
