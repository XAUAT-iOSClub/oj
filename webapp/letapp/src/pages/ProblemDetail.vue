<script setup lang="ts">
import { computed, defineAsyncComponent, markRaw, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { Icon } from '@iconify/vue';
import { useMessage, useDialog } from 'naive-ui';
import { useThemeStore } from '../stores/theme';
import { useAuthStore } from '../stores/auth';
import { storeToRefs } from 'pinia';
import type MonacoEditor from '../components/MonacoEditor.vue';
import type MarkdownComponent from '../components/MarkdownComponent.vue';
import JudgeResult from '../components/JudgeResult.vue';
import {
  apiRequest,
  getFavoriteStatus,
  addFavorite,
  getSubmission,
  removeFavorite,
  listMySubmissions,
  normalizeSamples,
  submitLibraryProblem,
  type SubmissionDetail,
  type SubmissionHistoryItem,
  type SubmissionResponse,
  type SubmissionSource,
} from '../services/api';
import { PENDING_JUDGE_STATES, startPolling } from '../services/polling';
import {
  getPreferredLanguage,
  setPreferredLanguage,
  stashCode,
  takeStashedCode,
  useProblemCode,
} from '../composables/useProblemCode';
import { useProblemProgress } from '../composables/useProblemProgress';
import { getJudgeStatus } from '../utils/judgeStatus';
import { EDITOR_LANGUAGES, getLanguageLabel, isEditorLanguage } from '../utils/languages';
import { formatDateTime, formatTime } from '../utils/time';

const SubmissionDrawer = defineAsyncComponent(() => import('../components/SubmissionDrawer.vue'));

const MonacoEditorComp = shallowRef<typeof MonacoEditor>();
const MarkdownComp = shallowRef<typeof MarkdownComponent>();

interface TestCase {
  input: string;
  output: string;
}
interface Problem {
  id: number;
  sourceNumber?: number;
  category?: string;
  categoryLabel?: string;
  title: string;
  difficulty: '简单' | '中等' | '困难';
  tags: string[];
  description: string;
  inputFormat: string;
  outputFormat: string;
  samples: TestCase[];
  testCaseCount: number;
  interactive?: boolean;
  judgeable?: boolean;
  timeLimit: number;
  memoryLimit: number;
  learningMaterial?: string;
  isLibrary?: boolean;
  contestProblemId?: number;
  contestId?: number;
  contestTitle?: string;
}

const route = useRoute();
const router = useRouter();
const message = useMessage();
const dialog = useDialog();
const themeStore = useThemeStore();
const authStore = useAuthStore();
const { isDark } = storeToRefs(themeStore);

const problemId = computed(() => Number(route.params.id));

/* ============ 布局状态 ============ */
const leftWidth = ref(30);
const bottomHeight = ref(280);
const isDraggingLeft = ref(false);
const isDraggingBottom = ref(false);
const mainRef = ref<HTMLElement | null>(null);
const isFocusMode = ref(false);
/** 窄屏下题目与代码分两页显示 */
const mobilePane = ref<'problem' | 'code'>('problem');

/* ============ 题目数据 ============ */
const problem = ref<Problem | null>(null);
const isProblemLoading = ref(true);
const problemLoadError = ref('');
const activeTab = ref<'desc' | 'submissions' | 'hints'>('desc');

/* ============ 代码 / 编辑器 ============ */
const languageTemplates: Record<string, string> = markRaw({
  c: '#include <stdio.h>\n\nint main(void) {\n  // 在此编写代码\n  return 0;\n}',
  cpp: '#include <iostream>\nusing namespace std;\n\nint main() {\n  // 在此编写代码\n  return 0;\n}',
  python: '# 在此编写代码\n',
  java: 'public class Main {\n  public static void main(String[] args) {\n    // 在此编写代码\n  }\n}',
});
const preferredLanguage = getPreferredLanguage();
const language = ref(preferredLanguage && isEditorLanguage(preferredLanguage) ? preferredLanguage : 'cpp');
const code = ref(languageTemplates[language.value] || '');
const editorRef = ref<any>(null);

const currentFilename = computed(
  () => EDITOR_LANGUAGES.find((item) => item.value === language.value)?.filename ?? 'main.txt',
);
const editorLanguageMap: Record<string, string> = {
  c: 'c',
  cpp: 'cpp',
  python: 'python',
  java: 'java',
};

/* ============ 草稿读取与保存 ============ */
type SaveStatus = 'idle' | 'saving' | 'saved' | 'local' | 'error';
const saveStatus = ref<SaveStatus>('idle');
const lastSavedTime = ref<Date | null>(null);
const { keepLocal, saveCode, loadCode } = useProblemCode();

type DraftState = 'loading' | 'ready' | 'failed';
const draftState = ref<DraftState>('loading');
// 编辑器内容当前所属的题目和语言。保存只认这里，不读路由：
// 切换题目或离开页面时路由会先变，按路由保存会把代码写到别的题目上。
let draftTarget: { problemId: number; language: string } | null = null;
// 最近一次载入或保存成功的内容，用来区分「用户编辑」和「程序填充」
let baseline = code.value;
let draftToken = 0;
let saveTimer: ReturnType<typeof setTimeout> | null = null;
let pageDisposed = false;

const setEditorCode = (value: string) => {
  baseline = value;
  code.value = value;
};

const persistDraft = async () => {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = null;
  const target = draftTarget;
  if (!target) return true;
  const value = code.value;
  saveStatus.value = 'saving';
  try {
    const savedTo = await saveCode(target.problemId, target.language, value);
    if (draftTarget !== target) return true;
    baseline = value;
    lastSavedTime.value = new Date();
    if (!saveTimer) saveStatus.value = savedTo === 'cloud' ? 'saved' : 'local';
    return true;
  } catch {
    if (draftTarget === target && !saveTimer) saveStatus.value = 'error';
    return false;
  }
};

const scheduleSave = () => {
  if (!draftTarget) return;
  // 先落到本机：即使随后断网、关闭页面或会话过期，代码也不会丢
  keepLocal(draftTarget.problemId, draftTarget.language, code.value);
  saveStatus.value = 'saving';
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => void persistDraft(), 1500);
};

/** 立即保存尚未上传的修改；没有修改时不发请求 */
const flushDraft = () => (saveTimer ? persistDraft() : Promise.resolve(true));

const saveNow = async () => {
  if (draftState.value !== 'ready') return;
  if (!(await persistDraft())) message.error('云端保存失败，代码已保留在本机');
};

watch(code, (value) => {
  if (value !== baseline || saveTimer) scheduleSave();
});

const applyHandoff = (handoffCode: string) => {
  code.value = handoffCode;
  if (handoffCode !== baseline) scheduleSave();
};

const openDraft = async (targetProblem: number, targetLanguage: string) => {
  const token = ++draftToken;
  draftTarget = null;
  draftState.value = 'loading';
  saveStatus.value = 'idle';
  lastSavedTime.value = null;

  const handoff = takeStashedCode(targetProblem);
  const nextLanguage = handoff && isEditorLanguage(handoff.language) ? handoff.language : targetLanguage;
  language.value = nextLanguage;
  const template = languageTemplates[nextLanguage] || '';
  setEditorCode(template);

  let saved: string | null;
  try {
    saved = await loadCode(targetProblem, nextLanguage);
  } catch {
    if (token !== draftToken || pageDisposed) return;
    if (handoff) stashCode(handoff);
    draftState.value = 'failed';
    return;
  }
  if (token !== draftToken || pageDisposed) return;

  if (saved) setEditorCode(saved);
  draftTarget = { problemId: targetProblem, language: nextLanguage };
  draftState.value = 'ready';
  if (!handoff || handoff.code === code.value) return;
  if (handoff.reason === 'login' || !saved || saved === template) applyHandoff(handoff.code);
  else confirmReplace(handoff.code);
};

const retryDraft = () => void openDraft(problemId.value, language.value);
/** 读取失败后由用户明确选择从模板开始，避免静默覆盖云端代码 */
const startFromTemplate = () => {
  draftTarget = { problemId: problemId.value, language: language.value };
  draftState.value = 'ready';
};

const confirmReplace = (nextCode: string) => {
  dialog.warning({
    title: '替换当前代码',
    content: '编辑器里已有这道题的草稿。用历史提交替换后，当前草稿不会保留。',
    positiveText: '替换草稿',
    negativeText: '保留草稿',
    onPositiveClick: () => applyHandoff(nextCode),
  });
};

/** 从历史提交恢复代码继续编辑 */
const reuseSubmission = async (detail: SubmissionDetail) => {
  openedSubmission.value = null;
  mobilePane.value = 'code';
  if (detail.language !== language.value) {
    stashCode({ problemId: problemId.value, language: detail.language, code: detail.code, reason: 'submission' });
    await flushDraft();
    await openDraft(problemId.value, detail.language);
    return;
  }
  if (detail.code === code.value) return;
  if (code.value === languageTemplates[language.value]) applyHandoff(detail.code);
  else confirmReplace(detail.code);
};

const langMenuOpen = ref(false);
const updateLanguage = async (lang: string) => {
  langMenuOpen.value = false;
  if (lang === language.value) return;
  // 每种语言各有一份草稿，切换前保存即可，不需要用户确认
  await flushDraft();
  setPreferredLanguage(lang);
  await openDraft(problemId.value, lang);
};

/* ============ 提交 / 判题 ============ */
const isSubmitting = ref(false);
const submission = ref<SubmissionResponse | null>(null);
const resultVisible = ref(true);
const activeResultTab = ref<'testcases' | 'run' | 'submit'>('submit');

const pollTimer = ref<(() => void) | null>(null);
const { loadProgress, loadSiteStats, getProgress, getAcceptRate, getSolveState } =
  useProblemProgress();

const stopJudging = () => {
  pollTimer.value?.();
  pollTimer.value = null;
  isSubmitting.value = false;
};

