// 前端 e2e 用本地 mock 后端：只服务 shell/static 静态文件 + 薄壳契约 mock API。
// 不接触生产容器/数据；场景通过 /__mock/scenario 切换。
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..', '..');
const staticDir = path.join(repoRoot, 'shell', 'static');

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

const state = {
  scenario: 'default',
  lastMessageBody: null,
  lastCodexBody: null,
};

const chats = [
  {
    id: 'c1',
    title: 'hi',
    updated_at: 1766700000,
    messages: [
      { id: 'u1', role: 'user', content: '你好', attachments: [] },
      {
        id: 'a1',
        role: 'assistant',
        content: '这是回复正文。',
        reasoning: { summary: '先核对需求，再组织回答。', duration_ms: 20000 },
        tools: [{ name: 'shell', status: 'done', summary: '读取目录' }],
        files: [{
          id: 'f1', name: 'report.pdf', size: 1234, mime: 'application/pdf',
          download_url: '/api/files/f1', source: 'generated',
        }],
        attachments: [{
          id: 'f2', name: 'a.png', size: 99, mime: 'image/png',
          download_url: '/api/files/f2', source: 'upload',
        }],
      },
    ],
  },
  {
    id: 'c2',
    title: '任务清单',
    updated_at: 1766700100,
    messages: [{ id: 'u2', role: 'user', content: '列一下任务', attachments: [] }],
  },
];

const models = [
  {
    id: 'm1', name: 'ChatGPT/GPT-5', display_name: '',
    reasoning_levels: ['low', 'medium', 'high'], default_reasoning_level: 'medium', selected: true,
  },
  {
    id: 'm2', name: 'GPT-4o', display_name: '',
    reasoning_levels: ['low', 'medium'], default_reasoning_level: 'low',
  },
];

const codexTargets = [
  { id: 'local', label: '本地电脑', online: true, configured: true, codex_logged_in: true, machine: 'owu-terminal', detail: '本机 WSL 容器' },
  { id: 'cloud', label: '云电脑', online: false, configured: false, codex_logged_in: false, machine: null, detail: '未部署云电脑节点' },
];

const statusItems = [
  { id: 'webui', name: 'Open WebUI', status: 'ok', message: '服务正常', checked_at: 1766700000 },
  { id: 'terminal', name: 'Open Terminal', status: 'warn', message: '待授权', checked_at: 1766700000, fix: '在终端中完成授权登录' },
  { id: 'codex_login', name: 'Codex 登录', status: 'error', message: '令牌已过期', checked_at: 1766700000, impact: '无法调用 Codex CLI', fix: '重新运行 Codex 登录', verify: '登录成功后该项变绿' },
  { id: 'remote_entry', name: '远程入口', status: 'disabled', message: '未启用', checked_at: 1766700000 },
];

function json(res, data, status = 200) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(data));
}

function readBody(req) {
  return new Promise((resolve) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      try { resolve(raw ? JSON.parse(raw) : {}); }
      catch { resolve({}); }
    });
  });
}

function serveStatic(req, res, pathname) {
  let name = pathname.replace('/assets/', '');
  if (pathname === '/') name = 'index.html';
  const filePath = path.join(staticDir, name);
  if (!filePath.startsWith(staticDir)) {
    res.writeHead(403); res.end(); return;
  }
  fs.readFile(filePath, (err, data) => {
    if (err) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream' });
    res.end(data);
  });
}

function quotaPayload() {
  if (state.scenario === 'quota-down') {
    return { ok: false, error: '额度暂不可用', primary: null, secondary: null };
  }
  return {
    ok: true,
    source: 'codex_auth',
    owner_label: '本机 Codex 登录的 ChatGPT 账号',
    fetched_at: 1766700000,
    plan_type: 'plus',
    primary: { used_percent: 63, remaining_percent: 37, window_seconds: 18000, reset_at: 1766700000, reset_after_seconds: 3600 },
    secondary: { used_percent: 43, remaining_percent: 57, window_seconds: 604800, reset_at: 1766700000, reset_after_seconds: 3600 },
  };
}

