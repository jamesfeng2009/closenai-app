/**
 * 响应式布局的纯逻辑（无 React / RN 依赖，可在 node 环境直接单测）。
 *
 * hook 层（`layout.ts`）只负责把窗口尺寸与安全区喂进来；所有判断与收敛
 * 都落在这里，避免「浏览器里看着对、单测里测不到」的假保护。
 */

/** 宽屏判定阈值（pt）。外屏 390 / Split View 469 / Duo 内屏约 626。 */
export const WIDE_BREAKPOINT = 600;

/** 弹层卡片等需要限制阅读宽度的默认上限。 */
export const DEFAULT_CONTENT_MAX_WIDTH = 460;

/** 按窗口宽度判断，不看设备型号 / 铰链姿态。 */
export function resolveIsWide(width: number): boolean {
  return width >= WIDE_BREAKPOINT;
}

/**
 * 把设计稿上的固定 maxWidth 收敛到当前可用宽度内。
 * 下限 1 而不是 0：rail 吃掉全部宽度的极端情况下也不给 RN 传 0 宽度。
 */
export function resolveContentMaxWidth(
  desired: number,
  contentWidth: number,
  sidePadding = 0,
): number {
  return Math.max(1, Math.min(desired, contentWidth - sidePadding));
}
