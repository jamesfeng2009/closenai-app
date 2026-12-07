/**
 * 探索页面 (P0-F05)。
 *
 * 按 UI 原型 screen-explore 实现：
 * - 性格画像卡片（主体 70%）
 * - 冷启动进度条（新用户 Day 1-6）
 * - 更多探索（性格名片）
 */
import React, { useState } from 'react';
import {
  View, Text, StyleSheet, ScrollView, TouchableOpacity, ActivityIndicator,
} from 'react-native';
import { useFocusEffect } from '@react-navigation/native';
import { Colors, Spacing, FontSize, LineHeight, BorderRadius } from '../theme/colors';
import { useResponsiveLayout } from '../theme/layout';
import { getPersonalityProfile, listReflections } from '../services/api';
import type { PersonalityProfile } from '../types';
import { personalityProfileRepo } from '../services/db/personalityProfileRepository';
import { reflectionRepo, type ReflectionRow } from '../services/db/reflectionRepository';
import { toLocalDate } from '../utils/datetime';
import { useAuth } from '../context/AuthContext';
import { useTranslation } from 'react-i18next';

/** 本地画像快照 → 前端 Profile（缺省字段用安全默认值，其余待远端补齐）。 */
function profileRowToState(row: {
  id: string; mbti: string | null; enneagram: string | null; created_at: string;
}): PersonalityProfile {
  return {
    id: row.id,
    mbti_type: row.mbti,
    mbti_label: null,
    enneagram_type: row.enneagram,
    observations: [],
    unique_traits: null,
    version: 1,
    refresh_quota_remaining: 0,
    cold_start_progress: null,
    cold_start_stage: null,
    created_at: row.created_at,
  };
}

function profileStateToRow(p: PersonalityProfile) {
  return {
    id: p.id,
    mbti: p.mbti_type,
    enneagram: p.enneagram_type,
    summary: null,
    refreshed_at: new Date().toISOString(),
    created_at: p.created_at,
    updated_at: new Date().toISOString(),
  };
}

