/**
 * TestPilot Console end-to-end real workflow.
 *
 * Creates a real project through the Web UI against the built-in Mock Shop target,
 * lets the real configured LLM run requirement analysis → Agentic RAG → test design
 * → review → Supervisor gate, approves the proposed cases through the UI, waits for
 * API execution + defect analysis + report generation, then verifies the report view.
 *
 * Prerequisites:
 *  - backend at 127.0.0.1:8000 with a reachable LLM (Ollama or API profile)
 *  - Mock Shop running at 127.0.0.1:8001
 *  - built UI served at /ui/
 *
 * Usage: npm run test:e2e:full
 * Env: TESTPILOT_UI_URL, TESTPILOT_API_URL, E2E_TIMEOUT_MS (default 900000), HEADED=1, E2E_ARTIFACT_DIR.
 */
import { chromium } from 'playwright-core';
import fs from 'node:fs';
import path from 'node:path';

const UI = process.env.TESTPILOT_UI_URL || 'http://127.0.0.1:8000/ui/';
const ROOT = new URL('/', UI).toString();
const API = process.env.TESTPILOT_API_URL || new URL('/api', UI).toString().replace(/\/$/, '');
const TIMEOUT_MS = Number(process.env.E2E_TIMEOUT_MS || 900_000);
const ARTIFACTS = process.env.E2E_ARTIFACT_DIR || '';
const HEADED = process.env.HEADED === '1';

const failures = [];
function assert(condition, message) {
  if (!condition) {
    failures.push(message);
    console.error(`  ✗ ${message}`);
  } else {
    console.log(`  ✓ ${message}`);
  }
}

async function shot(page, name) {
  if (!ARTIFACTS) return;
  fs.mkdirSync(ARTIFACTS, { recursive: true });
  await page.screenshot({ path: path.join(ARTIFACTS, `${name}.png`), fullPage: false });
}

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN' });
const page = await context.newPage();

const pageErrors = [];
page.on('pageerror', (error) => pageErrors.push(error.message));

async function resolveAuthHeaders() {
  const manual = process.env.TESTPILOT_ADMIN_TOKEN;
  if (manual) return { Authorization: `Bearer ${manual}` };
  const session = await context.request.get(`${ROOT}api/auth/session`);
  const data = await session.json().catch(() => ({}));
  return typeof data.token === 'string' && data.token ? { Authorization: `Bearer ${data.token}` } : {};
}
const API_AUTH = await resolveAuthHeaders();

const health = await context.request.get(`${ROOT}health`);
const healthPayload = await health.json().catch(() => ({}));
console.log(`Backend health: ${health.status()} · llm=${healthPayload.llm_provider} · model=${healthPayload.model}`);

const title = `Web E2E · Mock Shop close loop · ${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}`;

console.log(`\n[1] Create project from Web UI · ${title}`);
await page.goto(`${UI}#/projects`, { waitUntil: 'domcontentloaded' });
await page.waitForSelector('main.content');
await page.getByRole('button', { name: /新建测试项目/ }).first().click();
await page.getByRole('heading', { name: '新建测试项目', exact: true }).waitFor({ timeout: 10_000 });
const modal = page.locator('.overlay').last();
await modal.locator('input[type="text"]').first().fill(title);
await modal.getByLabel('测试目标').selectOption('mock_shop');
await modal.getByRole('button', { name: /载入示例需求/ }).click();
assert((await modal.locator('textarea').inputValue()).length > 80, 'Sample requirement loaded');
await shot(page, 'e2e-01-new-project');

const [createResponse, runResponse] = await Promise.all([
  page.waitForResponse((response) => /\/api\/tasks$/.test(new URL(response.url()).pathname) && response.request().method() === 'POST', { timeout: 60_000 }),
  page.waitForResponse((response) => /\/api\/tasks\/[^/]+\/run$/.test(new URL(response.url()).pathname) && response.request().method() === 'POST', { timeout: 60_000 }),
  modal.getByRole('button', { name: /创建并运行/ }).click(),
]);
assert(createResponse.ok(), `POST /api/tasks -> ${createResponse.status()}`);
const createdTask = await createResponse.json();
const taskId = createdTask.id;
assert(runResponse.ok(), `POST /api/tasks/${taskId}/run -> ${runResponse.status()}`);
console.log(`  task id: ${taskId}`);

await page.waitForFunction((id) => window.location.hash.includes(`/runs/${id}`), taskId, { timeout: 15_000 });
console.log(`  navigated to ${page.url()}`);

async function getTask() {
  const response = await context.request.get(`${API}/tasks/${taskId}`, { headers: API_AUTH });
  if (!response.ok()) throw new Error(`GET task failed: ${response.status()}`);
  return response.json();
}

async function waitForStatus(stopStatuses, label) {
  const deadline = Date.now() + TIMEOUT_MS;
  let last = '';
  let snapshot = null;
  while (Date.now() < deadline) {
    snapshot = await getTask();
    const status = snapshot.status;
    if (status !== last) {
      last = status;
      const stats = snapshot.stats || {};
      console.log(`  [${label}] status=${status} node=${snapshot.current_node ?? '-'} cases=${stats.cases_total ?? '-'}`);
    }
    if (stopStatuses.includes(status)) return snapshot;
    await page.waitForTimeout(3000);
  }
  throw new Error(`Timed out waiting for ${stopStatuses.join('/')} after ${TIMEOUT_MS}ms (last=${last})`);
}

