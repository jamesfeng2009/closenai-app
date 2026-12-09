/**
 * 语音 B / T60：multipart 请求的 header 行为证人。
 *
 * 只做源码断言会漏掉「函数被调了但头没加上」：这里真的走一遍 request()，
 * 看 fetch 收到的 headers。变异验证会故意把 FormData 分支删掉，本文件必须红。
 */
jest.mock('react-native', () => ({
  Platform: { select: (opts: Record<string, string>) => opts.default },
}));
jest.mock('expo-file-system', () => ({
  File: jest.fn(),
  Paths: { cache: { uri: '/cache/' } },
}));
jest.mock('expo-audio', () => ({
  requestRecordingPermissionsAsync: jest.fn(),
  setAudioModeAsync: jest.fn(async () => undefined),
}));
jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (key: string) => {
    if (key === '@closenai/access_token') return 'unit-access-token';
    if (key === '@closenai/refresh_token') return 'unit-refresh-token';
    return null;
  }),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));
jest.mock('@react-native-async-storage/async-storage', () => ({
  __esModule: true,
  default: {
    getItem: jest.fn(async () => null),
    setItem: jest.fn(async () => undefined),
    clear: jest.fn(async () => undefined),
  },
}));
jest.mock('expo-localization', () => ({ getLocales: () => [{ languageCode: 'zh' }] }));
jest.mock('../src/i18n', () => ({
  __esModule: true,
  default: { language: 'zh', t: (key: string) => key },
}));
jest.mock('@sentry/react-native', () => ({
  init: jest.fn(),
  captureException: jest.fn(),
  flush: jest.fn(() => Promise.resolve(true)),
}));

import { ApiError, getHeaders, loadSession, postAnalyticsBatch, transcribeVoice } from '../src/services/api';
import { voiceErrorFromApiError } from '../src/services/voiceTranscribe';

type FetchCall = [string, { headers: Record<string, string>; body: unknown }];

function fakeFetch(body: unknown = { code: 200, message: 'ok', data: { text: '你好', seconds: 3 } }) {
  const fn = jest.fn(async () => ({
    ok: true,
    status: 200,
    headers: { get: () => null },
    json: async () => body,
  }));
  (globalThis as Record<string, unknown>).fetch = fn;
  return fn;
}

function lastInit(fn: jest.Mock) {
  const calls = fn.mock.calls as FetchCall[];
  return calls[calls.length - 1][1];
}

describe('getHeaders：FormData 分支只跳过 Content-Type', () => {
  it('JSON 请求保留 application/json', () => {
    const headers = getHeaders(false);
    expect(headers['Content-Type']).toBe('application/json');
  });

  it('multipart 请求不写 Content-Type（boundary 由 fetch 生成）', () => {
    const headers = getHeaders(true);
    expect(headers['Content-Type']).toBeUndefined();
  });

  it('其余合规 header 一个都不能丢', async () => {
    await loadSession();
    const headers = getHeaders(true);
    expect(headers['X-Language']).toBe('zh');
    expect(headers['X-Client-Platform']).toMatch(/^(ios|android|web)$/);
    expect(headers['X-Trace-Id']).toMatch(/^[0-9a-f-]{36}$/);
    expect(headers['Authorization']).toBe('Bearer unit-access-token');
  });
});

describe('后端错误码 → 前端语音错误态', () => {
  it('40305 语音同意 / 40301 额度 / 429 限流各自分开', () => {
    expect(voiceErrorFromApiError(new ApiError(40305, 'x'))).toBe('consent_required');
    expect(voiceErrorFromApiError(new ApiError(40301, 'x'))).toBe('quota_exceeded');
    expect(voiceErrorFromApiError(new ApiError(429, 'x'))).toBe('rate_limited');
    expect(voiceErrorFromApiError(new ApiError(503, 'x'))).toBe('transcribe_failed');
  });
});

describe('transcribeVoice 真走 request()', () => {
  it('fetch 收到的 body 是原 FormData，且没有写死的 Content-Type', async () => {
    const fetchMock = fakeFetch();
    const form = new FormData();
    form.append('duration_ms', '3000');
    const result = await transcribeVoice(form);
    const init = lastInit(fetchMock);
    expect(init.body).toBe(form);
    expect(init.headers['Content-Type']).toBeUndefined();
    expect(init.headers['X-Trace-Id']).toBeDefined();
    expect(result).toEqual({ text: '你好', seconds: 3 });
  });

  it('现有 JSON 调用点不受影响（仍带 application/json）', async () => {
    const fetchMock = fakeFetch({
      code: 200, message: 'ok', data: { relayed: 0, dropped: 0 },
    });
    await postAnalyticsBatch([]);
    expect(lastInit(fetchMock).headers['Content-Type']).toBe('application/json');
  });
});
