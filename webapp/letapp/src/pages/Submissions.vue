<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { Icon } from '@iconify/vue';
import SubmissionDrawer from '../components/SubmissionDrawer.vue';
import { stashCode } from '../composables/useProblemCode';
import {
  listMySubmissions,
  type SubmissionDetail,
  type SubmissionHistoryItem,
  type SubmissionSource,
} from '../services/api';
import { PENDING_JUDGE_STATES } from '../services/polling';
import { getJudgeStatus, STATUS_FILTER_OPTIONS } from '../utils/judgeStatus';
import { getLanguageLabel, JUDGE_LANGUAGES } from '../utils/languages';
import { formatDateTime } from '../utils/time';

const PER_PAGE = 20;
/** 有提交仍在判题时的刷新间隔与次数上限，避免卡住的提交导致无限轮询 */
const REFRESH_INTERVAL = 3000;
const MAX_REFRESHES = 40;

const route = useRoute();
const router = useRouter();

const submissions = ref<SubmissionHistoryItem[]>([]);
const total = ref(0);
const loading = ref(true);
const loadError = ref('');
const selected = ref<{ id: number; source: SubmissionSource } | null>(null);

let requestId = 0;
let refreshTimer: ReturnType<typeof setTimeout> | undefined;
let refreshCount = 0;

// 筛选条件以 URL 为准：刷新、后退和分享链接都能还原；无法识别的值直接忽略
const oneOf = (value: unknown, options: { value: string }[]) =>
  typeof value === 'string' && options.some((item) => item.value === value) ? value : '';
const positiveInt = (value: unknown) => {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : undefined;
};

const statusFilter = computed(() => oneOf(route.query.status, STATUS_FILTER_OPTIONS));
const languageFilter = computed(() => oneOf(route.query.language, JUDGE_LANGUAGES));
const problemFilter = computed(() => positiveInt(route.query.problem));
const currentPage = computed(() => positiveInt(route.query.page) ?? 1);

const hasFilters = computed(() =>
  Boolean(statusFilter.value || languageFilter.value || problemFilter.value));
const totalPages = computed(() => Math.max(Math.ceil(total.value / PER_PAGE), 1));

const problemFilterLabel = computed(() => {
  const match = submissions.value.find((item) => item.problem_id === problemFilter.value);
  return match?.problem_title ?? '指定题目';
});

/** 首页、末页和当前页附近的页码；0 表示省略号 */
const pageItems = computed(() => {
  const pages = [...new Set([1, currentPage.value - 1, currentPage.value, currentPage.value + 1, totalPages.value])]
    .filter((page) => page >= 1 && page <= totalPages.value)
    .sort((a, b) => a - b);
  return pages.flatMap((page, index) => {
    const gap = page - (pages[index - 1] ?? page - 1);
    if (gap === 2) return [page - 1, page];
    return gap > 2 ? [0, page] : [page];
  });
});

/** 列表里还有提交在判题时，稍后静默刷新 */
const scheduleRefresh = () => {
  if (refreshCount >= MAX_REFRESHES) return;
  if (!submissions.value.some((item) => PENDING_JUDGE_STATES.has(item.status))) return;
  refreshCount += 1;
  refreshTimer = setTimeout(() => void load(true), REFRESH_INTERVAL);
};

const load = async (silent = false) => {
  clearTimeout(refreshTimer);
  const current = ++requestId;
  if (!silent) {
    loading.value = true;
    refreshCount = 0;
  }
  loadError.value = '';
  try {
    const result = await listMySubmissions(currentPage.value, PER_PAGE, {
      status: statusFilter.value,
      language: languageFilter.value,
      problemId: problemFilter.value,
    });
    if (current !== requestId) return;
    submissions.value = result.data;
    total.value = result.total;
    // 链接里的页码可能已经超出范围，回到最后一页
    if (!result.data.length && result.total > 0 && currentPage.value > totalPages.value) {
      void router.replace({ query: { ...route.query, page: String(totalPages.value) } });
    }
  } catch (error) {
    // 后台刷新失败时保留已有列表
    if (current !== requestId || silent) return;
    loadError.value = error instanceof Error ? error.message : '提交记录加载失败';
    submissions.value = [];
    total.value = 0;
  } finally {
    if (current === requestId) {
      loading.value = false;
      scheduleRefresh();
    }
  }
};

const setFilter = (key: 'status' | 'language' | 'problem', value: string) => {
  const query = { ...route.query, [key]: value || undefined, page: undefined };
  void router.replace({ query });
};

