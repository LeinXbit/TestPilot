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

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN' });
const page = await context.newPage();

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
  ['', 'Operations Dashboard', 'Dashboard'],
  ['projects', 'Projects & Targets', 'Projects & Targets'],
  ['cases', 'Requirements & Test Cases', 'Requirements & Test Cases'],
  ['runs', 'Test Runs', 'Test Runs'],
  ['defects', 'Defects & Reports', 'Defects & Reports'],
  ['evaluations', 'Evaluations', 'Evaluations'],
  ['workflow', 'Agent Workflow', 'Agent Workflow'],
  ['runtimes', 'Agent Runtime', 'Agent Runtime'],
  ['mcp', 'MCP Integration', 'MCP Integration'],
  ['observability', 'Observability', 'Observability'],
  ['knowledge', 'Knowledge Base', 'Knowledge Base'],
  ['system', 'System', 'System'],
  ['does-not-exist', 'Not found', 'Not found'],
];

for (const [route, expected, label] of routes) {
  await gotoRoute(page, route);
  const heading = await page.locator('h1').first().innerText().catch(() => '');
  const body = await page.locator('main.content').innerText().catch(() => '');
  assert(heading.includes(expected), `${label}: heading "${heading || '(none)'}"`);
  assert(!/加载失败|渲染失败|页面渲染失败|Navigation error/.test(body), `${label}: no error state`);
}

// Shell API pill should reflect backend reachability.
await gotoRoute(page, '');
await page.locator('.env-pills').getByText(/API online/i).waitFor({ timeout: 10_000 }).catch(() => undefined);
const pill = await page.locator('.env-pills').innerText();
assert(/API\s*online/i.test(pill), `Topbar API pill reports online (got: ${pill.replace(/\s+/g, ' ')})`);
await shot(page, 'smoke-dashboard');

// ---------------------------------------------------------------------------
// 2. Knowledge retrieval playground
// ---------------------------------------------------------------------------
console.log('\n[2] Knowledge retrieval');
await gotoRoute(page, 'knowledge');
await page.getByPlaceholder(/输入查询/).fill('取消订单 业务规则');
await page.getByPlaceholder(/target_key/).fill('mock_shop');
await page.getByRole('button', { name: 'Search evidence' }).click();
await page.waitForFunction(
  () => /\d+\s*hits/.test(document.querySelector('main.content')?.innerText || ''),
  undefined,
  { timeout: 15_000 },
).catch(() => undefined);
const hitsText = await page.locator('main.content').innerText();
assert(/\d+\s*hits/.test(hitsText), 'Retrieval returns scored hits');
assert(/ORDER_ALREADY_CANCELLED|order_business_rules/.test(hitsText), 'Retrieval surfaces relevant business-rule evidence');

// ---------------------------------------------------------------------------
// 3. Real completed task views (read-only)
// ---------------------------------------------------------------------------
console.log('\n[3] Completed project views');
const tasksResponse = await context.request.get(new URL('/api/tasks?limit=100&with_stats=true', UI).toString());
assert(tasksResponse.ok(), `GET /api/tasks -> ${tasksResponse.status()}`);
const tasksPayload = await tasksResponse.json();
const completed = (tasksPayload.items || []).find((task) => task.status === 'completed');
if (!completed) {
  assert(false, 'No completed task available for read-only workflow checks');
} else {
  const taskId = completed.id;
  console.log(`  using task ${taskId.slice(0, 8)} · ${completed.title}`);

  await gotoRoute(page, `runs/${taskId}`);
  let body = await page.locator('main.content').innerText();
  assert(body.includes('Test Run'), 'Run detail renders');
  assert(body.includes('Workflow progress'), 'Run detail overview tab renders');
  await shot(page, 'smoke-run-detail');

  await page.getByRole('tab', { name: /^Workflow/ }).click();
  await page.waitForTimeout(700);
  body = await page.locator('main.content').innerText();
  assert(body.includes('Agent Orchestration Graph'), 'Workflow tab renders orchestration graph');

  await page.getByRole('tab', { name: /Trace & Logs/ }).click();
  await page.waitForTimeout(1600);
  body = await page.locator('main.content').innerText();
  assert(/Trace timeline/.test(body), 'Trace tab renders timeline');
  await page.getByRole('tab', { name: /Task events log/ }).click();
  await page.waitForTimeout(700);
  body = await page.locator('main.content').innerText();
  assert(/Task events log/.test(body), 'Events log tab renders');

  await gotoRoute(page, `cases?task=${taskId}`);
  await page.waitForTimeout(900);
  body = await page.locator('main.content').innerText();
  assert(body.includes('Generated Test Cases') || body.includes('Requirement & Coverage'), 'Requirements & cases page renders task');
  assert(!/用例加载失败/.test(body), 'Cases load without error');

  await gotoRoute(page, `defects?task=${taskId}`);
  body = await page.locator('main.content').innerText();
  assert(body.includes('REPORTED DEFECTS') || body.includes('Reported defects') || body.includes('Defects & Reports'), 'Defects & reports page renders task');

  await gotoRoute(page, 'observability');
  await page.waitForTimeout(1800);
  body = await page.locator('main.content').innerText();
  assert(body.includes('Task trace & execution logs'), 'Observability renders task trace panel');
  await page.getByRole('tab', { name: /Task events log/ }).click();
  await page.waitForTimeout(800);
  await shot(page, 'smoke-observability');
}

// ---------------------------------------------------------------------------
// 4. New test project modal (open → sample → cancel, no side effects)
// ---------------------------------------------------------------------------
console.log('\n[4] New test project modal');
await gotoRoute(page, 'projects');
await page.getByRole('button', { name: /New test project/ }).click();
await page.getByRole('heading', { name: 'New Test Project', exact: true }).waitFor({ timeout: 10_000 });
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