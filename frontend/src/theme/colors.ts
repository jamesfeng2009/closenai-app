/**
 * ClosenAI Design Tokens。
 *
 * 最初从 UI 原型 (closenai-p0-prototype.html) 的 CSS 变量映射而来。
 * v2 交互稿 (closenai-v2-ui-prototype.html) 已确认视觉方向：
 * 冷蓝黑底 + 暖金光。冷色是默认骨架，暖光只在「被理解的时刻」启用。
 *
 * 实现侧只引用本文件；原型里的 CSS 变量仅供视觉稿使用，不要复制色值。
 * 暖光启用白名单见 .trellis/spec/ui-design-system.md §1.4。
 */
export const Colors = {
  // Gold
  gold400: '#FFD700',
  gold500: '#D4AF37',
  gold600: '#B8960C',

  // Warm light（情绪高点专用，不是背景色；映射 v2 原型 --warm / --warm-deep）
  warm100: '#FFF0C4',
  warm400: '#FFC46E',
  warm500: '#FF9F54',
  warmOn: '#2A1A06', // 暖色实心按钮上的文字色

  // Accent (Purple)
  accent500: '#6366F1',
  accent600: '#4F46E5',
  accent800: '#1E1B48',

  // Neon
  neonPink: '#E879F9',
  neonPurple: '#C084FC',
  neonDeep: '#7C3AED',

  // Backgrounds
  bgPrimary: '#050508',
  bgSecondary: '#0D0D12',
  bgTertiary: '#16161D',
  bgCard: '#1E1B48',
  bgElevated: '#1F0F22',

  // 材质叠层：磨砂玻璃 + 暖光洗色（叠在 bgPrimary 上，不替换底色）
  glassBg: 'rgba(16, 16, 26, 0.74)',
  glassBlur: 18,
  warmWash: 'rgba(255, 190, 104, 0.15)',
  warmGlow: 'rgba(255, 178, 88, 0.15)',

  // Text
  textPrimary: '#FFFFFF',
  textSecondary: '#A1A1AA',
  textTertiary: '#71717A',
  textGold: '#FFD700',
  textMuted: '#4A4A5A',

  // Borders
  borderGold: 'rgba(255, 215, 0, 0.1)',
  borderGoldStrong: 'rgba(255, 215, 0, 0.3)',
  borderLight: 'rgba(255, 255, 255, 0.1)',
  // 危险区（注销账号）描边：error 色的低透明度版本，与 borderGold 同一口径
  borderError: 'rgba(239, 68, 68, 0.35)',
  // 暖光描边：--warm-line / chip 选中态
  borderWarm: 'rgba(255, 196, 110, 0.30)',
  borderWarmSoft: 'rgba(255, 196, 110, 0.11)',

  // Semantic
  success: '#10B981',
  warning: '#F59E0B',
  error: '#EF4444',

  // Heatmap（v2 原型 heat i.l1–l4 + 空档）
  heatPositiveSoft: 'rgba(16, 185, 129, 0.42)',
  heatCalm: 'rgba(255, 196, 110, 0.85)',
  heatEmpty: '#22222E',

  // Gradients
  gradGold: ['#FFE566', '#FFD700', '#B8860B', '#FFE566'] as const,
  gradNeon: ['#E879F9', '#C084FC', '#7C3AED'] as const,
  gradCta: ['#8B05CF', '#8B5CF6', '#EC4899'] as const,
  gradCosmic: ['#050508', '#1E1B48', '#050508'] as const,
  gradCard: ['rgba(255,215,0,0.05)', 'rgba(255,215,0,0.02)'] as const,
  // 暖光渐变（中间 stop 约 45%，对应原型 --grad-warm-text / --grad-warm-btn / --warm-card）
  gradWarmText: ['#FFF0C4', '#FFD27A', '#EFA84E'] as const,
  gradWarmBtn: ['#FFD98A', '#FFC46E', '#F0A44E'] as const,
  gradWarmCard: ['rgba(255,196,110,0.115)', 'rgba(255,150,72,0.035)'] as const,
} as const;

export const Spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
} as const;

export const FontSize = {
  xs: 9,
  sm: 10,
  md: 11,
  lg: 12,
  xl: 13,
  xxl: 14,
  title: 15,
  h3: 18,
} as const;

// RN 的 lineHeight 单位是 pt，不是倍数（写成 1.6 会把行高压到 1.6pt，文字重叠）。
// 按 FontSize 就近取整：≥1.4 倍行距，小字号留相对更大的呼吸。
export const LineHeight = {
  caption: 18, // fontSize 9–12
  small: 20,   // fontSize 13
  body: 22,    // fontSize 14–15
  heading: 26, // fontSize ≥16
} as const;

export const BorderRadius = {
  sm: 8,
  md: 10,
  lg: 12,
  xl: 14,
  pill: 20,
  phone: 47,
} as const;

export const Shadow = {
  gold: {
    shadowColor: '#FFD700',
    shadowOffset: { width: 0, height: 0 },
    shadowOpacity: 0.3,
    shadowRadius: 20,
    elevation: 10,
  },
  card: {
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.3,
    shadowRadius: 16,
    elevation: 8,
  },
  // v2 原型 --warm-shadow：0 0 34px rgba(255,178,88,.15)
  warm: {
    shadowColor: '#FFB258',
    shadowOffset: { width: 0, height: 0 },
    shadowOpacity: 0.15,
    shadowRadius: 34,
    elevation: 12,
  },
} as const;
