// 薄壳前端 e2e：本地 mock 后端 + playwright-core（本机 Edge/Chrome）。
// 运行：node shell/tests/e2e/run.mjs
// 截图/日志输出到 work/e2e/。不接触生产环境。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { startMockServer, stopMockServer } from './mock-server.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..', '..');
const outDir = path.join(repoRoot, 'work', 'e2e');
fs.mkdirSync(outDir, { recursive: true });

const require = createRequire(import.meta.url);
const { chromium } = require(path.join(repoRoot, 'frontend-patch', 'node_modules', 'playwright-core'));

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, pass: !!cond, detail: String(detail).slice(0, 200) });
  console.log(`${cond ? 'PASS' : 'FAIL'} | ${name}${detail ? ' | ' + String(detail).slice(0, 160) : ''}`);
}

function detectBrowser() {
  const candidates = [
    process.env.CHROME_PATH,
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  ].filter(Boolean);
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error('未找到 Chrome/Edge 可执行文件，可用 CHROME_PATH 指定');
}

async function setScenario(page, scenario) {
  await page.evaluate(async (name) => {
    await fetch('/__mock/scenario', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scenario: name }),
    });
  }, scenario);
}

async function getMockBody(page) {
  return page.evaluate(async () => {
    const r = await fetch('/__mock/last-body');
    return r.json();
  });
}

const { server, base } = await startMockServer();
console.log(`mock server: ${base}`);

const executablePath = detectBrowser();
console.log(`browser: ${executablePath}`);
const browser = await chromium.launch({
  executablePath,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
});
const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
const page = await ctx.newPage();
const errors = [];
const requests = [];
page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
page.on('console', (m) => {
  if (m.type() === 'error' && !/Failed to load resource|favicon/i.test(m.text())) {
    errors.push('console: ' + m.text());
  }
});
page.on('request', (r) => requests.push(r.url()));