console.log('\n[2] Wait for agent design to reach review gate');
let task = await waitForStatus(['waiting_review', 'completed', 'failed'], 'design');
await shot(page, 'e2e-02-run-progress');
if (task.status === 'failed') {
  console.error('Workflow failed before approval:', task.error || task.current_node);
  await browser.close();
  process.exit(1);
}
assert(task.status === 'waiting_review' || task.status === 'completed', `Task reached ${task.status}`);

if (task.status === 'waiting_review') {
  console.log('\n[3] Approve proposed cases through Requirements & Test Cases');
  await page.goto(`${UI}#/cases?task=${taskId}`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('main.content');
  const approveAll = page.getByRole('button', { name: /全部批准并执行/ }).first();
  await approveAll.waitFor({ timeout: 20_000 });
  const approvalText = await page.locator('main.content').innerText();
  assert(/生成的测试用例|需求与覆盖/.test(approvalText), 'Cases page shows proposed cases before approval');
  await shot(page, 'e2e-03-cases-waiting-approval');

  await approveAll.click();
  await page.getByRole('heading', { name: /批准全部待审批用例并执行/, exact: true }).waitFor({ timeout: 8_000 });
  const confirmButton = page.locator('.overlay').last().getByRole('button', { name: /全部批准（/ });
  const [approveResponse] = await Promise.all([
    page.waitForResponse((response) => response.url().includes(`/api/tasks/${taskId}/approve`) && response.request().method() === 'POST', { timeout: 60_000 }),
    confirmButton.click(),
  ]);
  assert(approveResponse.ok(), `POST /api/tasks/${taskId}/approve -> ${approveResponse.status()}`);
  await page.waitForTimeout(1500);
  await shot(page, 'e2e-04-after-approval');

  console.log('\n[4] Wait for execution, defect analysis and report generation');
  task = await waitForStatus(['completed', 'failed'], 'execute');
}

assert(task.status === 'completed', `Task completed (status=${task.status}${task.error ? `, error=${task.error}` : ''})`);
await shot(page, 'e2e-05-run-completed');

console.log('\n[5] Verify shared artifacts and report');
const [casesRes, resultsRes, eventsRes, reportRes] = await Promise.all([
  context.request.get(`${API}/tasks/${taskId}/cases`, { headers: API_AUTH }),
  context.request.get(`${API}/tasks/${taskId}/results`, { headers: API_AUTH }),
  context.request.get(`${API}/tasks/${taskId}/events`, { headers: API_AUTH }),
  context.request.get(`${API}/tasks/${taskId}/report?format=json`, { headers: API_AUTH }),
]);
const cases = await casesRes.json();
const results = await resultsRes.json();
const events = await eventsRes.json();
const report = await reportRes.json();
assert((cases.cases || []).length > 0, `Cases generated: ${(cases.cases || []).length}`);
assert((results.executions || []).length > 0, `Executions recorded: ${(results.executions || []).length}`);
assert(Object.keys(report).length > 0, 'Report JSON available');
const createdEvent = (events.events || []).find((event) => event.event_type === 'task_created');
assert(createdEvent && createdEvent.payload?.source === 'web', `task_created source=web (got ${createdEvent?.payload?.source})`);

await page.goto(`${UI}#/defects?task=${taskId}`, { waitUntil: 'domcontentloaded' });
// Reload gives a clean document so any delayed in-app navigation from the approval mutation cannot race this check.
await page.reload({ waitUntil: 'domcontentloaded' });
await page.waitForSelector('main.content');
await page.getByRole('heading', { name: '缺陷与报告', exact: true }).waitFor({ timeout: 15_000 });
await page.waitForTimeout(1200);
// Navigate to report tab (URL param is preserved by the page).
const reportTab = page.getByRole('tab', { name: /质量报告/ });
await reportTab.click();
await page.waitForSelector('iframe.report-frame', { timeout: 25_000 });
const frame = page.frameLocator('iframe.report-frame');
const reportText = await frame.locator('body').innerText().catch(() => '');
assert(reportText.length > 100, `HTML report rendered in iframe (${reportText.length} chars)`);
await shot(page, 'e2e-06-quality-report');

// Run detail page must reflect completion.
await page.goto(`${UI}#/runs/${taskId}`, { waitUntil: 'domcontentloaded' });
await page.waitForSelector('main.content');
await page.waitForTimeout(1500);
const detailText = await page.locator('main.content').innerText();
assert(/运行已完成|已完成/.test(detailText), 'Run detail shows completed state');
await shot(page, 'e2e-07-run-detail-completed');

await browser.close();

if (pageErrors.length) {
  console.error('Page errors:', pageErrors);
  failures.push(...pageErrors.map((error) => `pageerror: ${error}`));
}

if (failures.length) {
  console.error(`\nFAILED: ${failures.length} assertion(s)`);
  process.exit(1);
}
console.log(`\nPASSED: full Web ↔ Agent ↔ Target loop completed (task ${taskId}).`);