function sseStream(res, events) {
  res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-store' });
  let i = 0;
  const next = () => {
    if (i >= events.length) { res.end(); return; }
    const ev = events[i++];
    if (ev.comment) res.write(`: ${ev.comment}\n\n`);
    else res.write(`data: ${JSON.stringify(ev)}\n\n`);
    setTimeout(next, 60);
  };
  next();
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const p = url.pathname;

  // 静态文件
  if (req.method === 'GET' && (p === '/' || p.startsWith('/assets/'))) {
    serveStatic(req, res, p);
    return;
  }

  // mock 控制面
  if (p === '/__mock/scenario') {
    if (req.method === 'POST') {
      const body = await readBody(req);
      state.scenario = body.scenario || 'default';
      json(res, { ok: true, scenario: state.scenario });
    } else {
      json(res, { scenario: state.scenario });
    }
    return;
  }
  if (p === '/__mock/last-body') {
    json(res, { body: state.lastMessageBody, codex: state.lastCodexBody });
    return;
  }

  // 认证
  if (p === '/api/register' || p === '/api/login') {
    const body = await readBody(req);
    res.writeHead(201, { 'Content-Type': 'application/json; charset=utf-8', 'Set-Cookie': 'mock_session=1; Path=/; SameSite=Lax' });
    res.end(JSON.stringify({ username: body.username || 'tester' }));
    return;
  }
  if (p === '/api/logout') {
    res.writeHead(200, { 'Content-Type': 'application/json', 'Set-Cookie': 'mock_session=; Path=/; Max-Age=0' });
    res.end(JSON.stringify({ ok: true }));
    return;
  }
  if (p === '/api/me') {
    const authed = (req.headers.cookie || '').includes('mock_session=1');
    if (!authed) { json(res, { error: '未登录' }, 401); return; }
    json(res, { username: 'tester' });
    return;
  }

  // 会话
  if (p === '/api/chats' && req.method === 'GET') { json(res, { chats }); return; }
  if (p === '/api/chats' && req.method === 'POST') {
    json(res, { chat: { id: 'c3', title: '新对话' } }, 201);
    return;
  }
  const msgMatch = p.match(/^\/api\/chats\/([^/]+)\/messages\/([^/]+)$/);
  if (msgMatch) {
    const [, chatId, messageId] = msgMatch;
    const chat = chats.find((c) => c.id === chatId);
    const msg = chat && chat.messages.find((m) => m.id === messageId);
    if (req.method === 'POST') {
      const body = await readBody(req);
      if (!body.content || !String(body.content).trim()) {
        json(res, { error: '消息内容不能为空' }, 400);
        return;
      }
      if (!msg) {
        json(res, { error: '消息不存在或无权访问' }, 404);
        return;
      }
      msg.content = String(body.content);
      json(res, { ok: true });
      return;
    }
    if (req.method === 'DELETE') {
      if (!chat || !msg) {
        json(res, { error: '消息不存在或无权访问' }, 404);
        return;
      }
      chat.messages = chat.messages.filter((m) => m.id !== messageId);
      json(res, { ok: true });
      return;
    }
  }

  const chatMatch = p.match(/^\/api\/chats\/([^/]+)(\/status|\/messages|\/stop)?$/);
  if (chatMatch) {
    const id = chatMatch[1];
    const suffix = chatMatch[2];
    if (suffix === '/status') { json(res, { state: 'idle', saved: true }); return; }
    if (suffix === '/stop') { json(res, { ok: true, stopped: true }); return; }
    if (suffix === '/messages') {
      state.lastMessageBody = await readBody(req);
      sseStream(res, [
        { type: 'start', chat_id: id, user_message_id: 'u', assistant_message_id: 'a' },
        { type: 'reasoning', delta: 'mock 思考片段' },
        { type: 'tool', name: 'shell', status: 'done', summary: '执行命令' },
        { type: 'content', delta: '流式回复第一部分。' },
        { comment: 'keepalive' },
        { type: 'content', delta: '第二部分。' },
        { type: 'file', file: { id: 'f9', name: 'out.txt', size: 32, mime: 'text/plain', download_url: '/api/files/f9', source: 'generated' } },
        { type: 'done' },
      ]);
      return;
    }
    const chat = chats.find((c) => c.id === id) || chats[0];
    json(res, { chat: { ...chat, messages: chat.messages.map((m) => ({ ...m })) } });
    return;
  }

  if (p === '/api/models') { json(res, { default_model: 'm1', models }); return; }

  if (p === '/api/quota') {
    if (state.scenario === 'quota-denied') { json(res, { error: '无权读取额度' }, 403); return; }
    json(res, quotaPayload());
    return;
  }

  // Codex
  if (p === '/api/codex/targets') { json(res, { default_target: 'local', targets: codexTargets }); return; }
  if (p === '/api/codex/sessions' && req.method === 'GET') {
    json(res, { sessions: [{ id: 'cs1', title: '历史 Codex 会话', target: 'local', workdir: '/home/user/proj', status: 'done', updated_at: 1766700000 }] });
    return;
  }
  if (p === '/api/codex/sessions' && req.method === 'POST') {
    state.lastCodexBody = await readBody(req);
    json(res, { session: { id: 'cs2', title: '新 Codex 会话', target: state.lastCodexBody.target, workdir: state.lastCodexBody.workdir, status: 'running' } }, 201);
    return;
  }
  const codexMatch = p.match(/^\/api\/codex\/sessions\/([^/]+)(\/stop)?$/);
  if (codexMatch) {
    if (codexMatch[2] === '/stop') { json(res, { ok: true }); return; }
    json(res, {
      session: {
        id: codexMatch[1], target: 'local', workdir: '/home/user/proj', status: 'done',
        events: ['任务已结束'], output: 'Codex 输出：完成任务。', diff: '+ 新增一行',
        files: [{ id: 'cf1', name: 'diff.txt', size: 12, mime: 'text/plain', download_url: '/api/files/cf1', source: 'generated' }],
      },
    });
    return;
  }

  // 状态自检
  if (p === '/api/status' && req.method === 'GET') {
    json(res, { overall: 'warn', summary: '1 项需要处理', checked_at: 1766700000, refresh_seconds: 30, items: statusItems });
    return;
  }
  if (p === '/api/status/check' && req.method === 'POST') {
    json(res, { overall: 'ok', summary: '重新检测完成', checked_at: 1766700100, refresh_seconds: 30, items: statusItems });
    return;
  }
  if (p === '/api/status/report') {
    res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8', 'Content-Disposition': 'attachment; filename=diagnostics.txt' });
    res.end('脱敏诊断报告 mock');
    return;
  }
  const logMatch = p.match(/^\/api\/status\/logs\/([^/]+)$/);
  if (logMatch) {
    json(res, { component: logMatch[1], lines: [`${logMatch[1]}: 最近日志一条`, `${logMatch[1]}: 最近日志两条`] });
    return;
  }

  if (p === '/api/files' && req.method === 'POST') {
    json(res, { file: { id: 'f9', name: 'upload.bin', size: 64, mime: 'application/octet-stream', download_url: '/api/files/f9', source: 'upload' } }, 201);
    return;
  }

  res.writeHead(404, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify({ error: `mock 未实现 ${p}` }));
});

export function startMockServer() {
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, base: `http://127.0.0.1:${addr.port}` });
    });
  });
}

export function stopMockServer() {
  return new Promise((resolve) => server.close(() => resolve()));
}