try {
  await page.goto(base + '/', { waitUntil: 'domcontentloaded' });

  // 登录/注册（OWU-012 既有链路保持可用）
  await page.waitForSelector('#auth-form', { timeout: 5000 });
  await page.locator('#username').fill('tester');
  await page.locator('#password').fill('pw-123456');
  await page.locator('#register-btn').click();
  await page.waitForSelector('#app-view:not([hidden])', { timeout: 5000 });

  // OWU-004：首页/列表无问候、欢迎卡、建议卡
  let bodyText = await page.locator('body').innerText();
  check('OWU-004 列表无问候/欢迎/建议卡', !/欢迎|你好，|建议卡/.test(bodyText), bodyText.slice(0, 80));

  // 会话列表
  await page.waitForSelector('#chat-list .chat-item', { timeout: 5000 });
  const listCount = await page.locator('#chat-list .chat-item').count();
  check('列表渲染两个历史会话', listCount === 2, `count=${listCount}`);

  // OWU-001：点击历史会话直接切换，hash 与内容一致
  await page.locator('#chat-list .chat-item').first().click();
  await page.waitForSelector('#chat-view:not([hidden])', { timeout: 5000 });
  await page.waitForTimeout(200);
  let url = page.url();
  let body = await page.locator('#message-list').innerText();
  check('OWU-001 点击后 hash 指向该会话', url.includes('#chat=c1'), url);
  check('OWU-001 消息内容已渲染', body.includes('你好') && body.includes('这是回复正文。'), body.slice(0, 80));

  // 返回列表 → 重复点击同一会议
  await page.locator('#back-to-list').click();
  await page.waitForSelector('#list-view:not([hidden])', { timeout: 3000 });
  await page.locator('#chat-list .chat-item').first().click();
  await page.waitForTimeout(200);
  check('OWU-001 重复点击仍渲染内容', (await page.locator('#message-list').innerText()).includes('这是回复正文。'));

  // 浏览器后退
  await page.goBack();
  await page.waitForTimeout(200);
  check('OWU-001 后退回到列表', await page.locator('#list-view').isVisible());

  // OWU-002/003：模型选择器 + 思考强度
  await page.locator('#chat-list .chat-item').first().click();
  await page.waitForSelector('#model-select', { timeout: 5000 });
  const modelOptions = await page.locator('#model-select option').count();
  check('OWU-003 模型列表为单选下拉（无搜索/全部/齿轮）', modelOptions === 2, `options=${modelOptions}`);
  let reasoningOptions = await page.locator('#reasoning-select option').count();
  let reasoningValue = await page.locator('#reasoning-select').inputValue();
  check('OWU-002 默认模型档位正确', reasoningOptions === 3 && reasoningValue === 'medium', `options=${reasoningOptions} value=${reasoningValue}`);

  await page.locator('#model-select').selectOption('m2');
  await page.waitForTimeout(100);
  reasoningOptions = await page.locator('#reasoning-select option').count();
  reasoningValue = await page.locator('#reasoning-select').inputValue();
  check('OWU-002 切换模型后档位按新模型展示并回落默认', reasoningOptions === 2 && reasoningValue === 'low', `options=${reasoningOptions} value=${reasoningValue}`);
  const remembered = await page.evaluate(() => localStorage.getItem('owu.reasoning.m2'));
  check('OWU-002 档位按模型本地记忆', remembered === 'low', remembered);

  await page.locator('#model-select').selectOption('m1');
  await page.waitForTimeout(100);

  // OWU-005：消息操作栏无点赞/点踩
  bodyText = await page.locator('body').innerText();
  check('OWU-005 无点赞/点踩按钮', !bodyText.includes('点赞') && !bodyText.includes('点踩'));
  const actionTexts = await page.locator('.message-actions').allInnerTexts();
  check('OWU-005 保留复制/重新生成/编辑/删除', actionTexts.some((t) => t.includes('复制') && t.includes('重新生成')));

  // OWU-006：思考过程默认折叠，显示“思考了 20s”，可展开
  const reasoningToggle = page.locator('.reasoning-toggle').first();
  await reasoningToggle.waitFor({ timeout: 3000 });
  const toggleText = await reasoningToggle.innerText();
  const reasoningHidden = await page.locator('.reasoning-body').first().isHidden();
  check('OWU-006 思考默认折叠且显示时长', reasoningHidden && toggleText.includes('思考了 20s'), toggleText);
  await reasoningToggle.click();
  await page.waitForTimeout(100);
  const reasoningVisible = await page.locator('.reasoning-body').first().isVisible();
  check('OWU-006 展开后显示 summary', reasoningVisible && (await page.locator('.reasoning-body').first().innerText()).includes('核对需求'));

  // OWU-007：文件卡片区分上传附件与生成文件
  const fileCards = page.locator('.file-card');
  const cardCount = await fileCards.count();
  const cardTexts = await fileCards.allInnerTexts();
  check('OWU-007 文件卡片存在且类型/大小可见', cardCount >= 2, cardTexts.join(' | '));
  check('OWU-007 上传与生成文件视觉区分',
    cardTexts.some((t) => t.includes('生成文件')) && cardTexts.some((t) => t.includes('上传附件')),
    cardTexts.join(' | '));

  // OWU-005：编辑/删除接通后端
  let firstUserMsg = page.locator('#message-list .role-user').first();
  await firstUserMsg.waitFor({ timeout: 3000 });
  const editBtn = firstUserMsg.locator('button', { hasText: '编辑' });
  check('编辑按钮仅用户消息可见', (await editBtn.count()) === 1);
  await editBtn.click();
  const editTextarea = firstUserMsg.locator('.edit-row textarea');
  check('编辑框预填原内容', (await editTextarea.inputValue()) === '你好');
  await editTextarea.fill('你好（已编辑）');
  await firstUserMsg.locator('.edit-row button.primary').click();
  await page.waitForTimeout(200);
  let listText = await page.locator('#message-list').innerText();
  check('编辑成功后刷新显示新内容', listText.includes('你好（已编辑）'), listText.slice(0, 80));

  firstUserMsg = page.locator('#message-list .role-user').first();
  const delBtn = firstUserMsg.locator('button', { hasText: '删除' });
  await delBtn.click();
  await page.waitForTimeout(100);
  const confirmRow = firstUserMsg.locator('.edit-row');
  check('删除二次确认出现', await confirmRow.isVisible());
  await confirmRow.locator('button.primary').click();
  await page.waitForTimeout(200);
  listText = await page.locator('#message-list').innerText();
  check('删除成功后消息不再显示', !listText.includes('你好（已编辑）'), listText.slice(0, 80));

  // 发送消息：请求体携带 model 与 reasoning_level（OWU-002/003）
  await page.locator('#message-input').fill('帮我总结一下');
  await page.locator('#send').click();
  await page.waitForFunction(() => {
    const body = document.querySelector('#message-list .role-assistant:last-child .message-body');
    return body && body.textContent.includes('第二部分');
  }, { timeout: 5000 });
  const lastBody = await getMockBody(page);
  check('OWU-002 发送请求携带 model 与 reasoning_level',
    lastBody && lastBody.body && lastBody.body.model === 'm1' && lastBody.body.reasoning_level === 'medium',
    JSON.stringify(lastBody && lastBody.body));

  // OWU-008：额度正常展示
  await page.waitForTimeout(200);
  let primaryLabel = await page.locator('#quota-primary-label').innerText();
  let secondaryLabel = await page.locator('#quota-secondary-label').innerText();
  check('OWU-008 额度双横条正常展示', primaryLabel.includes('5h 37%') && secondaryLabel.includes('7d 57%'), `${primaryLabel} / ${secondaryLabel}`);

  // OWU-008：失败场景降级为 --，不满格
  await setScenario(page, 'quota-down');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#app-view:not([hidden])', { timeout: 5000 });
  primaryLabel = await page.locator('#quota-primary-label').innerText();
  secondaryLabel = await page.locator('#quota-secondary-label').innerText();
  const fillWidth = await page.locator('#quota-primary-fill').evaluate((n) => parseInt(n.style.width, 10) || 0);
  check('OWU-008 失败显示 -- 且不满格', primaryLabel.includes('--') && secondaryLabel.includes('--') && fillWidth === 0, `${primaryLabel} / ${secondaryLabel} / ${fillWidth}`);

  // OWU-010/011：Codex 页面
  await page.goto(base + '/#codex', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#codex-view:not([hidden])', { timeout: 5000 });
  await page.waitForTimeout(200);
  const targetButtons = page.locator('.target-item');
  const targetCount = await targetButtons.count();
  const cloudText = await targetButtons.nth(1).innerText();
  check('OWU-011 本地/云电脑两个目标', targetCount === 2, `count=${targetCount}`);
  check('OWU-011 云电脑未配置有明确标记', cloudText.includes('未配置'), cloudText);

  await targetButtons.nth(1).click();
  await page.waitForTimeout(100);
  const targetNote = await page.locator('#codex-target-note').innerText();
  check('OWU-011 未配置有明确提示', targetNote.includes('未配置'), targetNote);
  const createDisabledOnCloud = await page.locator('#codex-create').isDisabled();
  check('OWU-011 选中云电脑后创建按钮仍禁用', createDisabledOnCloud, cloudText);

  await targetButtons.nth(0).click();
  await page.waitForTimeout(100);
  const createEnabledOnLocal = await page.locator('#codex-create').isEnabled();
  check('OWU-011 选中本地后创建可用', createEnabledOnLocal);
  await page.locator('#codex-workdir').fill('/home/user/proj');
  await page.locator('#codex-prompt').fill('整理一下目录');
  await page.locator('#codex-create').click();
  await page.waitForSelector('#codex-session-detail:not([hidden])', { timeout: 5000 });
  const codexOutput = await page.locator('#codex-session-output').innerText();
  check('OWU-010 创建会话并展示输出', codexOutput.includes('完成任务'), codexOutput);
  const lastCodex = await page.evaluate(async () => (await (await fetch('/__mock/last-body')).json()).codex);
  check('OWU-011 会话创建固定 target', lastCodex && lastCodex.target === 'local', JSON.stringify(lastCodex));

  // OWU-014：状态红绿灯
  await page.goto(base + '/#status', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('#status-items .status-item', { timeout: 5000 });
  await page.waitForTimeout(200);
  const lightClasses = await page.evaluate(() =>
    [...document.querySelectorAll('.status-light')].map((e) => e.className));
  check('OWU-014 四色灯包含 ok/warn/error/disabled',
    ['ok', 'warn', 'error', 'disabled'].every((s) => lightClasses.some((c) => c.includes(s))),
    lightClasses.join(','));
  const summary = await page.locator('#status-summary').innerText();
  check('OWU-014 顶部整体摘要', summary.includes('需要处理'), summary);

  // 展开红灯项：怎么修 + 日志
  await page.locator('.status-item').nth(2).click();
  await page.waitForTimeout(200);
  const detailText = await page.locator('.status-item').nth(2).innerText();
  check('OWU-014 红灯旁给出修复指引', detailText.includes('怎么修') && detailText.includes('重新运行 Codex 登录'), detailText.slice(0, 120));
  const logText = await page.locator('.status-item').nth(2).innerText();
  check('OWU-014 展开后可拉取组件日志', logText.includes('最近日志一条'));

  // 全部重新检测
  await page.locator('#status-refresh').click();
  await page.waitForTimeout(200);
  const refreshedSummary = await page.locator('#status-summary').innerText();
  check('OWU-014 全部重新检测生效', refreshedSummary.includes('重新检测完成'), refreshedSummary);
  const checkCalled = requests.some((u) => u.includes('/api/status/check'));
  check('OWU-014 重新检测调用后端接口', checkCalled);
  const reportHref = await page.locator('#status-report').getAttribute('data-href');
  check('OWU-014 导出报告入口存在', await page.locator('#status-report').isVisible());

  await page.screenshot({ path: path.join(outDir, 'shot-status.png') });
  await page.goto(base + '/#codex', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(outDir, 'shot-codex.png') });
  await page.goto(base + '/#chat=c1', { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(outDir, 'shot-chat.png') });
  await page.locator('#back-to-list').click().catch(() => {});
  await page.waitForTimeout(100);
  await page.screenshot({ path: path.join(outDir, 'shot-list.png') });

  check('无页面/控制台错误', errors.length === 0, errors.slice(0, 5).join(' || '));
} catch (error) {
  check('e2e 未抛异常', false, error.stack || error.message);
} finally {
  await browser.close();
  await stopMockServer();
}

const failed = results.filter((r) => !r.pass);
const log = results.map((r) => `${r.pass ? 'PASS' : 'FAIL'} | ${r.name} | ${r.detail}`).join('\n');
fs.writeFileSync(path.join(outDir, 'e2e-results.txt'), log + '\n', 'utf-8');
console.log(`\n=== ${results.length - failed.length}/${results.length} passed ===`);
process.exit(failed.length ? 1 : 0);