const goLogin = () => {
  // 登录会离开本站，先把当前代码带上，回来后继续
  if (draftTarget && code.value !== languageTemplates[language.value]) {
    stashCode({ ...draftTarget, code: code.value, reason: 'login' });
  }
  authStore.startOAuthLogin('iOSClub', router.currentRoute.value.fullPath, true);
};

const submitCode = async () => {
  if (isSubmitting.value || draftState.value !== 'ready') return;
  const p = problem.value;
  if (!p || p.judgeable === false) {
    message.info('这是一道练习题，不参与自动判题。');
    return;
  }
  if (!authStore.isAuthenticated) {
    dialog.warning({
      title: '登录后提交',
      content: '提交需要登录。当前代码会保留，登录后自动恢复。',
      positiveText: '去登录',
      negativeText: '取消',
      onPositiveClick: goLogin,
    });
    return;
  }
  if (!code.value.trim()) {
    message.warning('请先编写代码');
    return;
  }
  stopJudging();
  isSubmitting.value = true;
  resultVisible.value = true;
  activeResultTab.value = 'submit';
  mobilePane.value = 'code';
  submission.value = {
    id: 0, status: 'Pending', time_used: null, memory_used: null,
    testcase_results: null, fail_testcase_index: null, compile_error: null,
  };
  try {
    const isLibrary = !!p.isLibrary && !!p.contestProblemId;
    const source: SubmissionSource = isLibrary ? 'library' : 'regular';
    const createdId: number = isLibrary
      ? (await submitLibraryProblem({
          contest_problem_id: p.contestProblemId!,
          code: code.value,
          language: language.value,
        })).submission_id
      : (await apiRequest<SubmissionResponse>('/submissions', {
          method: 'POST',
          body: JSON.stringify({
            problem_id: p.id,
            code: code.value,
            language: language.value,
          }),
        })).id;
    if (pageDisposed || problem.value?.id !== p.id) return;
    pollTimer.value = startPolling(
      (signal) => getSubmission(createdId, source, signal),
      (res) => {
        submission.value = res;
        if (PENDING_JUDGE_STATES.has(res.status)) return false;
        isSubmitting.value = false;
        refreshAfterJudge();
        return true;
      },
      (error) => {
        isSubmitting.value = false;
        submission.value = null;
        message.error(error instanceof Error ? error.message : '查询判题结果失败，可稍后在提交记录中查看');
      },
    );
  } catch (e: any) {
    message.error(e?.message || '提交失败');
    isSubmitting.value = false;
    submission.value = null;
  }
};

const refreshAfterJudge = () => {
  void loadProgress().catch(() => {});
  if (activeTab.value === 'submissions') void loadProblemSubmissions();
};

/* ============ 运行（自测） ============ */
const stdin = ref('');
const expectedOutput = ref('');
const selfTestOutput = ref('');
/** 程序正常结束但写入了标准错误，例如调试输出或编译警告 */
const selfTestStderr = ref('');
const selfTestStatus = ref('');
const selfTestVerdict = ref<'pass' | 'fail' | null>(null);
const isSelfTesting = ref(false);

const runSelfTest = async () => {
  if (isSelfTesting.value || draftState.value !== 'ready') return;
  if (!code.value.trim()) {
    message.warning('请先编写代码');
    return;
  }
  isSelfTesting.value = true;
  mobilePane.value = 'code';
  selfTestOutput.value = '';
  selfTestStderr.value = '';
  selfTestStatus.value = '';
  selfTestVerdict.value = null;
  activeResultTab.value = 'run';
  resultVisible.value = true;
  try {
    const endpoint = authStore.isAuthenticated ? '/code/run' : '/code/run/public';
    const res = await apiRequest<any>(endpoint, {
      method: 'POST',
      skipAuth: !authStore.isAuthenticated,
      body: JSON.stringify({
        code: code.value,
        language: editorLanguageMap[language.value] || language.value,
        stdin: stdin.value,
      }),
    });
    // 编译失败、崩溃和超时由接口以错误状态返回；走到这里说明程序已正常结束，
    // 标准错误里的内容不代表运行失败。
    const normalize = (text: string) => text.replace(/\r\n/g, '\n').trim();
    const stdout = normalize(res.stdout || '');
    selfTestStderr.value = normalize(res.stderr || '');
    selfTestOutput.value = stdout;
    const expected = normalize(expectedOutput.value);
    if (expected) {
      selfTestVerdict.value = stdout === expected ? 'pass' : 'fail';
      selfTestStatus.value = stdout === expected ? '与预期输出一致' : '与预期输出不一致';
    } else {
      selfTestStatus.value = stdout ? '运行完成' : '运行完成，程序没有输出';
    }
  } catch (error) {
    selfTestOutput.value = error instanceof Error ? error.message : '请求失败，请重试';
    selfTestStatus.value = '运行出错';
    selfTestVerdict.value = 'fail';
  } finally {
    isSelfTesting.value = false;
  }
};

const runThisSample = (sample: TestCase) => {
  stdin.value = sample.input;
  expectedOutput.value = sample.output;
  selfTestStatus.value = '';
  selfTestVerdict.value = null;
  selfTestOutput.value = '';
  selfTestStderr.value = '';
  activeResultTab.value = 'run';
  resultVisible.value = true;
  void runSelfTest();
};

/* ============ 复制 ============ */
const copyText = async (text: string) => {
  try {
    await navigator.clipboard.writeText(text);
    message.success('已复制');
  } catch {
    message.error('复制失败');
  }
};

/* ============ 收藏 ============ */
const isFavorited = ref(false);
const favoriteBusy = ref(false);
const loadFavoriteStatus = async () => {
  isFavorited.value = false;
  if (!authStore.isAuthenticated) return;
  try {
    const r = await getFavoriteStatus(problemId.value);
    isFavorited.value = r.favorited;
  } catch {
    isFavorited.value = false;
  }
};
const toggleFavorite = async () => {
  if (!authStore.isAuthenticated) {
    message.warning('请先登录后再收藏题目');
    goLogin();
    return;
  }
  if (favoriteBusy.value) return;
  favoriteBusy.value = true;
  try {
    const r = isFavorited.value ? await removeFavorite(problemId.value) : await addFavorite(problemId.value);
    isFavorited.value = r.favorited;
    message.success(isFavorited.value ? '已加入收藏题目' : '已取消收藏');
  } catch (e: any) {
    message.error(e?.message || '操作失败，请稍后重试');
  } finally {
    favoriteBusy.value = false;
  }
};

/* ============ 题目加载 ============ */
const loadProblem = async () => {
  const requested = problemId.value;
  isProblemLoading.value = true;
  problemLoadError.value = '';
  problem.value = null;
  try {
    const loaded = await apiRequest<Problem>(`/problems/${requested}`, { skipAuth: true });
    if (requested !== problemId.value) return;
    loaded.samples = normalizeSamples(loaded.samples);
    problem.value = loaded;
  } catch (e: any) {
    if (requested !== problemId.value) return;
    problemLoadError.value = e?.message || '题目加载失败，请稍后重试。';
  } finally {
    if (requested === problemId.value) isProblemLoading.value = false;
  }
  await loadFavoriteStatus();
};

