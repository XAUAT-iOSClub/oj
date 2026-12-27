<script setup lang="ts">
import { computed } from 'vue';
import { Icon } from '@iconify/vue';
import { PENDING_JUDGE_STATES } from '../services/polling';
import type { SubmissionResponse } from '../services/api';
import { getJudgeStatus } from '../utils/judgeStatus';

interface TestPoint {
  /** null 表示前面的测试点已失败，本点没有运行 */
  status: string | null;
  timeUsed: number | null;
}

const props = withDefaults(
  defineProps<{
    result: SubmissionResponse;
    /** 编译错误中的行号是否可点击定位到编辑器 */
    locatable?: boolean;
  }>(),
  { locatable: false },
);

const emit = defineEmits<{ (e: 'locate', line: number): void }>();

const meta = computed(() => getJudgeStatus(props.result.status));
const isPending = computed(() => PENDING_JUDGE_STATES.has(props.result.status));

const testPoints = computed<TestPoint[]>(() => {
  const items = props.result.testcase_results ?? [];
  if (isPending.value || props.result.status === 'CE' || !items.length) return [];
  const judged = new Map(items.map((item, index) => [item.testCaseIndex ?? index, item]));
  const total = Math.max(props.result.test_case_count ?? 0, Math.max(...judged.keys()) + 1);
  const failedStatus = props.result.status === 'Partial' ? 'WA' : props.result.status;
  return Array.from({ length: total }, (_, index) => {
    const item = judged.get(index);
    if (!item || item.skipped) return { status: null, timeUsed: null };
    return {
      status: item.passed ? 'AC' : item.status ?? failedStatus,
      timeUsed: item.time_used ?? null,
    };
  });
});

const passedCount = computed(() => testPoints.value.filter((point) => point.status === 'AC').length);
const firstFailed = computed(() =>
  testPoints.value.findIndex((point) => point.status !== null && point.status !== 'AC'));

const usage = computed(() => {
  const parts: string[] = [];
  if (props.result.time_used != null) parts.push(`${props.result.time_used} ms`);
  if (props.result.memory_used) parts.push(`${(props.result.memory_used / 1024).toFixed(1)} MB`);
  return parts.join(' · ');
});

const pointTitle = (point: TestPoint, index: number) => {
  const label = point.status ? getJudgeStatus(point.status).label : '未运行';
  return `测试点 ${index + 1}：${label}${point.timeUsed != null ? `，${point.timeUsed} ms` : ''}`;
};

const HINTS: Record<string, string> = {
  WA: '检查边界情况、数据范围和输出格式，可以用自测输入对比预期结果。',
  TLE: '程序没有在时限内结束，检查循环是否会终止，或换用更快的算法。',
  MLE: '内存超过限制，检查数组大小和是否保存了不必要的数据。',
  OLE: '输出内容过多，检查是否有多余的调试输出或死循环。',
  RE: '程序异常退出，常见原因是数组越界、除以零或读取输入失败。',
  SIGSEGV: '访问了无效内存，检查数组越界、空指针和过深的递归。',
  SystemError: '这次失败不是代码的问题，请稍后重新提交。',
};
const hint = computed(() => HINTS[props.result.status] ?? '');

/** 把编译输出切成片段，带行号的位置可点击 */
const errorParts = computed(() => {
  const text = props.result.compile_error || '编译器没有返回错误信息。';
  const parts: { text: string; line?: number }[] = [];
  const pattern = /[\w./-]+\.(?:cpp|c|py|java|go|js):(\d+)|line\s+(\d+)/gi;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    if (match.index > last) parts.push({ text: text.slice(last, match.index) });
    parts.push({ text: match[0], line: Number(match[1] ?? match[2]) });
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last) });
  return parts;
});
</script>

<template>
  <div class="judge-result">
    <div class="judge-banner" :class="meta.badge" role="status">
      <Icon
        :icon="isPending
          ? 'material-symbols:progress-activity'
          : meta.solved ? 'material-symbols:check-circle-rounded' : 'material-symbols:error-rounded'"
        class="h-5 w-5 shrink-0"
        :class="{ 'animate-spin': isPending }"
        aria-hidden="true"
      />
      <span class="judge-banner__label">{{ meta.label }}</span>
      <span v-if="testPoints.length" class="judge-banner__meta">{{ passedCount }} / {{ testPoints.length }} 个测试点</span>
      <span v-if="usage && !isPending" class="judge-banner__meta judge-banner__usage">{{ usage }}</span>
    </div>

    <p v-if="hint" class="judge-hint">
      <template v-if="firstFailed >= 0">第 {{ firstFailed + 1 }} 个测试点未通过。</template>{{ hint }}
    </p>

    <section v-if="result.status === 'CE'" class="judge-compile">
      <h4 class="judge-compile__title">编译输出<template v-if="locatable && errorParts.some((part) => part.line)">（点击行号可定位）</template></h4>
      <pre class="judge-compile__body"><template v-for="(part, index) in errorParts" :key="index"><button
        v-if="part.line && locatable"
        type="button"
        class="judge-compile__link"
        @click="emit('locate', part.line)"
      >{{ part.text }}</button><template v-else>{{ part.text }}</template></template></pre>
    </section>

    <ol v-if="testPoints.length" class="judge-points" aria-label="测试点结果">
      <li
        v-for="(point, index) in testPoints"
        :key="index"
        class="judge-point"
        :class="point.status ? getJudgeStatus(point.status).badge : 'is-skipped'"
        :title="pointTitle(point, index)"
      >
        <span class="judge-point__no">{{ index + 1 }}</span>
        <span aria-hidden="true">{{ point.status ? getJudgeStatus(point.status).short : '—' }}</span>
        <span class="sr-only">{{ pointTitle(point, index) }}</span>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.judge-result {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.judge-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.625rem;
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius-card);
}
.judge-banner__label {
  font-size: 15px;
  font-weight: 600;
}
.judge-banner__meta {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.judge-banner__usage {
  margin-left: auto;
  font-family: var(--font-mono);
}
.judge-hint {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--color-muted-foreground);
}
.judge-compile {
  overflow: hidden;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card);
}
.judge-compile__title {
  margin: 0;
  padding: 0.5rem 0.75rem;
  font-size: 12px;
  font-weight: 500;
  color: var(--color-muted-foreground);
  background: var(--color-surface-muted);
}
.judge-compile__body {
  max-height: 20rem;
  margin: 0;
  padding: 0.75rem;
  overflow: auto;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--color-foreground);
}
.judge-compile__link {
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  color: var(--color-accent-text);
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
}
.judge-points {
  display: flex;
  flex-wrap: wrap;
  gap: 0.375rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.judge-point {
  display: inline-flex;
  align-items: baseline;
  gap: 0.375rem;
  padding: 0.25rem 0.5rem;
  border-radius: 4px;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 500;
}
.judge-point__no {
  opacity: 0.7;
}
.judge-point.is-skipped {
  background: var(--color-muted);
  color: var(--color-muted-foreground);
}
</style>
