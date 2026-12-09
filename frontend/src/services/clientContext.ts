/**
 * 客户端身份上下文：平台 + 应用版本。
 *
 * 用途：给所有 API 请求与分析事件提供统一的 `platform` / `app_version`，
 * 让 iOS / Web 的流量能在同一套接口上分开统计，而不需要分叉接口。
 *
 * 为什么不从 UA 猜：iOS App 与 Safari 的 UA 可能同源，Web 端又会被 WKWebView
 * 伪装成 iOS；显式声明才是唯一可信来源。服务端按白名单消毒，不接受任意值。
 */
import * as Application from 'expo-application';
import { Platform } from 'react-native';

export type ClientPlatform = 'ios' | 'android' | 'web';

export const CLIENT_PLATFORM: ClientPlatform =
  Platform.OS === 'ios' ? 'ios' : Platform.OS === 'android' ? 'android' : 'web';

/** 取不到版本时返回 'unknown'：宁可显式缺失，也不要让不同端造出各自的默认值。 */
export function getClientAppVersion(): string {
  const native = (Application as { nativeApplicationVersion?: string | null }).nativeApplicationVersion;
  const js = (Application as { applicationVersion?: string | null }).applicationVersion;
  const version = native || js;
  return version && version.trim() ? version.trim() : 'unknown';
}
