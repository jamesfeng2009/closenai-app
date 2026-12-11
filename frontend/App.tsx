import React, { useCallback, useEffect, useRef, useState } from 'react';
import { StatusBar } from 'expo-status-bar';
import {
  Linking,
  StyleSheet,
  ActivityIndicator,
  AppState,
  LogBox,
  Settings,
  View,
  type AppStateStatus,
} from 'react-native';
// RN 自带 SafeAreaView 只处理上下，Duo 侧边 rail 的左右 inset 会被忽略；
// 统一换成 react-native-safe-area-context 版本，并在根上挂 Provider。
import { SafeAreaProvider, SafeAreaView, type Edge } from 'react-native-safe-area-context';
import { NavigationContainer, useNavigationContainerRef } from '@react-navigation/native';
import type { NavigatorScreenParams } from '@react-navigation/native';
import type { ShareCardVariant } from './src/types';
// JS tab bar 不会进 iPhone Duo 的侧边 rail；原生 tab bar 由系统托管，
// 折叠态是底部栏、展开态自动迁移到 rail/sidebar，无需自己复刻 inset。
import { createNativeBottomTabNavigator } from '@bottom-tabs/react-navigation';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { I18nextProvider, useTranslation } from 'react-i18next';
import AsyncStorage from '@react-native-async-storage/async-storage';

import HomeScreen from './src/screens/HomeScreen';
import ExploreScreen from './src/screens/ExploreScreen';
import ReflectScreen from './src/screens/ReflectScreen';
import ProfileScreen from './src/screens/ProfileScreen';
import OnboardingScreen from './src/screens/OnboardingScreen';
import AuthScreen from './src/screens/AuthScreen';
import ForgotPasswordScreen from './src/screens/ForgotPasswordScreen';
import PersonalityScreen from './src/screens/PersonalityScreen';
import PaywallScreen from './src/screens/PaywallScreen';
import MemoriesScreen from './src/screens/MemoriesScreen';
import RelationshipTimelineScreen from './src/screens/RelationshipTimelineScreen';
import GrowthRecordsScreen from './src/screens/GrowthRecordsScreen';
import ShareCardScreen from './src/screens/ShareCardScreen';
import FirstReadCardScreen from './src/screens/FirstReadCardScreen';
import Week1ReportScreen from './src/screens/Week1ReportScreen';
import BedtimeReviewScreen from './src/screens/BedtimeReviewScreen';
import InsightsScreen from './src/screens/InsightsScreen';
import MessagesScreen from './src/screens/MessagesScreen';
import PrivacySecurityScreen from './src/screens/PrivacySecurityScreen';
import ConsentLedgerScreen from './src/screens/ConsentLedgerScreen';
import HelpFeedbackScreen from './src/screens/HelpFeedbackScreen';
import { Colors } from './src/theme/colors';
import { initI18n, default as i18n } from './src/i18n';
import { loadSession, updateUserSettings, isLoggedIn } from './src/services/api';
import { parseReferralFromUrl, savePendingReferral } from './src/services/referral';
import { flushAnalytics, track } from './src/services/analytics';
import { getActiveRouteName, screenViewProperties } from './src/services/screenTracking';
import { registerForPushNotifications, subscribePushTokenChanges, subscribeProactiveMessageSync } from './src/services/push';
import { getDatabase } from './src/services/db/database';
import { onSessionReset } from './src/services/session';
import { runColdStart } from './src/services/coldStart';
import { startMonitoring } from './src/services/monitoring';
import { AuthProvider } from './src/context/AuthContext';
import CrashBoundary from './src/components/CrashBoundary';

const ONBOARDED_KEY = '@closenai/onboarded';

const uiTestFlag = Settings.get('uiTest');
if (__DEV__ && (uiTestFlag === true || uiTestFlag === 'YES' || uiTestFlag === '1')) {
  LogBox.ignoreAllLogs();
}

/** 四边都吃：Duo 内屏的侧边 rail 属于 left/right inset，RN 自带 SafeAreaView 管不到。 */
const SAFE_EDGES: Edge[] = ['top', 'right', 'bottom', 'left'];