const clearFilters = () => void router.replace({ query: {} });

const goToPage = (page: number) => {
  void router.push({ query: { ...route.query, page: page > 1 ? String(page) : undefined } });
};

const formatSubmittedAt = (value: string | null) =>
  formatDateTime(value, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) || '—';

const reuseCode = (detail: SubmissionDetail) => {
  stashCode({
    problemId: detail.problem_id,
    language: detail.language,
    code: detail.code,
    reason: 'submission',
  });
  void router.push(`/problems/${detail.problem_id}`);
};

watch(
  [statusFilter, languageFilter, problemFilter, currentPage],
  () => {
    // 离开本页时 query 也会变化，此时不必再请求
    if (route.name === 'Submissions') void load();
  },
  { immediate: true },
);
onUnmounted(() => {
  requestId += 1;
  clearTimeout(refreshTimer);
});
</script>

<template>
  <div class="min-h-[calc(100vh-var(--header-h,4rem))] bg-[var(--color-background)]">
    <div class="app-container py-6">
      <header class="mb-4">
        <h1 class="text-2xl font-bold text-[var(--color-foreground)]">提交记录</h1>
        <p class="ui-section-sub mt-1">点击一条记录，查看代码和判题结果。</p>
      </header>

      <div class="submission-filters">
        <label class="submission-filters__field">
          <span class="sr-only">按状态筛选</span>
          <select
            class="ui-input"
            :value="statusFilter"
            @change="setFilter('status', ($event.target as HTMLSelectElement).value)"
          >
            <option value="">全部状态</option>
            <option v-for="item in STATUS_FILTER_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="submission-filters__field">
          <span class="sr-only">按语言筛选</span>
          <select
            class="ui-input"
            :value="languageFilter"
            @change="setFilter('language', ($event.target as HTMLSelectElement).value)"
          >
            <option value="">全部语言</option>
            <option v-for="item in JUDGE_LANGUAGES" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <button
          v-if="problemFilter"
          type="button"
          class="ui-btn ui-btn-secondary ui-btn-sm submission-filters__chip"
          :aria-label="`取消按题目筛选：${problemFilterLabel}`"
          @click="setFilter('problem', '')"
        >
          <span class="truncate">{{ problemFilterLabel }}</span>
          <Icon icon="material-symbols:close-rounded" class="h-4 w-4 shrink-0" aria-hidden="true" />
        </button>
        <p v-if="!loading && !loadError" class="submission-filters__count" role="status">
          {{ hasFilters ? '符合条件' : '共' }} <b>{{ total }}</b> 次提交
        </p>
      </div>

      <div v-if="loading" class="space-y-2" aria-busy="true" aria-label="正在加载提交记录">
        <div v-for="i in 6" :key="i" class="ui-skeleton h-14 w-full"></div>
      </div>

      <div v-else-if="loadError" class="ui-empty">
        <Icon icon="material-symbols:cloud-off-rounded" class="h-8 w-8 text-[var(--color-danger)]" aria-hidden="true" />
        <p class="font-semibold text-[var(--color-foreground)]">提交记录加载失败</p>
        <p>{{ loadError }}</p>
        <button type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="load()">重新加载</button>
      </div>

      <div v-else-if="!submissions.length && hasFilters" class="ui-empty">
        <Icon icon="material-symbols:search-off" class="h-8 w-8" aria-hidden="true" />
        <p class="font-semibold text-[var(--color-foreground)]">没有符合条件的提交</p>
        <button type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="clearFilters">清除筛选</button>
      </div>

      <div v-else-if="!submissions.length" class="ui-empty">
        <Icon icon="material-symbols:inbox-rounded" class="h-8 w-8" aria-hidden="true" />
        <p class="font-semibold text-[var(--color-foreground)]">还没有提交记录</p>
        <p>去题库挑一道题，提交后会显示在这里。</p>
        <router-link to="/problems" class="ui-btn ui-btn-primary ui-btn-sm">前往题库</router-link>
      </div>

      <template v-else>
        <ul class="submission-list">
          <li v-for="item in submissions" :key="`${item.source}-${item.id}`">
            <button type="button" class="submission-row" @click="selected = { id: item.id, source: item.source }">
              <span class="submission-row__status">
                <span class="ui-badge" :class="getJudgeStatus(item.status).badge">{{ getJudgeStatus(item.status).label }}</span>
              </span>
              <span class="submission-row__title">{{ item.problem_title }}</span>
              <span class="submission-row__meta">
                <span class="submission-row__language">{{ getLanguageLabel(item.language) }}</span>
                <span class="submission-row__runtime">{{ item.time_used != null ? `${item.time_used} ms` : '—' }}</span>
                <span class="submission-row__time">{{ formatSubmittedAt(item.created_at) }}</span>
              </span>
              <Icon icon="material-symbols:chevron-right-rounded" class="submission-row__chevron" aria-hidden="true" />
            </button>
          </li>
        </ul>

        <nav v-if="totalPages > 1" class="submission-pager" aria-label="提交记录分页">
          <button
            type="button"
            class="ui-btn ui-btn-secondary ui-btn-sm"
            :disabled="currentPage <= 1"
            @click="goToPage(currentPage - 1)"
          >
            上一页
          </button>
          <div class="ui-pager">
            <template v-for="(page, index) in pageItems" :key="`${page}-${index}`">
              <span v-if="page === 0" class="submission-pager__gap" aria-hidden="true">…</span>
              <button
                v-else
                type="button"
                class="ui-pager-item"
                :class="{ 'ui-pager-item-active': page === currentPage }"
                :aria-current="page === currentPage ? 'page' : undefined"
                :aria-label="`第 ${page} 页`"
                @click="goToPage(page)"
              >
                {{ page }}
              </button>
            </template>
          </div>
          <button
            type="button"
            class="ui-btn ui-btn-secondary ui-btn-sm"
            :disabled="currentPage >= totalPages"
            @click="goToPage(currentPage + 1)"
          >
            下一页
          </button>
        </nav>
      </template>
    </div>

    <SubmissionDrawer
      :target="selected"
      show-problem-link
      @close="selected = null"
      @reuse="reuseCode"
      @judged="load(true)"
    />
  </div>
