import { apiRequest } from '../services/api';
import { useAuthStore } from '../stores/auth';

/**
 * 做题草稿：每次编辑先写入本机，再同步到云端。
 *
 * 云端只保留最近几道题的代码，且可能因断网或会话过期保存失败，
 * 所以本机副本始终存在，并用 synced 标记它是否已经上传成功。
 */

const DRAFT_PREFIX = 'problem_draft:';
const HANDOFF_KEY = 'problem_code_handoff';
const LANGUAGE_KEY = 'problem_language';
const MAX_LOCAL_DRAFTS = 40;

interface LocalDraft {
  code: string;
  synced: boolean;
  at: number;
}

export interface CodeHandoff {
  problemId: number;
  language: string;
  code: string;
  /** login：登录跳转前的代码，直接恢复；submission：历史提交，覆盖草稿前需确认 */
  reason: 'login' | 'submission';
}

const readLocal = (key: string): LocalDraft | null => {
  try {
    const value = JSON.parse(localStorage.getItem(key) || 'null');
    return value && typeof value.code === 'string' ? value : null;
  } catch {
    return null;
  }
};

const localDraftKeys = () => {
  const keys: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (key?.startsWith(DRAFT_PREFIX)) keys.push(key);
  }
  return keys;
};

/** 只清理最旧的草稿；已同步的优先，避免丢掉仅存在本机的代码 */
const pruneLocal = (keep: number, except: string) => {
  const drafts = localDraftKeys()
    .filter((key) => key !== except)
    .map((key) => ({ key, draft: readLocal(key) }))
    .sort((a, b) => Number(b.draft?.synced ?? true) - Number(a.draft?.synced ?? true)
      || (a.draft?.at ?? 0) - (b.draft?.at ?? 0));
  drafts.slice(0, Math.max(0, drafts.length - keep)).forEach(({ key }) => localStorage.removeItem(key));
};

const writeLocal = (key: string, draft: LocalDraft): boolean => {
  try {
    localStorage.setItem(key, JSON.stringify(draft));
    pruneLocal(MAX_LOCAL_DRAFTS - 1, key);
    return true;
  } catch {
    try {
      pruneLocal(5, key);
      localStorage.setItem(key, JSON.stringify(draft));
      return true;
    } catch {
      return false;
    }
  }
};

export function useProblemCode() {
  const authStore = useAuthStore();

  // 草稿按账号隔离：公用电脑上换人登录不会看到或覆盖上一个人的代码
  const draftKey = (problemId: number, language: string) => {
    const owner = authStore.isAuthenticated ? `u${authStore.userInfo?.id ?? ''}` : 'guest';
    return `${DRAFT_PREFIX}${owner}:${problemId}:${language}`;
  };

  /** 立即写入本机，不等待网络 */
  const keepLocal = (problemId: number, language: string, code: string) =>
    writeLocal(draftKey(problemId, language), { code, synced: false, at: Date.now() });

  /** 保存草稿，返回实际保存到的位置；云端失败时抛出，本机副本仍保留 */
  const saveCode = async (problemId: number, language: string, code: string): Promise<'cloud' | 'local'> => {
    const key = draftKey(problemId, language);
    const stored = writeLocal(key, { code, synced: false, at: Date.now() });
    if (!authStore.isAuthenticated) {
      if (!stored) throw new Error('浏览器存储不可用，代码未保存');
      return 'local';
    }
    await apiRequest('/user/code', {
      method: 'PUT',
      body: JSON.stringify({ problem_id: problemId, language, code }),
    });
    // 上传期间可能又有新输入，只有内容一致时才算已同步
    if (readLocal(key)?.code === code) writeLocal(key, { code, synced: true, at: Date.now() });
    return 'cloud';
  };

  /** 读取草稿；没有草稿返回 null，云端读取失败且本机也没有副本时抛出 */
  const loadCode = async (problemId: number, language: string): Promise<string | null> => {
    const local = readLocal(draftKey(problemId, language));
    if (!authStore.isAuthenticated || (local && !local.synced)) return local?.code ?? null;
    try {
      const res = await apiRequest<{ code: string | null }>(
        `/user/code/${problemId}?language=${encodeURIComponent(language)}`,
      );
      return res.code ?? local?.code ?? null;
    } catch (error) {
      if (local) return local.code;
      throw error;
    }
  };

  return { keepLocal, saveCode, loadCode };
}

/** 在页面跳转之间传递代码：登录往返，或从提交记录回到编辑器 */
export const stashCode = (handoff: CodeHandoff) => {
  try {
    sessionStorage.setItem(HANDOFF_KEY, JSON.stringify(handoff));
  } catch {
    /* 存储不可用时退回普通草稿 */
  }
};

export const takeStashedCode = (problemId: number): CodeHandoff | null => {
  try {
    const value = JSON.parse(sessionStorage.getItem(HANDOFF_KEY) || 'null') as CodeHandoff | null;
    if (!value || value.problemId !== problemId || typeof value.code !== 'string') return null;
    sessionStorage.removeItem(HANDOFF_KEY);
    return value;
  } catch {
    return null;
  }
};

export const getPreferredLanguage = () => {
  try {
    return localStorage.getItem(LANGUAGE_KEY);
  } catch {
    return null;
  }
};

export const setPreferredLanguage = (language: string) => {
  try {
    localStorage.setItem(LANGUAGE_KEY, language);
  } catch {
    /* 仅影响下次默认语言 */
  }
};