// 崩溃监控须在首次渲染前初始化（DSN 留空时为 no-op，见 src/services/monitoring.ts）
startMonitoring();

export type RootTabParamList = {
  Growth: undefined;
  Explore: undefined;
  Reflect: undefined;
  // openDelete=1 表示进入本页后立即弹出注销确认（合规 5.1.1：隐私页可直达注销）
  Profile: { openDelete?: number } | undefined;
};

export type RootStackParamList = {
  // 支持 navigate('Tabs', { screen: 'Profile', params: {...} }) 跳到指定 Tab
  Tabs: NavigatorScreenParams<RootTabParamList> | undefined;
  Auth: undefined;
  ForgotPassword: undefined;
  Personality: undefined;
  Paywall: undefined;
  // Q8d：从聊天「本次参考」定位某条记忆；不传则直接打开列表。
  Memories: { initialMemoryId?: string } | undefined;
  RelationshipTimeline: undefined;
  GrowthRecords: undefined;
  // 回忆卡走第四模板时带 memory_id；不传即三张性格名片
  ShareCard: {
    variant?: ShareCardVariant;
    memory_id?: string;
    // 金句卡（KG-30）：source_* 是导出的输入，quote_* 只给本地预览排版
    source_type?: 'memory' | 'reflection';
    source_id?: string;
    quote_text?: string;
    quote_date?: string;
  } | undefined;
  FirstReadCard: undefined;
  Week1Report: undefined;
  // 睡前复盘全屏（§5.16 S1 / UI Screen 26）：三步流程带输入框，不做 modal
  BedtimeReview: undefined;
  // KG-27：情绪统计从 Explore/Profile 进入时直接滚到那一张卡（'mood'），不带即停在页首
  Insights: { initialSection?: 'mood' } | undefined;
  Messages: undefined;
  PrivacySecurity: undefined;
  // P2 #29：同意台账（六用途 × 版本 × 授予/撤回时刻），从隐私与安全页进入
  ConsentLedger: undefined;
  HelpFeedback: undefined;
};

const Tab = createNativeBottomTabNavigator<RootTabParamList>();
const Stack = createNativeStackNavigator<RootStackParamList>();

/** 四 Tab 顺序与审核叙事绑定（成长→探索→Reflect→我的），不随屏幕宽度变化。 */
function TabNavigator() {
  const { t } = useTranslation();
  return (
    <Tab.Navigator
      tabBarActiveTintColor={Colors.gold400}
      tabBarInactiveTintColor={Colors.textSecondary}
    >
      <Tab.Screen
        name="Growth"
        component={HomeScreen}
        options={{ tabBarLabel: t('tabs.growth'), tabBarIcon: () => ({ sfSymbol: 'chart.bar' }) }}
      />
      <Tab.Screen
        name="Explore"
        component={ExploreScreen}
        options={{ tabBarLabel: t('tabs.explore'), tabBarIcon: () => ({ sfSymbol: 'safari' }) }}
      />
      <Tab.Screen
        name="Reflect"
        component={ReflectScreen}
        options={{ tabBarLabel: t('tabs.reflect'), tabBarIcon: () => ({ sfSymbol: 'square.and.pencil' }) }}
      />
      <Tab.Screen
        name="Profile"
        component={ProfileScreen}
        options={{ tabBarLabel: t('tabs.profile'), tabBarIcon: () => ({ sfSymbol: 'person' }) }}
      />
    </Tab.Navigator>
  );
}

