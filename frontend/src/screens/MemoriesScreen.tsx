/**
 * 记忆管理页面 (P0-F02 + 合规)。
 *
 * - 列出 AI 当前记忆（current 状态）
 * - 新增一条（POST /memories：带向量化＋判重，不是瞬时写 ⇒ 有中间态、提交后回读）
 * - 点开详情（GET /memories/{id} 回读最新行）＋记录一次演变（POST /memories/version）
 * - 左滑/长按删除单条记忆（用户数据删除权）
 */
import React, { useCallback, useState } from 'react';
import { useCenteredContent, useResponsiveLayout } from '../theme/layout';
import {
  View, Text, StyleSheet, FlatList, TouchableOpacity, ActivityIndicator, Alert,
  Modal, TextInput, ScrollView, Switch, KeyboardAvoidingView, Platform,
  RefreshControl, useWindowDimensions,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useFocusEffect } from '@react-navigation/native';
import { Colors, Spacing, FontSize, LineHeight, BorderRadius } from '../theme/colors';
import {
  listMemories, createMemory, getMemory, versionMemory, deleteMemory, searchMemories,
  setMemoryInjectEnabled, setMemoryArchived, getMemoryChanges, ApiError,
} from '../services/api';
import {
  memoryInjectEnabled, memorySourceState, replaceMemoryById,
} from '../services/memoryUsage';
import { useAuth, useRequireAuth } from '../context/AuthContext';
import { applyMemoryChangesToList } from '../services/memorySync';
import {
  CONTROL_FONT_SCALE_CAP,
  actionAccessibilityState,
  resolveDetailModalMaxHeight,
  shouldStackAccessoryRow,
} from '../components/accessibilityLayout';
import type { Memory } from '../types';
import { useTranslation } from 'react-i18next';

const CATEGORY_ICONS: Record<Memory['category'], string> = {
  values: '💎',
  preference: '⭐',
  relationship: '💛',
  goal: '🎯',
  factual: '📌',
};

/** 类别集合与顺序以 backend/models/schemas.py 的 MemoryCreate.category 为准（闸在 memoriesWiring）。 */
const MEMORY_CATEGORIES: Memory['category'][] = ['values', 'preference', 'relationship', 'goal', 'factual'];

/** 内容上限同样取后端（MemoryCreate.content 的 max_length），前端另设小值＝第二真源。 */
const MEMORY_MAX_LENGTH = 4000;

