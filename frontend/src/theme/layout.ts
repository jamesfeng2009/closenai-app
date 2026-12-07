/**
 * 自适应布局基础（iPhone Duo / 折叠屏 / Split View 阶段 0）
 *
 * 设计原则：按「窗口宽度」而不是「设备型号」做判断。外屏、内屏、半折、
 * Split View 只是同一个连续宽度区间上的不同取值，不新增一套布局。
 *
 * 这里用 600pt 作为 isWide 的临时代理阈值：Expo 文档中 Split View 左窗
 * 示例为 469pt，Duo 内屏约 626pt，600 能把两者分开。升级到 Expo SDK 58
 * 拿到系统 size class / Arrangement 之后，可以把阈值来源换成系统信号，
 * 但调用方（`isWide`）保持不变。
 */

import { useMemo } from 'react';
import { useWindowDimensions, type ViewStyle } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useHinge, type HingeStatus } from 'expo-hinge';
import {
  resolveContentMaxWidth,
  resolveIsWide,
  WIDE_BREAKPOINT,
  DEFAULT_CONTENT_MAX_WIDTH,
} from './layoutMath';

export {
  resolveContentMaxWidth,
  resolveIsWide,
  WIDE_BREAKPOINT,
  DEFAULT_CONTENT_MAX_WIDTH,
} from './layoutMath';

export type LayoutInsets = {
  top: number;
  right: number;
  bottom: number;
  left: number;
};

export type ResponsiveLayout = {
  /** 当前窗口宽度（pt），每次尺寸变化都会重渲染。 */
  width: number;
  height: number;
  /** 窗口是否进入 regular width 区间。 */
  isWide: boolean;
  /** 安全区 inset；Duo 的侧边控制栏会体现为 left/right inset。 */
  insets: LayoutInsets;
  /** 扣掉左右安全区后的可用宽度。 */
  contentWidth: number;
};

/**
 * 一次拿到窗口尺寸 + 安全区，避免各屏各自重复监听。
 * 必须在 SafeAreaProvider 之下调用。
 */
export function useResponsiveLayout(): ResponsiveLayout {
  const { width, height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  return {
    width,
    height,
    isWide: resolveIsWide(width),
    insets,
    contentWidth: Math.max(0, width - insets.left - insets.right),
  };
}

/** 只需要知道「宽不宽」时用它，少一次安全区订阅。 */
export function useIsWide(): boolean {
  const { width } = useWindowDimensions();
  return resolveIsWide(width);
}

/**
 * 把设计稿上的固定 maxWidth 收敛到当前可用宽度内。
 *
 * 用法：`maxWidth: useContentMaxWidth(460)` —— 窄屏（含被 rail 吃掉宽度的窗口）
 * 自动回退到可用宽度，宽屏仍保持 460 的阅读宽度，不做全宽拉伸。
 */
export function useContentMaxWidth(desired: number, sidePadding = 0): number {
  const { contentWidth } = useResponsiveLayout();
  return resolveContentMaxWidth(desired, contentWidth, sidePadding);
}

/**
 * 聚焦卡片屏的内容宽度：窄屏占满，宽屏收敛到 desired 并居中。
 * 用在 ScrollView 的 contentContainerStyle 上；背景仍由外层容器全屏铺，
 * 只是内容不跟着内屏拉伸到 600pt。
 */
export function useCenteredContent(desired = DEFAULT_CONTENT_MAX_WIDTH): ViewStyle {
  const maxWidth = useContentMaxWidth(desired);
  return useMemo(
    () => ({ width: '100%' as const, maxWidth, alignSelf: 'center' as const }),
    [maxWidth],
  );
}

/**
 * 宽屏「section 网格」：让连续的 section 在宽屏并排成两列。
 * 关键约束是**单 ScrollView**——折叠/展开时不会丢滚动位置；
 * 只加样式，不改 JSX 层级，因此不碰任何交互与 testID。
 */
export const wideSectionGrid: ViewStyle = {
  flexDirection: 'row',
  flexWrap: 'wrap',
  alignItems: 'flex-start',
};

/** 两列网格中的普通 section：占半宽。 */
export const wideGridHalf: ViewStyle = { width: '50%', minWidth: 0 };

/** 两列网格中必须独占一行的元素：页标题、长文本、危险区、版本行。 */
export const wideGridFull: ViewStyle = { width: '100%', minWidth: 0 };

export type HingePresentation = {
  /** 原始铰链状态；无铰链 / 旧系统 / 窗口不跨折痕时为 null。 */
  status: HingeStatus | null;
  /** 完全展开。只用于视觉强度，不用于决定栏数。 */
  isUnfolded: boolean;
  /**
   * 回忆卡的暖光增强：仅在完全展开时开启。
   * expo-hinge 官方口径是「hinge 用于交互与效果，不用于布局」——
   * 栏数由 useResponsiveLayout().isWide 单独决定，铰链只调光的温度。
   */
  warmBoost: boolean;
};

/**
 * 铰链信息的展示层封装。没有原生模块时 useHinge() 返回 null，
 * 普通 iPhone / Expo Go / Web 全部安全降级为 false。
 */
export function useHingePresentation(): HingePresentation {
  const hinge = useHinge();
  const status = hinge?.status ?? null;
  return {
    status,
    isUnfolded: status === 'fullyOpen',
    warmBoost: status === 'fullyOpen',
  };
}
