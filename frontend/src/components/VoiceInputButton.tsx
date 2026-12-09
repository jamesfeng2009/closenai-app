/**
 * 语音 B / T60-2：应用内录音按钮（长按听写）。
 *
 * 四态：idle / recording / transcribing / error。触发用长按而非单击，避开双击指令冲突。
 * 边界：权限拒绝不反复弹窗；<800ms 误触静默取消；90s 自动停并转写；
 * 来电/切后台清理临时文件；转写失败保留音频到用户重试或离开页面。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, AppState, Pressable, StyleSheet, Text, View,
} from 'react-native';
import { RecordingPresets, useAudioRecorder, useAudioRecorderState } from 'expo-audio';
import { useTranslation } from 'react-i18next';
import { Colors, BorderRadius, FontSize } from '../theme/colors';
import {
  cleanupAudioFile,
  clampRecordDuration,
  ensureRecordingReady,
  HOLD_TO_RECORD_MS,
  MAX_RECORD_MS,
  MIN_RECORD_MS,
  type VoiceError,
} from '../services/voiceRecorder';
import { transcribeAudio, VoiceTranscribeError } from '../services/voiceTranscribe';

type Phase = 'idle' | 'recording' | 'transcribing' | 'error';

interface Props {
  onTranscript: (text: string, durationMs: number) => void;
  disabled?: boolean;
}

// 16kHz 单声道：ASR 不需要高保真，90s 音频体积远低于 5MB 上限。
const VOICE_OPTIONS = {
  ...RecordingPresets.HIGH_QUALITY,
  directory: 'cache' as const,
  sampleRate: 16000,
  numberOfChannels: 1,
  bitRate: 64000,
};

export default function VoiceInputButton({ onTranscript, disabled }: Props) {
  const { t } = useTranslation();
  const recorder = useAudioRecorder(VOICE_OPTIONS);
  const recorderState = useAudioRecorderState(recorder, 250);
  const [phase, setPhase] = useState<Phase>('idle');
  const [errorKind, setErrorKind] = useState<VoiceError | null>(null);
  const [elapsedMs, setElapsedMs] = useState(0);

  const phaseRef = useRef<Phase>('idle');
  const startedAtRef = useRef(0);
  const pendingUriRef = useRef<string | null>(null);
  const releaseRequestedRef = useRef(false);
  const seenRecordingRef = useRef(false);
  const holdTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const maxTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tickTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const changePhase = useCallback((next: Phase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  const clearTimers = useCallback(() => {
    if (holdTimerRef.current) clearTimeout(holdTimerRef.current);
    if (maxTimerRef.current) clearTimeout(maxTimerRef.current);
    if (tickTimerRef.current) clearInterval(tickTimerRef.current);
    holdTimerRef.current = null;
    maxTimerRef.current = null;
    tickTimerRef.current = null;
  }, []);

  const goIdle = useCallback(() => {
    changePhase('idle');
    setErrorKind(null);
    setElapsedMs(0);
  }, [changePhase]);

  const finishRecording = useCallback(async () => {
    if (phaseRef.current !== 'recording') return;
    clearTimers();
    if (recorder.isRecording) {
      await recorder.stop();
    }
    const uri = recorder.uri;
    const duration = clampRecordDuration(Date.now() - startedAtRef.current);
    if (!uri || duration < MIN_RECORD_MS) {
      // 误触：静默取消，不上传、不报错
      cleanupAudioFile(uri);
      goIdle();
      return;
    }
    pendingUriRef.current = uri;
    changePhase('transcribing');
    try {
      const result = await transcribeAudio(uri, duration);
      onTranscript(result.text, duration);
      cleanupAudioFile(uri);
      pendingUriRef.current = null;
      goIdle();
    } catch (error) {
      // 失败时保留文件：让用户重试，不必白说一遍；离开页面时 effect 会清。
      pendingUriRef.current = uri;
      setErrorKind(error instanceof VoiceTranscribeError ? error.kind : 'transcribe_failed');
      changePhase('error');
    }
  }, [changePhase, clearTimers, goIdle, onTranscript, recorder]);

  const startRecording = useCallback(async () => {
    if (disabled || phaseRef.current === 'recording' || phaseRef.current === 'transcribing') return;
    releaseRequestedRef.current = false;

    if (phaseRef.current === 'error' && pendingUriRef.current) {
      // 重试：用已保留的音频，不重新录
      const uri = pendingUriRef.current;
      const duration = clampRecordDuration(Date.now() - startedAtRef.current);
      changePhase('transcribing');
      try {
        const result = await transcribeAudio(uri, duration);
        onTranscript(result.text, duration);
        cleanupAudioFile(uri);
        pendingUriRef.current = null;
        goIdle();
      } catch (error) {
        setErrorKind(error instanceof VoiceTranscribeError ? error.kind : 'transcribe_failed');
        changePhase('error');
      }
      return;
    }

    if (!(await ensureRecordingReady())) {
      setErrorKind('permission_denied');
      changePhase('error');
      return;
    }
    try {
      await recorder.prepareToRecordAsync(VOICE_OPTIONS);
      recorder.record();
    } catch {
      setErrorKind('permission_denied');
      changePhase('error');
      return;
    }
    startedAtRef.current = Date.now();
    setElapsedMs(0);
    changePhase('recording');
    maxTimerRef.current = setTimeout(() => void finishRecording(), MAX_RECORD_MS);
    tickTimerRef.current = setInterval(() => {
      setElapsedMs(Date.now() - startedAtRef.current);
    }, 250);
    // 用户可能在权限弹窗期间就松手了：补一次停止，避免录音无人收尾。
    if (releaseRequestedRef.current) void finishRecording();
  }, [changePhase, disabled, finishRecording, goIdle, onTranscript, recorder]);

  const cancel = useCallback(() => {
    clearTimers();
    releaseRequestedRef.current = false;
    if (recorder.isRecording) void recorder.stop().catch(() => {});
    cleanupAudioFile(pendingUriRef.current);
    pendingUriRef.current = null;
    goIdle();
  }, [clearTimers, goIdle, recorder]);

  // 来电/系统打断：录音被 OS 停掉时 isRecording 从 true 变 false，清掉半截文件。
  useEffect(() => {
    if (recorderState.isRecording) {
      seenRecordingRef.current = true;
      return;
    }
    if (phaseRef.current === 'recording' && seenRecordingRef.current) {
      clearTimers();
      cleanupAudioFile(recorder.uri);
      goIdle();
    }
    seenRecordingRef.current = false;
  }, [clearTimers, goIdle, recorder.uri, recorderState.isRecording]);

  useEffect(() => {
    const subscription = AppState.addEventListener('change', (next) => {
      if (next !== 'active' && (phaseRef.current === 'recording' || phaseRef.current === 'transcribing')) {
        cancel();  // 不后台续录
      }
    });
    return () => {
      subscription.remove();
      clearTimers();
      if (recorder.isRecording) void recorder.stop().catch(() => {});
      cleanupAudioFile(pendingUriRef.current);
    };
  }, [cancel, clearTimers, recorder]);

  const onPressIn = () => {
    if (disabled) return;
    releaseRequestedRef.current = false;
    holdTimerRef.current = setTimeout(() => void startRecording(), HOLD_TO_RECORD_MS);
  };

  const onPressOut = () => {
    if (holdTimerRef.current) {
      clearTimeout(holdTimerRef.current);
      holdTimerRef.current = null;
    }
    if (phaseRef.current === 'recording') {
      releaseRequestedRef.current = true;
      void finishRecording();
    }
  };

  const errorText = errorKind
    ? t(`reflect.voiceError.${errorKind}`, { defaultValue: t('reflect.voiceError.transcribe_failed') })
    : null;

  return (
    <View style={styles.wrap}>
      <Pressable
        style={[styles.button, phase === 'recording' && styles.buttonRecording, disabled && styles.buttonDisabled]}
        onPressIn={onPressIn}
        onPressOut={onPressOut}
        disabled={disabled || phase === 'transcribing'}
        accessibilityRole="button"
        accessibilityLabel={t('reflect.voiceHold')}
        accessibilityState={{ disabled: disabled || phase === 'transcribing' }}
      >
        {phase === 'transcribing' ? (
          <ActivityIndicator color={Colors.gold400} />
        ) : (
          <Text style={styles.icon} maxFontSizeMultiplier={1.5} accessibilityElementsHidden>
            {phase === 'recording' ? '■' : '●'}
          </Text>
        )}
      </Pressable>
      {phase === 'recording' && (
        <Text style={styles.status}>{t('reflect.voiceRecording', { seconds: Math.floor(elapsedMs / 1000) })}</Text>
      )}
      {phase === 'transcribing' && <Text style={styles.status}>{t('reflect.voiceTranscribing')}</Text>}
      {phase === 'error' && errorText && (
        <>
          <Text style={styles.statusError}>{errorText}</Text>
          <Pressable onPress={() => void startRecording()} accessibilityRole="button" accessibilityLabel={t('reflect.voiceRetry')}>
            <Text style={styles.link}>{t('reflect.voiceRetry')}</Text>
          </Pressable>
          <Pressable onPress={cancel} accessibilityRole="button" accessibilityLabel={t('reflect.voiceCancel')}>
            <Text style={styles.linkMuted}>{t('reflect.voiceCancel')}</Text>
          </Pressable>
        </>
      )}
      {phase === 'idle' && <Text style={styles.hint}>{t('reflect.voiceHold')}</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { alignItems: 'center', justifyContent: 'center', minWidth: 60, gap: 2 },
  button: {
    width: 44, height: 44, borderRadius: BorderRadius.pill,
    alignItems: 'center', justifyContent: 'center',
    borderWidth: 1, borderColor: Colors.gold400, backgroundColor: 'rgba(255,215,0,0.06)',
  },
  buttonRecording: { backgroundColor: 'rgba(255,80,80,0.18)', borderColor: Colors.error ?? '#EF4444' },
  buttonDisabled: { opacity: 0.4 },
  icon: { color: Colors.gold400, fontSize: FontSize.lg ?? 18 },
  hint: { color: Colors.textTertiary, fontSize: FontSize.xs ?? 11 },
  status: { color: Colors.gold400, fontSize: FontSize.xs ?? 11 },
  statusError: { color: Colors.error ?? '#EF4444', fontSize: FontSize.xs ?? 11, textAlign: 'center' },
  link: { color: Colors.gold400, fontSize: FontSize.xs ?? 11 },
  linkMuted: { color: Colors.textTertiary, fontSize: FontSize.xs ?? 11 },
});
