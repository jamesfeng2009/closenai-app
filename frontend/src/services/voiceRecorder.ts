/**
 * 语音 B / T60-2：录音边界与临时文件清理。
 *
 * 隐私承诺边界（方案 §2）：expo-audio 只能录到文件，客户端**必然**产生临时文件；
 * 能保证的是写在 cache 目录（非 Documents，不进 iCloud/iTunes 备份）且用完即删。
 * 不写「纯内存」这种做不到的话。
 *
 * SDK 58 注意：`FileSystem.cacheDirectory` 与 `FileSystem.deleteAsync()` 会在运行时
 * 抛错，必须用 `Paths.cache` + `new File(uri).delete()`（见 pdfExport.ts 同款注释）。
 */
import { File } from 'expo-file-system';
import {
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
} from 'expo-audio';

export const MAX_RECORD_MS = 90_000;
export const MIN_RECORD_MS = 800;
export const MAX_AUDIO_BYTES = 5 * 1024 * 1024;  // Base64 后约 6.7MB < ASR 10MB 上限
export const HOLD_TO_RECORD_MS = 350;  // 长按门槛：短按留给其它手势

export type VoiceError =
  | 'permission_denied'
  | 'too_short'
  | 'too_long'
  | 'too_large'
  | 'transcribe_failed'
  | 'consent_required'
  | 'quota_exceeded'
  | 'rate_limited';

/** 申请录音权限 + 切音频模式。拒绝或系统限制都返回 false，不反复弹窗。 */
export async function ensureRecordingReady(): Promise<boolean> {
  const status = await requestRecordingPermissionsAsync();
  if (!status.granted) return false;
  await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
  return true;
}

/** 立即删临时文件；已不存在按成功处理（取消/失败路径会重复调）。 */
export function cleanupAudioFile(uri: string | null): void {
  if (!uri) return;
  try {
    const file = new File(uri);
    if (file.exists) file.delete();
  } catch {
    // 清理失败不掩盖主流程错误；OS 最终会回收 cache
  }
}

/** 上传前读实际大小：录音器报的时长不能代替文件体积检查。 */
export function audioFileSize(uri: string): number {
  const file = new File(uri);
  if (!file.exists) return 0;
  return file.info().size ?? 0;
}

/**
 * 转写文本合并进输入框：空框直接填；已有内容时只在两侧都是 ASCII 词字符间加空格。
 * 中文之间不加空格（「今天嗯」不该变成「今天 嗯」），英文单词之间必须加。
 */
export function mergeTranscriptIntoInput(previous: string, transcript: string): string {
  const next = transcript.trim();
  if (!next) return previous;
  if (!previous.trim()) return next;
  const left = previous[previous.length - 1] ?? '';
  const right = next[0] ?? '';
  const separator = /[A-Za-z0-9]/.test(left) && /[A-Za-z0-9]/.test(right) ? ' ' : '';
  return `${previous}${separator}${next}`;
}

/** 录音时长上限判据：超时自动停并继续转写，不报错。 */
export function clampRecordDuration(durationMs: number): number {
  return Math.max(MIN_RECORD_MS, Math.min(MAX_RECORD_MS, durationMs));
}
