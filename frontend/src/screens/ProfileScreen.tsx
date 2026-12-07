/**
 * 我的/设置页面。
 *
 * 按 UI 原型 screen-profile 实现：
 * - 头像 + 姓名 + 性格类型
 * - AI 与记忆（记忆管理、对话风格、主动消息时间）
 * - 订阅（升级 Pro、使用情况）
 * - 其他设置（语言、隐私、帮助）
 * - 账号安全（修改用户名、修改密码）
 * - 关于 AI（合规：免责声明、模型来源、数据共享）
 * - 退出登录 / 注销账号
 *
 * 游客态（未登录）：展示登录引导 CTA，不加载用户资料。
 */
import React, { useEffect, useState } from 'react';
import { useResponsiveLayout, wideSectionGrid, wideGridHalf, wideGridFull } from '../theme/layout';
import {
  View, Text, StyleSheet, ScrollView, TouchableOpacity, ActivityIndicator, Modal, FlatList, Alert, TextInput,
} from 'react-native';
import { useFocusEffect } from '@react-navigation/native';
import { useTranslation } from 'react-i18next';
import { Colors, Spacing, FontSize, LineHeight, BorderRadius } from '../theme/colors';
import {
  getUserProfile, updateUserSettings, setAiConsent, setAnalyticsConsent, ApiError,
  changePassword, updateUsername,
} from '../services/api';
import { useAuth, useRequireAuth } from '../context/AuthContext';
import {
  LocalCleanupError, resetSession, resetSessionFull,
} from '../services/session';
import AIConsentModal from '../components/AIConsentModal';
import { SHARING_STATE_KEYS, sharingHasConsent, sharingState } from '../config/consent';
import { clearAnalyticsQueue, setAnalyticsConsentAllowed } from '../services/analytics';
import { SUPPORTED_LANGUAGES, setAppLanguage } from '../i18n';
import type { ConversationStyle, PrimaryFramework, PushFrequency, UserProfile } from '../types';

