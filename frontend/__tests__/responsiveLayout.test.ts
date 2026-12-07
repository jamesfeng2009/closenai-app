/**
 * iPhone Duo 响应式适配闸（2026-12-07）。
 *
 * RN 屏在 node 环境渲染不了，沿用本仓「接线闸」手法：纯逻辑直接测函数，
 * 布局接线用源码扫描锁住。它防的是两类真实漂移：
 *   ① 新增屏时没接响应式 → 内屏 626pt 上内容一路拉满；
 *   ② 有人把双栏改成两个 ScrollView / 把 hinge 拿来决定栏数 → 折叠丢滚动位置、
 *      违背 Apple「hinge 驱动交互与效果，不驱动布局」的口径。
 *
 * 不测像素、不测真机；真机 Archive 仍需 Jeffery 本地终端执行。
 */
import fs from 'fs';
import path from 'path';
import {
  DEFAULT_CONTENT_MAX_WIDTH,
  WIDE_BREAKPOINT,
  resolveContentMaxWidth,
  resolveIsWide,
} from '../src/theme/layoutMath';

const ROOT = path.join(__dirname, '..');
const read = (rel: string) => fs.readFileSync(path.join(ROOT, rel), 'utf8');

const SCREENS = [
  'HomeScreen.tsx', 'ExploreScreen.tsx', 'ReflectScreen.tsx', 'ProfileScreen.tsx',
  'GrowthRecordsScreen.tsx', 'InsightsScreen.tsx', 'RelationshipTimelineScreen.tsx',
  'MemoriesScreen.tsx', 'MessagesScreen.tsx', 'PaywallScreen.tsx',
  'FirstReadCardScreen.tsx', 'Week1ReportScreen.tsx', 'BedtimeReviewScreen.tsx',
  'ShareCardScreen.tsx', 'PersonalityScreen.tsx', 'PrivacySecurityScreen.tsx',
  'ConsentLedgerScreen.tsx', 'HelpFeedbackScreen.tsx', 'AuthScreen.tsx',
  'OnboardingScreen.tsx', 'ForgotPasswordScreen.tsx', 'DemoArchiveScreen.tsx',
];

/** 设置/台账类：连续 section 在宽屏两列排布。 */
const GRID_SCREENS = [
  'ProfileScreen.tsx', 'PrivacySecurityScreen.tsx',
  'ConsentLedgerScreen.tsx', 'HelpFeedbackScreen.tsx',
];

/** 聚焦卡片/时序类：不拆栏，收敛阅读宽度并居中。 */
const CENTERED_WIDTH: Record<string, number> = {
  'AuthScreen.tsx': 420,
  'ForgotPasswordScreen.tsx': 420,
  'FirstReadCardScreen.tsx': 520,
  'ShareCardScreen.tsx': 520,
  'OnboardingScreen.tsx': 560,
  'PaywallScreen.tsx': 560,
  'Week1ReportScreen.tsx': 560,
  'BedtimeReviewScreen.tsx': 560,
  'PersonalityScreen.tsx': 560,
  'DemoArchiveScreen.tsx': 560,
  'MessagesScreen.tsx': 560,
  'MemoriesScreen.tsx': 620,
};

/** 阶段 0 的弹层限宽：走 useContentMaxWidth(460, padding)，不是内容区居中。 */
const MODAL_MAX_WIDTH_SCREENS = ['InsightsScreen.tsx', 'GrowthRecordsScreen.tsx'];