export default function MemoriesScreen({ navigation, route }: { navigation: any; route?: any }) {
  const centeredContent = useCenteredContent(620);
  const { contentWidth, height: windowHeight, insets } = useResponsiveLayout();
  const { fontScale } = useWindowDimensions();
  const stackAccessoryRows = shouldStackAccessoryRow(contentWidth, fontScale);
  const modalMaxHeight = resolveDetailModalMaxHeight(windowHeight, insets.top, insets.bottom);
  const { t } = useTranslation();
  const { isLoggedIn, user } = useAuth();
  const requireAuth = useRequireAuth();
  const [memories, setMemories] = useState<Memory[]>([]);
  const [loading, setLoading] = useState(true);
  // 失败态与空态必须分开：拉取失败若落到 memories=[] 就等于是对用户断言「你没有记忆」
  const [error, setError] = useState<string | null>(null);

  const [draft, setDraft] = useState('');
  const [draftCategory, setDraftCategory] = useState<Memory['category']>('factual');
  // 后端这一次写要过 embedding（0.75<s<0.85 时还要过一次 LLM 矛盾检测），耗时以秒计，
  // 所以按钮必须有「正在检查是否重复」这一档，而不是点完静默几秒
  const [saving, setSaving] = useState(false);

  const [detail, setDetail] = useState<Memory | null>(null);
  const [change, setChange] = useState('');
  const [versioning, setVersioning] = useState(false);
  // 注入开关按记忆 ID 锁定：PATCH 未返回前不做乐观更新，也禁止重复点击。
  const [usageSavingId, setUsageSavingId] = useState<string | null>(null);
  const usageSavingRef = React.useRef(false);
  const [archiveSaving, setArchiveSaving] = useState(false);
  const [showArchived, setShowArchived] = useState(false);

  // 语义检索（P2 #30）：null＝未检索（显示全量列表），数组＝检索结果（含空结果）。
  // 两者必须分开：空结果若塌回全量列表，用户会以为「搜出来的就是这些」。
  const [searchQuery, setSearchQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<Memory[] | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  // initialMemoryId 只消费一次：关闭详情后，聚焦刷新不能凭旧参数又把它弹开。
  const handledInitialIdRef = React.useRef<string | null>(null);

  const [refreshing, setRefreshing] = useState(false);
  const syncCursorRef = React.useRef<string | null>(null);
  const syncUserRef = React.useRef<string | null>(null);
  const syncFilterRef = React.useRef(showArchived);
  const loadSequenceRef = React.useRef(0);

  const load = useCallback(async (forceFull = false, manualRefresh = false) => {
    const accountId = user?.id ?? null;
    if (!isLoggedIn || !accountId) {
      syncCursorRef.current = null;
      syncUserRef.current = null;
      setLoading(false);
      setRefreshing(false);
      return; // 游客不请求（避免 401 噪声），呈现空态
    }
    if (syncUserRef.current !== accountId) {
      // Never apply cursor/delta or render rows from the previous account.
      syncUserRef.current = accountId;
      syncCursorRef.current = null;
      setMemories([]);
      setDetail(null);
      forceFull = true;
    }
    if (syncFilterRef.current !== showArchived) {
      syncFilterRef.current = showArchived;
      syncCursorRef.current = null;
      forceFull = true;
    }
    if (manualRefresh) setRefreshing(true);
    const sequence = ++loadSequenceRef.current;
    const canCommit = () => (
      sequence === loadSequenceRef.current
      && syncUserRef.current === accountId
      && user?.id === accountId
    );
    try {
      setError(null);
      const cursor = syncCursorRef.current;
      if (!forceFull && cursor) {
        let nextCursor: string | null = cursor;
        let pages = 0;
        // A bounded catch-up; a long offline gap falls back to a full list.
        while (nextCursor && pages < 5 && canCommit()) {
          const requestCursor: string = nextCursor;
          const page = await getMemoryChanges(requestCursor, 100);
          if (page.full_refresh_required || (page.has_more && pages === 4)) {
            forceFull = true;
            break;
          }
          setMemories((current) => applyMemoryChangesToList(current, page, showArchived));
          nextCursor = page.next_cursor;
          pages += 1;
          if (!page.has_more) break;
        }
        if (!forceFull && canCommit()) {
          syncCursorRef.current = nextCursor;
          return;
        }
      }

      if (forceFull || !cursor) {
        if (!manualRefresh) setLoading(true);
        const rows = await listMemories(50, showArchived);
        if (!canCommit()) return;
        setMemories(rows);
        // Establish an exact (updated_at,id) baseline without replaying all old
        // tombstones. If this fails, the next focus simply performs a full read.
        try {
          const anchor = await getMemoryChanges('latest', 100);
          if (canCommit()) syncCursorRef.current = anchor.next_cursor;
        } catch {
          if (canCommit()) syncCursorRef.current = null;
        }
      }
    } catch (e) {
      console.warn('Failed to load memories:', e);
      if (canCommit()) {
        // Keep the previous rows on failure; never turn a failed sync into an
        // empty-state assertion. Only a full-list failure sets the error banner.
        setError(e instanceof ApiError ? e.message : t('common.loadFailed'));
        syncCursorRef.current = null;
      }
    } finally {
      if (sequence === loadSequenceRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [isLoggedIn, showArchived, t, user?.id]);

  const errorMessage = (e: unknown, fallbackKey: string) =>
    e instanceof ApiError ? e.message : t(fallbackKey);

  const onAdd = async () => {
    if (!requireAuth()) return; // 游客拦截 → 跳 AuthScreen
    const content = draft.trim();
    if (!content || saving) return;
    try {
      setSaving(true);
      await createMemory({ content, category: draftCategory });
      // 清草稿在前：判重命中时后端根本不新建（只加固旧条），本地插一条会与库里分叉，
      // 所以一律回读列表，让界面说的就是库里那条
      setDraft('');
      await load(true);
    } catch (e) {
      Alert.alert(t('common.error'), errorMessage(e, 'errors.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  const openDetail = (item: Memory) => {
    setDetail(item);
    setChange('');
    // 列表是上次聚焦时的快照，而演变/加固可能已由 cron 写过；回读失败就退回快照，不空屏
    if (isLoggedIn) getMemory(item.id).then(setDetail).catch(() => {});
  };

  const closeDetail = () => {
    setDetail(null);
    setChange('');
  };

  /**
   * 从聊天参考项定位：先确保列表加载，再按 ID 回读详情。
   * 40405/无权限/已删除都静默关闭，不停在空白弹窗，也不泄漏他人记忆。
   */
  const openInitialMemory = useCallback(async (memoryId: string) => {
    if (!isLoggedIn) return;
    handledInitialIdRef.current = memoryId;
    try {
      await load(true);
      const item = await getMemory(memoryId);
      setDetail(item);
      setChange('');
    } catch {
      setDetail(null);
    }
  }, [isLoggedIn, load]);

  // 栈页每次聚焦都刷新列表；带 initialMemoryId 时由定位流程先加载列表再回读详情。
  useFocusEffect(
    useCallback(() => {
      const initialMemoryId = route?.params?.initialMemoryId as string | undefined;
      if (initialMemoryId && handledInitialIdRef.current !== initialMemoryId) {
        void openInitialMemory(initialMemoryId);
      } else {
        void load();
      }
    }, [load, route?.params?.initialMemoryId, openInitialMemory])
  );

  /**
   * 语义检索（P2 #30）。
   *
   * 空查询先挡住：服务端 embedding 失败时返回 []（memory_service.py:411-413），
   * 界面会把它念成「没有相关记忆」，而真实原因是没输入。
   * 结果只进 searchResults，不碰 memories——检索不是列表的新真源，退出检索要原样还回去。
   */
  const onSearch = async () => {
    if (!requireAuth()) return; // 游客拦截 → 跳 AuthScreen
    const query = searchQuery.trim();
    if (!query || searching) return;
    try {
      setSearching(true);
      setSearchError(null);
      setSearchResults(await searchMemories(query));
    } catch (e) {
      setSearchResults([]);
      setSearchError(e instanceof ApiError ? e.message : t('common.loadFailed'));
    } finally {
      setSearching(false);
    }
  };

  const clearSearch = () => {
    setSearchQuery('');
    setSearchResults(null);
    setSearchError(null);
  };

  /**
   * 金句卡入口（KG-30）：把这一条交给分享屏做**预览**，导出时才发 id。
   *
   * 不按 `detail.source` 预筛：那个字段是 LLM 给这条记忆的语义标注（self/others/hypothetical），
   * 不是「这句谁写的」的溯源位——溯源位在 `generation_run_id`，而它不在 MemoryResponse 里
   * （批 6 的逐字节对齐闸钉着那张响应，加字段要拖 Go 侧一起改）。所以入口一律给，
   * 「这条是 AI 整理的、不做成卡」由服务端 40405 说了算，前端照实念出来。
   */
  const onShareOriginal = (item: Memory) => {
    navigation.navigate('ShareCard', {
      variant: 'quote',
      source_type: 'memory',
      source_id: item.id,
      quote_text: item.content,
      quote_date: item.created_at ? new Date(item.created_at).toLocaleDateString() : '',
    });
  };

  const onUsageChange = async (enabled: boolean) => {
    if (!detail || usageSavingRef.current) return;
    if (!requireAuth()) return;
    const memoryId = detail.id;
    usageSavingRef.current = true;
    try {
      setUsageSavingId(memoryId);
      const updated = await setMemoryInjectEnabled(memoryId, enabled);
      // 不做乐观更新：只有 PATCH 返回的最新行才能替换详情、列表和搜索结果。
      setDetail((current) => current?.id === memoryId ? updated : current);
      setMemories((current) => replaceMemoryById(current, updated));
      setSearchResults((current) => current ? replaceMemoryById(current, updated) : current);
    } catch (e) {
      // Switch 仍显示旧值；失败时明确提示，不能让用户误以为已经停用/启用。
      Alert.alert(t('common.error'), errorMessage(e, 'errors.saveFailed'));
    } finally {
      usageSavingRef.current = false;
      setUsageSavingId(null);
    }
  };

  const onArchiveChange = async () => {
    if (!detail || archiveSaving || usageSavingId) return;
    if (!requireAuth()) return;
    const memoryId = detail.id;
    const archived = detail.archived_at == null;
    try {
      setArchiveSaving(true);
      const updated = await setMemoryArchived(memoryId, archived);
      setDetail((current) => current?.id === memoryId ? updated : current);
      setMemories((current) => {
        const replaced = replaceMemoryById(current, updated);
        if (!archived || showArchived) return replaced;
        return replaced.filter((item) => item.id !== memoryId);
      });
      setSearchResults((current) => current ? replaceMemoryById(current, updated) : current);
    } catch (e) {
      Alert.alert(t('common.error'), errorMessage(e, 'errors.saveFailed'));
    } finally {
      setArchiveSaving(false);
    }
  };

  const onChange = async () => {
    const newContent = change.trim();
    if (!detail || !newContent || versioning) return;
    try {
      setVersioning(true);
      const result = await versionMemory({ memoryId: detail.id, newContent });
      const newMemoryId = result.memory_id;
      closeDetail();
      await load(true);
      // 纠正产生新的 current 版本：打开新 ID 的详情；历史消息里的参考 ID 不改写。
      if (newMemoryId && newMemoryId !== detail.id) {
        try {
          setDetail(await getMemory(newMemoryId));
        } catch {
          // 列表已刷新；新版本回读失败时停留在列表，不展示旧详情。
        }
      }
    } catch (e) {
      Alert.alert(t('common.error'), errorMessage(e, 'errors.saveFailed'));
    } finally {
      setVersioning(false);
    }
  };

  const onDelete = (item: Memory) => {
    if (!requireAuth()) return; // 游客拦截 → 跳 AuthScreen
    Alert.alert(
      t('memories.deleteTitle'),
      t('memories.deleteConfirm'),
      [
        { text: t('common.cancel'), style: 'cancel', isPreferred: true },
        {
          text: t('common.delete'),
          style: 'destructive',
          onPress: async () => {
            try {
              await deleteMemory(item.id);
              setMemories((prev) => prev.filter((m) => m.id !== item.id));
              closeDetail();
            } catch (e) {
              const msg = e instanceof ApiError ? e.message : t('errors.deleteFailed');
              Alert.alert(t('common.error'), msg);
            }
          },
        },
      ],
    );
  };

  // 检索态下列表只显示检索结果：null 才回落到全量（空数组是「搜了，没结果」）
  const visible = searchResults ?? memories;

  if (loading) {
    return (
      <View style={styles.loading}>
        <ActivityIndicator color={Colors.gold400} />
      </View>
    );
  }

  return (
    <View style={styles.container}>
      {!!error && memories.length === 0 ? (
        <View style={styles.stateBox}>
          <Text style={styles.empty}>{error}</Text>
          <TouchableOpacity
            style={styles.retryBtn}
            onPress={() => void load(true)}
            accessibilityRole="button"
            accessibilityLabel={t('common.retry')}
          >
            <Text
              style={styles.retryText}
              maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
            >
              {t('common.retry')}
            </Text>
          </TouchableOpacity>
        </View>
      ) : (
      <FlatList
        data={visible}
        keyExtractor={(item) => item.id}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => void load(true, true)}
            tintColor={Colors.gold500}
            colors={[Colors.gold500]}
          />
        }
        contentContainerStyle={[styles.content, centeredContent]}
        ListHeaderComponent={
          <View>
            {/* 语义检索（P2 #30）：只改显示集合，不改 memories 这条真源 */}
            <View style={[styles.searchRow, stackAccessoryRows && styles.searchRowStacked]}>
              <TextInput
                testID="memorySearchInput"
                style={styles.searchInput}
                value={searchQuery}
                onChangeText={setSearchQuery}
                placeholder={t('memories.searchPlaceholder')}
                placeholderTextColor={Colors.textTertiary}
                returnKeyType="search"
                onSubmitEditing={onSearch}
                maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                accessibilityLabel={t('memories.searchPlaceholder')}
              />
              <TouchableOpacity
                testID="memorySearchSubmit"
                accessibilityRole="button"
                accessibilityLabel={searching ? t('memories.checking') : t('memories.searchSubmit')}
                accessibilityState={actionAccessibilityState(searching, !searchQuery.trim())}
                style={[styles.searchBtn, (!searchQuery.trim() || searching) && styles.addBtnDisabled]}
                onPress={onSearch}
                disabled={!searchQuery.trim() || searching}
              >
                <Text
                  style={styles.searchBtnText}
                  maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                >
                  {searching ? t('memories.checking') : t('memories.searchSubmit')}
                </Text>
              </TouchableOpacity>
            </View>
            <TouchableOpacity
              testID="memoryArchivedFilter"
              accessibilityRole="switch"
              accessibilityLabel={t(showArchived ? 'memories.hideArchived' : 'memories.showArchived')}
              accessibilityState={{ checked: showArchived }}
              style={styles.archiveFilter}
              onPress={() => setShowArchived((current) => !current)}
            >
              <Text style={styles.archiveFilterText}>
                {t(showArchived ? 'memories.hideArchived' : 'memories.showArchived')}
              </Text>
            </TouchableOpacity>
            {searchResults !== null && (
              <View style={[styles.searchBanner, stackAccessoryRows && styles.searchBannerStacked]}>
                <Text style={styles.searchBannerText}>
                  {t('memories.searchResultsFor', { query: searchQuery.trim() })}
                </Text>
                <TouchableOpacity
                  testID="memorySearchClear"
                  accessibilityRole="button"
                  accessibilityLabel={t('memories.searchClear')}
                  onPress={clearSearch}
                >
                  <Text
                    style={styles.searchClearText}
                    maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                  >
                    {t('memories.searchClear')}
                  </Text>
                </TouchableOpacity>
              </View>
            )}
          <View style={styles.compose}>
            <Text style={styles.composeTitle}>{t('memories.add')}</Text>
            <TextInput
              style={styles.composeInput}
              value={draft}
              onChangeText={setDraft}
              placeholder={t('memories.addPlaceholder')}
              placeholderTextColor={Colors.textTertiary}
              multiline
              maxLength={MEMORY_MAX_LENGTH}
              accessibilityLabel={t('memories.addPlaceholder')}
            />
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipRow}>
              {MEMORY_CATEGORIES.map((c) => (
                <TouchableOpacity
                  key={c}
                  accessibilityRole="button"
                  accessibilityLabel={t(`memories.category.${c}`)}
                  accessibilityState={{ selected: c === draftCategory }}
                  style={[styles.chip, c === draftCategory && styles.chipActive]}
                  onPress={() => setDraftCategory(c)}
                >
                  <Text
                    style={styles.chipText}
                    maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                  >
                    {CATEGORY_ICONS[c]} {t(`memories.category.${c}`)}
                  </Text>
                </TouchableOpacity>
              ))}
            </ScrollView>
            <TouchableOpacity
              accessibilityRole="button"
              accessibilityLabel={saving ? t('memories.checking') : t('memories.addSubmit')}
              accessibilityState={actionAccessibilityState(saving, !draft.trim())}
              style={[styles.addBtn, (!draft.trim() || saving) && styles.addBtnDisabled]}
              onPress={onAdd}
              disabled={!draft.trim() || saving}
            >
              <Text
                style={styles.addBtnText}
                maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
              >
                {saving ? t('memories.checking') : t('memories.addSubmit')}
              </Text>
            </TouchableOpacity>
          </View>
          </View>
        }
        ListEmptyComponent={
          <Text style={styles.empty}>
            {searchResults !== null
              ? (searchError || t('memories.searchEmpty'))
              : t('memories.empty')}
          </Text>
        }
        renderItem={({ item }) => (
          <View style={styles.card}>
            <Text style={styles.icon}>{CATEGORY_ICONS[item.category] || '📌'}</Text>
            <TouchableOpacity
              style={styles.body}
              accessibilityRole="button"
              onPress={() => openDetail(item)}
            >
              <Text style={styles.text}>{item.content}</Text>
              <Text style={styles.meta}>
                {t(`memories.category.${item.category}`)}
                {typeof item.similarity === 'number' ? ` · ${Math.round(item.similarity * 100)}%` : ''}
                {item.created_at ? ` · ${new Date(item.created_at).toLocaleDateString()}` : ''}
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={styles.deleteBtn}
              onPress={() => onDelete(item)}
              accessibilityRole="button"
              accessibilityLabel={t('memories.deleteTitle')}
            >
              <Text style={styles.deleteIcon} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">🗑</Text>
            </TouchableOpacity>
          </View>
        )}
      />
      )}

      {/* 详情 + 信念演变（D-G4）：字段全部来自 MemoryResponse，不自造状态。
          原文、纠正输入和所有操作在同一个 ScrollView 内：小屏、大字体或键盘出现时，
          不存在固定在滚动区外、被挤出屏幕的主要按钮。 */}
      <Modal visible={!!detail} transparent animationType="fade" onRequestClose={closeDetail}>
        <SafeAreaView edges={['top', 'right', 'bottom', 'left']} style={styles.modalOverlay}>
          <KeyboardAvoidingView
            style={styles.modalKeyboard}
            behavior={Platform.OS === 'ios' ? 'padding' : undefined}
            keyboardVerticalOffset={0}
          >
            <View
              style={[styles.modalCard, { maxHeight: modalMaxHeight }]}
              accessibilityViewIsModal
              onAccessibilityEscape={closeDetail}
            >
              <ScrollView
                style={styles.modalScroll}
                contentContainerStyle={styles.modalScrollContent}
                keyboardShouldPersistTaps="handled"
                keyboardDismissMode="interactive"
              >
                {!!detail && (
                  <>
                    <Text style={styles.modalIcon}>{CATEGORY_ICONS[detail.category] || '📌'}</Text>
                    <Text style={styles.modalText}>{detail.content}</Text>
                    <Text style={styles.modalMeta}>{t(`memories.category.${detail.category}`)}</Text>
                    <Text style={styles.modalMeta}>
                      {t(`memories.status.${detail.status}`)} · {t('memories.conviction', {
                        value: Math.round(detail.conviction * 100),
                      })}
                    </Text>
                    {!!detail.created_at && (
                      <Text style={styles.modalMeta}>{new Date(detail.created_at).toLocaleDateString()}</Text>
                    )}
                    {!!detail.archived_at && (
                      <Text style={styles.archivedBadge}>{t('memories.archivedBadge')}</Text>
                    )}
                    <View style={[styles.injectRow, stackAccessoryRows && styles.injectRowStacked]}>
                      <View style={styles.injectCopy}>
                        <Text style={styles.injectTitle}>{t('memories.injectTitle')}</Text>
                        <Text style={styles.injectHint}>{t('memories.injectHint')}</Text>
                      </View>
                      <Switch
                        testID="memoryInjectSwitch"
                        accessibilityRole="switch"
                        value={memoryInjectEnabled(detail)}
                        disabled={usageSavingId === detail.id}
                        onValueChange={onUsageChange}
                        accessibilityLabel={t('memories.injectTitle')}
                        accessibilityState={{
                          checked: memoryInjectEnabled(detail),
                          ...actionAccessibilityState(usageSavingId === detail.id),
                        }}
                      />
                    </View>
                    {usageSavingId === detail.id && (
                      <Text style={styles.injectSaving}>{t('common.saving')}</Text>
                    )}
                    {memorySourceState(detail) === 'available' && (
                      <View style={styles.sourceBox}>
                        <Text style={styles.sourceTitle}>{t('memories.sourceOriginal')}</Text>
                        <Text style={styles.sourceExcerpt}>{detail.source_excerpt}</Text>
                        {!!detail.occurred_at && (
                          <Text style={styles.modalMeta}>
                            {t('memories.sourceOccurredAt', {
                              date: new Date(detail.occurred_at).toLocaleDateString(),
                            })}
                          </Text>
                        )}
                      </View>
                    )}
                    {memorySourceState(detail) === 'unavailable' && (
                      <Text style={styles.sourceUnavailable}>{t('memories.sourceUnavailable')}</Text>
                    )}
                    {memorySourceState(detail) === 'early' && (
                      <Text style={styles.sourceUnavailable}>{t('memories.sourceEarly')}</Text>
                    )}
                    {!!detail.superseded_at && (
                      <Text style={styles.modalMeta}>
                        {t('memories.supersededAt', {
                          date: new Date(detail.superseded_at).toLocaleDateString(),
                        })}
                      </Text>
                    )}
                    {!!detail.transition_reason && (
                      <Text style={styles.modalReason}>{detail.transition_reason}</Text>
                    )}
                  </>
                )}
                <Text style={styles.changeTitle}>{t('memories.correctTitle')}</Text>
                <Text style={styles.changeHint}>{t('memories.correctHint')}</Text>
                <TextInput
                  style={styles.composeInput}
                  value={change}
                  onChangeText={setChange}
                  placeholder={t('memories.changedPlaceholder')}
                  placeholderTextColor={Colors.textTertiary}
                  multiline
                  maxLength={MEMORY_MAX_LENGTH}
                  accessibilityLabel={t('memories.changedPlaceholder')}
                />
                <TouchableOpacity
                  accessibilityRole="button"
                  accessibilityLabel={t('memories.correctSubmit')}
                  accessibilityState={actionAccessibilityState(versioning, !change.trim())}
                  style={[styles.addBtn, (!change.trim() || versioning) && styles.addBtnDisabled]}
                  onPress={onChange}
                  disabled={!change.trim() || versioning}
                >
                  <Text
                    style={styles.addBtnText}
                    maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                  >
                    {t('memories.correctSubmit')}
                  </Text>
                </TouchableOpacity>
                {!!detail && (
                  <TouchableOpacity
                    testID="memoryArchiveButton"
                    accessibilityRole="button"
                    accessibilityLabel={t(archiveSaving
                      ? 'common.saving'
                      : detail.archived_at == null ? 'memories.archiveAction' : 'memories.restoreAction')}
                    accessibilityState={{
                      ...actionAccessibilityState(archiveSaving, !!usageSavingId),
                    }}
                    style={[styles.archiveBtn, archiveSaving && styles.addBtnDisabled]}
                    onPress={onArchiveChange}
                    disabled={archiveSaving || !!usageSavingId}
                  >
                    <Text
                      style={styles.archiveBtnText}
                      maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                    >
                      {t(archiveSaving
                        ? 'common.saving'
                        : detail.archived_at == null ? 'memories.archiveAction' : 'memories.restoreAction')}
                    </Text>
                  </TouchableOpacity>
                )}
                {!!detail && (
                  <TouchableOpacity
                    accessibilityRole="button"
                    accessibilityLabel={t('share.quoteEntry')}
                    style={styles.shareQuoteBtn}
                    onPress={() => onShareOriginal(detail)}
                  >
                    <Text
                      style={styles.shareQuoteText}
                      maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                    >
                      {t('share.quoteEntry')}
                    </Text>
                  </TouchableOpacity>
                )}
                <TouchableOpacity
                  style={styles.cancelBtn}
                  onPress={closeDetail}
                  accessibilityRole="button"
                  accessibilityLabel={t('common.close')}
                >
                  <Text
                    style={styles.cancelText}
                    maxFontSizeMultiplier={CONTROL_FONT_SCALE_CAP}
                  >
                    {t('common.close')}
                  </Text>
                </TouchableOpacity>
              </ScrollView>
            </View>
          </KeyboardAvoidingView>
        </SafeAreaView>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: Colors.bgPrimary },
  content: { padding: Spacing.lg, paddingBottom: 40 },
  loading: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: Colors.bgPrimary },
  empty: { textAlign: 'center', color: Colors.textTertiary, fontSize: FontSize.title, marginTop: 60, lineHeight: LineHeight.body },
  stateBox: { alignItems: 'center', paddingHorizontal: Spacing.lg, gap: Spacing.md },
  retryBtn: {
    paddingHorizontal: 20, paddingVertical: 8, borderRadius: BorderRadius.pill,
    backgroundColor: 'rgba(255,215,0,0.12)', borderWidth: 1, borderColor: Colors.gold400,
  },
  retryText: { fontSize: FontSize.md, color: Colors.gold400, fontWeight: '600' },
  searchRow: { flexDirection: 'row', gap: Spacing.sm, marginBottom: Spacing.md },
  searchRowStacked: { flexDirection: 'column', alignItems: 'stretch' },
  searchInput: {
    flex: 1, minWidth: 0, minHeight: 44, borderWidth: 1, borderColor: Colors.borderLight,
    borderRadius: BorderRadius.pill, paddingHorizontal: Spacing.md, paddingVertical: 8,
    color: Colors.textPrimary, fontSize: FontSize.md,
    backgroundColor: 'rgba(255,255,255,0.03)',
  },
  searchBtn: {
    minHeight: 44, paddingHorizontal: Spacing.lg, paddingVertical: 8,
    borderRadius: BorderRadius.pill,
    backgroundColor: Colors.gold400, alignItems: 'center', justifyContent: 'center',
  },
  searchBtnText: {
    fontSize: FontSize.md, color: Colors.bgPrimary, fontWeight: '700',
    textAlign: 'center', flexShrink: 1,
  },
  searchBanner: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    marginBottom: Spacing.md, paddingHorizontal: Spacing.sm,
  },
  searchBannerStacked: { alignItems: 'flex-start', flexDirection: 'column', gap: Spacing.xs },
  searchBannerText: { flex: 1, minWidth: 0, fontSize: FontSize.sm, color: Colors.textSecondary },
  searchClearText: { fontSize: FontSize.sm, color: Colors.gold400, fontWeight: '600' },
  archiveFilter: { alignSelf: 'flex-start', marginBottom: Spacing.md, paddingVertical: 4 },
  archiveFilterText: { fontSize: FontSize.sm, color: Colors.gold400, fontWeight: '600' },
  archivedBadge: {
    alignSelf: 'flex-start', marginTop: Spacing.xs, paddingHorizontal: Spacing.sm,
    paddingVertical: 2, borderRadius: BorderRadius.sm, overflow: 'hidden',
    color: Colors.textSecondary, backgroundColor: 'rgba(255,255,255,0.08)',
    fontSize: FontSize.sm,
  },
  compose: {
    backgroundColor: 'rgba(99,102,241,0.06)', borderWidth: 1, borderColor: Colors.borderLight,
    borderRadius: BorderRadius.lg, padding: Spacing.md, marginBottom: Spacing.lg, gap: Spacing.sm,
  },
  composeTitle: { fontSize: FontSize.md, color: Colors.gold400, fontWeight: '600' },
  composeInput: {
    minHeight: 64, borderWidth: 1, borderColor: Colors.borderLight, borderRadius: BorderRadius.md,
    paddingHorizontal: Spacing.md, paddingVertical: Spacing.sm, color: Colors.textPrimary,
    fontSize: FontSize.title, lineHeight: LineHeight.body, textAlignVertical: 'top',
    backgroundColor: 'rgba(255,255,255,0.03)',
  },
  chipRow: { flexDirection: 'row' },
  chip: {
    paddingHorizontal: Spacing.md, paddingVertical: 6, borderRadius: BorderRadius.pill,
    borderWidth: 1, borderColor: Colors.borderLight, marginRight: Spacing.sm,
  },
  chipActive: { borderColor: Colors.gold400, backgroundColor: 'rgba(255,215,0,0.12)' },
  chipText: { fontSize: FontSize.sm, color: Colors.textSecondary },
  addBtn: {
    minHeight: 44, paddingVertical: 10, borderRadius: BorderRadius.pill,
    backgroundColor: Colors.gold400, alignItems: 'center', justifyContent: 'center',
  },
  addBtnDisabled: { opacity: 0.4 },
  addBtnText: {
    fontSize: FontSize.md, color: Colors.bgPrimary, fontWeight: '700',
    textAlign: 'center', flexShrink: 1,
  },
  card: {
    flexDirection: 'row', alignItems: 'center', gap: Spacing.md,
    backgroundColor: 'rgba(255,255,255,0.03)', borderWidth: 1, borderColor: Colors.borderLight,
    borderRadius: BorderRadius.lg, padding: Spacing.md, marginBottom: Spacing.sm,
  },
  icon: { fontSize: 20 },
  body: { flex: 1, minWidth: 0 },
  text: { fontSize: FontSize.title, color: Colors.textPrimary, lineHeight: LineHeight.body },
  meta: { fontSize: FontSize.sm, color: Colors.textTertiary, marginTop: 4 },
  deleteBtn: { minWidth: 44, minHeight: 44, padding: 8, alignItems: 'center', justifyContent: 'center' },
  deleteIcon: { fontSize: 18 },
  modalOverlay: {
    flex: 1, backgroundColor: 'rgba(0,0,0,0.6)', justifyContent: 'center', padding: Spacing.lg,
  },
  modalKeyboard: { flex: 1, justifyContent: 'center' },
  modalCard: {
    backgroundColor: Colors.bgCard, borderRadius: BorderRadius.lg, padding: Spacing.lg,
    borderWidth: 1, borderColor: Colors.borderLight,
    // maxHeight 由安全区/窗口高度计算；flexShrink 让键盘压缩后 ScrollView 仍可滚动。
    flexShrink: 1, minHeight: 0, width: '100%',
  },
  modalScroll: { flexGrow: 0, flexShrink: 1, minHeight: 0 },
  modalScrollContent: { paddingBottom: Spacing.xs },
  modalIcon: { fontSize: 24, marginBottom: Spacing.sm },
  modalText: { fontSize: FontSize.lg, color: Colors.textPrimary, lineHeight: LineHeight.body, marginBottom: Spacing.sm },
  modalMeta: { fontSize: FontSize.sm, color: Colors.textTertiary, marginTop: 2 },
  modalReason: { fontSize: FontSize.sm, color: Colors.textSecondary, marginTop: Spacing.sm, lineHeight: LineHeight.body },
  injectRow: {
    flexDirection: 'row', alignItems: 'center', gap: Spacing.md,
    marginTop: Spacing.md, paddingVertical: Spacing.sm,
    borderTopWidth: 1, borderTopColor: Colors.borderLight,
  },
  injectRowStacked: { flexDirection: 'column', alignItems: 'stretch' },
  injectCopy: { flex: 1, minWidth: 0 },
  injectTitle: { fontSize: FontSize.lg, color: Colors.textPrimary, fontWeight: '600' },
  injectHint: {
    fontSize: FontSize.sm, color: Colors.textTertiary,
    lineHeight: LineHeight.caption, marginTop: 2,
  },
  injectSaving: { fontSize: FontSize.sm, color: Colors.textTertiary, marginBottom: Spacing.xs },
  sourceBox: {
    marginTop: Spacing.sm, padding: Spacing.sm,
    borderLeftWidth: 2, borderLeftColor: Colors.borderGoldStrong,
    backgroundColor: 'rgba(255,215,0,0.05)', borderRadius: BorderRadius.sm,
  },
  sourceTitle: { fontSize: FontSize.sm, color: Colors.gold400, fontWeight: '600' },
  sourceExcerpt: {
    fontSize: FontSize.lg, color: Colors.textSecondary,
    lineHeight: LineHeight.body, marginTop: Spacing.xs,
  },
  sourceUnavailable: {
    fontSize: FontSize.sm, color: Colors.textTertiary,
    lineHeight: LineHeight.caption, marginTop: Spacing.sm,
  },
  changeTitle: { fontSize: FontSize.md, color: Colors.gold400, fontWeight: '600', marginBottom: 2 },
  changeHint: {
    fontSize: FontSize.sm, color: Colors.textTertiary,
    lineHeight: LineHeight.caption, marginBottom: Spacing.sm,
  },
  archiveBtn: {
    marginTop: Spacing.md, minHeight: 44, borderRadius: BorderRadius.md, paddingVertical: 12,
    alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: Colors.borderLight,
  },
  archiveBtnText: {
    fontSize: FontSize.md, color: Colors.textSecondary, fontWeight: '600',
    textAlign: 'center', flexShrink: 1,
  },
  shareQuoteBtn: {
    marginTop: Spacing.md, minHeight: 44, borderRadius: BorderRadius.md, paddingVertical: 12,
    alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: Colors.gold400,
  },
  shareQuoteText: {
    fontSize: FontSize.md, color: Colors.gold400, fontWeight: '600',
    textAlign: 'center', flexShrink: 1,
  },
  cancelBtn: {
    marginTop: Spacing.md, minHeight: 44, alignItems: 'center', justifyContent: 'center',
    paddingVertical: 6,
  },
  cancelText: { fontSize: FontSize.md, color: Colors.textTertiary, textAlign: 'center', flexShrink: 1 },
});
