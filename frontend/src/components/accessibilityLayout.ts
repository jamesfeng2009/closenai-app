/**
 * Q8f / Task 11：两个记忆相关屏幕共用的纯布局与无障碍状态口径。
 *
 * 这些函数不读取原生 API，便于在 node/Jest 中直接验证。组件只对**关键操作文字**
 * 设置 1.6 倍上限；长原文、聊天气泡与内容输入继续跟随系统字体缩放，并由滚动与
 * 换行承接，不能用全局 allowFontScaling={false} 换取表面上的不截断。
 */

/** 仅用于按钮/徽标等单行关键操作；正文不套用这个上限。 */
export const CONTROL_FONT_SCALE_CAP = 1.6;

/** 低于此可用宽度时，正文与尾部操作改为纵向，避免开关挤占长文本。 */
const ACCESSORY_ROW_MIN_WIDTH = 360;

/** 系统字体达到此倍率时，即使窗口较宽也改为纵向排列。 */
const ACCESSORY_ROW_FONT_SCALE = 1.3;

/** 与 modalOverlay 的上下 padding 保持一致；安全区 inset 另行扣除。 */
export const DETAIL_MODAL_VERTICAL_MARGIN = 16;

export type ActionAccessibilityState = {
  busy: boolean;
  disabled: boolean;
};

/** 忙碌对辅助技术必须同时表现为 disabled，避免“正在保存但仍可激活”的歧义。 */
export function actionAccessibilityState(
  busy: boolean,
  disabled = false,
): ActionAccessibilityState {
  return { busy, disabled: busy || disabled };
}

/** 窄屏或大字体下，把“正文 + 开关/操作”的横向行改成纵向。 */
export function shouldStackAccessoryRow(contentWidth: number, fontScale: number): boolean {
  if (!(contentWidth >= ACCESSORY_ROW_MIN_WIDTH)) return true;
  return Number.isFinite(fontScale) && fontScale >= ACCESSORY_ROW_FONT_SCALE;
}

/**
 * Modal 的最大高度必须落在安全区内，并给上下 overlay padding 留位。
 * 键盘出现时 KeyboardAvoidingView 会继续压缩实际可用空间；这里只负责非负上限。
 */
export function resolveDetailModalMaxHeight(
  windowHeight: number,
  topInset: number,
  bottomInset: number,
  verticalMargin = DETAIL_MODAL_VERTICAL_MARGIN,
): number {
  const usable = windowHeight - topInset - bottomInset - verticalMargin * 2;
  return Number.isFinite(usable) ? Math.max(0, usable) : 0;
}