describe('① 断点与宽度收敛（纯逻辑）', () => {
  it('600pt 是唯一断点：Split View 469 仍窄，Duo 内屏 626 进宽档', () => {
    expect(WIDE_BREAKPOINT).toBe(600);
    expect(DEFAULT_CONTENT_MAX_WIDTH).toBe(460);
    expect(resolveIsWide(390)).toBe(false);
    expect(resolveIsWide(469)).toBe(false);
    expect(resolveIsWide(599)).toBe(false);
    expect(resolveIsWide(600)).toBe(true);
    expect(resolveIsWide(626)).toBe(true);
  });

  it('maxWidth 取设计值与可用宽度的较小者', () => {
    expect(resolveContentMaxWidth(460, 626, 0)).toBe(460);
    expect(resolveContentMaxWidth(460, 390, 0)).toBe(390);
    expect(resolveContentMaxWidth(460, 469, 32)).toBe(437);
    expect(resolveContentMaxWidth(560, 626, 0)).toBe(560);
  });

  it('安全区吃光宽度时不返回 0 或负数', () => {
    expect(resolveContentMaxWidth(460, 0, 0)).toBe(1);
    expect(resolveContentMaxWidth(460, 10, 32)).toBe(1);
  });

  it('宽屏网格是单容器 flexWrap，不是两个滚动视图', () => {
    const src = read('src/theme/layout.ts');
    expect(src).toMatch(/export const wideSectionGrid: ViewStyle = \{[\s\S]*?flexDirection: 'row'/);
    expect(src).toMatch(/export const wideSectionGrid: ViewStyle = \{[\s\S]*?flexWrap: 'wrap'/);
    expect(src).toContain("export const wideGridHalf: ViewStyle = { width: '50%', minWidth: 0 }");
    expect(src).toContain("export const wideGridFull: ViewStyle = { width: '100%', minWidth: 0 }");
  });
});

describe('② 22 屏全部接入响应式', () => {
  it('目录里的每个 screen 都有响应式入口', () => {
    const dir = path.join(ROOT, 'src/screens');
    const actual = fs.readdirSync(dir).filter((f) => f.endsWith('.tsx')).sort();
    expect(actual.sort()).toEqual([...SCREENS].sort());
  });

  it.each(SCREENS)('%s 至少用一个响应式 hook', (file) => {
    const src = read(`src/screens/${file}`);
    expect(
      /use(ResponsiveLayout|IsWide|ContentMaxWidth|CenteredContent|HingePresentation)/.test(src),
    ).toBe(true);
    expect(src).toContain("from '../theme/layout'");
  });
});

describe('③ 双栏屏的结构约束', () => {
  it.each(GRID_SCREENS)('%s 只在唯一的根 ScrollView 上开网格', (file) => {
    const src = read(`src/screens/${file}`);
    expect(src).toContain('wideSectionGrid');
    expect(
      (src.match(/contentContainerStyle=\{\[styles\.content, isWide && wideSectionGrid\]\}/g) || []).length,
    ).toBe(1);
    // Modal 里可以有别的 ScrollView，但根容器只能有一个 —— 折叠时滚动位置不丢
    expect((src.match(/<ScrollView style=\{styles\.container\}/g) || []).length).toBe(1);
  });

  it('设置台账的关键 testID 一个都没被改掉', () => {
    expect(read('src/screens/ProfileScreen.tsx')).toContain('testID="quietToggle"');
    expect(read('src/screens/ProfileScreen.tsx')).toContain('testID="quietWindowRow"');
    expect(read('src/screens/PrivacySecurityScreen.tsx')).toContain('testID="consentLedgerEntry"');
    expect(read('src/screens/ConsentLedgerScreen.tsx')).toContain('testID="consentLedgerRetry"');
    expect(read('src/screens/ConsentLedgerScreen.tsx')).toContain('testID={`consentToggle-${item.purpose}`}');
  });

  it('Profile 的合规长文本与危险区独占整行', () => {
    const src = read('src/screens/ProfileScreen.tsx');
    expect(src).toMatch(/关于 AI（合规）[\s\S]{0,120}wideGridFull/);
    expect(src).toContain('style={[styles.dangerSection, isWide && wideGridFull]}');
    expect(src).toContain('style={[styles.version, isWide && wideGridFull]}');
  });
});

describe('④ 焦点屏限宽值', () => {
  it.each(Object.entries(CENTERED_WIDTH))(
    '%s 上限 %i',
    (file, width) => {
      const src = read(`src/screens/${file}`);
      expect(src).toContain(`useCenteredContent(${width})`);
      expect(src).toContain('contentContainerStyle={[styles.content, centeredContent]}');
    },
  );

  it.each(MODAL_MAX_WIDTH_SCREENS)('%s 的弹层仍按可用宽度收敛到 460', (file) => {
    const src = read(`src/screens/${file}`);
    expect(src).toContain('useContentMaxWidth(460, Spacing.lg * 2)');
    expect(src).toContain('{ maxWidth: modalMaxWidth }');
    // 弹层之外，整屏内容区同样不能被内屏拉满
    expect(src).toContain('useCenteredContent(620)');
    expect(src).toContain('contentContainerStyle={[styles.content, centeredContent]}');
  });

  it('登录/找回比报告页更窄：表单不该和内屏一样宽', () => {
    expect(CENTERED_WIDTH['AuthScreen.tsx']).toBeLessThan(CENTERED_WIDTH['Week1ReportScreen.tsx']);
    expect(CENTERED_WIDTH['ForgotPasswordScreen.tsx']).toBeLessThan(
      CENTERED_WIDTH['PersonalityScreen.tsx'],
    );
  });
});

describe('⑤ 铰链只调光，不决定栏数', () => {
  it('useHingePresentation 里没有宽度/栏数判断', () => {
    const src = read('src/theme/layout.ts');
    const hook = /export function useHingePresentation[\s\S]*?\n}/.exec(src)?.[0] ?? '';
    expect(hook).toContain("status === 'fullyOpen'");
    expect(hook).not.toMatch(/isWide|WIDE_BREAKPOINT|flexDirection|columns/);
  });

  it('只有首页消费 hinge，且双栏仍由 isWide 决定', () => {
    const consumers = SCREENS.filter((f) =>
      read(`src/screens/${f}`).includes('useHingePresentation'),
    );
    expect(consumers).toEqual(['HomeScreen.tsx']);
    expect(read('src/screens/HomeScreen.tsx')).toContain('const { isWide } = useResponsiveLayout()');
  });
});
