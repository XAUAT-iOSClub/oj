import { expect, test, type Page, type Route } from '@playwright/test';

/** 做题草稿与提交记录：接口全部用替身，只验证前端行为。 */

const API = 'http://127.0.0.1:6173';
const USER = { id: '7', username: 'tester', name: 'tester', role: 'member' };

interface SavedCode { problem_id: number; language: string; code: string }

interface Backend {
  /** 云端草稿，键为「题号:语言」 */
  drafts: Record<string, string>;
  saves: SavedCode[];
  historyQueries: URLSearchParams[];
  failDraftLoad: boolean;
}

const row = (id: number, status: string) => ({
  id, source: 'regular', problem_id: 1001, problem_title: '题目 1001', difficulty: '简单',
  language: 'cpp', status, time_used: 5, created_at: '2026-11-01T12:00:00',
});

async function mockBackend(page: Page, options: { signedIn: boolean }): Promise<Backend> {
  const backend: Backend = { drafts: {}, saves: [], historyQueries: [], failDraftLoad: false };
  const respond = (route: Route, json: unknown, status = 200) => route.fulfill({ status, json });

  await page.route(`${API}/**`, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;

    if (path === '/auth/verify') return respond(route, { valid: true, user_info: USER });
    if (path === '/auth/refresh') return respond(route, { error: 'no session' }, 400);
    if (path === '/auth/exchange') return respond(route, { access_token: 'token', user_info: USER });
    if (path.startsWith('/auth/login/')) {
      return route.fulfill({
        contentType: 'text/html',
        body: '<script>location.href = "http://127.0.0.1:4173/auth/callback?code=ok"</script>',
      });
    }
    if (path === '/user/code' && request.method() === 'PUT') {
      const body = request.postDataJSON() as SavedCode;
      backend.saves.push(body);
      backend.drafts[`${body.problem_id}:${body.language}`] = body.code;
      return respond(route, { success: true });
    }
    if (path.startsWith('/user/code/')) {
      if (backend.failDraftLoad) return respond(route, { error: '服务暂时不可用' }, 503);
      const key = `${path.split('/').pop()}:${url.searchParams.get('language')}`;
      return respond(route, { code: backend.drafts[key] ?? null });
    }
    if (path === '/submissions') {
      backend.historyQueries.push(url.searchParams);
      const status = url.searchParams.get('status');
      const data = [row(2, 'WA'), row(1, 'AC')].filter((item) => !status || item.status === status);
      return respond(route, { total: data.length, page: 1, per_page: 20, data });
    }
    if (/^\/submissions\/\d+$/.test(path)) {
      return respond(route, {
        ...row(2, 'WA'), code: '// from submission', memory_used: 1024, compile_error: null,
        fail_testcase_index: 0, test_case_count: 1, testcase_results: [{ testCaseIndex: 0, passed: false }],
      });
    }
    if (path === '/problems/stats' || path === '/problems/progress') return respond(route, { data: {} });
    if (path === '/problems') return respond(route, { data: [], total: 0 });
    const detail = path.match(/^\/problems\/(\d+)$/);
    if (detail) {
      return respond(route, {
        id: Number(detail[1]), title: `题目 ${detail[1]}`, difficulty: '简单', tags: [], description: '描述',
        inputFormat: '', outputFormat: '', samples: [], testCaseCount: 1, timeLimit: 1000, memoryLimit: 256,
      });
    }
    return respond(route, {});
  });

  if (options.signedIn) {
    await page.addInitScript((user) => {
      localStorage.setItem('access_token', 'token');
      localStorage.setItem('user_info', JSON.stringify(user));
    }, USER);
  }
  return backend;
}

/** 站内跳转，不刷新页面 */
const navigate = (page: Page, path: string) => page.evaluate((target) => {
  const root = document.querySelector('#app') as unknown as {
    __vue_app__: { config: { globalProperties: { $router: { push(to: string): void } } } };
  };
  root.__vue_app__.config.globalProperties.$router.push(target);
}, path);

const editorText = async (page: Page) =>
  (await page.locator('.editor-body .view-lines').innerText()).replace(/\u00a0/g, ' ').trim();