</template>

<style scoped>
.submission-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  margin-bottom: 1rem;
}
.submission-filters__field {
  flex: 1 1 8rem;
}
.submission-filters__chip {
  max-width: 100%;
}
.submission-filters__count {
  width: 100%;
  margin: 0;
  font-size: 13px;
  color: var(--color-muted-foreground);
}
.submission-filters__count b {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--color-foreground);
}

.submission-list {
  margin: 0;
  padding: 0;
  overflow: hidden;
  list-style: none;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card);
  background: var(--color-surface);
}
.submission-list > li + li {
  border-top: 1px solid var(--color-border);
}
.submission-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.375rem 0.75rem;
  width: 100%;
  min-height: 56px;
  padding: 0.75rem 1rem;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.18s ease;
}
.submission-row:hover {
  background: var(--color-surface-muted);
}
.submission-row:focus-visible {
  outline-offset: -2px;
}
.submission-row__status {
  grid-area: 1 / 2;
}
.submission-row__title {
  grid-area: 1 / 1;
  overflow: hidden;
  font-size: 15px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--color-foreground);
}
.submission-row__meta {
  grid-area: 2 / 1 / auto / span 2;
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem 0.75rem;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--color-muted-foreground);
}
.submission-row__chevron {
  display: none;
  width: 18px;
  height: 18px;
  color: var(--color-muted-foreground);
}

.submission-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  margin-top: 1rem;
}
.submission-pager__gap {
  width: 1.25rem;
  text-align: center;
  color: var(--color-muted-foreground);
}

@media (max-width: 479px) {
  /* 小屏只保留前后翻页与当前页，避免页码挤出屏幕 */
  .submission-pager {
    justify-content: space-between;
  }
  .submission-pager .ui-pager-item:not(.ui-pager-item-active),
  .submission-pager__gap {
    display: none;
  }
}

@media (min-width: 768px) {
  .submission-filters__field {
    flex: 0 0 11rem;
  }
  .submission-filters__chip {
    max-width: 16rem;
  }
  .submission-filters__count {
    width: auto;
    margin-left: auto;
  }
  .submission-row {
    grid-template-columns: 7.5rem minmax(0, 1fr) auto 18px;
  }
  .submission-row__status,
  .submission-row__title,
  .submission-row__meta {
    grid-area: auto;
  }
  .submission-row__meta {
    display: grid;
    grid-template-columns: 5.5rem 5rem 9.5rem;
    gap: 0.75rem;
  }
  .submission-row__runtime,
  .submission-row__time {
    text-align: right;
  }
  .submission-row__chevron {
    display: block;
  }
}
</style>
