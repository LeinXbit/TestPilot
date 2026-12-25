/**
 * TestPilot Console smoke test.
 *
 * Prerequisites: backend running on 127.0.0.1:8000 and serving the built UI at /ui/.
 * Usage: npm run test:e2e
 * Env: TESTPILOT_UI_URL (default http://127.0.0.1:8000/ui/), HEADED=1, E2E_ARTIFACT_DIR.
 */
import { chromium } from 'playwright-core';
import fs from 'node:fs';
import path from 'node:path';

const UI = process.env.TESTPILOT_UI_URL || 'http://127.0.0.1:8000/ui/';
const ARTIFACTS = process.env.E2E_ARTIFACT_DIR || '';
const HEADED = process.env.HEADED === '1';

const failures = [];
const consoleErrors = [];

function assert(condition, message) {
  if (!condition) {
    failures.push(message);
    console.error(`  ✗ ${message}`);
  } else {
    console.log(`  ✓ ${message}`);
  }
}

function want(name) {
  return new RegExp(name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
}

async function gotoRoute(page, route) {
  await page.goto(`${UI}#/${route}`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('main.content', { timeout: 15_000 });
  await page.waitForTimeout(900);
}

async function shot(page, name) {
  if (!ARTIFACTS) return;
  fs.mkdirSync(ARTIFACTS, { recursive: true });
  await page.screenshot({ path: path.join(ARTIFACTS, `${name}.png`), fullPage: false });
}

const ROOT = new URL('/', UI).toString();
const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN' });
const page = await context.newPage();

async function resolveAuthHeaders() {
  const manual = process.env.TESTPILOT_ADMIN_TOKEN;
  if (manual) return { Authorization: `Bearer ${manual}` };
  const session = await context.request.get(`${ROOT}api/auth/session`);
  const data = await session.json().catch(() => ({}));
  return typeof data.token === 'string' && data.token ? { Authorization: `Bearer ${data.token}` } : {};
}
const API_AUTH = await resolveAuthHeaders();

page.on('pageerror', (error) => consoleErrors.push(`pageerror: ${error.message}`));
page.on('console', (message) => {
  if (message.type() === 'error') {
    const text = message.text();
    if (!/favicon\.ico/.test(text)) consoleErrors.push(`console: ${text}`);
  }
});
page.on('response', (response) => {
  const url = response.url();
  if (url.includes('/api/') && response.status() >= 500) {
    consoleErrors.push(`HTTP ${response.status()} ${url}`);
  }
});

console.log(`\nTestPilot Console smoke · ${UI}`);

// ---------------------------------------------------------------------------
// 1. Route coverage & shell health
// ---------------------------------------------------------------------------
console.log('\n[1] Route rendering');
const routes = [
  ['', '运营总览', '运营总览'],
  ['projects', '项目与测试目标', '项目与测试目标'],
  ['cases', '需求与测试用例', '需求与测试用例'],
  ['runs', '测试运行', '测试运行'],
  ['defects', '缺陷与报告', '缺陷与报告'],
  ['evaluations', '评估结果', '评估结果'],
  ['workflow', 'Agent 工作流', 'Agent 工作流'],
  ['runtimes', '模型与 Agent 运行时', '模型与 Agent 运行时'],
  ['mcp', 'MCP 集成', 'MCP 集成'],
  ['observability', '可观测性', '可观测性'],
  ['knowledge', '知识库', '知识库'],
  ['system', '系统设置', '系统设置'],
  ['does-not-exist', '页面不存在', '页面不存在'],
];

for (const [route, expected, label] of routes) {
  await gotoRoute(page, route);
  const heading = await page.locator('h1').first().innerText().catch(() => '');
  const body = await page.locator('main.content').innerText().catch(() => '');
  assert(heading.includes(expected), `${label}: heading "${heading || '(none)'}"`);
  assert(!/加载失败|渲染失败|页面渲染失败|页面加载失败/.test(body), `${label}: no error state`);
}

// Shell API pill should reflect backend reachability.
await gotoRoute(page, '');
await page.locator('.env-pills').getByText(/API\s*在线/).waitFor({ timeout: 10_000 }).catch(() => undefined);
const pill = await page.locator('.env-pills').innerText();
assert(/API\s*在线/.test(pill), `Topbar API pill reports online (got: ${pill.replace(/\s+/g, ' ')})`);
await shot(page, 'smoke-dashboard');

// ---------------------------------------------------------------------------
// 2. Knowledge retrieval playground
// ---------------------------------------------------------------------------
console.log('\n[2] Knowledge retrieval');
await gotoRoute(page, 'knowledge');
await page.getByPlaceholder(/输入查询/).fill('取消订单 业务规则');
await page.getByPlaceholder(/目标范围/).fill('mock_shop');
await page.getByRole('button', { name: '检索证据' }).click();
await page.waitForFunction(
  () => /召回\s*\d+\s*条/.test(document.querySelector('main.content')?.innerText || ''),
  undefined,
  { timeout: 15_000 },
).catch(() => undefined);
const hitsText = await page.locator('main.content').innerText();
assert(/召回\s*\d+\s*条/.test(hitsText), 'Retrieval returns scored hits');
assert(/ORDER_ALREADY_CANCELLED|order_business_rules/.test(hitsText), 'Retrieval surfaces relevant business-rule evidence');

// ---------------------------------------------------------------------------
// 3. Real completed task views (read-only)
// ---------------------------------------------------------------------------
console.log('\n[3] Completed project views');
const tasksResponse = await context.request.get(new URL('/api/tasks?limit=100&with_stats=true', UI).toString(), { headers: API_AUTH });
assert(tasksResponse.ok(), `GET /api/tasks -> ${tasksResponse.status()}`);
const tasksPayload = await tasksResponse.json();
let completed = (tasksPayload.items || []).find((task) => task.status === 'completed');
if (!completed) {
  // E2E isolation: never depend on pre-seeded history in the database. Prepare a
  // dedicated completed task through the public API, then verify read-only views.
  console.log('  no completed task found; preparing an isolated completed task via public API');
  const targetUrl = process.env.TESTPILOT_E2E_TARGET_URL || 'http://127.0.0.1:8001';
  const createRes = await context.request.post(new URL('/api/tasks', UI).toString(), {
    headers: API_AUTH,
    data: {
      title: `E2E 隔离验收 ${Date.now()}`,
      requirement_text: '用户只能查询自己的订单，已发货订单不能取消。',
      target_key: 'mock_shop',
      target_base_url: targetUrl,
      auto_approve: true,
    },
  });
  assert(createRes.status() === 201, `Isolated task created via API -> ${createRes.status()}`);
  const created = await createRes.json();
  const runRes = await context.request.post(new URL(`/api/tasks/${created.id}/run`, UI).toString(), { headers: API_AUTH });
  assert(runRes.status() === 202, `Isolated task run accepted -> ${runRes.status()}`);
  const deadline = Date.now() + 240_000;
  let last = null;
  while (Date.now() < deadline) {
    const poll = await context.request.get(new URL(`/api/tasks/${created.id}`, UI).toString(), { headers: API_AUTH });
    last = await poll.json();
    if (last.status === 'completed' || last.status === 'failed' || last.status === 'cancelled') break;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  assert(last?.status === 'completed', `Isolated task completed (status=${last?.status}, error=${String(last?.error || '').slice(0, 160)})`);
  completed = last?.status === 'completed' ? last : null;
}
if (!completed) {
  assert(false, 'No completed task available after isolated preparation');
} else {
  const taskId = completed.id;
  console.log(`  using task ${taskId.slice(0, 8)} · ${completed.title}`);

  await gotoRoute(page, `runs/${taskId}`);
  let body = await page.locator('main.content').innerText();
  assert(body.includes('运行详情'), 'Run detail renders');
  assert(body.includes('工作流进度'), 'Run detail overview tab renders');
  await shot(page, 'smoke-run-detail');

  await page.getByRole('tab', { name: /^工作流/ }).click();
  await page.waitForTimeout(700);
  body = await page.locator('main.content').innerText();
  assert(body.includes('Agent 编排执行图'), 'Workflow tab renders orchestration graph');

  await page.getByRole('tab', { name: /Trace 与日志/ }).click();
  await page.waitForTimeout(1600);
  body = await page.locator('main.content').innerText();
  assert(/Trace 时间线/.test(body), 'Trace tab renders timeline');
  await page.getByRole('tab', { name: /任务事件日志/ }).click();
  await page.waitForTimeout(700);
  body = await page.locator('main.content').innerText();
  assert(/任务事件日志/.test(body), 'Events log tab renders');

  await gotoRoute(page, `cases?task=${taskId}`);
  await page.waitForTimeout(900);
  body = await page.locator('main.content').innerText();
  assert(body.includes('生成的测试用例') || body.includes('需求与覆盖'), 'Requirements & cases page renders task');
  assert(!/用例加载失败/.test(body), 'Cases load without error');

  await gotoRoute(page, `defects?task=${taskId}`);
  body = await page.locator('main.content').innerText();
  assert(body.includes('缺陷与报告') || body.includes('已报告缺陷'), 'Defects & reports page renders task');

  await gotoRoute(page, 'observability');
  await page.waitForTimeout(1800);
  body = await page.locator('main.content').innerText();
  assert(body.includes('任务 Trace 与执行日志'), 'Observability renders task trace panel');
  await page.getByRole('tab', { name: /任务事件日志/ }).click();
  await page.waitForTimeout(800);
  await shot(page, 'smoke-observability');
}

// ---------------------------------------------------------------------------
// 4. New test project modal (open → sample → cancel, no side effects)
// ---------------------------------------------------------------------------
console.log('\n[4] New test project modal');
await gotoRoute(page, 'projects');
await page.getByRole('button', { name: /新建测试项目/ }).first().click();
await page.getByRole('heading', { name: '新建测试项目', exact: true }).waitFor({ timeout: 10_000 });
const modal = page.locator('.overlay').last();
await modal.getByLabel('测试目标').selectOption('mock_shop');
await modal.getByRole('button', { name: /载入示例需求/ }).click();
const reqValue = await modal.locator('textarea').inputValue();
assert(reqValue.length > 80, `Sample requirement loaded (${reqValue.length} chars)`);
const titleValue = await modal.locator('input[type="text"]').first().inputValue();
assert(titleValue.length > 0, 'Sample title auto-filled');
await shot(page, 'smoke-new-project');
await modal.getByRole('button', { name: '取消' }).click();
await page.waitForTimeout(300);
assert((await page.locator('.overlay').count()) === 0, 'Modal closes on cancel');

// ---------------------------------------------------------------------------
// 5. Mobile layout sanity
// ---------------------------------------------------------------------------
console.log('\n[5] Responsive layout');
await page.setViewportSize({ width: 390, height: 844 });
await gotoRoute(page, '');
await page.waitForTimeout(700);
const overflow = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth }));
assert(overflow.sw <= overflow.iw + 2, `No horizontal overflow on mobile (${overflow.sw} <= ${overflow.iw + 2})`);
const menuToggle = page.locator('.menu-toggle');
assert(await menuToggle.isVisible(), 'Mobile navigation toggle visible');
await menuToggle.click();
await page.waitForTimeout(300);
assert(await page.locator('.sidebar.sidebar-open').count() === 1, 'Sidebar opens on mobile');
await shot(page, 'smoke-mobile');
await page.setViewportSize({ width: 1600, height: 1000 });

// ---------------------------------------------------------------------------
// Result
// ---------------------------------------------------------------------------
await browser.close();

if (consoleErrors.length) {
  console.error('\nBrowser console / server errors:');
  for (const line of consoleErrors) console.error(`  - ${line}`);
}

if (failures.length || consoleErrors.length) {
  console.error(`\nFAILED: ${failures.length} assertion(s), ${consoleErrors.length} browser error(s)`);
  process.exit(1);
}
console.log('\nPASSED: all console smoke checks succeeded.');