const writeCode = async (page: Page, code: string) => {
  await expect(page.getByText('未修改')).toBeVisible();
  await page.locator('.editor-body .view-lines').click();
  await page.keyboard.press('ControlOrMeta+A');
  await page.keyboard.type(code);
  await expect.poll(() => editorText(page)).toBe(code);
};

test('切换题目时，未保存的代码写回原来的题目', async ({ page }) => {
  const backend = await mockBackend(page, { signedIn: true });
  await page.goto('/problems/1001');
  await writeCode(page, '// draft 1001');
  await navigate(page, '/problems/1002');
  await expect(page.locator('.problem-title')).toContainText('题目 1002');
  await expect.poll(() => editorText(page)).toContain('int main');
  expect(backend.saves).toEqual([{ problem_id: 1001, language: 'cpp', code: '// draft 1001' }]);

  await navigate(page, '/problems/1001');
  await expect.poll(() => editorText(page)).toBe('// draft 1001');
  expect(backend.saves).toHaveLength(1);
});

test('离开做题页时立即保存，不写到错误的题目', async ({ page }) => {
  const backend = await mockBackend(page, { signedIn: true });
  await page.goto('/problems/1001');
  await writeCode(page, '// leaving');
  await page.getByRole('button', { name: '返回题库' }).click();
  await expect(page).toHaveURL(/\/problems$/);
  await expect.poll(() => backend.saves).toEqual([{ problem_id: 1001, language: 'cpp', code: '// leaving' }]);
});

test('云端草稿读取失败时编辑器只读，重试后恢复且不覆盖云端', async ({ page }) => {
  const backend = await mockBackend(page, { signedIn: true });
  backend.drafts['1001:cpp'] = '// cloud draft';
  backend.failDraftLoad = true;
  await page.goto('/problems/1001');
  await expect(page.getByText('草稿读取失败')).toBeVisible();
  await page.locator('.editor-body .view-lines').click();
  await page.keyboard.type('should not appear');
  expect(await editorText(page)).not.toContain('should not appear');
  await page.waitForTimeout(1800);
  expect(backend.saves).toEqual([]);

  backend.failDraftLoad = false;
  await page.getByRole('button', { name: '重试' }).click();
  await expect.poll(() => editorText(page)).toBe('// cloud draft');
});

test('未登录时写的代码在登录后恢复', async ({ page }) => {
  await mockBackend(page, { signedIn: false });
  await page.goto('/problems/1001');
  await writeCode(page, '// written as guest');
  await page.getByRole('button', { name: /提交代码/ }).click();
  await page.getByRole('button', { name: '去登录' }).click();
  await expect(page).toHaveURL(/\/problems\/1001$/, { timeout: 15000 });
  await expect.poll(() => editorText(page)).toBe('// written as guest');
});

test('提交记录由服务端筛选，条件保留在链接里', async ({ page }) => {
  const backend = await mockBackend(page, { signedIn: true });
  await page.goto('/submissions');
  await expect(page.locator('.submission-row')).toHaveCount(2);
  await page.getByLabel('按状态筛选').selectOption('WA');
  await expect(page).toHaveURL(/status=WA/);
  await expect(page.locator('.submission-row')).toHaveCount(1);
  expect(backend.historyQueries.at(-1)?.get('status')).toBe('WA');

  await page.reload();
  await expect(page.getByLabel('按状态筛选')).toHaveValue('WA');
  await page.getByLabel('按状态筛选').selectOption('TLE');
  await expect(page.getByText('没有符合条件的提交')).toBeVisible();
});

test('用历史提交继续写时，已有草稿需确认后才替换', async ({ page }) => {
  const backend = await mockBackend(page, { signedIn: true });
  backend.drafts['1001:cpp'] = '// my draft';
  await page.goto('/submissions');
  await page.locator('.submission-row').first().click();
  await page.getByRole('button', { name: '用这份代码继续写' }).click();
  await expect(page).toHaveURL(/\/problems\/1001$/);
  await expect(page.getByText('替换当前代码')).toBeVisible();
  expect(await editorText(page)).toBe('// my draft');
  await page.getByRole('button', { name: '替换草稿' }).click();
  await expect.poll(() => editorText(page)).toBe('// from submission');
});