/* ============ 学习资料 / 提示 ============ */
const learningMarkdown = ref<{ content: string } | undefined>();
const isLearningLoading = ref(false);
const learningError = ref('');
// 学习资料 markdown 内相对图片的基准目录
const learningBaseDir = computed(() => {
  const file = problem.value?.learningMaterial || '';
  const parts = file.split('/');
  parts.pop();
  return parts.join('/');
});
const loadLearningMaterial = async () => {
  const file = problem.value?.learningMaterial;
  if (!file) {
    learningMarkdown.value = undefined;
    return;
  }
  isLearningLoading.value = true;
  learningError.value = '';
  try {
    const url = `/learn-dist/${file.split('/').map((s) => encodeURIComponent(s)).join('/')}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    learningMarkdown.value = { content: await res.text() };
  } catch {
    learningMarkdown.value = undefined;
    learningError.value = '学习资料加载失败，请稍后重试。';
  } finally {
    isLearningLoading.value = false;
  }
};
const descMarkdown = computed(() => ({ content: problem.value?.description || '' }));

/* ============ 提交记录 ============ */
const problemSubmissions = ref<SubmissionHistoryItem[]>([]);
const submissionsLoading = ref(false);
const submissionsTotal = ref(0);
const submissionsError = ref('');
const openedSubmission = ref<{ id: number; source: SubmissionSource } | null>(null);
const loadProblemSubmissions = async () => {
  if (!authStore.isAuthenticated) {
    problemSubmissions.value = [];
    return;
  }
  const requested = problemId.value;
  submissionsLoading.value = problemSubmissions.value.length === 0;
  submissionsError.value = '';
  try {
    const res = await listMySubmissions(1, 20, { problemId: requested });
    if (requested !== problemId.value) return;
    problemSubmissions.value = res.data;
    submissionsTotal.value = res.total;
  } catch (error) {
    if (requested !== problemId.value) return;
    submissionsError.value = error instanceof Error ? error.message : '提交记录加载失败';
  } finally {
    submissionsLoading.value = false;
  }
};

/* ============ 编辑器设置 ============ */
interface EditorSettings {
  fontSize: number;
  tabSize: number;
  wordWrap: 'on' | 'off';
  minimap: boolean;
  theme: 'auto' | 'light' | 'dark';
}
const SETTINGS_KEY = 'editor_settings';
const defaultSettings: EditorSettings = {
  fontSize: 14,
  tabSize: 2,
  wordWrap: 'on',
  minimap: false,
  theme: 'auto',
};
const loadSettings = (): EditorSettings => {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (raw) return { ...defaultSettings, ...JSON.parse(raw) };
  } catch {
    /* ignore */
  }
  return { ...defaultSettings };
};
const editorSettings = reactive<EditorSettings>(loadSettings());
watch(
  editorSettings,
  () => {
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(editorSettings));
    } catch {
      /* ignore */
    }
    applyEditorSettings();
  },
  { deep: true },
);
const effectiveDark = computed(() =>
  editorSettings.theme === 'auto' ? isDark.value : editorSettings.theme === 'dark',
);
const applyEditorSettings = () => {
  const ed = editorRef.value;
  if (!ed) return;
  ed.updateOptions({
    fontSize: editorSettings.fontSize,
    tabSize: editorSettings.tabSize,
    wordWrap: editorSettings.wordWrap,
    minimap: { enabled: editorSettings.minimap },
    readOnly: draftState.value !== 'ready',
  });
};
// 草稿读取完成前保持只读，避免刚输入的内容被载入的代码覆盖
watch(draftState, () => applyEditorSettings());
const onEditorReady = (e: any) => {
  editorRef.value = e;
  applyEditorSettings();
};
const settingsOpen = ref(false);

const resetCode = () => {
  dialog.warning({
    title: '恢复初始代码',
    content: '当前代码会被该语言的初始模板替换，此操作无法撤销。',
    positiveText: '恢复初始代码',
    negativeText: '取消',
    onPositiveClick: () => {
      code.value = languageTemplates[language.value] || '';
      message.success('已恢复初始代码');
    },
  });
};

/* ============ 错误定位 ============ */
const gotoLine = (line: number) => {
  const ed = editorRef.value;
  if (!ed) return;
  ed.revealLineInCenter(line);
  ed.setPosition({ lineNumber: line, column: 1 });
  ed.focus();
};

/* ============ 拖拽分割线 ============ */
const startLeftDrag = (_e: MouseEvent) => {
  if (!mainRef.value) return;
  isDraggingLeft.value = true;
  const rect = mainRef.value.getBoundingClientRect();
  const onMove = (ev: MouseEvent) => {
    const pct = ((ev.clientX - rect.left) / rect.width) * 100;
    leftWidth.value = Math.min(Math.max(pct, 25), 75);
  };
  const onUp = () => {
    isDraggingLeft.value = false;
    document.removeEventListener('mousemove', onMove);
    document.removeEventListener('mouseup', onUp);
  };
  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp);
};
const startBottomDrag = (e: MouseEvent) => {
  isDraggingBottom.value = true;
  const startY = e.clientY;
  const startH = bottomHeight.value;
  const onMove = (ev: MouseEvent) => {
    bottomHeight.value = Math.min(Math.max(startH + (startY - ev.clientY), 120), 560);
  };
  const onUp = () => {
    isDraggingBottom.value = false;
    document.removeEventListener('mousemove', onMove);
    document.removeEventListener('mouseup', onUp);
  };
  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp);
};

/* ============ 专注模式 ============ */
const onFullscreenChange = () => {
  if (!document.fullscreenElement && isFocusMode.value) {
    isFocusMode.value = false;
  }
};
watch(isFocusMode, (v) => {
  if (v) {
    document.documentElement.classList.add('focus-mode');
    document.documentElement.requestFullscreen().catch(() => {});
  } else {
    document.documentElement.classList.remove('focus-mode');
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    }
  }
});

/* ============ 快捷键 ============ */
const handleKeyboard = (e: KeyboardEvent) => {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key === 'Enter') {
    e.preventDefault();
    if (e.shiftKey) submitCode();
    else runSelfTest();
    return;
  }
  if (mod && e.key.toLowerCase() === 's') {
    e.preventDefault();
    saveNow();
    return;
  }
};

/* ============ 标签 / 统计 ============ */
const goTag = (tag: string) => router.push({ path: '/problems', query: { tag } });
/** 从带筛选条件的题库进来时原路返回，保留筛选 */
const backToList = () => {
  if (String(window.history.state?.back ?? '').startsWith('/problems?')) router.back();
  else void router.push('/problems');
};
const siteAcceptRate = computed(() => getAcceptRate(problemId.value));
const myProgress = computed(() => getProgress(problemId.value));
const mySolveState = computed(() => getSolveState(problemId.value));

const difficultyClass = (d: string) =>
  d === '简单' ? 'ui-diff-easy' : d === '中等' ? 'ui-diff-mid' : 'ui-diff-hard';

const fmtTime = (d: Date | null) =>
  d ? formatTime(d, { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '';

const saveStatusText = computed(() => {
  if (draftState.value === 'loading') return '正在读取草稿…';
  if (draftState.value === 'failed') return '草稿读取失败';
  if (saveStatus.value === 'saving') return '正在保存…';
  if (saveStatus.value === 'saved') return `已保存 ${fmtTime(lastSavedTime.value)}`;
  if (saveStatus.value === 'local') return '已保存在本机，登录后可同步';
  if (saveStatus.value === 'error') return '云端保存失败，已保留在本机';
  return '未修改';
});
const saveStatusIcon = computed(() => {
  if (saveStatus.value === 'saving' || draftState.value === 'loading') return 'material-symbols:sync';
  if (saveStatus.value === 'error' || draftState.value === 'failed') return 'material-symbols:error-outline';
  return 'material-symbols:check-circle';
});

/* ============ 生命周期 ============ */
onMounted(async () => {
  window.addEventListener('keydown', handleKeyboard);
  document.addEventListener('fullscreenchange', onFullscreenChange);
  void loadProblem();
  void openDraft(problemId.value, language.value);
  void loadSiteStats().catch(() => {});
  void loadProgress().catch(() => {});
  const [monacoMod, mdMod] = await Promise.all([
    import('../components/MonacoEditor.vue'),
    import('../components/MarkdownComponent.vue'),
  ]);
  MonacoEditorComp.value = monacoMod.default;
  MarkdownComp.value = mdMod.default;
});
watch(problemId, async (id) => {
  if (!Number.isInteger(id)) return; // 正在离开做题页
  stopJudging();
  submission.value = null;
  problemSubmissions.value = [];
  submissionsTotal.value = 0;
  openedSubmission.value = null;
  learningMarkdown.value = undefined;
  learningError.value = '';
  activeTab.value = 'desc';
  mobilePane.value = 'problem';
  stdin.value = '';
  expectedOutput.value = '';
  selfTestOutput.value = '';
  selfTestStderr.value = '';
  selfTestStatus.value = '';
  selfTestVerdict.value = null;
  void flushDraft();
  void loadProblem();
  void openDraft(id, language.value);
});
watch(activeTab, (t) => {
  if (t === 'hints') loadLearningMaterial();
  if (t === 'submissions') loadProblemSubmissions();
});
onUnmounted(() => {
  void flushDraft();
  pageDisposed = true;
  window.removeEventListener('keydown', handleKeyboard);
  document.removeEventListener('fullscreenchange', onFullscreenChange);
  pollTimer.value?.();
  document.documentElement.classList.remove('focus-mode');
});
</script>

<template>
  <div
    class="editor-page"
    :class="{ 'editor-page--focus': isFocusMode, 'is-dragging': isDraggingLeft || isDraggingBottom }"
  >
    <!-- 顶栏 -->
    <header class="editor-topbar">
      <div class="topbar-left">
        <button class="icon-btn" title="返回题库" aria-label="返回题库" @click="backToList">
          <Icon icon="material-symbols:arrow-back" class="h-5 w-5" />
        </button>
        <div class="problem-id">
          <span class="problem-no">#{{ problem?.sourceNumber ?? problem?.id }}</span>
          <span class="problem-name">{{ problem?.title || '加载中…' }}</span>
        </div>
        <button
          class="fav-mini"
          :class="isFavorited ? 'active' : ''"
          :title="isFavorited ? '取消收藏' : '收藏题目'"
          :aria-label="isFavorited ? '取消收藏' : '收藏题目'"
          :aria-pressed="isFavorited"
          :disabled="favoriteBusy"
          @click.stop="toggleFavorite"
        >
          <Icon
            :icon="isFavorited ? 'material-symbols:star-rounded' : 'material-symbols:star-outline-rounded'"
            class="h-4 w-4"
            :class="isFavorited ? 'text-[var(--color-warning)]' : ''"
          />
        </button>
      </div>

      <div v-if="!isFocusMode" class="topbar-right">
        <span v-if="mySolveState === 'solved'" class="ui-badge ui-badge-green">已解决</span>
        <span v-else-if="mySolveState === 'attempted'" class="ui-badge ui-badge-amber">尝试过</span>
        <span v-if="problem?.judgeable === false" class="mode-chip">练习题 · 不判题</span>
      </div>
      <button v-else class="icon-btn" title="退出专注模式" aria-label="退出专注模式" @click="isFocusMode = false">
        <Icon icon="material-symbols:fullscreen-exit" class="h-5 w-5" />
      </button>
    </header>

    <!-- 窄屏：题目与代码切换 -->
    <div class="mobile-switch">
      <div class="ui-segmented ui-segmented-fill" role="group" aria-label="切换题目与代码">
        <button type="button" class="ui-segmented-item" :class="{ 'is-active': mobilePane === 'problem' }" :aria-pressed="mobilePane === 'problem'" @click="mobilePane = 'problem'">题目</button>
        <button type="button" class="ui-segmented-item" :class="{ 'is-active': mobilePane === 'code' }" :aria-pressed="mobilePane === 'code'" @click="mobilePane = 'code'">代码</button>
      </div>
    </div>

    <!-- 主体 -->
    <div ref="mainRef" class="editor-main" :class="`shows-${mobilePane}`">
      <!-- 左侧题目面板 -->
      <section class="problem-panel" :style="{ width: leftWidth + '%' }">
        <div class="problem-panel-tabs">
          <button :class="{ active: activeTab === 'desc' }" @click="activeTab = 'desc'">题目</button>
          <button :class="{ active: activeTab === 'submissions' }" @click="activeTab = 'submissions'">提交记录</button>
          <button :class="{ active: activeTab === 'hints' }" @click="activeTab = 'hints'">提示</button>
        </div>

        <div class="problem-scroll">
          <div v-if="isProblemLoading" class="state-box">
            <Icon icon="material-symbols:progress-activity" class="h-10 w-10 animate-spin text-[var(--color-accent-text)]" />
            <p>正在加载题目…</p>
          </div>
          <div v-else-if="problemLoadError || !problem" class="state-box">
            <Icon icon="material-symbols:error-outline" class="h-10 w-10 text-slate-300 dark:text-slate-600" />
            <p>{{ problemLoadError || '题目不存在' }}</p>
            <button class="text-btn" @click="router.push('/problems')">返回题库</button>
          </div>

          <!-- 题目 -->
          <div v-else-if="activeTab === 'desc'">
            <div class="problem-info">
              <div class="problem-info-head">
                <span class="problem-no-lg">#{{ problem.sourceNumber ?? problem.id }}</span>
                <h1 class="problem-title">{{ problem.title }}</h1>
                <span class="ui-diff" :class="difficultyClass(problem.difficulty)">{{ problem.difficulty }}</span>
              </div>
              <div class="problem-meta">
                <span class="meta-item"><Icon icon="material-symbols:timer" class="h-4 w-4" />{{ problem.timeLimit }}ms</span>
                <span class="meta-item"><Icon icon="material-symbols:memory" class="h-4 w-4" />{{ problem.memoryLimit }}MB</span>
              </div>
              <div v-if="problem.tags?.length" class="problem-tags">
                <button v-for="tag in problem.tags" :key="tag" class="tag-pill" @click="goTag(tag)">{{ tag }}</button>
              </div>
              <!-- 全站数据有缓存，只显示比例；提交次数会与本人的实时次数对不上 -->
              <div v-if="siteAcceptRate !== null || myProgress.submissions" class="problem-stat">
                <span v-if="siteAcceptRate !== null">全站通过率 <b>{{ siteAcceptRate }}%</b></span>
                <span v-if="siteAcceptRate !== null && myProgress.submissions" class="dot">·</span>
                <span v-if="myProgress.submissions">我提交了 <b>{{ myProgress.submissions }}</b> 次，通过 <b>{{ myProgress.accepted }}</b> 次</span>
              </div>
            </div>

            <section class="md-section">
              <div class="md-head">题目描述</div>
              <div class="md-body markdown-body text-sm leading-7">
                <component v-if="MarkdownComp" :is="MarkdownComp" :content="descMarkdown" :show-nav="false" :show-heading-links="false" />
              </div>
            </section>

            <section class="md-section">
              <div class="md-head">输入格式</div>
              <p class="md-body whitespace-pre-line text-sm leading-7 text-slate-700 dark:text-slate-300">{{ problem.inputFormat || '无特别说明' }}</p>
            </section>

            <section class="md-section">
              <div class="md-head">输出格式</div>
              <p class="md-body whitespace-pre-line text-sm leading-7 text-slate-700 dark:text-slate-300">{{ problem.outputFormat || '无特别说明' }}</p>
            </section>

            <section class="md-section" v-if="problem.samples?.length">
              <div class="md-head">样例</div>
              <div class="sample-list space-y-4">
                <div v-for="(sample, i) in problem.samples" :key="i" class="sample-card">
                  <div class="sample-head">
                    <span>样例 #{{ i + 1 }}</span>
                    <button class="sample-run" @click="runThisSample(sample)">
                      <Icon icon="material-symbols:play-arrow" class="h-4 w-4" />运行此样例
                    </button>
                  </div>
                  <div class="sample-io-row">
                    <div class="sample-io">
                      <div class="sample-io-head">输入<button class="copy-btn" @click="copyText(sample.input)">复制</button></div>
                      <pre class="sample-io-body">{{ sample.input }}</pre>
                    </div>
                    <div class="sample-io-divider"></div>
                    <div class="sample-io">
                      <div class="sample-io-head">输出<button class="copy-btn" @click="copyText(sample.output)">复制</button></div>
                      <pre class="sample-io-body">{{ sample.output }}</pre>
                    </div>
                  </div>
                </div>
              </div>
            </section>

            <div v-if="problem.learningMaterial" class="tip-box">
              <Icon icon="material-symbols:lightbulb" class="h-4 w-4 text-amber-500" />
              切换到「提示」可查看本题学习资料，边看边写。
            </div>
          </div>

          <!-- 提交记录 -->
          <div v-else-if="activeTab === 'submissions'">
            <div v-if="!authStore.isAuthenticated" class="state-box">
              <p>登录后可查看本题提交记录</p>
              <button class="text-btn" @click="goLogin">去登录</button>
            </div>
            <div v-else-if="submissionsLoading" class="state-box">
              <Icon icon="material-symbols:progress-activity" class="h-8 w-8 animate-spin text-[var(--color-accent-text)]" />
            </div>
            <div v-else-if="submissionsError" class="state-box">
              <p>{{ submissionsError }}</p>
              <button class="text-btn" @click="loadProblemSubmissions">重新加载</button>
            </div>
            <div v-else-if="problemSubmissions.length === 0" class="state-box">
              <Icon icon="material-symbols:inbox" class="h-10 w-10 text-slate-300 dark:text-slate-600" />
              <p>还没有提交记录</p>
            </div>
            <template v-else>
              <ul class="sub-list">
                <li v-for="s in problemSubmissions" :key="`${s.source}-${s.id}`">
                  <button type="button" class="sub-row" @click="openedSubmission = { id: s.id, source: s.source }">
                    <span class="ui-badge" :class="getJudgeStatus(s.status).badge">{{ getJudgeStatus(s.status).label }}</span>
                    <span class="sub-lang">{{ getLanguageLabel(s.language) }}</span>
                    <span v-if="s.time_used != null" class="sub-lang">{{ s.time_used }} ms</span>
                    <span class="sub-time">{{ formatDateTime(s.created_at, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }}</span>
                    <Icon icon="material-symbols:chevron-right-rounded" class="h-4 w-4 shrink-0 text-[var(--color-muted-foreground)]" aria-hidden="true" />
                  </button>
                </li>
              </ul>
              <router-link
                v-if="submissionsTotal > problemSubmissions.length"
                class="ui-link sub-more"
                :to="{ path: '/submissions', query: { problem: problemId } }"
              >查看全部 {{ submissionsTotal }} 次提交</router-link>
            </template>
          </div>

          <!-- 提示 -->
          <div v-else-if="activeTab === 'hints'">
            <div v-if="!problem?.learningMaterial" class="state-box">
              <Icon icon="material-symbols:lightbulb" class="h-10 w-10 text-slate-300 dark:text-slate-600" />
              <p>本题暂无额外提示</p>
            </div>
            <div v-else-if="isLearningLoading" class="state-box">
              <Icon icon="material-symbols:progress-activity" class="h-8 w-8 animate-spin text-[var(--color-accent-text)]" />
            </div>
            <div v-else-if="learningError" class="state-box">
              <p class="text-rose-500">{{ learningError }}</p>
            </div>
            <div v-else-if="learningMarkdown" class="md-body markdown-body">
              <component v-if="MarkdownComp" :is="MarkdownComp" :content="learningMarkdown" :base-dir="learningBaseDir" :show-nav="false" :show-heading-links="false" />
            </div>
          </div>
        </div>
      </section>

      <!-- 竖向拖拽分割 -->
      <div
        class="v-resizer"
        :class="{ active: isDraggingLeft }"
        title="拖拽调整题目区宽度，双击恢复"
        @mousedown.prevent="startLeftDrag"
        @dblclick="leftWidth = 30"
      >
        <span class="resizer-grip"></span>
      </div>

      <!-- 右侧编辑 + 结果 -->
      <section class="editor-column">
        <!-- 工具栏 -->
        <div class="editor-toolbar">
          <div class="toolbar-left">
            <div class="lang-select">
              <button class="lang-trigger" @click.stop="langMenuOpen = !langMenuOpen">
                <span>{{ getLanguageLabel(language) }}</span>
                <Icon icon="material-symbols:expand-more" class="h-4 w-4" />
              </button>
              <div v-if="langMenuOpen" class="lang-menu">
                <button
                  v-for="opt in EDITOR_LANGUAGES"
                  :key="opt.value"
                  class="lang-item"
                  :class="{ active: opt.value === language }"
                  @click="updateLanguage(opt.value)"
                >
                  {{ opt.label }}
                  <Icon v-if="opt.value === language" icon="material-symbols:check" class="h-4 w-4" />
                </button>
              </div>
            </div>
            <div class="file-name">
              <span>{{ currentFilename }}</span>
              <span v-if="saveStatus === 'saving'" class="unsaved-dot" title="有未保存修改"></span>
            </div>
          </div>

          <div class="toolbar-right">
            <button class="tool-btn tool-danger" title="恢复初始代码" :disabled="draftState !== 'ready'" @click="resetCode">
              <Icon icon="material-symbols:restart-alt" class="h-4 w-4" />恢复
            </button>
            <button class="tool-btn" :title="isFocusMode ? '退出专注模式' : '专注模式'" :aria-label="isFocusMode ? '退出专注模式' : '专注模式'" @click="isFocusMode = !isFocusMode">
              <Icon :icon="isFocusMode ? 'material-symbols:fullscreen-exit' : 'material-symbols:fullscreen'" class="h-4 w-4" />
            </button>
          </div>
        </div>

        <!-- 编辑器 -->
        <div v-if="draftState === 'failed'" class="draft-notice" role="alert">
          <span>没能读取上次保存的代码。</span>
          <button type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="retryDraft">重试</button>
          <button type="button" class="ui-btn ui-btn-ghost ui-btn-sm" @click="startFromTemplate">从初始代码开始</button>
        </div>
        <div class="editor-body">
          <component
            v-if="MonacoEditorComp"
            :is="MonacoEditorComp"
            v-model="code"
            :language="editorLanguageMap[language] || 'cpp'"
            :is-dark="effectiveDark"
            height="100%"
            @ready="onEditorReady"
          />
          <div v-else class="flex h-full items-center justify-center text-sm text-[var(--color-muted-foreground)]">正在加载编辑器…</div>
        </div>

        <!-- 底部结果区 -->
        <div class="result-panel" :class="{ collapsed: !resultVisible }" :style="{ height: resultVisible ? bottomHeight + 'px' : 'auto' }">
          <div class="result-tabs">
            <button :class="{ active: activeResultTab === 'testcases' }" @click="activeResultTab = 'testcases'">测试用例</button>
            <button :class="{ active: activeResultTab === 'run' }" @click="activeResultTab = 'run'">运行结果</button>
            <button :class="{ active: activeResultTab === 'submit' }" @click="activeResultTab = 'submit'">提交结果</button>
            <button
              type="button"
              class="result-collapse"
              :aria-label="resultVisible ? '收起结果区' : '展开结果区'"
              :aria-expanded="resultVisible"
              @click="resultVisible = !resultVisible"
            >
              <Icon :icon="resultVisible ? 'material-symbols:expand-more' : 'material-symbols:expand-less'" class="h-5 w-5" aria-hidden="true" />
            </button>
          </div>

          <div v-if="resultVisible" class="result-content">
            <!-- 测试用例 -->
            <div v-show="activeResultTab === 'testcases'" class="result-pane">
              <div class="io-grid">
                <div class="io-block">
                  <div class="io-head">输入数据<button class="copy-btn" @click="stdin = ''">清空</button></div>
                  <textarea v-model="stdin" class="io-textarea" placeholder="在此填写自定义测试输入…"></textarea>
                </div>
                <div class="io-block">
                  <div class="io-head">预期输出（选填）</div>
                  <textarea v-model="expectedOutput" class="io-textarea" placeholder="填写后自动对比实际输出"></textarea>
                </div>
              </div>
              <div class="io-output">
                <div class="io-head">
                  运行输出
                  <span v-if="selfTestVerdict" class="verdict" :class="selfTestVerdict">{{ selfTestVerdict === 'pass' ? '一致' : '不一致' }}</span>
                </div>
                <pre v-if="selfTestOutput" class="io-pre" :class="{ err: selfTestVerdict === 'fail' }">{{ selfTestOutput }}</pre>
                <div v-else class="io-placeholder">运行结果和报错都会显示在这里。</div>
                <template v-if="selfTestStderr">
                  <div class="io-head io-head--stderr">标准错误（不影响判题）</div>
                  <pre class="io-pre">{{ selfTestStderr }}</pre>
                </template>
                <div v-if="selfTestStatus" class="io-status" :class="selfTestVerdict === 'pass' ? 'ok' : selfTestVerdict === 'fail' ? 'bad' : ''">{{ selfTestStatus }}</div>
              </div>
            </div>

            <!-- 运行结果 -->
            <div v-show="activeResultTab === 'run'" class="result-pane">
              <div v-if="isSelfTesting" class="state-box">
                <Icon icon="material-symbols:progress-activity" class="h-8 w-8 animate-spin text-[var(--color-accent-text)]" />
                <p>正在运行…</p>
              </div>
              <div v-else-if="!selfTestOutput && !selfTestStatus" class="state-box">
                <Icon icon="material-symbols:terminal" class="h-9 w-9 text-slate-300 dark:text-slate-600" />
                <p>点击「运行代码」查看输出</p>
              </div>
              <div v-else class="result-pane-scroll">
                <div class="io-head">
                  标准输出
                  <span v-if="selfTestVerdict" class="verdict" :class="selfTestVerdict">{{ selfTestVerdict === 'pass' ? '一致' : '不一致' }}</span>
                  <button v-if="selfTestOutput" class="copy-btn" @click="copyText(selfTestOutput)">复制</button>
                </div>
                <pre v-if="selfTestOutput" class="io-pre" :class="{ err: selfTestVerdict === 'fail' }">{{ selfTestOutput }}</pre>
                <template v-if="selfTestStderr">
                  <div class="io-head io-head--stderr">标准错误（不影响判题）</div>
                  <pre class="io-pre">{{ selfTestStderr }}</pre>
                </template>
                <div v-if="selfTestStatus" class="io-status" :class="selfTestVerdict === 'pass' ? 'ok' : selfTestVerdict === 'fail' ? 'bad' : ''">{{ selfTestStatus }}</div>
              </div>
            </div>

            <!-- 提交结果 -->
            <div v-show="activeResultTab === 'submit'" class="result-pane">
              <div v-if="!submission" class="state-box">
                <Icon icon="material-symbols:gpp-maybe" class="h-9 w-9 text-slate-300 dark:text-slate-600" />
                <p>提交后在此查看判题结果</p>
              </div>
              <JudgeResult v-else :result="submission" locatable @locate="gotoLine" />
            </div>
          </div>

          <!-- 横向拖拽分割 -->
          <div
            v-if="resultVisible"
            class="h-resizer"
            :class="{ active: isDraggingBottom }"
            title="拖拽调整结果区高度"
            @mousedown.prevent="startBottomDrag"
          ></div>
        </div>
      </section>
    </div>

    <!-- 底部操作栏 -->
    <footer class="action-bar">
      <div class="action-left">
        <span class="save-chip" :class="`save-${draftState === 'failed' ? 'error' : saveStatus}`" role="status">
          <Icon
            :icon="saveStatusIcon"
            class="h-4 w-4"
            :class="{ 'animate-spin': saveStatusIcon === 'material-symbols:sync' }"
            aria-hidden="true"
          />
          {{ saveStatusText }}
        </span>
      </div>
      <div class="action-center">
        <button v-if="!isFocusMode" class="action-settings" @click="settingsOpen = !settingsOpen">
          <Icon icon="material-symbols:tune" class="h-4 w-4" />编辑器设置
        </button>
      </div>
      <div class="action-right">
        <button class="btn-run" :disabled="isSelfTesting || draftState !== 'ready'" @click="runSelfTest">
          <Icon :icon="isSelfTesting ? 'material-symbols:hourglass-top' : 'material-symbols:play-arrow'" class="h-4 w-4" :class="{ 'animate-spin': isSelfTesting }" />
          运行代码 <kbd>Ctrl+Enter</kbd>
        </button>
        <button class="btn-submit" :disabled="isSubmitting || draftState !== 'ready'" @click="submitCode">
          <Icon v-if="isSubmitting" icon="material-symbols:hourglass-top" class="h-4 w-4 animate-spin" />
          {{ isSubmitting ? '正在评测…' : '提交代码' }} <kbd>Ctrl+Shift+Enter</kbd>
        </button>
      </div>
    </footer>

    <!-- 编辑器设置 Popover -->
    <div v-if="settingsOpen" class="settings-backdrop" @click="settingsOpen = false"></div>
    <div v-if="settingsOpen" class="settings-popover">
      <div class="settings-title">编辑器设置</div>
      <div class="settings-row">
        <span>字体大小</span>
        <div class="ui-segmented" role="group" aria-label="编辑器字体大小">
          <button
            v-for="s in [12, 14, 16, 18]"
            :key="s"
            type="button"
            class="ui-segmented-item"
            :class="{ 'is-active': editorSettings.fontSize === s }"
            :aria-pressed="editorSettings.fontSize === s"
            @click="editorSettings.fontSize = s"
          >
            {{ s }}
          </button>
        </div>
      </div>
      <div class="settings-row">
        <span>Tab 宽度</span>
        <div class="ui-segmented" role="group" aria-label="Tab 宽度">
          <button
            v-for="t in [2, 4, 8]"
            :key="t"
            type="button"
            class="ui-segmented-item"
            :class="{ 'is-active': editorSettings.tabSize === t }"
            :aria-pressed="editorSettings.tabSize === t"
            @click="editorSettings.tabSize = t"
          >
            {{ t }}
          </button>
        </div>
      </div>
      <div class="settings-row">
        <span>自动换行</span>
        <button class="switch" :class="{ on: editorSettings.wordWrap === 'on' }" @click="editorSettings.wordWrap = editorSettings.wordWrap === 'on' ? 'off' : 'on'">{{ editorSettings.wordWrap === 'on' ? '开' : '关' }}</button>
      </div>
      <div class="settings-row">
        <span>小地图</span>
        <button class="switch" :class="{ on: editorSettings.minimap }" @click="editorSettings.minimap = !editorSettings.minimap">{{ editorSettings.minimap ? '开' : '关' }}</button>
      </div>
      <div class="settings-row">
        <span>主题</span>
        <div class="ui-segmented" role="group" aria-label="编辑器主题">
          <button
            v-for="t in (['auto', 'light', 'dark'] as const)"
            :key="t"
            type="button"
            class="ui-segmented-item"
            :class="{ 'is-active': editorSettings.theme === t }"
            :aria-pressed="editorSettings.theme === t"
            @click="editorSettings.theme = t"
          >
            {{ t === 'auto' ? '跟随' : t === 'light' ? '浅色' : '深色' }}
          </button>
        </div>
      </div>
      <div class="settings-hint">
        <p>快捷键</p>
        <p>Ctrl/⌘+Enter 运行 · Ctrl/⌘+Shift+Enter 提交</p>
        <p>Ctrl/⌘+S 立即保存</p>
      </div>
    </div>

    <!-- 菜单背景遮罩 -->
    <div v-if="langMenuOpen" class="menu-backdrop" @click="langMenuOpen = false"></div>

    <SubmissionDrawer
      v-if="openedSubmission"
      :target="openedSubmission"
      @close="openedSubmission = null"
      @reuse="reuseSubmission"
      @judged="refreshAfterJudge"
    />
  </div>
</template>

<style scoped>
@reference 'tailwindcss';

.editor-page {
  display: flex;
  flex-direction: column;
  height: calc(100dvh - var(--header-h, 5rem));
  min-height: 0;
  background: var(--color-background);
  color: var(--color-foreground);
  overflow: hidden;
}
:global(.dark) .editor-page {
  background: var(--color-surface);
  color: var(--color-foreground);
}
.editor-page--focus,
:fullscreen .editor-page {
  position: fixed;
  inset: 0;
  z-index: 60;
  height: 100dvh;
}
.editor-page.is-dragging {
  cursor: col-resize;
  user-select: none;
}

/* 顶栏 */
.editor-topbar {
  display: flex;
  align-items: center;
  gap: 1rem;
  height: 60px;
  flex-shrink: 0;
  padding: 0 1rem;
  background: var(--color-surface);
  border-bottom: 1px solid var(--color-border);
}
:global(.dark) .editor-topbar {
  background: var(--color-background);
  border-color: var(--color-border);
}
.topbar-left {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
  flex: 1;
}
.topbar-center {
  flex-shrink: 0;
}
.topbar-right {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  flex-shrink: 0;
}
.problem-id {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  min-width: 0;
}
.problem-no {
  color: var(--color-muted-foreground);
  font-size: 0.8rem;
  font-weight: 700;
  flex-shrink: 0;
}
.problem-name {
  font-weight: 800;
  font-size: 1rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--color-foreground);
}
:global(.dark) .problem-name {
  color: var(--color-foreground);
}
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: 0.625rem;
  color: var(--color-muted-foreground);
  transition: background 0.15s, color 0.15s;
}
.icon-btn:hover {
  background: var(--color-muted);
  color: var(--color-foreground);
}
:global(.dark) .icon-btn {
  color: var(--color-muted-foreground);
}
:global(.dark) .icon-btn:hover {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
.fav-mini {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2rem;
  height: 2rem;
  border-radius: 0.625rem;
  color: var(--color-muted-foreground);
  transition: background 0.15s, color 0.15s;
}
.fav-mini:hover {
  background: var(--color-muted);
}
.fav-mini.active {
  color: var(--color-warning-text);
}
.mode-chip {
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  background: var(--color-muted);
  border-radius: 999px;
  padding: 0.25rem 0.75rem;
}
:global(.dark) .mode-chip {
  background: var(--color-surface-muted);
  color: var(--color-muted-foreground);
}
.save-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--color-muted-foreground);
}
.save-chip.save-saving {
  color: var(--color-accent-text);
}
.save-chip.save-local {
  color: var(--color-warning-text);
}
.save-chip.save-error {
  color: var(--color-danger-text);
}
.save-chip.save-saved {
  color: var(--color-signal-text);
}

/* 窄屏切换条，桌面端隐藏 */
.mobile-switch {
  display: none;
}
/* 主体 */
.editor-main {
  display: flex;
  flex: 1;
  min-height: 0;
}
.problem-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--color-surface);
  border-right: 1px solid var(--color-border);
}
:global(.dark) .problem-panel {
  background: var(--color-background);
  border-color: var(--color-border);
}
.problem-panel-tabs {
  display: flex;
  gap: 0.25rem;
  padding: 0.5rem 0.75rem;
  border-bottom: 1px solid var(--color-border);
  flex-shrink: 0;
}
:global(.dark) .problem-panel-tabs {
  border-color: var(--color-border);
}
.problem-panel-tabs button {
  padding: 0.4rem 0.9rem;
  border-radius: 0.625rem;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  transition: background 0.15s, color 0.15s;
}
.problem-panel-tabs button:hover {
  background: var(--color-muted);
}
.problem-panel-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-text);
}
:global(.dark) .problem-panel-tabs button {
  color: var(--color-muted-foreground);
}
:global(.dark) .problem-panel-tabs button:hover {
  background: var(--color-surface-muted);
}
:global(.dark) .problem-panel-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-soft-foreground);
}
.problem-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 1.25rem;
}

/* 题目信息 */
.problem-info {
  margin-bottom: 1.25rem;
}
.problem-info-head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.problem-no-lg {
  color: var(--color-muted-foreground);
  font-weight: 700;
  font-size: 0.95rem;
}
:global(.dark) .problem-no-lg {
  color: var(--color-muted-foreground);
}
.problem-title {
  font-size: 1.4rem;
  font-weight: 800;
  line-height: 1.3;
  color: var(--color-foreground);
}
:global(.dark) .problem-title {
  color: var(--color-foreground);
}
.problem-meta {
  display: flex;
  gap: 1rem;
  margin-top: 0.6rem;
}
.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--color-muted-foreground);
}
:global(.dark) .meta-item {
  color: var(--color-muted-foreground);
}
.problem-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.7rem;
}
.tag-pill {
  font-size: 0.75rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  background: var(--color-muted);
  border-radius: 999px;
  padding: 0.2rem 0.7rem;
  transition: background 0.15s, color 0.15s;
}
.tag-pill:hover {
  background: #e0f2fe;
  color: var(--color-accent-text);
}
:global(.dark) .tag-pill {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
.problem-stat {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.4rem;
  margin-top: 0.7rem;
  font-size: 0.78rem;
  color: var(--color-muted-foreground);
}
:global(.dark) .problem-stat {
  color: var(--color-muted-foreground);
}
.problem-stat b {
  color: var(--color-foreground);
}
:global(.dark) .problem-stat b {
  color: var(--color-foreground);
}
.problem-stat .dot {
  color: var(--color-foreground);
}

/* markdown 区块 */
.md-section {
  margin-bottom: 1.25rem;
}
.md-head {
  font-size: 1rem;
  font-weight: 800;
  color: var(--color-foreground);
  padding-left: 0.6rem;
  border-left: 3px solid var(--color-accent);
  margin-bottom: 0.6rem;
}
:global(.dark) .md-head {
  color: var(--color-foreground);
}
.md-body {
  color: var(--color-foreground);
}
:global(.dark) .md-body {
  color: var(--color-foreground);
}

/* 样例 */
.sample-card {
  border: 1px solid var(--color-border);
  border-radius: 0.75rem;
  overflow: hidden;
}
:global(.dark) .sample-card {
  border-color: var(--color-border);
}
.sample-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.5rem 0.75rem;
  font-size: 0.8rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  background: var(--color-surface-muted);
  border-bottom: 1px solid var(--color-border);
}
:global(.dark) .sample-head {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
  border-color: var(--color-border);
}
.sample-run {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--color-accent-text);
  padding: 0.2rem 0.6rem;
  border-radius: 0.5rem;
  transition: background 0.15s;
}
.sample-run:hover {
  background: var(--color-accent-soft);
}
:global(.dark) .sample-run {
  color: var(--color-accent-text);
}
:global(.dark) .sample-run:hover {
  background: var(--color-accent-soft);
}
.sample-io-row {
  display: flex;
  min-height: 6rem;
}
.sample-io-row .sample-io {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.sample-io-row .sample-io-body {
  flex: 1;
}
.sample-io-divider {
  width: 1px;
  background: var(--color-muted);
  align-self: stretch;
}
:global(.dark) .sample-io-divider {
  background: var(--color-surface-muted);
}
@media (max-width: 480px) {
  .sample-io-row {
    flex-direction: column;
    min-height: auto;
  }
  .sample-io-divider {
    width: 100%;
    height: 1px;
  }
}
.sample-io {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.sample-io-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.35rem 0.6rem;
  font-size: 0.72rem;
  font-weight: 800;
  color: var(--color-muted-foreground);
  background: var(--color-muted);
}
:global(.dark) .sample-io-head {
  background: var(--color-surface-muted);
  color: var(--color-muted-foreground);
}
.sample-io-body,
.io-pre {
  margin: 0;
  padding: 0.6rem;
  font-family: ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace;
  font-size: 0.8rem;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--color-muted);
  color: var(--color-foreground);
  overflow: auto;
}
:global(.dark) .sample-io-body,
:global(.dark) .io-pre {
  background: var(--color-background);
  color: var(--color-signal-text);
}
.sample-io-body.err,
.io-pre.err {
  color: var(--color-danger-text);
}
:global(.dark) .sample-io-body.err,
:global(.dark) .io-pre.err {
  color: var(--color-danger-text);
}
.copy-btn {
  font-size: 0.7rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  padding: 0.1rem 0.45rem;
  border-radius: 0.35rem;
  transition: background 0.15s;
}
.copy-btn:hover {
  background: var(--color-muted);
}
:global(.dark) .copy-btn {
  color: var(--color-muted-foreground);
}
:global(.dark) .copy-btn:hover {
  background: var(--color-muted);
}
.tip-box {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.75rem;
  border-radius: 0.75rem;
  background: #fffbeb;
  color: #92400e;
  font-size: 0.85rem;
  font-weight: 600;
}
:global(.dark) .tip-box {
  background: #422006;
  color: #fcd34d;
}

/* 状态盒 */
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 0.5rem;
  padding: 3rem 1rem;
  color: var(--color-muted-foreground);
  text-align: center;
  font-size: 0.9rem;
}
:global(.dark) .state-box {
  color: var(--color-muted-foreground);
}
.text-btn {
  margin-top: 0.5rem;
  color: var(--color-accent-text);
  font-weight: 700;
}
:global(.dark) .text-btn {
  color: var(--color-accent-text);
}

/* 提交记录 */
.sub-list {
  margin: 0;
  padding: 0;
  list-style: none;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card);
  overflow: hidden;
}
.sub-list li + li {
  border-top: 1px solid var(--color-border);
}
.sub-row {
  display: flex;
  align-items: center;
  gap: 0.625rem;
  width: 100%;
  min-height: 48px;
  padding: 0.5rem 0.75rem;
  border-radius: 0;
  font-size: 13px;
  text-align: left;
  color: var(--color-foreground);
  background: var(--color-surface);
  transition: background-color 0.15s;
}
.sub-row:hover {
  background: var(--color-surface-muted);
}
.sub-row:focus-visible {
  outline-offset: -2px;
}
.sub-lang,
.sub-time {
  color: var(--color-muted-foreground);
  white-space: nowrap;
}
.sub-time {
  margin-left: auto;
  font-variant-numeric: tabular-nums;
}
.sub-more {
  display: inline-block;
  margin-top: 0.75rem;
  font-size: 13px;
}
.draft-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.75rem;
  font-size: 13px;
  color: var(--color-warning-soft-foreground);
  background: var(--color-warning-soft);
  border-bottom: 1px solid var(--color-border);
}

/* 分割线 */
.v-resizer {
  width: 6px;
  flex-shrink: 0;
  cursor: col-resize;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--color-muted);
  transition: background 0.15s;
}
.v-resizer:hover,
.v-resizer.active {
  background: var(--color-accent-solid-hover);
}
.resizer-grip {
  width: 2px;
  height: 2rem;
  border-radius: 2px;
  background: #94a3b8;
}
:global(.dark) .v-resizer {
  background: var(--color-surface-muted);
}
:global(.dark) .v-resizer:hover,
:global(.dark) .v-resizer.active {
  background: var(--color-accent-solid-hover);
}
.editor-page.is-dragging .v-resizer.active {
  cursor: col-resize;
}

/* 右侧列 */
.editor-column {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
}
.editor-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  height: 52px;
  flex-shrink: 0;
  padding: 0 0.75rem;
  background: var(--color-surface);
  border-bottom: 1px solid var(--color-border);
}
:global(.dark) .editor-toolbar {
  background: var(--color-background);
  border-color: var(--color-border);
}
.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}
.lang-select {
  position: relative;
}
.lang-trigger {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  height: 2.1rem;
  padding: 0 0.75rem;
  border: 1px solid var(--color-border);
  border-radius: 0.625rem;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--color-foreground);
  background: var(--color-surface);
}
.lang-trigger:hover {
  border-color: var(--color-accent);
}
:global(.dark) .lang-trigger {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
.lang-menu {
  position: absolute;
  top: calc(100% + 0.4rem);
  left: 0;
  z-index: 70;
  min-width: 9rem;
  border: 1px solid var(--color-border);
  border-radius: 0.75rem;
  background: var(--color-surface);
  padding: 0.3rem;
  box-shadow: 0 18px 40px rgba(15, 23, 42, 0.16);
}
:global(.dark) .lang-menu {
  background: var(--color-background);
  border-color: var(--color-border);
}
.lang-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding: 0.5rem 0.75rem;
  border-radius: 0.5rem;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--color-foreground);
  transition: background 0.15s;
}
.lang-item:hover {
  background: var(--color-muted);
}
.lang-item.active {
  color: var(--color-accent-text);
}
.file-name {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--color-muted-foreground);
}
.unsaved-dot {
  width: 0.5rem;
  height: 0.5rem;
  border-radius: 999px;
  background: var(--color-warning);
}
.tool-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  height: 2.1rem;
  padding: 0 0.7rem;
  border: 1px solid var(--color-border);
  border-radius: 0.625rem;
  font-size: 0.8rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  background: var(--color-surface);
  transition: all 0.15s;
}
.tool-btn:hover {
  border-color: var(--color-accent);
  color: var(--color-accent-text);
}
.tool-danger:hover {
  border-color: #ef4444;
  color: var(--color-danger-text);
}
:global(.dark) .tool-btn {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}

/* 编辑器 */
.editor-body {
  flex: 1;
  min-height: 0;
  background: var(--color-surface);
}
:global(.dark) .editor-body {
  background: #1e1e1e;
}

/* 结果区 */
.result-panel {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  background: var(--color-surface);
  border-top: 1px solid var(--color-border);
  min-height: 0;
}
:global(.dark) .result-panel {
  background: var(--color-background);
  border-color: var(--color-border);
}
.result-panel.collapsed {
  border-top: 1px solid var(--color-border);
}
.result-tabs {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0 0.5rem;
  height: 44px;
  flex-shrink: 0;
  border-bottom: 1px solid var(--color-border);
}
:global(.dark) .result-tabs {
  border-color: var(--color-border);
}
.result-tabs button {
  padding: 0.35rem 0.85rem;
  border-radius: 0.5rem;
  font-size: 0.82rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  transition: background 0.15s, color 0.15s;
}
.result-tabs button:hover {
  background: var(--color-muted);
}
.result-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-text);
}
:global(.dark) .result-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-soft-foreground);
}
.result-tabs .result-collapse {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.5rem;
  height: 2.5rem;
  padding: 0;
  border-radius: 0.5rem;
  color: var(--color-muted-foreground);
}
.result-collapse:hover {
  background: var(--color-muted);
}
.result-content {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.result-pane {
  height: 100%;
  overflow-y: auto;
  padding: 0.75rem;
}
.result-pane-scroll {
  height: 100%;
  overflow-y: auto;
}
.io-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  grid-template-rows: 1fr;
  gap: 0.75rem;
  align-items: stretch;
}
@media (max-width: 640px) {
  .io-grid {
    grid-template-columns: 1fr;
  }
}
.io-block {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.io-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.35rem 0.6rem;
  font-size: 0.75rem;
  font-weight: 800;
  color: var(--color-muted-foreground);
  background: var(--color-muted);
  border-radius: 0.5rem 0.5rem 0 0;
}
:global(.dark) .io-head {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
.io-textarea {
  width: 100%;
  min-height: 120px;
  height: 100%;
  flex: 1;
  resize: vertical;
  border: 1px solid var(--color-border);
  border-top: none;
  border-radius: 0 0 0.5rem 0.5rem;
  padding: 0.6rem;
  font-family: ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace;
  font-size: 0.8rem;
  line-height: 1.6;
  background: var(--color-surface);
  color: var(--color-foreground);
  outline: none;
  box-sizing: border-box;
}
.io-textarea:focus {
  border-color: var(--color-accent);
}
:global(.dark) .io-textarea {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
.io-output {
  margin-top: 0.75rem;
}
.io-head--stderr {
  margin-top: 0.75rem;
}
.io-placeholder {
  padding: 1rem;
  text-align: center;
  color: var(--color-muted-foreground);
  font-size: 0.85rem;
}
.io-status {
  padding: 0.4rem 0.6rem;
  font-size: 0.8rem;
  font-weight: 700;
  background: var(--color-muted);
  color: var(--color-muted-foreground);
}
:global(.dark) .io-status {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
.io-status.ok {
  background: var(--color-signal-soft);
  color: var(--color-signal-text);
}
:global(.dark) .io-status.ok {
  background: #064e3b;
  color: var(--color-signal-text);
}
.io-status.bad {
  background: var(--color-danger-soft);
  color: var(--color-danger-text);
}
:global(.dark) .io-status.bad {
  background: var(--color-danger-soft);
  color: var(--color-danger-text);
}
.verdict {
  font-size: 0.7rem;
  font-weight: 900;
  letter-spacing: 0.05em;
  padding: 0.1rem 0.5rem;
  border-radius: 999px;
}
.verdict.pass {
  color: var(--color-signal-text);
  background: rgba(16, 185, 129, 0.15);
}
.verdict.fail {
  color: var(--color-danger-text);
  background: rgba(239, 68, 68, 0.15);
}
.io-pre {
  margin: 0;
  padding: 0.6rem;
  background: var(--color-muted);
  color: var(--color-foreground);
  border-radius: 0 0 0.5rem 0.5rem;
  max-height: 14rem;
  overflow: auto;
}
:global(.dark) .io-pre {
  background: var(--color-background);
  color: var(--color-signal-text);
}
.io-pre.err {
  color: var(--color-danger-text);
}
:global(.dark) .io-pre.err {
  color: var(--color-danger-text);
}
/* 横向分割 */
.h-resizer {
  height: 6px;
  flex-shrink: 0;
  cursor: row-resize;
  background: var(--color-muted);
  transition: background 0.15s;
}
.h-resizer:hover,
.h-resizer.active {
  background: var(--color-accent-solid-hover);
}
:global(.dark) .h-resizer {
  background: var(--color-surface-muted);
}
:global(.dark) .h-resizer:hover,
:global(.dark) .h-resizer.active {
  background: var(--color-accent-solid-hover);
}

/* 底部操作栏 */
.action-bar {
  display: flex;
  align-items: center;
  gap: 1rem;
  height: 56px;
  flex-shrink: 0;
  padding: 0 1rem;
  background: var(--color-surface);
  border-top: 1px solid var(--color-border);
}
:global(.dark) .action-bar {
  background: var(--color-background);
  border-color: var(--color-border);
}
.action-left {
  flex-shrink: 0;
}
.action-center {
  flex: 1;
  display: flex;
  justify-content: center;
}
.action-right {
  display: flex;
  gap: 0.6rem;
  flex-shrink: 0;
}
.action-settings {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.5rem 1rem;
  border-radius: 0.625rem;
  font-size: 0.82rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  border: 1px solid var(--color-border);
  transition: all 0.15s;
}
.action-settings:hover {
  border-color: var(--color-accent);
  color: var(--color-accent-text);
}
:global(.dark) .action-settings {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
.btn-run {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  height: 2.4rem;
  padding: 0 1.1rem;
  border-radius: 0.625rem;
  font-size: 0.88rem;
  font-weight: 800;
  color: var(--color-foreground);
  background: var(--color-muted);
  border: 1px solid var(--color-border);
  transition: all 0.15s;
}
.btn-run:hover:not(:disabled) {
  background: var(--color-muted);
}
.btn-run:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
:global(.dark) .btn-run {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
.btn-submit {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  height: 2.4rem;
  padding: 0 1.2rem;
  border-radius: 0.625rem;
  font-size: 0.88rem;
  font-weight: 800;
  color: var(--color-accent-foreground);
  background: var(--color-accent-solid);
  transition: background 0.15s;
}
.btn-submit:hover:not(:disabled) {
  background: var(--color-accent-solid-hover);
}
.btn-submit:disabled {
  opacity: 0.7;
  cursor: not-allowed;
}
.btn-run kbd,
.btn-submit kbd {
  font-size: 0.68rem;
  font-weight: 700;
  padding: 0.05rem 0.35rem;
  border-radius: 0.3rem;
  background: rgba(255, 255, 255, 0.25);
  color: inherit;
}
.btn-run kbd {
  background: rgba(0, 0, 0, 0.08);
}

/* 设置 Popover */
.settings-backdrop,
.menu-backdrop {
  position: fixed;
  inset: 0;
  z-index: 65;
}
.settings-popover {
  position: fixed;
  right: 1rem;
  bottom: 4.5rem;
  z-index: 70;
  width: 18rem;
  border: 1px solid var(--color-border);
  border-radius: 1rem;
  background: var(--color-surface);
  padding: 1rem;
  box-shadow: 0 24px 50px rgba(15, 23, 42, 0.2);
}
:global(.dark) .settings-popover {
  background: var(--color-background);
  border-color: var(--color-border);
}
.settings-title {
  font-size: 0.95rem;
  font-weight: 800;
  margin-bottom: 0.75rem;
}
.settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 0.6rem;
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--color-muted-foreground);
}
:global(.dark) .settings-row {
  color: var(--color-foreground);
}
.switch {
  padding: 0.3rem 0.9rem;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--color-muted-foreground);
  background: var(--color-muted);
  border: 1px solid var(--color-border);
}
.switch.on {
  background: var(--color-accent-solid);
  color: #fff;
  border-color: var(--color-accent);
}
.settings-hint {
  margin-top: 0.5rem;
  padding-top: 0.6rem;
  border-top: 1px solid var(--color-border);
  font-size: 0.75rem;
  color: var(--color-muted-foreground);
  line-height: 1.7;
}
.settings-hint p:first-child {
  font-weight: 800;
  color: var(--color-muted-foreground);
}
:global(.dark) .settings-hint {
  border-color: var(--color-border);
}
:global(.dark) .settings-hint p:first-child {
  color: var(--color-foreground);
}

/* markdown 代码块等 */
.markdown-body :deep(pre) {
  background: var(--color-background);
  color: var(--color-foreground);
  border-radius: 0.6rem;
  padding: 0.8rem;
  overflow: auto;
}
.markdown-body :deep(code) {
  font-family: ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace;
}
.markdown-body :deep(table) {
  border-collapse: collapse;
  width: 100%;
}
.markdown-body :deep(th),
.markdown-body :deep(td) {
  border: 1px solid var(--color-border);
  padding: 0.4rem 0.6rem;
}

/* 窄屏：题目与代码各占一屏，操作栏只留主要按钮 */
@media (max-width: 900px) {
  .mobile-switch {
    display: block;
    flex-shrink: 0;
    padding: 0.5rem 0.75rem;
    background: var(--color-surface);
    border-bottom: 1px solid var(--color-border);
  }
  .problem-panel {
    width: 100% !important;
    border-right: 0;
  }
  .editor-main.shows-problem .editor-column,
  .editor-main.shows-code .problem-panel,
  .v-resizer {
    display: none;
  }
  .action-bar {
    gap: 0.5rem;
    padding: 0 0.75rem;
  }
  .action-left {
    flex: 1;
    min-width: 0;
  }
  .save-chip {
    min-width: 0;
    font-size: 12px;
    line-height: 1.3;
  }
  .action-center,
  .btn-run kbd,
  .btn-submit kbd {
    display: none;
  }
  .btn-run,
  .btn-submit {
    height: 44px;
  }
}
</style>

<!--
  非 scoped <style>：深色模式全局覆盖。
  scoped CSS + :global(.dark) 无法可靠穿透 MarkdownComponent 内部的
  prose / v-html 生成节点，因此必须用无作用域的全局选择器 + !important
  来强制覆盖。
-->
<style>
/* ===== 编辑器页面 - 深色模式全局覆盖 ===== */

/* 顶栏 */
html.dark .editor-topbar {
  background: var(--color-background);
  border-color: var(--color-border);
}

/* 题目面板 */
html.dark .problem-panel {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .problem-panel-tabs {
  border-color: var(--color-border);
}
html.dark .problem-panel-tabs button {
  color: var(--color-muted-foreground);
}
html.dark .problem-panel-tabs button:hover {
  background: var(--color-surface-muted);
}
html.dark .problem-panel-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-soft-foreground);
}

/* 题目信息 */
html.dark .problem-no-lg {
  color: var(--color-muted-foreground);
}
html.dark .problem-title {
  color: var(--color-foreground);
}
html.dark .problem-name {
  color: var(--color-foreground);
}
html.dark .meta-item {
  color: var(--color-muted-foreground);
}
html.dark .tag-pill {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
html.dark .tag-pill:hover {
  background: var(--color-muted);
  color: var(--color-accent-text);
}
html.dark .problem-stat {
  color: var(--color-muted-foreground);
}
html.dark .problem-stat b {
  color: var(--color-foreground);
}

/* Markdown 区块标题 */
html.dark .md-head {
  color: var(--color-foreground);
}
html.dark .md-body {
  color: var(--color-foreground);
}

/* 样例卡片 */
html.dark .sample-card {
  border-color: var(--color-border);
}
html.dark .sample-head {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
  border-color: var(--color-border);
}
html.dark .sample-run {
  color: var(--color-accent-text);
}
html.dark .sample-run:hover {
  background: var(--color-accent-soft);
}
html.dark .sample-io-head {
  background: var(--color-surface-muted);
  color: var(--color-muted-foreground);
}
html.dark .sample-io-body,
html.dark .io-pre {
  background: var(--color-background);
  color: var(--color-signal-text);
}
html.dark .sample-io-body.err,
html.dark .io-pre.err {
  color: var(--color-danger-text);
}
html.dark .copy-btn {
  color: var(--color-muted-foreground);
}
html.dark .copy-btn:hover {
  background: var(--color-muted);
}

/* 提示框 */
html.dark .tip-box {
  background: #422006;
  color: #fcd34d;
}

/* 状态盒 */
html.dark .state-box {
  color: var(--color-muted-foreground);
}
html.dark .text-btn {
  color: var(--color-accent-text);
}

/* 提交记录 */
html.dark .sub-row {
  border-color: var(--color-border);
  background: var(--color-background);
}
html.dark .sub-lang {
  color: var(--color-muted-foreground);
}

/* 右侧编辑器 */
html.dark .editor-toolbar {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .lang-trigger {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
html.dark .lang-menu {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .lang-item {
  color: var(--color-foreground);
}
html.dark .lang-item:hover {
  background: var(--color-surface-muted);
}
html.dark .tool-btn {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
html.dark .editor-body {
  background: #1e1e1e;
}

/* 结果区 */
html.dark .result-panel {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .result-tabs {
  border-color: var(--color-border);
}
html.dark .result-tabs button {
  color: var(--color-muted-foreground);
}
html.dark .result-tabs button:hover {
  background: var(--color-surface-muted);
}
html.dark .result-tabs button.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-soft-foreground);
}
html.dark .result-collapse {
  color: var(--color-muted-foreground);
}
html.dark .result-collapse:hover {
  background: var(--color-surface-muted);
}

/* IO 区块 */
html.dark .io-head {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
html.dark .io-textarea {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
html.dark .io-textarea:focus {
  border-color: var(--color-accent);
}
html.dark .io-status {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
html.dark .io-status.ok {
  background: #064e3b;
  color: var(--color-signal-text);
}
html.dark .io-status.bad {
  background: var(--color-danger-soft);
  color: var(--color-danger-text);
}

/* 判题结果 */

/* 底部操作栏 */
html.dark .action-bar {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .action-settings {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}
html.dark .btn-run {
  background: var(--color-surface-muted);
  border-color: var(--color-border-strong);
  color: var(--color-foreground);
}

/* 设置弹窗 */
html.dark .settings-popover {
  background: var(--color-background);
  border-color: var(--color-border);
}
html.dark .settings-row {
  color: var(--color-foreground);
}
html.dark .settings-hint {
  border-color: var(--color-border);
  color: var(--color-muted-foreground);
}
html.dark .settings-hint p:first-child {
  color: var(--color-foreground);
}

/* 分割线 */
html.dark .v-resizer {
  background: var(--color-surface-muted);
}
html.dark .h-resizer {
  background: var(--color-surface-muted);
}

/* 导航菜单 */
html.dark .icon-btn {
  color: var(--color-muted-foreground);
}
html.dark .icon-btn:hover {
  background: var(--color-surface-muted);
  color: var(--color-foreground);
}
html.dark .mode-chip {
  background: var(--color-surface-muted);
  color: var(--color-muted-foreground);
}

/* Markdown prose 深色覆盖 */
html.dark .markdown-article {
  color: var(--color-foreground);
}
html.dark .markdown-article .markdown-content :is(p, li, blockquote, td, th, dd, dt, figcaption, span, strong, em) {
  color: var(--color-foreground);
}
html.dark .markdown-article .markdown-content :is(h1, h2, h3, h4, h5, h6) {
  color: #ffffff;
}
html.dark .markdown-article .markdown-content :is(a, a:visited) {
  color: var(--color-accent-text);
}
html.dark .markdown-article .markdown-content :is(code):not(pre code) {
  color: var(--color-foreground);
}
html.dark .markdown-article header {
  color: var(--color-foreground);
}
html.dark .markdown-article header time,
html.dark .markdown-article header span {
  color: var(--color-muted-foreground);
}
</style>
