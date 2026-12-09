/**
 * T11/T12/T13/T21/T40 页面接线闸：纯函数和构造器对了，不等于接进页面了。
 *
 * 这里断言的是「用户能摸到的东西真的在代码里」：
 * 三个轻选项按钮、开场标识、15 语言键、五个埋点调用、派生状态重算、互斥。
 */
import fs from 'fs';
import path from 'path';

const ROOT = path.join(__dirname, '..');
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const screen = read('src/screens/ReflectScreen.tsx');
const presentation = read('src/services/reflectOpenerPresentation.ts');

function block(src: string, signature: string): string {
  const start = src.indexOf(signature);
  expect(start).toBeGreaterThanOrEqual(0);
  let depth = 0;
  for (let i = src.indexOf('{', start); i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    else if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('花括号没配平');
}

describe('T11 开场呈现接线', () => {
  it('气泡用 isOpener 加标识，且与 draft 样式并存', () => {
    expect(screen).toContain('msg.isOpener && styles.bubbleOpener');
    expect(screen).toContain("{t('reflect.openerBadge')}");
  });

  it('三个轻选项按钮都在，且各自接 onOpenerChoice', () => {
    for (const key of ['openerSwap', 'openerFreeTalk', 'openerStop']) {
      expect(screen).toContain(`accessibilityLabel={t('reflect.${key}')}`);
    }
    expect(screen).toContain("onPress={() => onOpenerChoice('swap')}");
    expect(screen).toContain("onPress={() => onOpenerChoice('free_talk')}");
    expect(screen).toContain("onPress={() => onOpenerChoice('stop')}");
  });

  it('只在 canShowOpenerChoice 为真时渲染，不追问第二次', () => {
    expect(screen).toContain('{canShowOpenerChoice(openerUi) && (');
    expect(block(presentation, 'export function canShowOpenerChoice'))
      .toContain('state.showOptions');
  });

  it('输入框 placeholder 走 resolvePlaceholder，无障碍名称同源', () => {
    expect(screen).toContain('placeholder={inputPlaceholder}');
    expect(screen).toContain('accessibilityLabel={inputPlaceholder}');
    expect(screen).toContain("t('reflect.openerFreeTalkPlaceholder')");
  });

  it('开场态每次渲染从 messages 重算（派生状态，不是存布尔）', () => {
    const buildAt = screen.indexOf('const openerUi = buildOpenerUiState');
    expect(buildAt).toBeGreaterThanOrEqual(0);
    expect(block(screen, 'const openerUi = buildOpenerUiState'))
      .toContain('messages, now: new Date()');
  });
});

describe('T12 互斥接线', () => {
  it('loadInitial 里 reconcileOpenerFlags 用 openerState.opener 的 id', () => {
    expect(block(screen, 'const loadInitial = React.useCallback'))
      .toContain('reconcileOpenerFlags(msgs, openerState.opener?.id ?? null)');
  });
});

describe('T13 兜底接线', () => {
  it('用户发言后开场自动作废：发送时从 messages 快照重算判据', () => {
    const send = block(screen, 'const sendMessage = () =>');
    expect(send).toContain('buildOpenerUiState({');
    expect(send).toContain('messages, now: new Date()');
    expect(send).toContain('canShowOpenerChoice(uiAtSend)');
  });
});

describe('T21 五埋点接线', () => {
  it('五个事件都调了 track，且都用映射表构造器（无内联属性）', () => {
    const pairs: Array<[string, string]> = [
      ['reflect_opened', 'reflectOpenedProperties'],
      ['reflect_opener_action', 'reflectOpenerActionProperties'],
      ['reflect_input_started', 'reflectInputStartedProperties'],
      ['reflect_sent', 'reflectSentProperties'],
      ['reflect_abandoned', 'reflectAbandonedProperties'],
    ];
    for (const [event, ctor] of pairs) {
      expect(screen).toContain(`track('${event}', ${ctor}(`);
    }
    expect(screen).not.toMatch(/track\('reflect_(sent|opener_action|abandoned|input_started)',\s*\{/);
  });

  it('离开时未发送才报 abandon，且只报一次', () => {
    const focus = block(screen, 'useFocusEffect(');
    expect(focus).toContain('reflect_abandoned');
    expect(focus).toContain('sentThisFocusRef.current');
    expect(focus).toContain('abandonedTrackedRef.current');
  });

  it('首次输入耗时只报一次', () => {
    expect(block(screen, 'const onInputChange = '))
      .toContain('firstInputTrackedRef.current');
  });
});

describe('T40 语音 A 只做文案', () => {
  it('有引导文案，但没有麦克风按钮 / 权限申请 / 录音依赖', () => {
    expect(screen).toContain("t('reflect.dictationHint')");
    expect(screen).not.toMatch(/requestPermission|expo-av|Audio\.requestPermissions/);
  });
});

describe('T14 i18n 键接线', () => {
  const keys = [
    'openerBadge', 'openerSwap', 'openerFreeTalk', 'openerStop',
    'openerFreeTalkPlaceholder', 'dictationHint',
  ];
  it.each(keys)('reflect.%s 在 15 个语言文件里都存在', (key) => {
    const langs = ['de', 'en', 'es', 'fr', 'id', 'it', 'ja', 'km', 'ko', 'ms', 'pt', 'ru', 'th', 'vi', 'zh'];
    for (const lang of langs) {
      const src = read(`src/i18n/locales/${lang}.ts`);
      expect(src).toContain(`"${key}"`);
    }
  });
});
