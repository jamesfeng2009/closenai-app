/**
 * 语音 B / T60：接线断言（node jest 渲染不了 RN 组件，用源码结构兜底）。
 *
 * 这里守的是「代码写了但没接进页面」这类假绿：组件存在 ≠ ReflectScreen 挂了它；
 * 埋点构造器存在 ≠ 发送时真调了 track。变异验证会分别把这几处删掉。
 */
import fs from 'fs';
import path from 'path';

const root = path.join(__dirname, '..');
const read = (p: string) => fs.readFileSync(path.join(root, p), 'utf8');

describe('ReflectScreen 接线', () => {
  const src = read('src/screens/ReflectScreen.tsx');

  it('挂了 VoiceInputButton 并接上转写回调', () => {
    expect(src).toContain("import VoiceInputButton from '../components/VoiceInputButton'");
    expect(src).toContain('<VoiceInputButton onTranscript={onVoiceTranscript}');
  });

  it('转写文本走 onInputChange（不绕过首次输入埋点），且不自动发送', () => {
    expect(src).toContain('onInputChange(mergeTranscriptIntoInput(input, text))');
    expect(src).not.toMatch(/onVoiceTranscript[\s\S]{0,300}sendMessage\(\)/);
  });

  it('录音成功上报 voice_dictation_used，且用映射表构造器', () => {
    expect(src).toContain("track('voice_dictation_used', voiceDictationUsedProperties(durationMs))");
  });
});

describe('上传链路', () => {
  const api = read('src/services/api.ts');
  const service = read('src/services/voiceTranscribe.ts');

  it('FormData 请求不写 Content-Type，其余 header 保留', () => {
    expect(api).toContain('fetchOptions.body instanceof FormData');
    expect(api).toContain('getHeaders(isFormData)');
    expect(api).toContain("...(isFormData ? {} : { 'Content-Type': 'application/json' })");
  });

  it('音频上传走统一 request 出口，不另开 fetch', () => {
    expect(service).toContain("transcribeVoice(form)");
    expect(service).not.toContain('fetch(');
  });
});

describe('权限与隐私配置', () => {
  const appJson = JSON.parse(read('app.json'));
  const pkg = JSON.parse(read('package.json'));
  const recorder = read('src/services/voiceRecorder.ts');
  const component = read('src/components/VoiceInputButton.tsx');

  it('expo-audio 已进依赖并在 plugins 里注册麦克风权限文案', () => {
    expect(pkg.dependencies['expo-audio']).toBeDefined();
    const plugin = appJson.expo.plugins.find((p: unknown) => Array.isArray(p) && p[0] === 'expo-audio');
    expect(plugin).toBeDefined();
    expect(plugin[1].microphonePermission).toContain('不会保存');
    expect(plugin[1].recordAudioAndroid).toBe(true);
  });

  it('临时文件放 cache 且用完即删，没有音频落库/进埋点', () => {
    expect(recorder).toContain('new File(uri)');
    expect(component).toContain('cleanupAudioFile(');
    expect(component).not.toContain('AsyncStorage');
  });

  it('切后台/来电打断会停录，误触与 90s 上限都有边界', () => {
    expect(component).toContain("AppState.addEventListener('change'");
    expect(component).toContain('MAX_RECORD_MS');
    expect(component).toContain('MIN_RECORD_MS');
  });
});

describe('15 语言文案', () => {
  const languages = ['de', 'en', 'es', 'fr', 'id', 'it', 'ja', 'km', 'ko', 'ms', 'pt', 'ru', 'th', 'vi', 'zh'];
  const keys = ['voiceHold', 'voiceRecording', 'voiceTranscribing', 'voiceRetry', 'voiceCancel'];

  for (const lang of languages) {
    it(`${lang} 五个语音键与同意用途名都在`, () => {
      const src = read(`src/i18n/locales/${lang}.ts`);
      for (const key of keys) expect(src).toContain(`"${key}"`);
      expect(src).toContain('"voice_processing"');
    });
  }
});
