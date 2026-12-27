<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import { NDrawer, NDrawerContent, useMessage } from 'naive-ui';
import { Icon } from '@iconify/vue';
import JudgeResult from './JudgeResult.vue';
import { getSubmission, type SubmissionDetail, type SubmissionSource } from '../services/api';
import { PENDING_JUDGE_STATES, startPolling } from '../services/polling';
import { highlightCode } from '../utils/highlightCode';
import { getLanguageLabel, isEditorLanguage } from '../utils/languages';
import { formatDateTime } from '../utils/time';

const props = defineProps<{
  /** 为 null 时抽屉关闭 */
  target: { id: number; source: SubmissionSource } | null;
  /** 在题目页之外使用时，把题名显示为题目链接 */
  showProblemLink?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'reuse', detail: SubmissionDetail): void;
  /** 打开时仍在判题的提交得到了最终结果 */
  (e: 'judged'): void;
}>();

/** 与站内面板同色，否则深色模式下抽屉会用组件库自带的灰底 */
const DRAWER_THEME = {
  color: 'var(--color-surface)',
  titleTextColor: 'var(--color-foreground)',
  headerBorderBottom: '1px solid var(--color-border)',
  footerBorderTop: '1px solid var(--color-border)',
};

const message = useMessage();
const detail = ref<SubmissionDetail | null>(null);
const loadError = ref('');
let stopPolling: (() => void) | null = null;

const highlighted = computed(() =>
  detail.value ? highlightCode(detail.value.code, detail.value.language) : '');
const lineCount = computed(() => detail.value?.code.split('\n').length ?? 0);
const canReuse = computed(() => Boolean(detail.value && isEditorLanguage(detail.value.language)));

const load = () => {
  stopPolling?.();
  stopPolling = null;
  detail.value = null;
  loadError.value = '';
  const target = props.target;
  if (!target) return;
  let wasPending = false;
  stopPolling = startPolling(
    (signal) => getSubmission(target.id, target.source, signal),
    (value) => {
      detail.value = value;
      if (PENDING_JUDGE_STATES.has(value.status)) {
        wasPending = true;
        return false;
      }
      if (wasPending) emit('judged');
      return true;
    },
    (error) => {
      loadError.value = error instanceof Error ? error.message : '提交详情加载失败';
    },
    1500,
  );
};

const copyCode = async () => {
  if (!detail.value) return;
  try {
    await navigator.clipboard.writeText(detail.value.code);
    message.success('代码已复制');
  } catch {
    message.error('复制失败，请手动选择代码复制');
  }
};

watch(() => props.target, load, { immediate: true });
onUnmounted(() => stopPolling?.());
</script>

<template>
  <NDrawer
    :show="target !== null"
    width="min(720px, 100vw)"
    placement="right"
    :theme-overrides="DRAWER_THEME"
    @update:show="(show: boolean) => { if (!show) emit('close'); }"
  >
    <NDrawerContent closable :native-scrollbar="true">
      <template #header>提交 #{{ target?.id }}</template>

      <div v-if="loadError" class="ui-empty">
        <p>{{ loadError }}</p>
        <button type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="load">重新加载</button>
      </div>

      <div v-else-if="!detail" class="space-y-3" aria-busy="true" aria-label="正在加载提交详情">
        <div class="ui-skeleton h-6 w-2/3"></div>
        <div class="ui-skeleton h-11 w-full"></div>
        <div class="ui-skeleton h-64 w-full"></div>
      </div>

      <div v-else class="submission-detail">
        <div>
          <h3 class="submission-detail__title">
            <RouterLink v-if="showProblemLink" :to="`/problems/${detail.problem_id}`" class="ui-link">{{ detail.problem_title }}</RouterLink>
            <template v-else>{{ detail.problem_title }}</template>
          </h3>
          <p class="submission-detail__meta">
            {{ getLanguageLabel(detail.language) }} · {{ formatDateTime(detail.created_at) || '时间未知' }}
          </p>
        </div>

        <JudgeResult :result="detail" />

        <section class="submission-code">
          <header class="submission-code__head">
            <span>{{ lineCount }} 行</span>
            <button type="button" class="ui-btn ui-btn-ghost ui-btn-sm" @click="copyCode">
              <Icon icon="material-symbols:content-copy-outline-rounded" class="h-4 w-4" aria-hidden="true" />
              复制代码
            </button>
          </header>
          <!-- highlightCode 会先转义源码，输出只含高亮标签 -->
          <pre class="submission-code__body" tabindex="0" aria-label="提交的代码"><code v-html="highlighted"></code></pre>
        </section>
      </div>

      <template v-if="detail" #footer>
        <p v-if="!canReuse" class="submission-detail__note">编辑器暂不支持 {{ getLanguageLabel(detail.language) }}</p>
        <button v-else type="button" class="ui-btn ui-btn-primary ui-btn-md" @click="emit('reuse', detail)">
          用这份代码继续写
        </button>
      </template>
    </NDrawerContent>
  </NDrawer>
</template>

<style scoped>
.submission-detail {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.submission-detail__title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--color-foreground);
}
.submission-detail__meta,
.submission-detail__note {
  margin: 0.25rem 0 0;
  font-size: 13px;
  color: var(--color-muted-foreground);
}
.submission-code {
  overflow: hidden;
  border: 1px solid var(--color-term-line);
  border-radius: var(--radius-card);
  background: var(--color-term-bg);
}
.submission-code__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.25rem 0.25rem 0.25rem 0.75rem;
  border-bottom: 1px solid var(--color-term-line);
  font-size: 12px;
  color: var(--color-term-muted);
  background: var(--color-term-surface);
}
.submission-code__body {
  max-height: 60vh;
  margin: 0;
  padding: 0.75rem;
  overflow: auto;
  font-size: 13px;
  line-height: 1.65;
  tab-size: 4;
  color: var(--color-term-text);
}
.submission-code__body :deep(.token.comment) {
  color: var(--color-term-code-muted);
}
.submission-code__body :deep(.token.string),
.submission-code__body :deep(.token.char) {
  color: var(--color-term-code-string);
}
.submission-code__body :deep(.token.keyword) {
  color: var(--color-term-code-keyword);
}
.submission-code__body :deep(.token.function),
.submission-code__body :deep(.token.number) {
  color: var(--color-term-code-function);
}
.submission-code__body :deep(.token.directive),
.submission-code__body :deep(.token.macro) {
  color: var(--color-term-code-directive);
}
.submission-code__body :deep(.token.operator),
.submission-code__body :deep(.token.punctuation) {
  color: inherit;
  background: none;
}
</style>
