/**
 * 成长首页 (P0-F06)。
 *
 * 按 UI 原型 screen-home 实现：
 * - 日期 + 问候
 * - Streak 条（🔥 天数 + 等级 + 聊天次数）
 * - Today's Reflection（情绪签到）
 * - Growth This Week（6 维度指标 + 迷你热力图）
 * - 本周 Insight
 * - 昨天记录延续
 * - 性格画像入口
 */
import React, { useEffect, useState, useRef } from 'react';
import {
  View, Text, StyleSheet, ScrollView, TouchableOpacity, ActivityIndicator, Alert, Animated, Share,
} from 'react-native';
import { useFocusEffect } from '@react-navigation/native';
import { Colors, Spacing, FontSize, LineHeight, BorderRadius } from '../theme/colors';
import {
  getGrowthDashboard, getMoodHistory, moodCheckin, getJourneyEvents,
  getOnThisDay, getCurriculumWeek, markCurriculumRead, getBedtimeToday, getShareLink, ApiError,
} from '../services/api';
import { trackFunnelOnce, trackFunnelShare } from '../services/funnel';
import { MOOD_ANALYSIS_EVENTS, showMoodAnalysisEntry } from '../services/moodAnalysis';
import { decideNextStep, readCompletedSteps, STAGE_TARGET, type NextStepStage } from '../services/nextStep';
import { track } from '../services/analytics';
import {
  ARCHIVE_TITLE_KEY, archiveCards, archiveShareMessage, pickThemeCard, showBedtimeCard, weekCells, weekSlot,
} from '../config/dailyCards';
import { isFirstReadUnseen, loadFirstReadCard } from '../services/firstRead';
import { settingsRepo } from '../services/db/settingsRepository';
import { moodCheckinRepo, type MoodCheckinRow } from '../services/db/moodCheckinRepository';
import { toLocalDate } from '../utils/datetime';
import { useAuth, useRequireAuth } from '../context/AuthContext';
import InsightBlurGate from '../components/InsightBlurGate';
import MoodAnalysisSheet from '../components/MoodAnalysisSheet';
import ShareManifest from '../components/ShareManifest';
import type {
  GrowthDashboard, MoodEmoji, OnThisDayCandidate, OnThisDayResponse, CurriculumWeekResponse,
} from '../types';
import { useTranslation } from 'react-i18next';
import { useResponsiveLayout, useHingePresentation } from '../theme/layout';

// 与后端 MOOD_MAP 严格一致（schemas.py: emoji 字段契约）
const MOOD_EMOJIS: MoodEmoji[] = ['😊', '😌', '😰', '😢', '😡', '😴'];

// 仪表盘本地缓存（SWR：先渲染 SQLite 缓存秒开首屏，后台刷新覆盖）
// 数据走本地 app_settings（Tier 2 AI 计算缓存），见 src/services/db/settingsRepository.ts
const DASHBOARD_CACHE_KEY = '@closenai/dashboard_cache';

// 与后端 ErrorCode.QUOTA_EXCEEDED 对齐（免费配额耗尽 → 引导付费）
const CODE_QUOTA_EXCEEDED = 40301;

/** 签到历史落库：服务端记录 → 本地 mood_checkins（同 id upsert 幂等）。 */
async function syncMoodHistory(): Promise<void> {
  try {
    const { checkins } = await getMoodHistory();
    await moodCheckinRepo.mergeRemoteHistory(checkins);
  } catch {
    // 同步失败不影响仪表盘主流程
  }
}

const HEAT_DAYS = 14;

/** 五格引导各自的文案键（`loop_done` 不渲染，所以不进这张表）。 */
const NEXT_STEP_COPY: Record<Exclude<NextStepStage, 'loop_done'>, string> = {
  checkin: 'home.nextStepCheckin',
  reflect: 'home.nextStepReflect',
  insight: 'home.nextStepInsight',
  action: 'home.nextStepAction',
  outcome: 'home.nextStepOutcome',
};

/** 落点取自 `STAGE_TARGET`（`services/nextStep.ts`）：下一步去哪只有一张表，不在屏里再抄一份。 */
function goNextStep(
  nav: { navigate: (name: string, params?: unknown) => void },
  stage: Exclude<NextStepStage, 'loop_done'>,
) {
  const target = STAGE_TARGET[stage];
  if ('screen' in target) nav.navigate(target.name, { screen: target.screen });
  else nav.navigate(target.name);
}

/** 最近 14 天热力图格子（今日在最右）：有签到显示 emoji，无签到显示暗格。 */
function buildHeatCells(checkins: MoodCheckinRow[]): { date: string; emoji: string | null }[] {
  const byDate = new Map(checkins.map((c) => [c.date, c.emoji]));
  const cells: { date: string; emoji: string | null }[] = [];
  const pad = (n: number) => String(n).padStart(2, '0');
  for (let i = HEAT_DAYS - 1; i >= 0; i--) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    const date = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    cells.push({ date, emoji: byDate.get(date) ?? null });
  }
  return cells;
}