// 主动消息时间：00:00–23:00 整点（不引入 datetimepicker 依赖）
const PUSH_HOURS = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, '0')}:00`);
// 对话风格三枚举（与后端 CONVERSATION_STYLES 一致，展示顺序即默认排序）
const CONVERSATION_STYLES: ConversationStyle[] = ['warm', 'rational', 'philosophical'];
// 主要性格框架两枚举（P0-F05：画像页与解读以所选框架为主；占星已按 PRD v2.1 移除）
const PRIMARY_FRAMEWORKS: PrimaryFramework[] = ['mbti', 'enneagram'];
// 推送频率三档（U3-a）：顺序照后端 Literal 的 daily|important|off，
// 判档在 cron_service.py:445-447——off 直接不发，important 只在有里程碑时发。
const PUSH_FREQUENCIES: PushFrequency[] = ['daily', 'important', 'off'];
// 免打扰默认窗口（T5-02）：库里两列是 NULL＝关闭，第一次开启得有个起点，
// 22:00–08:00 是「晚上别吵我」的最小惊讶选择，用户可在同一屏改。
const QUIET_DEFAULT_WINDOW = { start: '22:00', end: '08:00' };

export default function ProfileScreen({
  navigation, route,
}: {
  navigation: any;
  route?: { params?: { openDelete?: number } };
}) {
  const { isWide } = useResponsiveLayout();
  const { t, i18n } = useTranslation();
  const { isLoggedIn, logout, deleteMyAccount } = useAuth();
  const requireAuth = useRequireAuth();
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [langVisible, setLangVisible] = useState(false);
  const [aboutVisible, setAboutVisible] = useState(false);
  const [consentVisible, setConsentVisible] = useState(false);
  const [pwdVisible, setPwdVisible] = useState(false);
  const [usernameVisible, setUsernameVisible] = useState(false);
  const [timeVisible, setTimeVisible] = useState(false);
  const [styleVisible, setStyleVisible] = useState(false);
  const [frameworkVisible, setFrameworkVisible] = useState(false);
  const [freqVisible, setFreqVisible] = useState(false);
  // 免打扰时段（T5-02）：modal 里可连续改起止，busy 期间同样禁点
  const [quietVisible, setQuietVisible] = useState(false);
  const [quietBusy, setQuietBusy] = useState(false);
  // 撤回分析同意后的结果文案（后端按 PostHog 是否配置决定能否真的删除）：
  // 「已删除」与「已停止上报」是两句不同的话，说错了就是向用户虚假承诺
  const [analyticsNote, setAnalyticsNote] = useState<string | null>(null);
  const [analyticsBusy, setAnalyticsBusy] = useState(false);
  // 推送总开关（D-G6）：写一次 PATCH，busy 期间不许连点（否则两次翻转谁后到谁赢）
  const [pushBusy, setPushBusy] = useState(false);

  // Tab 常驻不卸载：每次聚焦都刷新（仅登录态；游客跳过请求避免 401 噪声）
  useFocusEffect(
    React.useCallback(() => {
      if (isLoggedIn) {
        loadProfile();
      } else {
        setLoading(false);
      }
    }, [isLoggedIn])
  );

  const loadProfile = async () => {
    try {
      const data = await getUserProfile();
      setProfile(data);
      // 灌入分析同意：track() 的本地门闸靠这个值（api.ts 不能反向 import analytics，
      // 两者互相依赖会成环，所以在拿到 profile 的调用点灌）
      setAnalyticsConsentAllowed(data.analytics_consent);
    } catch (e) {
      console.warn('Failed to load profile:', e);
    } finally {
      setLoading(false);
    }
  };

  const changeLanguage = async (code: string) => {
    setLangVisible(false);
    await setAppLanguage(code);
    // 同步到后端 users.language（供 LLM 语言跟随）
    try {
      await updateUserSettings({ language: code });
    } catch (e) {
      console.warn('Failed to sync language:', e);
    }
  };

  // 数据共享设置：弹 consent 弹窗变更选择（合规 5.1.2(i)，可随时撤回）
  const onConsentChange = async (consent: boolean) => {
    try {
      await setAiConsent(consent);
      setProfile((prev) => (prev ? { ...prev, ai_consent: consent } : prev));
      // 仅成功时关闭 Modal；失败时保持打开以便用户重试
      setConsentVisible(false);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    }
  };

  // 匿名行为分析同意：与 AI 共享分开的第二项同意，可单独撤回（合规 5.1.2(i)）
  const onAnalyticsConsentChange = async (consent: boolean) => {
    if (!requireAuth()) return;
    if (analyticsBusy) return;
    try {
      setAnalyticsBusy(true);
      const res = await setAnalyticsConsent(consent);
      setAnalyticsConsentAllowed(res.analytics_consent);
      if (!consent) {
        // 撤回要连本地未上送的一起清掉：只改服务端标志位，队列里的历史事件
        // 下次联网还会照样发出去
        clearAnalyticsQueue();
        setAnalyticsNote(
          res.posthog_erased ? t('profile.analyticsErased') : t('profile.analyticsErasePending')
        );
      } else {
        setAnalyticsNote(null);
      }
      setProfile((prev) => (prev ? { ...prev, analytics_consent: res.analytics_consent } : prev));
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    } finally {
      setAnalyticsBusy(false);
    }
  };

  // 主动消息时间：整点选择 → PATCH /user/settings → 用响应刷新本地展示
  const onSelectPushTime = async (time: string) => {
    try {
      const updated = await updateUserSettings({ push_time: time });
      setProfile(updated);
      setTimeVisible(false);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    }
  };

  // 推送频率：三档选择 → PATCH /user/settings → 用响应刷新（后端 update_settings
  // 走 get_profile，写后回读的是库里的值，不是请求体，所以档位真存上了才会变绿勾）
  const onSelectPushFrequency = async (frequency: PushFrequency) => {
    try {
      const updated = await updateUserSettings({ push_frequency: frequency });
      setProfile(updated);
      setFreqVisible(false);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    }
  };

  // 推送总开关：与频率各管一件事（开关＝要不要，频率＝要什么），所以关掉开关时频率条目照旧可改。
  // 读的是 profile.push_enabled（后端 PATCH 后走 get_profile 回读），不是本地 state——
  // 这条缺陷的正题就是「写得进读不出」，用本地 state 会把同一个洞换个地方再挖一次。
  const onTogglePushEnabled = async (next: boolean) => {
    if (!requireAuth()) return;
    if (pushBusy) return;
    try {
      setPushBusy(true);
      const updated = await updateUserSettings({ push_enabled: next });
      setProfile(updated);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    } finally {
      setPushBusy(false);
    }
  };

  // 免打扰时段（T5-02）：后端把「两列任一为 NULL」定义为关闭，所以
  // 开启必须同时给起止（schemas.py 的 quiet_hours_enabled 校验拒半开窗口），
  // 关闭只发 enabled=false，两列由 service 一起写回 NULL。
  const quietOn = !!profile?.quiet_start && !!profile?.quiet_end;
  const quietWindow = (override?: { start?: string; end?: string }) => ({
    quiet_start: override?.start || profile?.quiet_start || QUIET_DEFAULT_WINDOW.start,
    quiet_end: override?.end || profile?.quiet_end || QUIET_DEFAULT_WINDOW.end,
  });

  const onToggleQuiet = async (next: boolean) => {
    if (!requireAuth()) return;
    if (quietBusy) return;
    try {
      setQuietBusy(true);
      const updated = await updateUserSettings(
        next
          ? { quiet_hours_enabled: true, ...quietWindow() }
          : { quiet_hours_enabled: false }
      );
      setProfile(updated);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    } finally {
      setQuietBusy(false);
    }
  };

  // 改起止：两个值一起发（只发一列在后端是「半开窗口」400 的语义，不是「改一端」），
  // modal 保持打开，允许连着把开始和结束都调完。
  const onSelectQuietMoment = async (which: 'start' | 'end', time: string) => {
    if (!requireAuth()) return;
    if (quietBusy) return;
    try {
      setQuietBusy(true);
      const updated = await updateUserSettings(
        quietWindow(which === 'start' ? { start: time } : { end: time })
      );
      setProfile(updated);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    } finally {
      setQuietBusy(false);
    }
  };

  // 对话风格：三枚举选择 → PATCH /user/settings → 用响应刷新本地展示
  const onSelectStyle = async (style: ConversationStyle) => {
    try {
      const updated = await updateUserSettings({ conversation_style: style });
      setProfile(updated);
      setStyleVisible(false);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    }
  };

  // 主要框架：PATCH /user/settings 落库，展示以服务端回显为准（重进页面才不会退回默认）
  const onSelectFramework = async (framework: PrimaryFramework) => {
    try {
      const updated = await updateUserSettings({ primary_framework: framework });
      setProfile(updated);
      setFrameworkVisible(false);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : t('errors.saveFailed');
      Alert.alert(t('common.error'), msg);
    }
  };

  // 服务端动作已完成、本机数据没清干净：明确告知并给重试入口，
  // 不能把「本机数据已全部删除」当成完成态展示（注销承诺的是彻底删除）。
  const showLocalCleanupAlert = (retry: () => Promise<void>) => {
    Alert.alert(t('common.error'), t('errors.localCleanupFailed'), [
      { text: t('common.cancel'), style: 'cancel' },
      {
        text: t('common.retry'),
        onPress: async () => {
          try {
            await retry();
          } catch (e) {
            if (e instanceof LocalCleanupError) showLocalCleanupAlert(retry);
            else Alert.alert(t('common.error'), t('errors.unknown'));
          }
        },
      },
    ]);
  };

  // 退出登录：吊销 refresh + 清本机态（保留引导，游客可继续浏览）
  const onLogout = () => {
    Alert.alert(
      t('profile.logoutConfirmTitle'),
      t('profile.logoutConfirmMessage'),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('profile.logout'),
          style: 'destructive',
          onPress: async () => {
            try {
              await logout();
            } catch (e) {
              if (e instanceof LocalCleanupError) {
                showLocalCleanupAlert(() => resetSession());
              } else {
                console.warn('Logout failed:', e);
              }
            }
          },
        },
      ],
    );
  };

  // 注销账号：级联删除全部数据（不可恢复），随后全量重置回引导页
  const onDeleteAccount = () => {
    Alert.alert(
      t('profile.deleteConfirmTitle'),
      t('profile.deleteConfirmMessage'),
      [
        { text: t('common.cancel'), style: 'cancel' },
        {
          text: t('common.delete'),
          style: 'destructive',
          onPress: async () => {
            try {
              await deleteMyAccount();
            } catch (e) {
              if (e instanceof LocalCleanupError) {
                // 账号已在服务端删除，只是本机残留没清掉：不能说「删除失败」
                showLocalCleanupAlert(() => resetSessionFull());
                return;
              }
              // ApiError 透传服务端文案；其余（网络异常、非 Error 等）走 i18n 通用兜底
              const msg = e instanceof ApiError && e.message ? e.message : t('errors.deleteFailed');
              Alert.alert(t('common.error'), msg);
            }
          },
        },
      ],
    );
  };

  // 隐私与安全页可直达注销（App Store 5.1.1：删除账号入口须应用内可达）。
  // 参数一次性消费后立刻清空：Tab 常驻不卸载，否则每次切回「我的」都会重复弹窗。
  useEffect(() => {
    if (!isLoggedIn || !route?.params?.openDelete) return;
    navigation.setParams?.({ openDelete: undefined });
    onDeleteAccount();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoggedIn, route?.params?.openDelete]);

  // ── 游客态：登录引导 CTA ──
  if (!isLoggedIn) {
    return (
      <View style={styles.guestContainer}>
        <Text style={styles.guestAvatar}>🧑</Text>
        <Text style={styles.guestTitle}>{t('auth.guestTitle')}</Text>
        <Text style={styles.guestDesc}>{t('auth.guestDesc')}</Text>
        <TouchableOpacity style={styles.primaryBtn} onPress={() => navigation.navigate('Auth')}>
          <Text style={styles.primaryBtnText}>{t('auth.login')}</Text>
        </TouchableOpacity>
      </View>
    );
  }

  if (loading) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={Colors.gold400} />
      </View>
    );
  }

  const currentLang = (i18n.language || 'en').slice(0, 2);

  return (
    <ScrollView style={styles.container} contentContainerStyle={[styles.content, isWide && wideSectionGrid]}>
      {/* User Info */}
      <View style={[styles.profileHeader, isWide && wideGridFull]}>
        <Text style={styles.avatar}>🧑</Text>
        <Text style={styles.name}>{profile?.name || t('profile.defaultName')}</Text>
        {profile?.mbti_type && (
          <Text style={styles.type}>{profile.mbti_type} · {t(`mbti.${profile.mbti_type}`)}</Text>
        )}
      </View>

      {/* AI 与记忆 */}
      <View style={[styles.section, isWide && wideGridHalf]}>
        <Text style={styles.sectionTitle}>{t('profile.sectionAI')}</Text>
        <TouchableOpacity style={styles.settingItem} onPress={() => navigation.navigate('Memories')}>
          <Text style={styles.settingIcon}>🧠</Text>
          <Text style={styles.settingLabel}>{t('profile.memoryManagement')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        {/* KG-27：从「我的」也给一条直达情绪统计的路——签到的人最想看的正是「我记了多久」 */}
        <TouchableOpacity
          style={styles.settingItem}
          accessibilityRole="button"
          onPress={() => navigation.navigate('Insights', { initialSection: 'mood' })}
        >
          <Text style={styles.settingIcon}>📊</Text>
          <Text style={styles.settingLabel}>{t('profile.moodStats')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={styles.settingItem}
          onPress={() => { if (requireAuth()) setStyleVisible(true); }}
        >
          <Text style={styles.settingIcon}>💬</Text>
          <Text style={styles.settingLabel}>{t('profile.chatStyle')}</Text>
          <Text style={styles.settingValueSmall}>
            {t(`profile.style.${profile?.conversation_style || 'warm'}`)}
          </Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={styles.settingItem}
          onPress={() => { if (requireAuth()) setFrameworkVisible(true); }}
        >
          <Text style={styles.settingIcon}>🧭</Text>
          <Text style={styles.settingLabel}>{t('profile.framework')}</Text>
          <Text style={styles.settingValueSmall}>
            {t(`profile.frameworkOption.${profile?.primary_framework || 'mbti'}`)}
          </Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={styles.settingItem}
          onPress={() => { if (requireAuth()) setTimeVisible(true); }}
        >
          <Text style={styles.settingIcon}>🔔</Text>
          <Text style={styles.settingLabel}>{t('profile.activeTime')}</Text>
          <Text style={styles.settingValue}>{profile?.push_time || '09:00'}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        {/* 推送总开关（D-G6）：后端七处闸（cron_service 六处＋journey_service:339）早就在读这列，
            缺的只是界面上那一下。文案只宣称主动消息，不宣称「所有通知」。 */}
        <TouchableOpacity
          style={[styles.settingItem, pushBusy && styles.settingItemDisabled]}
          disabled={pushBusy}
          accessibilityRole="switch"
          accessibilityState={{ checked: !!profile?.push_enabled }}
          onPress={() => onTogglePushEnabled(!profile?.push_enabled)}
        >
          <Text style={styles.settingIcon}>🔕</Text>
          <Text style={styles.settingLabel}>{t('profile.pushEnabled')}</Text>
          <Text style={profile?.push_enabled ? styles.settingValueGreen : styles.settingValueSmall}>
            {profile?.push_enabled ? t('profile.pushEnabledOn') : t('profile.pushEnabledOff')}
          </Text>
        </TouchableOpacity>
        {/* 推送频率（U3-a）：后端三档早已在 cron_service 判档，此前只有时间没有频率入口 */}
        <TouchableOpacity
          style={styles.settingItem}
          accessibilityRole="button"
          onPress={() => { if (requireAuth()) setFreqVisible(true); }}
        >
          <Text style={styles.settingIcon}>📮</Text>
          <Text style={styles.settingLabel}>{t('profile.pushFreq')}</Text>
          <Text style={styles.settingValueSmall}>
            {t(`profile.pushFreqOption.${profile?.push_frequency || 'daily'}`)}
          </Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        {/* 免打扰时段（T5-02）：开关一行 + 起止一行。库里两列 NULL＝关闭，
            所以关闭态下起止行只读不可点——没有窗口就没有「起止」可编辑。 */}
        <TouchableOpacity
          style={[styles.settingItem, quietBusy && styles.settingItemDisabled]}
          disabled={quietBusy}
          accessibilityRole="switch"
          accessibilityState={{ checked: quietOn }}
          testID="quietToggle"
          onPress={() => onToggleQuiet(!quietOn)}
        >
          <Text style={styles.settingIcon}>🌙</Text>
          <Text style={styles.settingLabel}>{t('profile.quietHours')}</Text>
          <Text style={quietOn ? styles.settingValueGreen : styles.settingValueSmall}>
            {quietOn ? t('profile.quietHoursOn') : t('profile.quietHoursOff')}
          </Text>
        </TouchableOpacity>
        <TouchableOpacity
          style={[styles.settingItem, !quietOn && styles.settingItemDisabled]}
          disabled={!quietOn || quietBusy}
          accessibilityRole="button"
          testID="quietWindowRow"
          onPress={() => { if (requireAuth()) setQuietVisible(true); }}
        >
          <Text style={styles.settingIcon}>🕙</Text>
          <Text style={styles.settingLabel}>{t('profile.quietWindow')}</Text>
          <Text style={styles.settingValue}>
            {quietOn ? `${profile?.quiet_start} – ${profile?.quiet_end}` : t('profile.quietHoursOff')}
          </Text>
          {quietOn && <Text style={styles.arrow}>›</Text>}
        </TouchableOpacity>
      </View>

      {/* 账号安全 */}
      <View style={[styles.section, isWide && wideGridHalf]}>
        <Text style={styles.sectionTitle}>{t('profile.sectionAccount')}</Text>
        <TouchableOpacity style={styles.settingItem} onPress={() => setUsernameVisible(true)}>
          <Text style={styles.settingIcon}>👤</Text>
          <Text style={styles.settingLabel}>{t('auth.changeUsername')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.settingItem} onPress={() => setPwdVisible(true)}>
          <Text style={styles.settingIcon}>🔑</Text>
          <Text style={styles.settingLabel}>{t('auth.changePassword')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
      </View>

      {/* 订阅 */}
      <View style={[styles.section, isWide && wideGridHalf]}>
        <Text style={styles.sectionTitle}>{t('profile.sectionSubscription')}</Text>
        <TouchableOpacity
          style={styles.settingItem}
          onPress={() => navigation.navigate('Paywall')}
        >
          <Text style={styles.settingIcon}>⭐</Text>
          <Text style={styles.settingLabel}>{t('profile.upgradePro')}</Text>
          <Text style={styles.proBadge}>PRO</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        {/* 只读信息：额度展示，无跳转目标，不做成可点行（避免死目标） */}
        <View style={styles.settingItem}>
          <Text style={styles.settingIcon}>📊</Text>
          <Text style={styles.settingLabel}>{t('profile.usage')}</Text>
          <Text style={styles.settingValue}>
            {profile?.daily_quota_used || 0}/{profile?.daily_quota_total ?? 0} {t('profile.today')}
          </Text>
        </View>
      </View>

      {/* 其他设置 */}
      <View style={[styles.section, isWide && wideGridHalf]}>
        <Text style={styles.sectionTitle}>{t('profile.sectionOther')}</Text>
        <TouchableOpacity style={styles.settingItem} onPress={() => setLangVisible(true)}>
          <Text style={styles.settingIcon}>🌐</Text>
          <Text style={styles.settingLabel}>{t('profile.language')}</Text>
          <Text style={styles.settingValue}>{t(`language.${currentLang}`)}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.settingItem} onPress={() => navigation.navigate('PrivacySecurity')}>
          <Text style={styles.settingIcon}>🔒</Text>
          <Text style={styles.settingLabel}>{t('profile.privacy')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.settingItem} onPress={() => navigation.navigate('HelpFeedback')}>
          <Text style={styles.settingIcon}>❓</Text>
          <Text style={styles.settingLabel}>{t('profile.help')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
      </View>

      {/* 关于 AI（合规） */}
      <View style={[styles.section, isWide && wideGridFull]}>
        <Text style={styles.sectionTitle}>{t('profile.sectionAboutAI')}</Text>
        <View style={styles.complianceItem}>
          <Text style={styles.settingIcon}>⚠️</Text>
          <Text style={styles.complianceText}>{t('profile.compliance')}</Text>
        </View>
        <TouchableOpacity style={styles.settingItem} onPress={() => setAboutVisible(true)}>
          <Text style={styles.settingIcon}>🤖</Text>
          <Text style={styles.settingLabel}>{t('profile.modelSource')}</Text>
          <Text style={styles.settingValueSmall}>{t('profile.modelSourceValue')}</Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <TouchableOpacity style={styles.settingItem} onPress={() => setConsentVisible(true)}>
          <Text style={styles.settingIcon}>📋</Text>
          <Text style={styles.settingLabel}>{t('profile.dataSharing')}</Text>
          <Text
            style={
              sharingHasConsent(sharingState(!!profile?.ai_consent, !!profile?.analytics_consent))
                ? styles.settingValueGreen
                : styles.settingValueSmall
            }
          >
            {t(SHARING_STATE_KEYS[sharingState(!!profile?.ai_consent, !!profile?.analytics_consent)])}
          </Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        {/* 匿名行为分析：单独一项同意，单独一个撤回入口 */}
        <TouchableOpacity
          style={[styles.settingItem, analyticsBusy && styles.settingItemDisabled]}
          disabled={analyticsBusy}
          onPress={() => onAnalyticsConsentChange(!profile?.analytics_consent)}
        >
          <Text style={styles.settingIcon}>📊</Text>
          <Text style={styles.settingLabel}>{t('profile.analyticsRow')}</Text>
          <Text style={profile?.analytics_consent ? styles.settingValueGreen : styles.settingValueSmall}>
            {profile?.analytics_consent ? t('profile.agreed') : t('profile.declined')}
          </Text>
          <Text style={styles.arrow}>›</Text>
        </TouchableOpacity>
        <Text style={styles.analyticsHint}>{analyticsNote ?? t('profile.analyticsHint')}</Text>
      </View>

      {/* 退出登录：可逆操作，降为次级灰字，不与注销同权重 */}
      <TouchableOpacity style={[styles.logoutBtn, isWide && wideGridFull]} onPress={onLogout}>
        <Text style={styles.logoutText}>{t('profile.logout')}</Text>
      </TouchableOpacity>

      {/* 注销账号（合规：数据删除权）——独立危险区，描边与登出分离，先讲清不可逆 */}
      <View style={[styles.dangerSection, isWide && wideGridFull]}>
        <TouchableOpacity style={styles.deleteBtn} onPress={onDeleteAccount}>
          <Text style={styles.deleteText}>{t('profile.deleteAccount')}</Text>
        </TouchableOpacity>
        <Text style={styles.deleteHint}>{t('profile.deleteHint')}</Text>
      </View>

      {/* Version */}
      <Text style={[styles.version, isWide && wideGridFull]}>{t('profile.version')}</Text>

      {/* 语言选择 Modal */}
      <Modal
        visible={langVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setLangVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('language.title')}</Text>
            <FlatList
              data={SUPPORTED_LANGUAGES}
              keyExtractor={(item) => item}
              renderItem={({ item }) => (
                <TouchableOpacity
                  style={[styles.langRow, item === currentLang && styles.langRowActive]}
                  onPress={() => changeLanguage(item)}
                >
                  <Text style={styles.langName}>{t(`language.${item}`)}</Text>
                  {item === currentLang && <Text style={styles.langCheck}>✓</Text>}
                </TouchableOpacity>
              )}
            />
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setLangVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 关于 AI（免责声明 + 模型来源披露，合规 §4/§5） */}
      <Modal
        visible={aboutVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setAboutVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.aboutAITitle')}</Text>
            <ScrollView>
              <Text style={styles.aboutText}>{t('profile.aboutAIDesc')}</Text>
              <Text style={styles.aboutText}>{t('profile.aboutAIDisclaimer')}</Text>
              <Text style={styles.aboutText}>{t('profile.aboutAIModel')}</Text>
            </ScrollView>
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setAboutVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 数据共享设置（5.1.2(i)，可随时同意/撤回） */}
      <AIConsentModal
        visible={consentVisible}
        onAgree={() => onConsentChange(true)}
        onDecline={() => onConsentChange(false)}
      />

      {/* 修改密码 */}
      <ChangePasswordModal visible={pwdVisible} onClose={() => setPwdVisible(false)} />

      {/* 修改用户名 */}
      <ChangeUsernameModal
        visible={usernameVisible}
        onClose={() => setUsernameVisible(false)}
        currentUsername={profile?.username || ''}
        onUpdated={() => loadProfile()}
      />

      {/* 主动消息时间选择（00:00–23:00 整点） */}
      <Modal
        visible={timeVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setTimeVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.pushTimeTitle')}</Text>
            <FlatList
              data={PUSH_HOURS}
              keyExtractor={(item) => item}
              renderItem={({ item }) => (
                <TouchableOpacity
                  style={[styles.langRow, item === (profile?.push_time || '09:00') && styles.langRowActive]}
                  onPress={() => onSelectPushTime(item)}
                >
                  <Text style={styles.langName}>
                    {t('profile.hourOption', { hour: item.slice(0, 2) })}
                  </Text>
                  {item === (profile?.push_time || '09:00') && <Text style={styles.langCheck}>✓</Text>}
                </TouchableOpacity>
              )}
            />
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setTimeVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 推送频率选择（daily / important / off，U3-a） */}
      <Modal
        visible={freqVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setFreqVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.pushFreqTitle')}</Text>
            {PUSH_FREQUENCIES.map((f) => {
              const active = f === (profile?.push_frequency || 'daily');
              return (
                <TouchableOpacity
                  key={f}
                  accessibilityRole="button"
                  style={[styles.langRow, active && styles.langRowActive]}
                  onPress={() => onSelectPushFrequency(f)}
                >
                  <View style={styles.styleOptionText}>
                    <Text style={styles.langName}>{t(`profile.pushFreqOption.${f}`)}</Text>
                    <Text style={styles.styleDesc}>{t(`profile.pushFreqHint.${f}`)}</Text>
                  </View>
                  {active && <Text style={styles.langCheck}>✓</Text>}
                </TouchableOpacity>
              );
            })}
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setFreqVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 免打扰起止（T5-02）：两排整点 chip，每点一次都成对 PATCH（只发一列在后端是
          「半开窗口」400 的语义，不是「改一端」）。modal 不关，方便连着调完两端。 */}
      <Modal
        visible={quietVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setQuietVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.quietWindowTitle')}</Text>
            <ScrollView style={styles.quietScroll}>
              <Text style={styles.quietGroupLabel}>{t('profile.quietStart')}</Text>
              <View style={styles.quietChipRow}>
                {PUSH_HOURS.map((h) => (
                  <TouchableOpacity
                    key={h}
                    testID={`quietStart-${h}`}
                    accessibilityRole="button"
                    style={[styles.quietChip, h === profile?.quiet_start && styles.quietChipActive]}
                    onPress={() => onSelectQuietMoment('start', h)}
                  >
                    <Text style={styles.quietChipText}>{h.slice(0, 2)}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <Text style={styles.quietGroupLabel}>{t('profile.quietEnd')}</Text>
              <View style={styles.quietChipRow}>
                {PUSH_HOURS.map((h) => (
                  <TouchableOpacity
                    key={h}
                    testID={`quietEnd-${h}`}
                    accessibilityRole="button"
                    style={[styles.quietChip, h === profile?.quiet_end && styles.quietChipActive]}
                    onPress={() => onSelectQuietMoment('end', h)}
                  >
                    <Text style={styles.quietChipText}>{h.slice(0, 2)}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <Text style={styles.styleDesc}>{t('profile.quietWindowHint')}</Text>
            </ScrollView>
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setQuietVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 对话风格选择（warm / rational / philosophical） */}
      <Modal
        visible={styleVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setStyleVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.chatStyle')}</Text>
            {CONVERSATION_STYLES.map((s) => {
              const active = s === (profile?.conversation_style || 'warm');
              return (
                <TouchableOpacity
                  key={s}
                  style={[styles.langRow, active && styles.langRowActive]}
                  onPress={() => onSelectStyle(s)}
                >
                  <View style={styles.styleOptionText}>
                    <Text style={styles.langName}>{t(`profile.style.${s}`)}</Text>
                    <Text style={styles.styleDesc}>{t(`profile.style.${s}Desc`)}</Text>
                  </View>
                  {active && <Text style={styles.langCheck}>✓</Text>}
                </TouchableOpacity>
              );
            })}
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setStyleVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

      {/* 主要框架选择（mbti / enneagram） */}
      <Modal
        visible={frameworkVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setFrameworkVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalCard}>
            <Text style={styles.modalTitle}>{t('profile.framework')}</Text>
            {PRIMARY_FRAMEWORKS.map((f) => {
              const active = f === (profile?.primary_framework || 'mbti');
              return (
                <TouchableOpacity
                  key={f}
                  style={[styles.langRow, active && styles.langRowActive]}
                  onPress={() => onSelectFramework(f)}
                >
                  <Text style={styles.langName}>{t(`profile.frameworkOption.${f}`)}</Text>
                  {active && <Text style={styles.langCheck}>✓</Text>}
                </TouchableOpacity>
              );
            })}
            <TouchableOpacity style={styles.cancelBtn} onPress={() => setFrameworkVisible(false)}>
              <Text style={styles.cancelText}>{t('common.done')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>
    </ScrollView>
  );
}

// ═══ 修改密码 Modal ═══
function ChangePasswordModal({ visible, onClose }: { visible: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const { logout } = useAuth();
  const [oldPwd, setOldPwd] = useState('');
  const [newPwd, setNewPwd] = useState('');
  const [confirmPwd, setConfirmPwd] = useState('');
  const [loading, setLoading] = useState(false);

  const reset = () => {
    setOldPwd('');
    setNewPwd('');
    setConfirmPwd('');
  };

  const onSubmit = async () => {
    if (!oldPwd || !newPwd) {
      Alert.alert(t('common.error'), t('auth.fillAllFields'));
      return;
    }
    if (newPwd !== confirmPwd) {
      Alert.alert(t('common.error'), t('auth.passwordMismatch'));
      return;
    }
    try {
      setLoading(true);
      await changePassword(oldPwd, newPwd);
      reset();
      onClose();
      // 改密后后端吊销全部 refresh，需重新登录
      Alert.alert(t('auth.passwordChangedTitle'), t('auth.passwordChangedMessage'), [
        { text: t('auth.login'), onPress: () => logout() },
      ]);
    } catch (e) {
      Alert.alert(t('common.error'), e instanceof ApiError ? e.message : t('errors.requestFailed'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={styles.modalOverlay}>
        <View style={styles.modalCard}>
          <Text style={styles.modalTitle}>{t('auth.changePassword')}</Text>
          <TextInput
            style={styles.modalInput}
            placeholder={t('auth.oldPassword')}
            placeholderTextColor={Colors.textTertiary}
            value={oldPwd}
            onChangeText={setOldPwd}
            secureTextEntry
            autoCapitalize="none"
            autoCorrect={false}
          />
          <TextInput
            style={styles.modalInput}
            placeholder={t('auth.passwordPlaceholder')}
            placeholderTextColor={Colors.textTertiary}
            value={newPwd}
            onChangeText={setNewPwd}
            secureTextEntry
            autoCapitalize="none"
            autoCorrect={false}
          />
          <TextInput
            style={styles.modalInput}
            placeholder={t('auth.confirmPassword')}
            placeholderTextColor={Colors.textTertiary}
            value={confirmPwd}
            onChangeText={setConfirmPwd}
            secureTextEntry
            autoCapitalize="none"
            autoCorrect={false}
          />
          <View style={styles.modalActions}>
            <TouchableOpacity style={styles.modalCancelBtn} onPress={() => { reset(); onClose(); }}>
              <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.modalConfirmBtn, loading && styles.primaryBtnDisabled]}
              disabled={loading}
              onPress={onSubmit}
            >
              <Text style={styles.modalConfirmText}>
                {loading ? t('common.loading') : t('common.done')}
              </Text>
            </TouchableOpacity>
          </View>
        </View>
      </View>
    </Modal>
  );
}

// ═══ 修改用户名 Modal ═══
function ChangeUsernameModal({
  visible, onClose, currentUsername, onUpdated,
}: {
  visible: boolean; onClose: () => void; currentUsername: string; onUpdated: () => void;
}) {
  const { t } = useTranslation();
  const [newName, setNewName] = useState('');
  const [loading, setLoading] = useState(false);

  const onSubmit = async () => {
    if (!newName.trim()) {
      Alert.alert(t('common.error'), t('auth.fillAllFields'));
      return;
    }
    try {
      setLoading(true);
      await updateUsername(newName.trim());
      setNewName('');
      onClose();
      onUpdated();
    } catch (e) {
      Alert.alert(t('common.error'), e instanceof ApiError ? e.message : t('errors.requestFailed'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <View style={styles.modalOverlay}>
        <View style={styles.modalCard}>
          <Text style={styles.modalTitle}>{t('auth.changeUsername')}</Text>
          <Text style={styles.modalHint}>
            {t('auth.currentUsername')}: {currentUsername || '-'}
          </Text>
          <TextInput
            style={styles.modalInput}
            placeholder={t('auth.newUsername')}
            placeholderTextColor={Colors.textTertiary}
            value={newName}
            onChangeText={setNewName}
            autoCapitalize="none"
            autoCorrect={false}
          />
          <View style={styles.modalActions}>
            <TouchableOpacity style={styles.modalCancelBtn} onPress={() => { setNewName(''); onClose(); }}>
              <Text style={styles.modalCancelText}>{t('common.cancel')}</Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.modalConfirmBtn, loading && styles.primaryBtnDisabled]}
              disabled={loading}
              onPress={onSubmit}
            >
              <Text style={styles.modalConfirmText}>
                {loading ? t('common.loading') : t('auth.save')}
              </Text>
            </TouchableOpacity>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: Colors.bgPrimary },
  content: { padding: Spacing.lg, paddingBottom: 80 },
  loading: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: Colors.bgPrimary },
  guestContainer: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: Colors.bgPrimary, padding: Spacing.xl },
  guestAvatar: { fontSize: 64, marginBottom: Spacing.lg },
  guestTitle: { fontSize: FontSize.h3, fontWeight: '700', color: Colors.textPrimary, marginBottom: Spacing.sm },
  guestDesc: { fontSize: FontSize.lg, color: Colors.textSecondary, textAlign: 'center', marginBottom: Spacing.xl, lineHeight: LineHeight.caption },
  primaryBtn: {
    backgroundColor: Colors.gold400, borderRadius: BorderRadius.pill,
    paddingVertical: 14, paddingHorizontal: 48, alignItems: 'center',
  },
  primaryBtnText: { fontSize: FontSize.xl, fontWeight: '700', color: '#050508' },
  primaryBtnDisabled: { opacity: 0.5 },
  profileHeader: { alignItems: 'center', paddingVertical: Spacing.xl },
  avatar: { fontSize: 48, marginBottom: Spacing.md },
  name: { fontSize: FontSize.h3, fontWeight: '700', color: Colors.textPrimary },
  type: { fontSize: FontSize.lg, color: Colors.textSecondary, marginTop: 4 },
  section: { marginBottom: Spacing.xl },
  sectionTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.textTertiary, marginBottom: Spacing.md },
  settingItem: {
    flexDirection: 'row', alignItems: 'center', gap: Spacing.md,
    paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: Colors.borderLight,
  },
  settingIcon: { fontSize: 18, width: 24 },
  settingLabel: { fontSize: FontSize.title, color: Colors.textPrimary, flex: 1 },
  settingValue: { fontSize: FontSize.xl, color: Colors.textSecondary, marginRight: 8 },
  settingValueSmall: {
    fontSize: FontSize.lg, color: Colors.textTertiary, marginRight: 8,
    // 四态文案比「已同意」长得多，且 15 语言长短不一：不给 flexShrink 会把箭头挤出屏
    flexShrink: 1, textAlign: 'right',
  },
  settingValueGreen: {
    fontSize: FontSize.lg, color: Colors.success, marginRight: 8,
    flexShrink: 1, textAlign: 'right',
  },
  settingItemDisabled: { opacity: 0.5 },
  analyticsHint: {
    fontSize: FontSize.md, color: Colors.textTertiary, lineHeight: LineHeight.caption,
    marginTop: Spacing.sm,
  },
  arrow: { fontSize: 20, color: Colors.textTertiary },
  proBadge: {
    fontSize: FontSize.sm, fontWeight: '700', color: Colors.gold400,
    backgroundColor: 'rgba(255,215,0,0.15)', paddingHorizontal: 6, paddingVertical: 2, borderRadius: 4,
  },
  complianceItem: {
    flexDirection: 'row', alignItems: 'flex-start', gap: Spacing.md,
    paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: Colors.borderLight,
  },
  complianceText: { fontSize: FontSize.lg, color: Colors.textSecondary, lineHeight: LineHeight.caption, flex: 1 },
  logoutBtn: { justifyContent: 'center', alignItems: 'center', paddingVertical: 14 },
  logoutText: { fontSize: FontSize.lg, color: Colors.textTertiary },
  dangerSection: {
    marginTop: Spacing.md, marginBottom: Spacing.md,
    borderRadius: BorderRadius.lg, borderWidth: 1, borderColor: Colors.borderError,
  },
  deleteBtn: { justifyContent: 'center', alignItems: 'center', paddingVertical: 14 },
  deleteText: { fontSize: FontSize.title, fontWeight: '600', color: Colors.error },
  deleteHint: {
    fontSize: FontSize.sm, color: Colors.textTertiary, textAlign: 'center',
    paddingHorizontal: Spacing.lg, paddingBottom: Spacing.md, lineHeight: LineHeight.caption,
  },
  aboutText: {
    fontSize: FontSize.title, color: Colors.textSecondary, lineHeight: 22, marginBottom: Spacing.md,
  },
  version: { textAlign: 'center', fontSize: FontSize.lg, color: Colors.textMuted, paddingVertical: 16 },
  modalOverlay: {
    flex: 1, backgroundColor: 'rgba(0,0,0,0.6)', justifyContent: 'center', padding: Spacing.lg,
  },
  modalCard: {
    backgroundColor: Colors.bgSecondary, borderRadius: BorderRadius.xl, padding: Spacing.lg,
    maxHeight: '70%',
  },
  modalTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.textPrimary, marginBottom: Spacing.md },
  modalHint: { fontSize: FontSize.md, color: Colors.textTertiary, marginBottom: Spacing.md },
  modalInput: {
    borderWidth: 1, borderColor: Colors.borderLight, borderRadius: BorderRadius.lg,
    paddingVertical: 12, paddingHorizontal: Spacing.md, marginBottom: Spacing.md,
    color: Colors.textPrimary, fontSize: FontSize.title,
  },
  modalActions: { flexDirection: 'row', gap: Spacing.md, marginTop: Spacing.sm },
  modalCancelBtn: {
    flex: 1, alignItems: 'center', paddingVertical: 12,
    borderWidth: 1, borderColor: Colors.borderLight, borderRadius: BorderRadius.lg,
  },
  modalCancelText: { fontSize: FontSize.title, color: Colors.textSecondary },
  modalConfirmBtn: {
    flex: 1, alignItems: 'center', paddingVertical: 12,
    backgroundColor: Colors.gold400, borderRadius: BorderRadius.lg,
  },
  modalConfirmText: { fontSize: FontSize.title, fontWeight: '700', color: '#050508' },
  langRow: {
    flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center',
    paddingVertical: 14, borderBottomWidth: 1, borderBottomColor: Colors.borderLight,
  },
  langRowActive: { backgroundColor: 'rgba(255,215,0,0.06)' },
  langName: { fontSize: FontSize.title, color: Colors.textPrimary },
  langCheck: { fontSize: FontSize.title, color: Colors.gold400 },
  styleOptionText: { flex: 1, marginRight: Spacing.md },
  styleDesc: { fontSize: FontSize.md, color: Colors.textTertiary, marginTop: 2 },
  // 免打扰起止（T5-02）：整点 chip 两排，用 ScrollView 兜小屏
  quietScroll: { maxHeight: 360 },
  quietGroupLabel: {
    fontSize: FontSize.sm, color: Colors.textTertiary, marginTop: Spacing.md,
  },
  quietChipRow: { flexDirection: 'row', flexWrap: 'wrap', marginTop: Spacing.xs },
  quietChip: {
    width: 52, paddingVertical: 8, marginVertical: 3, marginRight: 6, borderRadius: BorderRadius.md,
    borderWidth: 1, borderColor: Colors.borderLight, alignItems: 'center',
  },
  quietChipActive: { borderColor: Colors.gold400, backgroundColor: 'rgba(255,215,0,0.10)' },
  quietChipText: { fontSize: FontSize.md, color: Colors.textPrimary },
  cancelBtn: { alignItems: 'center', paddingVertical: 14, marginTop: Spacing.xs },
  cancelText: { fontSize: FontSize.title, color: Colors.gold400, fontWeight: '600' },
});
