import { computed, shallowRef } from 'vue';
import { getProblemProgress, getProblemStats, type ProblemCount } from '../services/api';
import { useAuthStore } from '../stores/auth';

/**
 * 题库进度与通过率。
 *
 * 数据以服务端为准，换设备或清除浏览器数据后仍然正确；
 * 模块级缓存让页面切换时先显示上次结果，再在后台刷新。
 */

const EMPTY: ProblemCount = { submissions: 0, accepted: 0 };

const progress = shallowRef<Record<string, ProblemCount>>({});
const progressOwner = shallowRef<string | null>(null);
const siteStats = shallowRef<Record<string, ProblemCount>>({});

export type SolveState = 'solved' | 'attempted' | 'todo';

export function useProblemProgress() {
  const authStore = useAuthStore();
  const currentUser = computed(() => (authStore.isAuthenticated ? String(authStore.userInfo?.id ?? 'me') : null));

  // 缓存属于其他账号（或已退出登录）时视为空，避免串号
  const ownProgress = computed(() =>
    currentUser.value && progressOwner.value === currentUser.value ? progress.value : {});

  const loadProgress = async () => {
    const owner = currentUser.value;
    if (!owner) return;
    const { data } = await getProblemProgress();
    if (owner !== currentUser.value) return;
    progress.value = data;
    progressOwner.value = owner;
  };

  const loadSiteStats = async () => {
    siteStats.value = (await getProblemStats()).data;
  };

  const getProgress = (problemId: number): ProblemCount => ownProgress.value[problemId] ?? EMPTY;

  const getSolveState = (problemId: number): SolveState => {
    const own = getProgress(problemId);
    if (own.accepted > 0) return 'solved';
    return own.submissions > 0 ? 'attempted' : 'todo';
  };

  const getSiteStats = (problemId: number): ProblemCount => siteStats.value[problemId] ?? EMPTY;

  /** 全站通过率（百分比）；无人提交时返回 null，不显示误导性的 0% */
  const getAcceptRate = (problemId: number): number | null => {
    const { submissions, accepted } = getSiteStats(problemId);
    return submissions > 0 ? Math.round((accepted / submissions) * 100) : null;
  };

  return { loadProgress, loadSiteStats, getProgress, getSolveState, getSiteStats, getAcceptRate };
}