export default function HomeScreen({ navigation }: { navigation: any }) {
  const { t } = useTranslation();
  // 栏数只看窗口宽度；铰链只调「被理解时刻」的暖光强度（expo-hinge 官方口径）
  const { isWide } = useResponsiveLayout();
  const { warmBoost } = useHingePresentation();
  const { isLoggedIn } = useAuth();
  const requireAuth = useRequireAuth();
  const [dashboard, setDashboard] = useState<GrowthDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [checkingIn, setCheckingIn] = useState(false);
  // 签到后的 AI 解读：屏内卡片承载（旧写法塞进 Alert，长文读不完）
  const [checkinNote, setCheckinNote] = useState<{ emoji: string; label: string; text: string } | null>(null);
  // 标记网络请求是否已完成，防止缓存 setDashboard 覆盖网络新数据（F8 竞态修复）
  const networkLoaded = useRef(false);
  // 连点守卫用 ref 而不是 checkingIn：setState 要等下一次渲染才生效，
  // 同一帧里的第二次点击读到的仍是旧值，会把同一天签到提交两遍（P2 #25）。
  const checkingInRef = useRef(false);
  // 本地签到热力图（Tier 1 用户原创，纯本地读秒开；网络同步后台覆盖）
  const [localCheckins, setLocalCheckins] = useState<MoodCheckinRow[]>([]);
  // KG-28 三层次情绪分析面板：入口只在服务端开关为真且今天已签到时出现
  const [analysisOpen, setAnalysisOpen] = useState(false);

  const refreshLocalCheckins = React.useCallback(() => {
    moodCheckinRepo
      .getRecentDays(14)
      .then(setLocalCheckins)
      .catch(() => {});
  }, []);

  const loadDashboard = React.useCallback(async () => {
    try {
      const data = await getGrowthDashboard();
      setDashboard(data);
      settingsRepo.setJson(DASHBOARD_CACHE_KEY, data).catch(() => {});
      // 签到历史同步进本地表（失败不影响仪表盘）；完成后刷新本地热力图
      syncMoodHistory().then(refreshLocalCheckins).catch(() => {});
    } catch (e) {
      console.warn('Failed to load dashboard:', e);
    } finally {
      networkLoaded.current = true;
      setLoading(false);
    }
  }, []);

  // 首屏：先读缓存立即渲染（无缓存则保持 loading，由聚焦时的网络请求兜底）
  // 竞态防护：若网络请求已先完成则跳过缓存写入，避免过期缓存覆盖新数据
  useEffect(() => {
    (async () => {
      try {
        const cached = await settingsRepo.getJson<GrowthDashboard>(DASHBOARD_CACHE_KEY);
        if (cached && !networkLoaded.current) {
          setDashboard(cached);
          setLoading(false);
        }
      } catch {
        // 缓存损坏忽略，走网络
      }
    })();
  }, []);

  // Tab 常驻不卸载：每次聚焦都拉最新数据（mount 时也会触发一次）
  // 游客态跳过请求（401 噪声），显示空仪表盘
  useFocusEffect(
    React.useCallback(() => {
      // 本地热力图每次聚焦刷新（纯 SQLite 读，秒级返回）
      refreshLocalCheckins();
      if (isLoggedIn) {
        loadDashboard();
      } else {
        setDashboard(null);
        setLoading(false);
      }
    }, [loadDashboard, refreshLocalCheckins, isLoggedIn])
  );

  // D0 初读卡入口（P1-B01）：卡已生成且未打开过时展示，打开后进 FirstReadCardScreen
  const [showFirstReadEntry, setShowFirstReadEntry] = useState(false);
  useFocusEffect(
    React.useCallback(() => {
      (async () => {
        const card = await loadFirstReadCard();
        setShowFirstReadEntry(!!card && (await isFirstReadUnseen()));
      })();
    }, [])
  );

  // 第一周剧本红点（P1-B02 · §5.19.3）：已投递未读的剧本事件 → App 内红点（除 D2 外不推送）
  const [journeyUnseen, setJourneyUnseen] = useState(0);
  useFocusEffect(
    React.useCallback(() => {
      if (!isLoggedIn) {
        setJourneyUnseen(0);
        return;
      }
      getJourneyEvents()
        .then((data) => setJourneyUnseen(data.unseen_count))
        .catch(() => setJourneyUnseen(0));
    }, [isLoggedIn])
  );

  // 首日价值路径（KG-25）：这一环跑到哪一格了。签到成功会把 today_mood 写进仪表盘，
  // 依赖里带上它，「今天还没签到」那一格在签完之后就自己翻篇，不用额外的刷新信号。
  const [nextStage, setNextStage] = useState<NextStepStage>('loop_done');
  const checkedInToday = !!dashboard?.today_mood;
  useEffect(() => {
    let alive = true;
    if (!isLoggedIn) {
      setNextStage('loop_done');
      return;
    }
    readCompletedSteps()
      .then((done) => {
        if (alive) setNextStage(decideNextStep({ checkedInToday, done }));
      })
      .catch(() => {
        // 判定读不到就当「这一环已跑通」：这条引导是加法，不许因为本地存储抖动而变成噪音
        if (alive) setNextStage('loop_done');
      });
    return () => { alive = false; };
  }, [isLoggedIn, checkedInToday]);

  // 首页每日卡三张（C4 记忆考古主位 / C2 本周主题次位 / C1 睡前复盘晚间兜底）
  // 考古卡是用户自己的历史原话、零 LLM（share_service.on_this_day），不挂同意门；
  // 主题卡与复盘两条挂 require_ai_consent：未同意 → 403/40303，首页只把卡收起来继续走
  // （同意弹窗归 AI 入口屏 ReflectScreen，不在首页拦人）。
  // 请求各自独立：一条失败不牵连另两条出卡。
  const [archive, setArchive] = useState<OnThisDayResponse | null>(null);
  // 折叠态只端第一条候选，展开后才列满并逐条给分享出口
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [week, setWeek] = useState<CurriculumWeekResponse | null>(null);
  const [bedtimeDone, setBedtimeDone] = useState(false);
  // 晚间窗口判定用设备本地时刻，每次聚焦重取：跨午夜后窗口自然结束（复盘归为昨日）
  const [minutesOfDay, setMinutesOfDay] = useState(0);
  // 分享进行中的候选 id（取深链是一次网络请求，无反馈时用户会连点）
  const [sharingId, setSharingId] = useState<string | null>(null);

  useFocusEffect(
    React.useCallback(() => {
      if (!isLoggedIn) {
        setArchive(null);
        setWeek(null);
        setBedtimeDone(false);
        return;
      }
      const now = new Date();
      setMinutesOfDay(now.getHours() * 60 + now.getMinutes());
      getOnThisDay()
        .then((data) => {
          setArchive(data);
          setArchiveOpen(false);
        })
        .catch(() => setArchive(null));
      getCurriculumWeek()
        .then(setWeek)
        .catch(() => setWeek(null));
      getBedtimeToday()
        .then((data) => setBedtimeDone(data.completed))
        .catch(() => setBedtimeDone(false));
    }, [isLoggedIn])
  );

  const visibleCards = archiveCards(archive?.candidates ?? []);
  const themeCard = week ? pickThemeCard(week.days) : null;
  const bedtimeCardVisible = showBedtimeCard(minutesOfDay, bedtimeDone);

  // 短失败的单一出口：长文一律屏内卡片，Alert 只留这一处 + 配额引导（trustPresentation 盯计数）。
  const showError = (msg: string) => Alert.alert(t('common.error'), msg);

  /** 考古卡分享：原话 + 带本人推荐码的深链（PDF 出口缺原生依赖，见 tasks.md 勘误）。 */
  const onArchiveShare = async (candidate: OnThisDayCandidate) => {
    if (sharingId) return; // 防连点：并发请求会白取一个推荐码
    try {
      setSharingId(candidate.memory_id);
      // 深链只在真要分享时取（后端首次调用才惰性生成 referral_code）
      const { link } = await getShareLink();
      trackFunnelShare('share_tapped', 'memory');
      const res = await Share.share({ message: archiveShareMessage(candidate.content, link) });
      if (res.action === Share.sharedAction) trackFunnelShare('share_completed', 'memory');
    } catch (e) {
      showError(e instanceof ApiError ? e.message : t('home.archiveShareFailed'));
    } finally {
      setSharingId(null);
    }
  };

  /** 主题卡：先记已读（消费当周未读），再进对话——点击的语义就是「今天聊这个」。 */
  const onThemePress = async (eventId: string) => {
    track('curriculum_card_opened', { feature: 'curriculum', action: 'open' });
    try {
      await markCurriculumRead(eventId);
      setWeek((prev) =>
        prev
          ? {
              ...prev,
              days: prev.days.map((d) => (d.id === eventId ? { ...d, read: true } : d)),
              unread_count: Math.max(0, prev.unread_count - 1),
            }
          : prev
      );
    } catch {
      // 已读标记失败不拦跳转：下次仍会看到这张卡，比进不去对话好
    }
    navigation.navigate('Tabs', { screen: 'Reflect' });
  };

  // F2 · PRD §5.20 揭幕动画：首次发现 is_pro=true 时的一次性庆祝遮罩
  // （本地标记只打一次，之后不再打扰；闪烁感来自淡入→停留→淡出，全程不可交互）
  const REVEAL_FLAG_KEY = '@closenai/pro_reveal_celebrated';
  const [revealUnlocked, setRevealUnlocked] = useState(false);
  const revealAnim = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (dashboard?.is_pro !== true) return;
    let cancelled = false;
    let hideTimer: ReturnType<typeof setTimeout> | undefined;
    (async () => {
      try {
        const celebrated = await settingsRepo.get(REVEAL_FLAG_KEY);
        if (celebrated || cancelled) return;
        await settingsRepo.set(REVEAL_FLAG_KEY, '1');
        if (cancelled) return;
        setRevealUnlocked(true);
        Animated.timing(revealAnim, { toValue: 1, duration: 400, useNativeDriver: true }).start();
        hideTimer = setTimeout(() => {
          Animated.timing(revealAnim, { toValue: 0, duration: 600, useNativeDriver: true }).start(
            () => {
              if (!cancelled) setRevealUnlocked(false);
            },
          );
        }, 2200);
      } catch {
        // 本地存储失败：跳过庆祝，不影响主流程
      }
    })();
    return () => {
      cancelled = true;
      if (hideTimer) clearTimeout(hideTimer);
    };
  }, [dashboard?.is_pro, revealAnim]);

  const onMoodPress = async (emoji: MoodEmoji) => {
    if (!requireAuth()) return; // 游客拦截 → 跳 AuthScreen
    if (checkingInRef.current || dashboard?.today_mood) return; // 已签到或请求中则忽略
    checkingInRef.current = true;
    try {
      setCheckingIn(true);
      const res = await moodCheckin(emoji);
      // 漏斗第三段：PRD 的 D1 节点。客户端拿不到注册日（UserProfile 无 created_at，
      // types/index.ts:342-358），所以口径取「本设备首次签到成功」，由门闸保证只报一次。
      void trackFunnelOnce('first_checkin');
      // 本地立即更新：标记今日已签到 + 刷新 streak
      setDashboard((prev) =>
        prev
          ? { ...prev, today_mood: res.mood_emoji, streak_count: res.streak_updated }
          : prev,
      );
      // 本地签到记录落库（Tier 1 用户原创；热力图离线可用）。
      // 走 merge 而不是整行覆盖：Home 没有备注输入框，不能把用户当天在
      // Reflect 写下的 note / 历史强度用 null / 0.5 抹掉。
      moodCheckinRepo
        .mergeRemoteCheckin(res)
        .then(refreshLocalCheckins)
        .catch(() => {});
      if (res.ai_interpretation) {
        // 长文不进 Alert：系统弹窗会截断、无法滚动，用户读不到半句解读。
        // 改为屏内卡片，签到后就留在本页慢慢看。
        setCheckinNote({
          emoji: res.mood_emoji,
          label: res.mood_label,
          text: res.deep_interpretation
            ? `${res.ai_interpretation}\n\n${res.deep_interpretation}`
            : res.ai_interpretation,
        });
      }
    } catch (e) {
      // 配额耗尽（40301）：引导付费，与 ReflectScreen 行为一致
      if (e instanceof ApiError && e.code === CODE_QUOTA_EXCEEDED) {
        Alert.alert(
          t('reflect.quotaTitle'),
          t('reflect.quotaMessage'),
          [
            { text: t('common.cancel'), style: 'cancel' },
            { text: t('reflect.quotaUpgrade'), onPress: () => navigation.navigate('Paywall') },
          ],
        );
        return;
      }
      const msg = e instanceof ApiError ? e.message : t('errors.checkinFailed');
      showError(msg);
    } finally {
      checkingInRef.current = false;
      setCheckingIn(false);
    }
  };

  if (loading) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={Colors.gold400} />
      </View>
    );
  }

  return (
    <>
      <ScrollView
        style={styles.container}
        contentContainerStyle={[styles.content, isWide && styles.contentWide]}
      >
        {/* 左栏：情绪落点（回忆 / 主题旅程 / 签到）。窄屏时两栏塌成单列，顺序不变。 */}
        <View style={isWide ? styles.wideColumn : styles.narrowColumn}>
      {/* 日期 + 问候 */}
      <View style={styles.header}>
        <Text style={styles.date}>{dashboard?.date || '...'}</Text>
        <Text style={styles.greeting}>{dashboard?.greeting || t('home.greeting')}</Text>
      </View>

      {/* 记忆考古 · 首页每日主位（C4 / §10.1 ①「N 年前的今天，你在想什么」）
          内容全是用户自己的历史原话，零 LLM；周年判定取服务端 years_ago，前端不自算日期 */}
      {visibleCards.length > 0 && (
        <View style={[styles.dailyCard, warmBoost && styles.dailyCardWarm]}>
          <View style={styles.dailyCardHeader}>
            <Text style={styles.dailyCardKicker}>
              🕰️ {t(ARCHIVE_TITLE_KEY, {
                count: visibleCards[0].years_ago,
                years: visibleCards[0].years_ago,
              })}
            </Text>
            <Text style={styles.dailyCardTag}>{t('home.archiveTag')}</Text>
          </View>
          {(archiveOpen ? visibleCards : visibleCards.slice(0, 1)).map((c) => (
            <View key={c.memory_id} style={styles.archiveQuoteBox}>
              <Text style={styles.archiveQuote}>{c.content}</Text>
              {/* 日期不可知就不写日期：不拿「今天」或年份差反推一个看起来像的落库日 */}
              {!!c.created_at && (
                <Text style={styles.archiveSource}>
                  —— {toLocalDate(c.created_at)} · {t('home.archiveSourceSuffix')}
                </Text>
              )}
              {archiveOpen && (
                <>
                  <ShareManifest
                    items={[t('home.archiveManifestQuote'), t('share.manifestLink')]}
                  />
                  <TouchableOpacity
                    style={styles.archiveShareBtn}
                    disabled={sharingId === c.memory_id}
                    onPress={() => onArchiveShare(c)}
                    accessibilityRole="button"
                  >
                    <Text style={styles.archiveShareText}>
                      {sharingId === c.memory_id ? t('common.saving') : t('home.archiveShare')}
                    </Text>
                  </TouchableOpacity>
                  {/* 回忆卡（§10.1 ① 行动方案「日期大字＋当年原文＋情绪色环＋水印」）：
                      带 memory_id 进分享屏的第四模板，情绪数据来自候选自带的 mood */}
                  <TouchableOpacity
                    style={styles.archiveRecallBtn}
                    onPress={() => {
                      track('memory_card_opened', { feature: 'memory', action: 'open' });
                      navigation.navigate('ShareCard', { variant: 'memory', memory_id: c.memory_id });
                    }}
                    accessibilityRole="button"
                  >
                    <Text style={styles.archiveRecallText}>{t('home.archiveRecallCard')}</Text>
                  </TouchableOpacity>
                </>
              )}
            </View>
          ))}
          <TouchableOpacity
            onPress={() => setArchiveOpen((v) => !v)}
            accessibilityRole="button"
            accessibilityState={{ expanded: archiveOpen }}
          >
            <Text style={styles.archiveToggle}>
              {archiveOpen
                ? t('home.archiveCollapse')
                : t('home.archiveMore', { n: Math.max(0, visibleCards.length - 1) })}
            </Text>
          </TouchableOpacity>
        </View>
      )}

      {/* 本周主题旅程 · 首页次位（C2 / §5.17）：服务端周日预生成，断网与零输入也有内容 */}
      {!!themeCard && (
        <TouchableOpacity
          style={styles.dailyCard}
          onPress={() => onThemePress(themeCard.id)}
          accessibilityRole="button"
        >
          <View style={styles.dailyCardHeader}>
            <Text style={styles.dailyCardKicker}>
              🗺️ {t('home.themeTitle')} ·{' '}
              {t('home.themeDay', { n: weekSlot(themeCard.day_no) + 1 })}
            </Text>
            <View style={styles.themeTagRow}>
              {(week?.unread_count ?? 0) > 0 && (
                <View style={styles.badge}>
                  <Text style={styles.badgeText}>{week?.unread_count}</Text>
                </View>
              )}
              <Text style={styles.dailyCardTag}>{t('home.themeTag')}</Text>
            </View>
          </View>
          {!!themeCard.title && <Text style={styles.themeTitle}>「{themeCard.title}」</Text>}
          {!!themeCard.assertion && (
            <Text style={styles.themeAssertion}>{themeCard.assertion}</Text>
          )}
          <View style={styles.weekProgressRow}>
            {weekCells(week?.days ?? []).map((cell, i) => (
              <View
                key={i}
                style={[
                  styles.weekCell,
                  cell === 'read' && styles.weekCellRead,
                  cell === 'unread' && styles.weekCellUnread,
                ]}
              />
            ))}
            <Text style={styles.weekProgressHint}>{t('home.themeHint')}</Text>
          </View>
        </TouchableOpacity>
      )}

      {/* 睡前复盘 · 晚间兜底卡（C1 / §5.16 S1）：UI 原型「未授权推送则显示为首页顶部卡片」
          已完成即整卡消失——晚间重复打扰的闸门就是完成态本身 */}
      {bedtimeCardVisible && (
        <TouchableOpacity
          style={styles.dailyCard}
          onPress={() => {
            track('bedtime_card_opened', { feature: 'bedtime', action: 'open' });
            navigation.navigate('BedtimeReview');
          }}
          accessibilityRole="button"
        >
          <View style={styles.dailyCardHeader}>
            <Text style={styles.dailyCardKicker}>🌙 {t('bedtime.title')}</Text>
            <Text style={styles.dailyCardTag}>{t('bedtime.windowTag')}</Text>
          </View>
          <Text style={styles.bedtimeHint}>{t('bedtime.homeEntry')}</Text>
        </TouchableOpacity>
      )}

      {/* D0 性格初读卡入口（P1-B01：初读卡 → 首条记录，死亡谷漏斗第一环） */}
      {showFirstReadEntry && (
        <TouchableOpacity
          style={styles.firstReadEntry}
          onPress={() => navigation.navigate('FirstReadCard')}
        >
          <View style={styles.firstReadTextBlock}>
            <Text style={styles.firstReadTitle}>🌱 {t('firstRead.homeEntryTitle')}</Text>
            <Text style={styles.firstReadHint}>{t('firstRead.homeEntry')}</Text>
          </View>
          <Text style={styles.detailArrow}>→</Text>
        </TouchableOpacity>
      )}

      {/* 第一周剧本红点（P1-B02：D0–D7 已投递未读 → App 内提示，不额外推送） */}
      {journeyUnseen > 0 && (
        <TouchableOpacity
          style={styles.firstReadEntry}
          onPress={() => navigation.navigate('Week1Report')}
        >
          <View style={styles.firstReadTextBlock}>
            <Text style={styles.firstReadTitle}>📋 {t('journey.homeEntryTitle')}</Text>
            <Text style={styles.firstReadHint}>{t('journey.homeEntry')}</Text>
          </View>
          <View style={styles.badge}>
            <Text style={styles.badgeText}>{journeyUnseen}</Text>
          </View>
          <Text style={styles.detailArrow}>→</Text>
        </TouchableOpacity>
      )}

      {/* 首日价值路径的下一步引导（KG-25）：只挂「这一环还没跑通」的那一格。
          判据与漏斗的一次性门闸同键（services/nextStep.ts），所以引导说的下一步
          和分析里数到的下一步不会是两件事。`loop_done` 整卡消失，老用户首页不许长出常驻任务条。 */}
      {nextStage !== 'loop_done' && (
        <TouchableOpacity
          style={styles.firstReadEntry}
          onPress={() => {
            if (!requireAuth()) return;
            track('next_step_tapped', { feature: 'next_step', action: 'tap', section: nextStage });
            goNextStep(navigation, nextStage);
          }}
          accessibilityRole="button"
        >
          <View style={styles.firstReadTextBlock}>
            <Text style={styles.firstReadTitle}>🧭 {t('home.nextStepTitle')}</Text>
            <Text style={styles.firstReadHint}>{t(NEXT_STEP_COPY[nextStage])}</Text>
          </View>
          <Text style={styles.detailArrow}>{t('home.nextStepCta')} →</Text>
        </TouchableOpacity>
      )}

      {/* Streak + 等级（关系进度入口：点击进关系时间线 P0-F04，游客守卫） */}
      <TouchableOpacity
        style={styles.streakBar}
        onPress={() => { if (requireAuth()) navigation.navigate('RelationshipTimeline'); }}
      >
        <View style={styles.streakItem}>
          <Text style={styles.streakIcon}>🔥</Text>
          <Text style={styles.streakNum}>{dashboard?.streak_count || 0}</Text>
          <Text style={styles.streakLabel}>{t('common.days')}</Text>
        </View>
        <View style={styles.divider} />
        <View style={styles.streakItem}>
          <Text style={styles.levelLabel}>{dashboard?.relationship_level || ''}</Text>
          <View style={styles.progressBar}>
            <View style={[styles.progressFill, { width: `${(dashboard?.level_progress || 0) * 100}%` }]} />
          </View>
        </View>
        <View style={styles.divider} />
        <Text style={styles.chatCount}>💬 {dashboard?.chat_count || 0} {t('common.times')}</Text>
        {/* Streak 冻结券（PRD P0-F05：断签日自动消耗 1 张保住连续记录） */}
        {(dashboard?.streak_freeze_count ?? 0) > 0 && (
          <>
            <View style={styles.divider} />
            <Text style={styles.freezeCount}>
              🧊 {dashboard?.streak_freeze_count} {t('home.streakFreeze')}
            </Text>
          </>
        )}
      </TouchableOpacity>

      {/* 里程碑徽章（PRD P0-F05：连续 7/30/100/365 天） */}
      {!!dashboard?.milestones?.length && (
        <View style={styles.milestoneRow}>
          {dashboard.milestones.map((m) => (
            <View key={m.milestone_type} style={[styles.milestoneItem, !m.achieved && styles.milestoneLocked]}>
              <Text style={styles.milestoneIcon}>{m.achieved ? '🏅' : '🔒'}</Text>
              <Text style={[styles.milestoneDays, m.achieved && styles.milestoneDaysAchieved]}>
                {t('home.milestoneStreak', { days: m.days, count: m.days })}
              </Text>
            </View>
          ))}
        </View>
      )}

      {/* Today's Reflection */}
      <View style={styles.card}>
        <View style={styles.cardHeader}>
          <Text style={styles.cardTitle}>✓ {t('home.todayReflection')}</Text>
          {dashboard?.today_mood && (
            <Text style={styles.doneTag}>✓ {t('common.done')}</Text>
          )}
        </View>
        <Text style={styles.cardSubtitle}>{t('home.todayReflectionSubtitle')}</Text>
        <View style={styles.moodRow}>
          {MOOD_EMOJIS.map((emoji) => {
            const selected = dashboard?.today_mood === emoji;
            const disabled = checkingIn || !!dashboard?.today_mood;
            return (
              <TouchableOpacity
                key={emoji}
                style={[styles.moodBtn, selected && styles.moodBtnSelected]}
                disabled={disabled}
                onPress={() => onMoodPress(emoji)}
              >
                <Text style={[styles.moodEmoji, disabled && !selected && styles.moodEmojiDim]}>
                  {emoji}
                </Text>
              </TouchableOpacity>
            );
          })}
        </View>

        {/* 最近 14 天签到热力图（本地 SQLite 读，离线秒开） */}
        {localCheckins.length > 0 && (
          <View style={styles.heatRow}>
            {buildHeatCells(localCheckins).map((cell) => (
              <View
                key={cell.date}
                style={[styles.heatCell, !cell.emoji && styles.heatCellEmpty]}
              >
                {!!cell.emoji && <Text style={styles.heatEmoji}>{cell.emoji}</Text>}
              </View>
            ))}
          </View>
        )}

        {checkinNote && (
          <View style={styles.checkinNote}>
            <View style={styles.checkinNoteHeader}>
              <Text style={styles.checkinNoteTitle}>
                {checkinNote.emoji} {checkinNote.label}
              </Text>
              <TouchableOpacity onPress={() => setCheckinNote(null)}>
                <Text style={styles.checkinNoteClose}>{t('common.close')}</Text>
              </TouchableOpacity>
            </View>
            <Text style={styles.checkinNoteBody}>{checkinNote.text}</Text>
          </View>
        )}

        {/* KG-28 三层次情绪分析入口。
            两个条件缺一不可：features 快照为真（开关关着时端点直接 40402，入口在就是骗人），
            且今天已签到（分析的证据池以当天签到为锚，没签到点了只会拿到 40402）。
            `showMoodAnalysisEntry` 用 `=== true` 判，升级前落盘的旧缓存没有 features 字段 ⇒ 不显示。 */}
        {showMoodAnalysisEntry(dashboard?.features) && !!dashboard?.today_mood && (
          <TouchableOpacity
            style={styles.analysisEntry}
            onPress={() => {
              // 入口点击只带 feature/action 两个白名单键：此刻还没有深度可选，
              // 把 depth 塞进去会伪造一次「用户选了 light」。
              track(MOOD_ANALYSIS_EVENTS.entry, { feature: 'mood_analysis', action: 'open' });
              setAnalysisOpen(true);
            }}
            accessibilityRole="button"
          >
            <View style={styles.analysisEntryHead}>
              <Text style={styles.analysisEntryTitle}>🔍 {t('moodAnalysis.entry')}</Text>
              <Text style={styles.arrow}>→</Text>
            </View>
            <Text style={styles.analysisEntryDesc}>{t('moodAnalysis.entryDesc')}</Text>
          </TouchableOpacity>
        )}
      </View>
        </View>

        {/* 右栏：工具区（指标 / 洞察 / 记录延续 / 画像）。宽屏与情绪卡分区，不铺满拉伸。 */}
        <View style={isWide ? styles.wideColumn : styles.narrowColumn}>
      {/* Growth This Week（点击进入高级洞察页 P1-F03） */}
      <TouchableOpacity style={styles.card} onPress={() => navigation.navigate('Insights')}>
        <View style={styles.cardHeader}>
          <Text style={styles.cardTitlePurple}>📈 {t('home.growthThisWeek')}</Text>
          <Text style={styles.detailArrow}>{t('home.details')} →</Text>
        </View>
        {/* 指标 + 迷你热力图是「理解的呈现」（§5.20）：免费模糊 + 解锁角标（点击进 Paywall）；
            聚合最小洞察（weekly_insight 卡）保留在闸门外，锁呈现不锁原始数据 */}
        <InsightBlurGate
          locked={!dashboard?.is_pro}
          onPressUnlock={() => navigation.navigate('Paywall')}
        >
          <View style={styles.metricsRow}>
            {dashboard?.growth_metrics && ([
              ['😌', t('home.emotion'), dashboard.growth_metrics.emotion_change],
              ['💛', t('home.social'), dashboard.growth_metrics.social_change],
              ['💪', t('home.confidence'), dashboard.growth_metrics.confidence_change],
              ['⚡', t('home.stress'), dashboard.growth_metrics.stress_change],
              ['🔍', t('home.curiosity'), dashboard.growth_metrics.curiosity_change],
              ['🎯', t('home.goals'), dashboard.growth_metrics.goals_change],
            ] as [string, string, string | number][]).map(([emoji, name, value]) => {
              const isPositive = typeof value === 'number' ? value > 0 : value === '↑';
              const isNegative = typeof value === 'number' ? value < 0 : value === '↓';
              const color = isPositive ? Colors.success : isNegative ? Colors.error : Colors.warning;
              const arrow = isPositive ? '↑' : isNegative ? '↓' : '→';
              const displayValue = typeof value === 'number' ? `${Math.abs(value)}%` : '';
              return (
                <View key={name} style={styles.metricItem}>
                  <Text style={styles.metricEmoji}>{emoji}</Text>
                  <Text style={styles.metricName}>{name}</Text>
                  <Text style={[styles.metricValue, { color }]}>
                    {arrow}{displayValue}
                  </Text>
                </View>
              );
            })}
          </View>
          {/* 迷你热力图 */}
          <View style={styles.miniTimeline}>
            {(dashboard?.mood_timeline || []).map((color, i) => (
              <View key={i} style={[styles.timelineDot, { backgroundColor: color }]} />
            ))}
          </View>
        </InsightBlurGate>
        <Text style={styles.timelineHint}>
          {t('common.days')} {dashboard?.streak_count || 0} · {t('home.timelineHint')} →
        </Text>
      </TouchableOpacity>

      {/* 本周 Insight（点击进入高级洞察页；等级徽章由洞察页展示真实 level） */}
      {dashboard?.weekly_insight && (
        <TouchableOpacity style={styles.card} onPress={() => navigation.navigate('Insights')}>
          <View style={styles.cardHeader}>
            <Text style={styles.cardTitlePurple}>📈 {t('home.weeklyInsight')}</Text>
            <Text style={styles.detailArrow}>{t('home.details')} →</Text>
          </View>
          <Text style={styles.insightText}>{dashboard.weekly_insight}</Text>
        </TouchableOpacity>
      )}

      {/* 昨天记录延续（点开直达复盘 Tab，箭头不是装饰） */}
      {dashboard?.yesterday_record && (
        <TouchableOpacity
          style={styles.yesterdayCard}
          onPress={() => navigation.navigate('Tabs', { screen: 'Reflect' })}
        >
          <Text style={styles.yesterdayText}>{dashboard.yesterday_record}</Text>
          <Text style={styles.arrow}>→</Text>
        </TouchableOpacity>
      )}

      {/* 性格画像入口 */}
      <TouchableOpacity
        style={styles.card}
        onPress={() => navigation.navigate('Personality')}
      >
        <View style={styles.cardHeader}>
          <Text style={styles.profileTitle}>🧬 {t('home.personality')}</Text>
          <Text style={styles.arrow}>→</Text>
        </View>
        <Text style={styles.profileDesc}>
          {dashboard?.mbti_type || '—'} · {t('home.personalityDesc')}
        </Text>
      </TouchableOpacity>
        </View>
      </ScrollView>

      {/* F2 · PRD §5.20 揭幕动画：一次性庆祝遮罩（淡入→停留→淡出，不可交互） */}
      {revealUnlocked && (
        <Animated.View style={[styles.revealOverlay, { opacity: revealAnim }]} pointerEvents="none">
          <Text style={styles.revealEmoji}>✨</Text>
          <Text style={styles.revealText}>{t('home.revealUnlocked')}</Text>
        </Animated.View>
      )}

      {/* KG-28：40303（未同意 AI）这一格面板里不套第二层 Modal，交回本页去 Profile Tab 办 */}
      <MoodAnalysisSheet
        visible={analysisOpen}
        onClose={() => setAnalysisOpen(false)}
        onOpenSettings={() => {
          setAnalysisOpen(false);
          navigation.navigate('Tabs', { screen: 'Profile' });
        }}
        onOpenMemories={() => {
          setAnalysisOpen(false);
          navigation.navigate('Memories');
        }}
      />
    </>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: Colors.bgPrimary },
  content: { padding: Spacing.lg, paddingBottom: 80 },
  // Duo 展开 / 宽窗口：单 ScrollView 内两栏并排，滚动位置与状态共用，折叠时不丢
  contentWide: { flexDirection: 'row', alignItems: 'flex-start', gap: Spacing.lg },
  narrowColumn: { width: '100%' },
  wideColumn: { flex: 1, minWidth: 0 },
  loading: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: Colors.bgPrimary },
  // F2 揭幕动画遮罩：盖住整屏，深色底 + 金色文案（与 Splash/主题同色系）
  revealOverlay: {
    ...StyleSheet.absoluteFill,
    alignItems: 'center', justifyContent: 'center',
    backgroundColor: 'rgba(5,5,8,0.92)',
  },
  revealEmoji: { fontSize: 48, marginBottom: Spacing.md },
  revealText: { fontSize: FontSize.xl, fontWeight: '700', color: Colors.gold400 },
  header: { marginBottom: Spacing.md },
  date: { fontSize: FontSize.md, color: Colors.textTertiary },
  greeting: { fontSize: FontSize.h3, fontWeight: '700', color: Colors.gold400, marginTop: Spacing.xs },
  firstReadEntry: {
    flexDirection: 'row', alignItems: 'center', gap: Spacing.md,
    padding: Spacing.md, backgroundColor: 'rgba(255,215,0,0.06)',
    borderWidth: 1, borderColor: 'rgba(255,215,0,0.18)', borderRadius: BorderRadius.lg,
    marginBottom: Spacing.md,
  },
  firstReadTextBlock: { flex: 1 },
  firstReadTitle: { fontSize: FontSize.md, fontWeight: '700', color: Colors.gold400 },
  firstReadHint: { fontSize: FontSize.sm, color: Colors.textTertiary, marginTop: 2 },
  // 首页每日卡三张（C4 主位 / C2 次位 / C1 晚间兜底）：紫色系与「理解的呈现」同色，
  // 与金色系的里程碑、用户自产入口区分开（UI 原型 screen-home 同款配色）
  dailyCard: {
    backgroundColor: 'rgba(99,102,241,0.06)', borderWidth: 1, borderColor: 'rgba(99,102,241,0.15)',
    borderRadius: BorderRadius.xl, padding: Spacing.md, marginBottom: Spacing.md,
  },
  // 完全展开时回忆卡才加暖边：hinge 只调温度，不决定栏数与内容
  dailyCardWarm: {
    borderColor: Colors.borderWarm,
    shadowColor: Colors.warm400,
    shadowOpacity: 0.18,
    shadowRadius: 24,
    elevation: 6,
  },
  dailyCardHeader: {
    flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center',
    gap: Spacing.sm, marginBottom: Spacing.sm,
  },
  dailyCardKicker: {
    flexShrink: 1, fontSize: FontSize.xl, fontWeight: '600', color: '#A78BFA',
    lineHeight: LineHeight.small,
  },
  dailyCardTag: { fontSize: FontSize.sm, color: Colors.textTertiary },
  archiveQuoteBox: {
    backgroundColor: 'rgba(255,255,255,0.04)', borderLeftWidth: 3,
    borderLeftColor: 'rgba(165,180,252,0.5)', borderRadius: BorderRadius.sm,
    padding: Spacing.md, marginTop: Spacing.sm,
  },
  archiveQuote: { fontSize: FontSize.lg, color: Colors.textSecondary, lineHeight: LineHeight.caption },
  archiveSource: {
    fontSize: FontSize.sm, color: Colors.textTertiary, marginTop: 6, lineHeight: LineHeight.caption,
  },
  archiveShareBtn: {
    marginTop: Spacing.sm, alignSelf: 'flex-start', paddingVertical: 6, paddingHorizontal: 10,
    borderRadius: BorderRadius.sm, borderWidth: 1, borderColor: 'rgba(167,139,250,0.35)',
  },
  archiveShareText: { fontSize: FontSize.md, color: '#A78BFA' },
  archiveRecallBtn: {
    marginTop: Spacing.sm, alignSelf: 'flex-start', paddingVertical: 6, paddingHorizontal: 10,
    borderRadius: BorderRadius.sm, borderWidth: 1, borderColor: Colors.borderGold,
  },
  archiveRecallText: { fontSize: FontSize.md, color: Colors.gold400 },
  archiveToggle: { marginTop: Spacing.sm, fontSize: FontSize.md, color: Colors.textTertiary },
  themeTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.textPrimary },
  themeAssertion: {
    fontSize: FontSize.lg, color: Colors.textSecondary, marginTop: 6, lineHeight: LineHeight.caption,
  },
  themeTagRow: { flexDirection: 'row', alignItems: 'center', gap: Spacing.sm },
  weekProgressRow: { flexDirection: 'row', alignItems: 'center', gap: 5, marginTop: Spacing.md },
  weekCell: { width: 18, height: 5, borderRadius: 3, backgroundColor: 'rgba(255,255,255,0.12)' },
  weekCellRead: { backgroundColor: 'rgba(167,139,250,0.8)' },
  weekCellUnread: { backgroundColor: Colors.gold400 },
  weekProgressHint: {
    flexShrink: 1, fontSize: FontSize.xs, color: Colors.textTertiary, marginLeft: 4,
    lineHeight: LineHeight.caption,
  },
  bedtimeHint: { fontSize: FontSize.lg, color: Colors.textSecondary, lineHeight: LineHeight.caption },
  streakBar: {
    flexDirection: 'row', alignItems: 'center', gap: Spacing.md,
    padding: 10, backgroundColor: 'rgba(255,215,0,0.04)',
    borderWidth: 1, borderColor: 'rgba(255,215,0,0.1)', borderRadius: BorderRadius.lg,
    marginBottom: Spacing.md,
  },
  streakItem: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  streakIcon: { fontSize: 16 },
  streakNum: { fontSize: 16, fontWeight: '700', color: Colors.gold400 },
  streakLabel: { fontSize: FontSize.sm, color: Colors.textTertiary },
  levelLabel: { fontSize: FontSize.sm, color: Colors.textSecondary },
  progressBar: {
    width: 40, height: 4, backgroundColor: 'rgba(255,255,255,0.1)',
    borderRadius: 2, overflow: 'hidden', marginLeft: 4,
  },
  progressFill: { height: '100%', backgroundColor: Colors.gold400, borderRadius: 2 },
  divider: { width: 1, height: 16, backgroundColor: 'rgba(255,255,255,0.1)' },
  chatCount: { fontSize: FontSize.sm, color: Colors.textTertiary },
  freezeCount: { fontSize: FontSize.sm, color: Colors.textTertiary },
  milestoneRow: {
    flexDirection: 'row', gap: 6, marginBottom: Spacing.md,
  },
  milestoneItem: {
    flex: 1, alignItems: 'center', paddingVertical: 8,
    backgroundColor: 'rgba(255,215,0,0.06)', borderWidth: 1, borderColor: 'rgba(255,215,0,0.15)',
    borderRadius: BorderRadius.md,
  },
  milestoneLocked: { opacity: 0.45, backgroundColor: 'rgba(255,255,255,0.02)', borderColor: Colors.borderLight },
  milestoneIcon: { fontSize: 16 },
  milestoneDays: { fontSize: FontSize.xs, color: Colors.textTertiary, marginTop: 2 },
  milestoneDaysAchieved: { color: Colors.gold400, fontWeight: '600' },
  card: {
    backgroundColor: 'rgba(255,215,0,0.06)',
    borderWidth: 1, borderColor: 'rgba(255,215,0,0.15)',
    borderRadius: BorderRadius.xl, padding: Spacing.lg, marginBottom: Spacing.md,
  },
  cardHeader: {
    flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10,
  },
  cardTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.gold400 },
  cardTitlePurple: { fontSize: FontSize.xl, fontWeight: '600', color: '#A78BFA' },
  cardSubtitle: { fontSize: FontSize.md, color: Colors.textTertiary, marginBottom: 10 },
  doneTag: { fontSize: FontSize.sm, color: Colors.success, backgroundColor: 'rgba(16,185,129,0.1)', paddingHorizontal: 8, paddingVertical: 2, borderRadius: 10 },
  moodRow: { flexDirection: 'row', justifyContent: 'space-around', gap: 8 },
  // 14 天签到热力图条（本地数据渲染，无签到日为暗格）
  heatRow: { flexDirection: 'row', gap: 3, marginTop: Spacing.md },
  heatCell: {
    flex: 1, height: 22, borderRadius: 4,
    backgroundColor: 'rgba(255,215,0,0.12)',
    alignItems: 'center', justifyContent: 'center',
  },
  heatCellEmpty: { backgroundColor: 'rgba(255,255,255,0.04)' },
  heatEmoji: { fontSize: 12 },
  checkinNote: {
    marginTop: Spacing.md,
    paddingTop: Spacing.md,
    borderTopWidth: 1,
    borderTopColor: Colors.borderGold,
  },
  checkinNoteHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  checkinNoteTitle: { fontSize: FontSize.md, fontWeight: '600', color: Colors.gold400 },
  checkinNoteClose: { fontSize: FontSize.sm, color: Colors.textTertiary, paddingHorizontal: Spacing.xs },
  checkinNoteBody: {
    marginTop: Spacing.sm,
    fontSize: FontSize.lg,
    color: Colors.textSecondary,
    lineHeight: LineHeight.small,
  },
  analysisEntry: {
    marginTop: Spacing.md,
    paddingTop: Spacing.md,
    borderTopWidth: 1,
    borderTopColor: Colors.borderGold,
  },
  analysisEntryHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  analysisEntryTitle: { fontSize: FontSize.lg, fontWeight: '600', color: Colors.gold400 },
  analysisEntryDesc: { fontSize: FontSize.sm, color: Colors.textTertiary, lineHeight: LineHeight.caption, marginTop: 4 },
  moodBtn: { flex: 1, alignItems: 'center', padding: 8, backgroundColor: 'rgba(255,255,255,0.03)', borderRadius: 10 },
  moodBtnSelected: { backgroundColor: 'rgba(255,215,0,0.18)', borderWidth: 1, borderColor: Colors.gold400 },
  moodEmoji: { fontSize: 22 },
  moodEmojiDim: { opacity: 0.35 },
  metricsRow: { flexDirection: 'row', gap: 6, marginBottom: 10 },
  metricItem: {
    flex: 1, alignItems: 'center', padding: 6,
    backgroundColor: 'rgba(99,102,241,0.06)', borderRadius: 8,
  },
  metricEmoji: { fontSize: 14 },
  metricName: { fontSize: FontSize.xs, color: Colors.textTertiary, marginTop: 2 },
  metricValue: { fontSize: FontSize.sm, fontWeight: '600' },
  miniTimeline: { flexDirection: 'row', gap: 2, height: 20, marginTop: 10 },
  timelineDot: { flex: 1, borderRadius: 2 },
  timelineHint: { fontSize: FontSize.xs, color: Colors.textTertiary, marginTop: 4 },
  insightText: { fontSize: FontSize.md, color: Colors.textSecondary, lineHeight: LineHeight.caption },
  yesterdayCard: {
    flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center',
    backgroundColor: 'rgba(255,255,255,0.02)', borderWidth: 1, borderColor: 'rgba(255,255,255,0.06)',
    borderRadius: 10, padding: 10, paddingHorizontal: 14, marginBottom: Spacing.md,
  },
  yesterdayText: { fontSize: FontSize.lg, color: Colors.textSecondary },
  arrow: { fontSize: 16, color: Colors.textTertiary },
  detailArrow: { fontSize: FontSize.sm, color: Colors.textTertiary },
  badge: {
    minWidth: 20, height: 20, paddingHorizontal: 6, borderRadius: 10,
    backgroundColor: Colors.error, alignItems: 'center', justifyContent: 'center',
  },
  badgeText: { fontSize: FontSize.sm, fontWeight: '700', color: '#fff' },
  profileTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.textPrimary },
  profileDesc: { fontSize: FontSize.md, color: Colors.textTertiary, marginTop: 4 },
});