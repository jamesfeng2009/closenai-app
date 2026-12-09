/**
 * 语音 B / T60-3：录音文件 → multipart 上传 → 转写文本。
 *
 * 只做「帮你把话打进输入框」：转写结果不自动发送，走现有 ReflectScreen 发送链路。
 * 音频内容绝不进埋点（analytics 白名单没有内容字段）。
 */
import { ApiError, transcribeVoice } from './api';
import { audioFileSize, MAX_AUDIO_BYTES, type VoiceError } from './voiceRecorder';

export class VoiceTranscribeError extends Error {
  readonly kind: VoiceError;

  constructor(kind: VoiceError) {
    super(`voice transcribe failed: ${kind}`);
    this.name = 'VoiceTranscribeError';
    this.kind = kind;
  }
}

/** 与后端 ErrorCode 对齐；不要把服务端 message 直接显示（可能含内部细节）。 */
export function voiceErrorFromApiError(error: unknown): VoiceError {
  if (!(error instanceof ApiError)) return 'transcribe_failed';
  if (error.code === 40305) return 'consent_required';
  if (error.code === 40301) return 'quota_exceeded';
  if (error.code === 429 || error.code === 42901) return 'rate_limited';
  return 'transcribe_failed';
}

export async function transcribeAudio(
  uri: string,
  durationMs: number,
): Promise<{ text: string; seconds: number }> {
  // 客户端先挡一次：后端还会按魔数和 5MB 再挡一次，两边口径同源。
  if (audioFileSize(uri) > MAX_AUDIO_BYTES) {
    throw new VoiceTranscribeError('too_large');
  }
  const form = new FormData();
  form.append('audio', {
    uri,
    name: 'voice.m4a',
    type: 'audio/m4a',
  } as unknown as Blob);
  form.append('duration_ms', String(durationMs));
  try {
    return await transcribeVoice(form);
  } catch (error) {
    throw new VoiceTranscribeError(voiceErrorFromApiError(error));
  }
}
