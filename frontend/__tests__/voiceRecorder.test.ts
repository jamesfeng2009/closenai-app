/** 语音 B / T60：录音边界纯函数 + 临时文件清理行为。 */
jest.mock('expo-file-system', () => ({
  File: jest.fn(),
  Paths: { cache: { uri: '/cache/' } },
}));
jest.mock('expo-audio', () => ({
  requestRecordingPermissionsAsync: jest.fn(),
  setAudioModeAsync: jest.fn(async () => undefined),
}));

import { File } from 'expo-file-system';
import {
  cleanupAudioFile,
  clampRecordDuration,
  ensureRecordingReady,
  MAX_AUDIO_BYTES,
  MAX_RECORD_MS,
  MIN_RECORD_MS,
  mergeTranscriptIntoInput,
} from '../src/services/voiceRecorder';
import { voiceDictationUsedProperties } from '../src/services/reflectTracking';

describe('录音边界常量', () => {
  it('90s / 800ms / 5MB 与后端口径一致', () => {
    expect(MAX_RECORD_MS).toBe(90_000);
    expect(MIN_RECORD_MS).toBe(800);
    expect(MAX_AUDIO_BYTES).toBe(5 * 1024 * 1024);
  });

  it('时长钳制：误触与超时都不把越界值发给后端', () => {
    expect(clampRecordDuration(100)).toBe(MIN_RECORD_MS);
    expect(clampRecordDuration(120_000)).toBe(MAX_RECORD_MS);
    expect(clampRecordDuration(5000)).toBe(5000);
  });
});

describe('转写文本合并进输入框', () => {
  it('空输入框直接填', () => {
    expect(mergeTranscriptIntoInput('', '  今天不错 ')).toBe('今天不错');
  });

  it('中文之间不加空格', () => {
    expect(mergeTranscriptIntoInput('今天', '心情不错')).toBe('今天心情不错');
  });

  it('英文单词之间加空格，避免黏成一词', () => {
    expect(mergeTranscriptIntoInput('hello', 'world')).toBe('hello world');
  });

  it('中英交界不加空格（ChosenAI很好 是用户原话，不替他断词）', () => {
    expect(mergeTranscriptIntoInput('今天', 'ClosenAI')).toBe('今天ClosenAI');
  });

  it('空转写不改原文', () => {
    expect(mergeTranscriptIntoInput('原文', '   ')).toBe('原文');
  });
});

describe('权限与临时文件', () => {
  it('拒绝授权时不切音频模式（不反复弹窗）', async () => {
    const audio = require('expo-audio');
    audio.requestRecordingPermissionsAsync.mockResolvedValueOnce({ granted: false });
    audio.setAudioModeAsync.mockClear();
    expect(await ensureRecordingReady()).toBe(false);
    expect(audio.setAudioModeAsync).not.toHaveBeenCalled();
  });

  it('授权后切录音模式', async () => {
    const audio = require('expo-audio');
    audio.requestRecordingPermissionsAsync.mockResolvedValueOnce({ granted: true });
    expect(await ensureRecordingReady()).toBe(true);
    expect(audio.setAudioModeAsync).toHaveBeenCalledWith({
      allowsRecording: true,
      playsInSilentMode: true,
    });
  });

  it('存在才删，删除失败不抛到主流程', () => {
    const del = jest.fn();
    (File as unknown as jest.Mock).mockImplementation(() => ({ exists: true, delete: del }));
    cleanupAudioFile('/cache/voice.m4a');
    expect(del).toHaveBeenCalledTimes(1);

    (File as unknown as jest.Mock).mockImplementation(() => {
      throw new Error('file gone');
    });
    expect(() => cleanupAudioFile('/cache/gone.m4a')).not.toThrow();
  });
});

describe('voice_dictation_used 埋点（T60 才有真实触发点）', () => {
  it('value 是整数秒，不带音频内容', () => {
    const props = voiceDictationUsedProperties(3200) as Record<string, unknown>;
    expect(props).toEqual({ feature: 'reflect_opener', value: 3 });
    expect(JSON.stringify(props)).not.toMatch(/voice\.m4a|base64/);
  });

  it('时长为负时钳到 0，不产生负数统计', () => {
    expect(voiceDictationUsedProperties(-500)).toEqual({
      feature: 'reflect_opener', value: 0,
    });
  });
});