export default function ExploreScreen({ navigation }: { navigation: any }) {
  const { t } = useTranslation();
  // 宽屏下三个入口格不跟着窗口拉伸，保持和窄屏接近的阅读宽度
  const { isWide } = useResponsiveLayout();
  // 宽屏：画像主区在左，入口侧栏在右；入口格改为纵排，避免横排被窗口拉伸
  const exploreTileStyle = isWide ? { width: '100%' as const, maxWidth: 280 } : undefined;
  const { isLoggedIn } = useAuth();
  const [profile, setProfile] = useState<PersonalityProfile | null>(null);
  const [loading, setLoading] = useState(true);
  // 远端画像拉取失败且本地无缓存 → 显式失败态；只渲染「—」会让用户以为还没有画像
  const [failed, setFailed] = useState(false);
  // 我的反思列表（Tier 1 用户原创：本地 SQLite 秒开，网络同步后台覆盖）
  const [reflections, setReflections] = useState<ReflectionRow[]>([]);

  // Tab 常驻不卸载：每次聚焦都刷新画像（评估/刷新后返回不过期；mount 时也会触发一次）
  // 游客态跳过请求（401 噪声），展示空画像
  useFocusEffect(
    React.useCallback(() => {
      // 反思列表先读本地（纯 SQLite 读，秒级返回）
      reflectionRepo
        .getRecent(5)
        .then(setReflections)
        .catch(() => {});
      if (isLoggedIn) {
        loadProfile();
        // 反思记录网络同步：远端 → 本地表（同 id upsert 幂等）→ 刷新 UI
        listReflections(20)
          .then((items) =>
            Promise.all(
              items.map((r) =>
                reflectionRepo
                  .save({
                    id: r.id,
                    date: toLocalDate(r.created_at),
                    mood: null,
                    mood_emoji: null,
                    summary: r.content,
                    full_content_url: null,
                    is_ai_generated: 0,
                    created_at: r.created_at,
                    updated_at: r.created_at,
                  })
                  .catch(() => {}),
              ),
            ),
          )
          .then(() => reflectionRepo.getRecent(5))
          .then(setReflections)
          .catch(() => {});
      } else {
        setProfile(null);
        setReflections([]);
        setLoading(false);
      }
    }, [isLoggedIn])
  );

  const loadProfile = async () => {
    // 首屏秒开：先读本地画像缓存（Tier 2 展示缓存）
    const cached = await personalityProfileRepo.getLatest().catch(() => null);
    if (cached) setProfile(profileRowToState(cached));
    setLoading(false);

    try {
      // 后台拉取远端最新，覆盖本地缓存并刷新 UI
      const data = await getPersonalityProfile();
      setProfile(data);
      setFailed(false);
      personalityProfileRepo.cache(profileStateToRow(data)).catch(() => {});
    } catch (e) {
      console.warn('Failed to load profile:', e);
      if (!cached) setFailed(true);
    }
  };

  // MBTI 名称按类型查 i18n 表（不依赖后端中文 label，多语言安全）
  const mbtiLabel = profile?.mbti_type ? t(`mbti.${profile.mbti_type}`) : null;

  if (loading) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={Colors.gold400} />
      </View>
    );
  }

  return (
    <ScrollView
      style={styles.container}
      contentContainerStyle={[styles.content, isWide && styles.contentWide]}
    >
      <Text style={styles.title}>{t('explore.title')}</Text>

      {/* 左栏：画像主体。审核第一眼仍是人格心理学，不是占星。 */}
      <View style={isWide ? styles.wideColumn : styles.narrowColumn}>
      {failed && !profile && (
        <View style={styles.failBox}>
          <Text style={styles.failText}>{t('common.loadFailed')}</Text>
          <TouchableOpacity style={styles.retryBtn} onPress={loadProfile}>
            <Text style={styles.retryText}>{t('common.retry')}</Text>
          </TouchableOpacity>
        </View>
      )}

      {/* 性格画像主体卡片 */}
      <TouchableOpacity
        style={styles.personalityCard}
        onPress={() => navigation.navigate('Personality')}
      >
        <Text style={styles.personalityIcon}>🧠</Text>
        <Text style={styles.mbtiType}>{profile?.mbti_type || '—'}</Text>
        <Text style={styles.mbtiLabel}>
          {mbtiLabel ? `${mbtiLabel} · ${t('explore.personalityLabel')}` : t('explore.personalityLabel')}
        </Text>
        {(profile?.observations || []).map((obs, i) => (
          <Text key={i} style={styles.observation}>• {obs}</Text>
        ))}
        <Text style={styles.viewFull}>{t('explore.viewFull')}</Text>
      </TouchableOpacity>

      {/* 冷启动进度（新用户） */}
      {profile?.cold_start_progress != null && profile.cold_start_progress < 1 && (
        <View style={styles.coldStartCard}>
          <View style={styles.coldStartHeader}>
            <Text style={styles.coldStartIcon}>🧠</Text>
            <View style={styles.flex1}>
              <Text style={styles.coldStartTitle}>{t('explore.coldStartTitle')}</Text>
              <Text style={styles.coldStartStatus}>
                {t('explore.coldStartStatus', { day: Math.ceil(profile.cold_start_progress * 7) || 1 })}
              </Text>
            </View>
          </View>
          <View style={styles.coldStartBar}>
            <View style={[styles.coldStartFill, { width: `${profile.cold_start_progress * 100}%` }]} />
          </View>
          <View style={styles.coldStartStages}>
            {['stageIntro', 'stageObserve', 'stageExplore', 'stageReveal', 'stageApply'].map((stageKey, i) => (
              <Text
                key={stageKey}
                style={[
                  styles.stageText,
                  profile.cold_start_stage === i && styles.stageActive,
                ]}
              >
                {i + 1} {t(`explore.${stageKey}`)}
              </Text>
            ))}
          </View>
        </View>
      )}

      {/* 我的反思（Tier 1 用户原创，本地 SQLite 秒开；来自 Reflect 页保存的草稿） */}
      <View style={styles.reflectionSection}>
        <Text style={styles.sectionTitle}>{t('explore.reflectionsTitle')}</Text>
        {reflections.length === 0 ? (
          <Text style={styles.reflectionEmpty}>{t('explore.reflectionsEmpty')}</Text>
        ) : (
          reflections.map((r) => (
            <View key={r.id} style={styles.reflectionItem}>
              <Text style={styles.reflectionDate}>{r.date}</Text>
              <Text style={styles.reflectionSummary} numberOfLines={3}>
                {r.summary}
              </Text>
              {/* 金句卡入口（KG-30）：空正文不给按钮——点下去只会拿到一句「这句是空的」 */}
              {!!r.summary?.trim() && (
                <TouchableOpacity
                  accessibilityRole="button"
                  style={styles.reflectionShare}
                  onPress={() => navigation.navigate('ShareCard', {
                    variant: 'quote',
                    source_type: 'reflection',
                    source_id: r.id,
                    quote_text: r.summary,
                    quote_date: r.date,
                  })}
                >
                  <Text style={styles.reflectionShareText}>{t('share.quoteEntry')}</Text>
                </TouchableOpacity>
              )}
            </View>
          ))
        )}
      </View>
      </View>

      {/* 右栏：可选入口。宽屏纵排，窄屏接在画像下方。 */}
      <View style={isWide ? styles.wideColumn : styles.narrowColumn}>
      {/* 更多探索 */}
      <View style={styles.moreSection}>
        <Text style={styles.sectionTitle}>{t('explore.moreTitle')}</Text>
        <View style={isWide ? styles.exploreGridWide : styles.exploreGrid}>
          <TouchableOpacity
            style={[styles.exploreTile, exploreTileStyle]}
            onPress={() => navigation.navigate('ShareCard')}
          >
            <Text style={styles.tileIcon}>🃏</Text>
            <Text style={styles.tileName}>{t('explore.personCard')}</Text>
            <Text style={styles.tileDesc}>{t('explore.personCardDesc')}</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.exploreTile, exploreTileStyle]}
            onPress={() => navigation.navigate('GrowthRecords')}
          >
            <Text style={styles.tileIcon}>📖</Text>
            <Text style={styles.tileName}>{t('explore.growthRecords')}</Text>
            <Text style={styles.tileDesc}>{t('explore.growthRecordsDesc')}</Text>
          </TouchableOpacity>
          {/* KG-27：情绪统计原本只在 Insights 屏里，而 Insights 挂在洞察流里、没有直达入口。
              这块格子把它变成一次点击可达；带 initialSection 直接落到那张卡。 */}
          <TouchableOpacity
            style={[styles.exploreTile, exploreTileStyle]}
            accessibilityRole="button"
            onPress={() => navigation.navigate('Insights', { initialSection: 'mood' })}
          >
            <Text style={styles.tileIcon}>📊</Text>
            <Text style={styles.tileName}>{t('explore.moodStats')}</Text>
            <Text style={styles.tileDesc}>{t('explore.moodStatsDesc')}</Text>
          </TouchableOpacity>
        </View>
      </View>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: Colors.bgPrimary },
  flex1: { flex: 1 },
  content: { padding: Spacing.lg, paddingBottom: 80 },
  contentWide: { flexDirection: 'row', alignItems: 'flex-start', gap: Spacing.lg },
  narrowColumn: { width: '100%' },
  wideColumn: { flex: 1, minWidth: 0 },
  loading: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: Colors.bgPrimary },
  title: { fontSize: FontSize.title, fontWeight: '600', color: Colors.textPrimary, marginBottom: Spacing.md },
  // 我的反思（本地数据渲染；内容区填满可用空间，不做大留白）
  reflectionSection: { marginTop: Spacing.md, marginBottom: Spacing.lg },
  reflectionEmpty: { fontSize: FontSize.md, color: Colors.textTertiary, lineHeight: LineHeight.caption },
  reflectionItem: {
    paddingVertical: Spacing.md,
    borderBottomWidth: 1, borderBottomColor: Colors.borderLight,
  },
  reflectionDate: { fontSize: FontSize.sm, color: Colors.gold400, marginBottom: 2 },
  reflectionSummary: { fontSize: FontSize.md, color: Colors.textSecondary, lineHeight: LineHeight.caption },
  reflectionShare: { alignSelf: 'flex-start', marginTop: Spacing.xs },
  reflectionShareText: { fontSize: FontSize.sm, color: Colors.gold400 },
  failBox: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: Spacing.md,
    borderWidth: 1, borderColor: Colors.borderLight, borderRadius: BorderRadius.lg,
    padding: Spacing.md, marginBottom: Spacing.md, backgroundColor: 'rgba(255,255,255,0.03)',
  },
  failText: { flex: 1, fontSize: FontSize.md, color: Colors.textSecondary, lineHeight: LineHeight.caption },
  retryBtn: {
    paddingHorizontal: 16, paddingVertical: 6, borderRadius: BorderRadius.pill,
    backgroundColor: 'rgba(255,215,0,0.12)', borderWidth: 1, borderColor: Colors.gold400,
  },
  retryText: { fontSize: FontSize.md, color: Colors.gold400, fontWeight: '600' },
  personalityCard: {
    backgroundColor: 'rgba(255,215,0,0.06)',
    borderWidth: 1, borderColor: 'rgba(255,215,0,0.15)',
    borderRadius: BorderRadius.xl, padding: Spacing.lg, marginBottom: Spacing.md,
  },
  personalityIcon: { fontSize: 32, textAlign: 'center', marginBottom: 8 },
  mbtiType: { fontSize: 28, fontWeight: '800', color: Colors.gold400, textAlign: 'center' },
  mbtiLabel: { fontSize: FontSize.lg, color: Colors.textSecondary, textAlign: 'center', marginBottom: 12 },
  observation: { fontSize: FontSize.md, color: Colors.textSecondary, lineHeight: LineHeight.caption, marginBottom: 4 },
  viewFull: { fontSize: FontSize.md, color: Colors.gold400, marginTop: 8, textAlign: 'right' },
  coldStartCard: {
    backgroundColor: 'rgba(99,102,241,0.04)',
    borderWidth: 1, borderColor: 'rgba(99,102,241,0.25)', borderStyle: 'dashed',
    borderRadius: BorderRadius.xl, padding: Spacing.lg, marginBottom: Spacing.md,
  },
  coldStartHeader: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 12 },
  coldStartIcon: { fontSize: 20 },
  coldStartTitle: { fontSize: FontSize.xl, fontWeight: '600', color: Colors.textSecondary },
  coldStartStatus: { fontSize: FontSize.md, color: Colors.textTertiary },
  coldStartBar: {
    height: 4, backgroundColor: 'rgba(255,255,255,0.06)',
    borderRadius: 2, overflow: 'hidden', marginBottom: 10,
  },
  coldStartFill: { height: '100%', backgroundColor: '#C084FC', borderRadius: 2 },
  coldStartStages: { flexDirection: 'row', justifyContent: 'space-between' },
  stageText: { fontSize: FontSize.xs, color: Colors.textTertiary },
  stageActive: { color: '#C084FC' },
  moreSection: { marginTop: Spacing.md },
  sectionTitle: { fontSize: FontSize.title, fontWeight: '600', color: Colors.textPrimary, marginBottom: Spacing.md },
  exploreGrid: { flexDirection: 'row', gap: Spacing.md, flexWrap: 'wrap' },
  exploreGridWide: { flexDirection: 'column', gap: Spacing.md },
  exploreTile: {
    flex: 1, alignItems: 'center',
    backgroundColor: 'rgba(255,255,255,0.03)',
    borderWidth: 1, borderColor: 'rgba(255,255,255,0.08)',
    borderRadius: BorderRadius.xl, padding: Spacing.lg,
  },
  tileIcon: { fontSize: 28, marginBottom: 8 },
  tileName: { fontSize: FontSize.lg, fontWeight: '600', color: Colors.textPrimary, marginBottom: 4 },
  tileDesc: { fontSize: FontSize.sm, color: Colors.textTertiary },
});