function AppRoot() {
  const [ready, setReady] = useState(false);
  const [onboarded, setOnboarded] = useState(false);

  // 页面埋点（H2）：导航就绪与状态变化各检一次，落到本地队列由 flushAnalytics 批量上送
  // 带 RootStackParamList 泛型：泛型留空时 navigate 的参数是 never（埋点只用 isReady/getRootState 时看不出来，
  // D-G7 要点开通知跳 Messages 才暴露）
  const navRef = useNavigationContainerRef<RootStackParamList>();
  const lastScreenRef = useRef<string | null>(null);
  const emitScreenView = useCallback(() => {
    if (!navRef.isReady()) return;
    const props = screenViewProperties(
      lastScreenRef.current,
      getActiveRouteName(navRef.getRootState())
    );
    if (!props) return;
    lastScreenRef.current = props.screen;
    track('screen_view', props);
  }, [navRef]);

  useEffect(() => {
    // M4 Universal Links：已安装用户点别人分享的 closenai.app/r/{code} 会直接打开本 App，
    // 路由解析不了这条链接（它不属于任何 screen），所以这里只做一件事——把推荐码存成
    // 待消费引用，注册/首次登录时随 ref 上送。未安装时同一条链接落到 CF Pages 落地页。
    // 归因上限（App Store 一跳丢参数）见 src/services/referral.ts 头注释。
    const ingestReferral = (url: string | null | undefined): void => {
      const code = parseReferralFromUrl(url);
      if (code) savePendingReferral(code).catch(() => {});
    };
    Linking.getInitialURL()
      .then(ingestReferral)
      .catch(() => {});
    const linkSubscription = Linking.addEventListener('url', ({ url }) => ingestReferral(url));

    // 时区上报为非关键路径：fire-and-forget，不阻塞启动
    // （出海规范：后端按用户本地时区计算配额重置/streak/主动消息时间）
    // 游客守卫：未登录不上报——production 无 Bearer 必 401、development 匿名身份必 40401，
    // 纯噪音请求；登录成功后由 AuthContext.login 补报一次
    const reportTimezone = () => {
      try {
        if (!isLoggedIn()) return;
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (tz) updateUserSettings({ timezone: tz }).catch(() => {});
      } catch {
        // ignore
      }
    };

    // 冷启动关键路径：i18n / 登录态恢复 / 引导标记 / SQLite 预热 四者无依赖并行加载，整体 4s 上限
    // （loadSession 从 SecureStore 读 access/refresh token；原生侧挂起时强制放行，
    //  详见 src/services/coldStart.ts 的超时与「向上修正」口径）
    // SQLite 预热：打开 + 迁移在 ready 前完成，首屏 SWR 缓存读/热力图/消息中心不再碰首查开销
    const coldStart = runColdStart({
      initI18n,
      loadSession,
      readOnboarded: () => AsyncStorage.getItem(ONBOARDED_KEY),
      initDatabase: async () => getDatabase(),
      onReady: () => {
        setReady(true);
        // 首帧渲染之后上报时区（仅已登录用户；游客被守卫跳过）
        reportTimezone();
        // 首帧后注册推送 token（fire-and-forget，不阻塞 ready 门闸；
        // 游客/模拟器/权限被拒由 push.ts 内静默跳过；登录成功后由 AuthContext.login 补报）
        registerForPushNotifications().catch(() => {});
        // 首帧后上送本地分析事件队列（仅已登录；后端校验 consent + 匿名化转发 PostHog）
        if (isLoggedIn()) flushAnalytics().catch(() => {});
      },
      onOnboarded: setOnboarded,
    });

    // App 从后台回到前台时重新检测时区（跨时区旅行场景：streak 重置/push 时间需按新时区）
    const subscription = AppState.addEventListener('change', (nextAppState: AppStateStatus) => {
      if (nextAppState === 'active') {
        reportTimezone();
        // 回到前台时上送累积的分析事件（离线期间的事件延迟批量上送，口径按 occurred_at）
        if (isLoggedIn()) flushAnalytics().catch(() => {});
      }
    });

    // 会话重置（登出 / token 失效 / 注销）：重读引导标记
    // - 登出 / token 失效：引导标记保留（游客可继续浏览 Tabs）
    // - 注销账号：引导标记已清（resetSessionFull），回到引导页
    const sessionCleanup = onSessionReset(() => {
      AsyncStorage.getItem(ONBOARDED_KEY)
        .then((stored) => setOnboarded(stored === '1'))
        .catch(() => setOnboarded(false));
    });

    // APNs/FCM device token 轮换时重新上报后端（游客态在 push.ts 内守卫）
    const pushTokenCleanup = subscribePushTokenChanges();
    // 主动消息推送落库（前台收到/点击通知/冷启动拉起三时机），消息中心离线可见
    // D-G7：点开通知（后台 response + 冷启动两支）顺手跳到消息中心。导航真源留在这里，
    // push.ts 只回调不 import 导航容器；未 ready 或路由抛错一律静默——落库先于跳转，消息不会丢。
    const proactiveSyncCleanup = subscribeProactiveMessageSync(() => {
      if (!navRef.isReady()) return;
      try {
        navRef.navigate('Messages');
      } catch {
        // 静默：导航失败只意味着用户停在原页面，推送本身已经落库
      }
    });

    return () => {
      coldStart.cancel();
      linkSubscription.remove();
      subscription.remove();
      sessionCleanup();
      pushTokenCleanup();
      proactiveSyncCleanup();
    };
  }, []);

  if (!ready) {
    return (
      <SafeAreaView edges={SAFE_EDGES} style={styles.container}>
        <StatusBar style="light" />
        <ActivityIndicator testID="app-loading" color={Colors.gold400} style={styles.loading} />
      </SafeAreaView>
    );
  }

  if (!onboarded) {
    // 引导页自己按四边安全区排版，根节点只负责 Provider 和背景色
    return (
      <View style={styles.container}>
        <StatusBar style="light" />
        <I18nextProvider i18n={i18n}>
          <OnboardingScreen onComplete={() => setOnboarded(true)} />
        </I18nextProvider>
      </View>
    );
  }

  return (
    // 导航容器自己会消费 SafeAreaProvider 的 inset（header / tab bar），
    // 这里再包一层 SafeAreaView 会把 Duo 的左右 rail inset 算两遍
    <View style={styles.container}>
      <StatusBar style="light" />
      <I18nextProvider i18n={i18n}>
        <AuthProvider>
          <NavigationContainer ref={navRef} onReady={emitScreenView} onStateChange={emitScreenView}>
            <Stack.Navigator screenOptions={{ headerShown: false }}>
              <Stack.Screen name="Tabs" component={TabNavigator} />
              <Stack.Screen
                name="Auth"
                component={AuthScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="ForgotPassword"
                component={ForgotPasswordScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="Personality"
                component={PersonalityScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="Paywall"
                component={PaywallScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '', presentation: 'modal' }}
              />
              <Stack.Screen
                name="Memories"
                component={MemoriesScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="RelationshipTimeline"
                component={RelationshipTimelineScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="GrowthRecords"
                component={GrowthRecordsScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="ShareCard"
                component={ShareCardScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="FirstReadCard"
                component={FirstReadCardScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="Week1Report"
                component={Week1ReportScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="BedtimeReview"
                component={BedtimeReviewScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="Insights"
                component={InsightsScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="Messages"
                component={MessagesScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="PrivacySecurity"
                component={PrivacySecurityScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="ConsentLedger"
                component={ConsentLedgerScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
              <Stack.Screen
                name="HelpFeedback"
                component={HelpFeedbackScreen}
                options={{ headerShown: true, headerStyle: { backgroundColor: Colors.bgPrimary }, headerTintColor: Colors.textPrimary, headerTitle: '' }}
              />
            </Stack.Navigator>
          </NavigationContainer>
        </AuthProvider>
      </I18nextProvider>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: Colors.bgPrimary,
  },
  loading: {
    flex: 1,
  },
});

/**
 * 根导出 = 崩溃兜底边界 + 真正的 App。
 * 边界在最外层，因此引导页/导航/任一屏的渲染异常都会落到本地化兜底页，
 * 而不是白屏或闪退（未捕获异常同时被 Sentry 捕获，前提是配了 DSN）。
 */
export default function App() {
  return (
    <SafeAreaProvider>
      <CrashBoundary>
        <AppRoot />
      </CrashBoundary>
    </SafeAreaProvider>
  );
}
