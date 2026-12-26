/* OwuMobile 薄壳前端。只依赖 /assets/app.js 与 /assets/style.css，无外部资源。
 * 路由：#chat=<id> / #codex / #status / #settings；无 hash 默认会话列表。
 */
"use strict";

const $ = (id) => document.getElementById(id);

const authView = $("auth-view");
const appView = $("app-view");
const topBar = $("top-bar");
const mainNav = $("main-nav");
const listView = $("list-view");
const chatView = $("chat-view");
const codexView = $("codex-view");
const statusView = $("status-view");
const settingsView = $("settings-view");

const LEVEL_LABELS = {
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "较高",
  max: "最高",
  ultra: "极致",
  persistent: "持久",
};

let busy = false;
let currentUser = null;
let currentChatId = null;
let detailSeq = 0;
let detailAbort = null;

let models = [];
let selectedModelId = null;
let selectedReasoning = null;
let pendingAttachments = [];

let generating = false;
let streamAbort = null;
let streamNodes = null;

let quotaData = null;
let codexTargets = [];
let selectedTargetId = null;
let codexSessions = [];
let lastCodexSessionId = null;
let statusTimer = null;

/* ---------- 基础工具 ---------- */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    // 非 JSON 响应按状态码处理
  }
  if (!response.ok) {
    const error = new Error((data && data.error) || `请求失败（${response.status}）`);
    error.status = response.status;
    throw error;
  }
  return data || {};
}

function formatTime(value) {
  if (!value) return "";
  let date;
  if (typeof value === "number") {
    date = new Date(value < 1e12 ? value * 1000 : value);
  } else {
    date = new Date(value);
  }
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("zh-CN", { hour12: false });
}

function humanSize(bytes) {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[i]}`;
}

function levelLabel(level) {
  return LEVEL_LABELS[level] || level || "默认";
}

function modelDisplayName(model) {
  const raw = model.display_name || model.name || model.id || "未命名模型";
  return String(raw).replace(/^ChatGPT\//, "");
}

function decodeHashComponent(raw) {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

/* ---------- 登录 / 登出 ---------- */

function showAuth(message = "") {
  cancelDetail();
  if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  appView.hidden = true;
  topBar.hidden = true;
  mainNav.hidden = true;
  authView.hidden = false;
  $("chats-error").textContent = "";
  $("auth-error").textContent = message;
}

function showApp(username) {
  currentUser = username;
  authView.hidden = true;
  appView.hidden = false;
  topBar.hidden = false;
  mainNav.hidden = false;
  $("current-user").textContent = username;
}

async function submitAuth(action) {
  if (busy) return;
  busy = true;
  $("auth-error").textContent = "";
  const username = $("username").value.trim();
  const password = $("password").value;
  try {
    const data = await api(`/api/${action}`, {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    $("password").value = "";
    await enterApp(data.username);
  } catch (error) {
    $("auth-error").textContent = error.message;
  } finally {
    busy = false;
  }
}

async function logout() {
  try {
    await api("/api/logout", { method: "POST" });
  } catch {
    // 即使请求失败也回到登录页
  }
  $("auth-form").reset();
  showAuth();
}

/* ---------- 路由 ---------- */

function parseHash() {
  const h = location.hash || "";
  if (h.startsWith("#chat=")) {
    return { route: "chat", chatId: decodeHashComponent(h.slice("#chat=".length)) };
  }
  if (h === "#codex") return { route: "codex" };
  if (h === "#status") return { route: "status" };
  if (h === "#settings") return { route: "settings" };
  return { route: "list" };
}

function showView(name) {
  listView.hidden = name !== "list";
  chatView.hidden = name !== "chat";
  codexView.hidden = name !== "codex";
  statusView.hidden = name !== "status";
  settingsView.hidden = name !== "settings";
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.route === name);
  });
}

function showList() {
  cancelDetail();
  showView("list");
}

async function route() {
  if (!authView.hidden) return;
  const parsed = parseHash();
  if (parsed.route === "chat") {
    if (parsed.chatId) {
      await openChat(parsed.chatId);
    } else {
      showList();
    }
    return;
  }
  showView(parsed.route);
  if (parsed.route === "codex") await loadCodex();
  if (parsed.route === "status") await loadStatus();
}

function navigate(hash) {
  if (location.hash === hash) {
    route();
  } else {
    location.hash = hash;
  }
}

/* ---------- 会话列表 ---------- */

function cancelDetail() {
  detailSeq += 1;
  if (detailAbort) {
    detailAbort.abort();
    detailAbort = null;
  }
  currentChatId = null;
}

async function loadChats() {
  $("chats-error").textContent = "";
  try {
    const data = await api("/api/chats");
    const chats = Array.isArray(data.chats) ? data.chats : [];
    const list = $("chat-list");
    list.replaceChildren();
    for (const chat of chats) {
      const item = el("li");
      const button = el("button");
      button.type = "button";
      button.className = "chat-item";
      const title = el("div", "chat-title", chat.title || "未命名对话");
      const meta = el("div", "chat-meta", formatTime(chat.updated_at || chat.created_at));
      button.append(title, meta);
      button.addEventListener("click", () => {
        const target = `#chat=${encodeURIComponent(chat.id)}`;
        if (location.hash === target) {
          openChat(chat.id);
        } else {
          location.hash = target;
        }
      });
      item.append(button);
      list.append(item);
    }
    $("empty").hidden = chats.length !== 0;
  } catch (error) {
    if (error.status === 401) {
      showAuth();
      return;
    }
    $("chats-error").textContent = error.message;
  }
}

async function createChat() {
  try {
    const body = selectedModelId ? { model: selectedModelId } : {};
    const data = await api("/api/chats", { method: "POST", body: JSON.stringify(body) });
    const chat = data.chat || {};
    if (chat.id) {
      await loadChats();
      navigate(`#chat=${encodeURIComponent(chat.id)}`);
    }
  } catch (error) {
    if (error.status === 401) showAuth();
    else $("chats-error").textContent = error.message;
  }
}

/* ---------- 会话详情 ---------- */

function roleLabel(role) {
  if (role === "user") return "我";
  if (role === "assistant") return "助手";
  if (role === "system") return "系统";
  if (role === "tool") return "工具";
  return role || "消息";
}

function buildReasoningBlock(reasoning) {
  const block = el("div", "reasoning");
  const summary = reasoning && typeof reasoning.summary === "string" ? reasoning.summary : "";
  if (!summary) return null;
  const toggle = el("button", "reasoning-toggle");
  const dur = reasoning && typeof reasoning.duration_ms === "number" ? reasoning.duration_ms : null;
  const label = dur !== null ? `思考了 ${Math.round(dur / 1000)}s` : "思考过程";
  const labelNode = el("span", null, label);
  const arrow = el("span", null, "▸");
  toggle.append(labelNode, arrow);
  const body = el("div", "reasoning-body");
  body.textContent = summary;
  body.hidden = true;
  toggle.addEventListener("click", () => {
    body.hidden = !body.hidden;
    arrow.textContent = body.hidden ? "▸" : "▾";
  });
  block.append(toggle, body);
  block._labelNode = labelNode;
  block._body = body;
  block._arrow = arrow;
  return block;
}

function buildTools(tools) {
  const wrap = el("div", "tool-list");
  for (const tool of Array.isArray(tools) ? tools : []) {
    const row = el("div", "tool-item");
    const status = el("span", `tool-status ${tool.status || ""}`, tool.status || "");
    const summary = el("span", "tool-summary", tool.summary || tool.name || "工具");
    row.append(status, summary);
    wrap.append(row);
  }
  return wrap;
}

function fileBadge(source) {
  if (source === "upload") return "上传附件";
  if (source === "generated") return "生成文件";
  return "文件";
}

function buildFileCard(file) {
  const card = el("button", "file-card");
  card.type = "button";
  const icon = el("div", "file-icon", (file.mime || file.name || "?").slice(0, 4));
  const meta = el("div", "file-meta");
  const name = el("div", "file-name", file.name || "未命名文件");
  const sub = el("div", "file-sub", [humanSize(file.size), file.mime].filter(Boolean).join(" · "));
  meta.append(name, sub);
  const badge = el("span", "file-badge", fileBadge(file.source));
  card.append(icon, meta, badge);
  const url = file.download_url || (file.id ? `/api/files/${encodeURIComponent(file.id)}` : "");
  if (url) {
    card.addEventListener("click", () => {
      window.open(url, "_blank", "noopener");
    });
  } else {
    card.disabled = true;
  }
  return card;
}

function buildFileCards(message) {
  const wrap = el("div", "file-cards");
  const files = Array.isArray(message.files) ? message.files : [];
  const attachments = Array.isArray(message.attachments) ? message.attachments : [];
  for (const file of [...files, ...attachments]) {
    wrap.append(buildFileCard(file));
  }
  return wrap;
}

async function copyText(text) {
  if (!text) return false;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function startEdit(message, item, body) {
  if (item.querySelector(".edit-row")) return;
  const row = el("div", "edit-row");
  const textarea = el("textarea");
  textarea.value = message.content || "";
  const bar = el("div", "actions");
  const saveBtn = el("button", "primary", "保存");
  const cancelBtn = el("button", null, "取消");
  bar.append(saveBtn, cancelBtn);
  row.append(textarea, bar);
  body.replaceWith(row);
  let saving = false;

  cancelBtn.addEventListener("click", () => row.replaceWith(body));

  saveBtn.addEventListener("click", async () => {
    const content = textarea.value.trim();
    if (!content) {
      $("chat-detail-error").textContent = "消息内容不能为空";
      return;
    }
    if (saving) return;
    saving = true;
    saveBtn.disabled = true;
    try {
      await api(`/api/chats/${encodeURIComponent(currentChatId)}/messages/${encodeURIComponent(message.id)}`, {
        method: "POST",
        body: JSON.stringify({ content }),
      });
      await openChat(currentChatId);
    } catch (error) {
      saving = false;
      saveBtn.disabled = false;
      if (error.status === 401) {
        showAuth();
        return;
      }
      $("chat-detail-error").textContent = error.message;
    }
  });
  textarea.focus();
}

function startDelete(message, item) {
  if (item.querySelector(".edit-row")) return;
  const actions = item.querySelector(".message-actions");
  const row = el("div", "edit-row");
  const tip = el("span", null, "确认删除这条消息？");
  const yesBtn = el("button", "primary", "删除");
  const noBtn = el("button", null, "取消");
  row.append(tip, yesBtn, noBtn);
  actions.replaceWith(row);
  let deleting = false;

  noBtn.addEventListener("click", () => openChat(currentChatId));
  yesBtn.addEventListener("click", async () => {
    if (deleting) return;
    deleting = true;
    yesBtn.disabled = true;
    try {
      await api(`/api/chats/${encodeURIComponent(currentChatId)}/messages/${encodeURIComponent(message.id)}`, {
        method: "DELETE",
      });
      await openChat(currentChatId);
    } catch (error) {
      deleting = false;
      yesBtn.disabled = false;
      if (error.status === 401) {
        showAuth();
        return;
      }
      $("chat-detail-error").textContent = error.message;
    }
  });
}

function buildActions(message, item, body) {
  const actions = el("div", "message-actions");
  const copyBtn = el("button", null, "复制");
  copyBtn.addEventListener("click", async () => {
    const ok = await copyText(message.content || "");
    copyBtn.textContent = ok ? "已复制" : "复制失败";
    setTimeout(() => { copyBtn.textContent = "复制"; }, 1500);
  });
  actions.append(copyBtn);

  const regenBtn = el("button", null, "重新生成");
  regenBtn.addEventListener("click", () => {
    $("chat-detail-error").textContent = "重新生成待后端接口支持";
  });
  actions.append(regenBtn);

  if (message.role === "user" && message.id) {
    const editBtn = el("button", null, "编辑");
    editBtn.addEventListener("click", () => startEdit(message, item, body));
    actions.append(editBtn);
  }
  if (message.id) {
    const delBtn = el("button", null, "删除");
    delBtn.addEventListener("click", () => startDelete(message, item));
    actions.append(delBtn);
  }
  return actions;
}

function buildMessage(message) {
  const item = el("li", `message role-${message.role || "message"}`);
  item.append(el("div", "message-role", roleLabel(message.role)));

  const reasoning = buildReasoningBlock(message.reasoning);
  if (reasoning) item.append(reasoning);

  const tools = buildTools(message.tools);
  if (tools.children.length) item.append(tools);

  const body = el("div", "message-body", message.content || "");
  item.append(body);

  const files = buildFileCards(message);
  if (files.children.length) item.append(files);

  if (message.role === "assistant" || message.role === "user") {
    item.append(buildActions(message, item, body));
  }
  return item;
}

function renderMessages(messages) {
  const list = $("message-list");
  list.replaceChildren();
  for (const message of messages) list.append(buildMessage(message));
  $("chat-empty").hidden = messages.length !== 0;
}

async function openChat(chatId) {
  cancelDetail();
  currentChatId = chatId;
  const seq = detailSeq;
  const controller = new AbortController();
  detailAbort = controller;

  showView("chat");
  $("chat-detail-error").textContent = "";
  $("chat-status-note").hidden = true;
  $("chat-empty").hidden = true;
  $("message-list").replaceChildren();
  $("chat-view-title").textContent = "对话";
  $("chat-loading").hidden = false;

  try {
    const data = await api(`/api/chats/${encodeURIComponent(chatId)}`, {
      signal: controller.signal,
    });
    if (seq !== detailSeq || currentChatId !== chatId) return;
    const chat = data.chat || {};
    $("chat-view-title").textContent = chat.title || "未命名对话";
    renderMessages(Array.isArray(chat.messages) ? chat.messages : []);
    $("composer").hidden = false;
  } catch (error) {
    if (seq !== detailSeq || controller.signal.aborted || error.name === "AbortError") return;
    if (error.status === 401) {
      showAuth();
      return;
    }
    $("chat-detail-error").textContent = error.message;
  } finally {
    if (seq === detailSeq) {
      $("chat-loading").hidden = true;
      if (detailAbort === controller) detailAbort = null;
    }
  }

  // 断线/刷新恢复：先查状态，未知只提示，不自动重发。
  try {
    const status = await api(`/api/chats/${encodeURIComponent(chatId)}/status`, {
      signal: controller.signal,
    });
    if (seq !== detailSeq || currentChatId !== chatId) return;
    const note = $("chat-status-note");
    if (status.state === "generating") {
      note.textContent = "上次生成尚未结束，已保留当前内容；可直接发送新消息，不会自动重发。";
      note.hidden = false;
    } else if (status.state === "unknown") {
      note.textContent = "会话状态未知；如内容缺失，请刷新或稍后再查看。";
      note.hidden = false;
    }
  } catch {
    // 状态查询失败不打断阅读
  }
}

/* ---------- 模型与思考强度（OWU-002 / 003） ---------- */

function renderModelSelect() {
  const select = $("model-select");
  select.replaceChildren();
  if (!models.length) {
    const opt = el("option", null, "暂无可用模型");
    select.append(opt);
    select.disabled = true;
    return;
  }
  select.disabled = false;
  for (const model of models) {
    const opt = el("option", null, modelDisplayName(model));
    opt.value = model.id;
    if (model.id === selectedModelId) opt.selected = true;
    select.append(opt);
  }
}

function renderReasoningSelect(levels, level) {
  const select = $("reasoning-select");
  const row = $("reasoning-row-label");
  select.replaceChildren();
  if (!levels.length) {
    const opt = el("option", null, "该模型不支持");
    select.append(opt);
    select.disabled = true;
    row.hidden = false;
    return;
  }
  select.disabled = false;
  row.hidden = false;
  for (const item of levels) {
    const opt = el("option", null, levelLabel(item));
    opt.value = item;
    if (item === level) opt.selected = true;
    select.append(opt);
  }
}

function applyModelSelection(modelId) {
  const model = models.find((m) => m.id === modelId) || null;
  selectedModelId = model ? model.id : (models[0] ? models[0].id : null);
  const levels = model && Array.isArray(model.reasoning_levels) ? model.reasoning_levels : [];
  let remembered = null;
  try {
    remembered = localStorage.getItem(`owu.reasoning.${selectedModelId}`);
  } catch {
    remembered = null;
  }
  let level = null;
  if (remembered && levels.includes(remembered)) level = remembered;
  else if (model && model.default_reasoning_level && levels.includes(model.default_reasoning_level)) {
    level = model.default_reasoning_level;
  } else if (levels.length) level = levels[0];
  selectedReasoning = level;
  if (selectedModelId && level) {
    try { localStorage.setItem(`owu.reasoning.${selectedModelId}`, level); } catch { /* 忽略 */ }
  }
  renderModelSelect();
  renderReasoningSelect(levels, level);
}

async function loadModels() {
  try {
    const data = await api("/api/models");
    models = Array.isArray(data.models) ? data.models : [];
    const rememberedModel = (() => {
      try { return localStorage.getItem("owu.model"); } catch { return null; }
    })();
    const preferred =
      models.find((m) => m.id === rememberedModel) ||
      models.find((m) => m.selected) ||
      models.find((m) => m.id === data.default_model) ||
      models[0];
    applyModelSelection(preferred ? preferred.id : null);
  } catch {
    models = [];
    applyModelSelection(null);
  }
}

function onModelChange() {
  const select = $("model-select");
  applyModelSelection(select.value);
  try { localStorage.setItem("owu.model", selectedModelId || ""); } catch { /* 忽略 */ }
}

function onReasoningChange() {
  selectedReasoning = $("reasoning-select").value;
  try { localStorage.setItem(`owu.reasoning.${selectedModelId}`, selectedReasoning || ""); } catch { /* 忽略 */ }
}

/* ---------- 发送与流式渲染（OWU-006 / 007） ---------- */

function updateStopButton() {
  $("stop-gen").hidden = !generating;
  $("send").disabled = generating;
}

function appendUserMessage(content, attachmentIds) {
  const message = { role: "user", content, attachments: pendingAttachments.map((a) => ({ ...a })) };
  $("message-list").append(buildMessage(message));
  $("chat-empty").hidden = true;
  return message;
}

function createAssistantNode() {
  const item = el("li", "message role-assistant");
  item.append(el("div", "message-role", "助手"));
  const body = el("div", "message-body");
  item.append(body);
  const files = el("div", "file-cards");
  item.append(files);
  $("message-list").append(item);
  const nodes = { item, body, reasoning: null, reasoningBody: null, reasoningLabel: null, reasoningArrow: null, toolsEl: el("div", "tool-list"), files };
  item.insertBefore(nodes.toolsEl, body);
  return nodes;
}

function ensureReasoningNode(nodes) {
  if (nodes.reasoning) return;
  const block = el("div", "reasoning");
  const toggle = el("button", "reasoning-toggle");
  const label = el("span", null, "思考过程");
  const arrow = el("span", null, "▸");
  toggle.append(label, arrow);
  const body = el("div", "reasoning-body");
  body.hidden = true;
  toggle.addEventListener("click", () => {
    body.hidden = !body.hidden;
    arrow.textContent = body.hidden ? "▸" : "▾";
  });
  block.append(toggle, body);
  nodes.item.insertBefore(block, nodes.toolsEl);
  nodes.reasoning = block;
  nodes.reasoningBody = body;
  nodes.reasoningLabel = label;
  nodes.reasoningArrow = arrow;
}

function handleStreamEvent(ev) {
  if (!ev || typeof ev !== "object") return;
  switch (ev.type) {
    case "start":
      streamNodes = createAssistantNode();
      break;
    case "content":
      if (streamNodes && typeof ev.delta === "string") {
        streamNodes.body.textContent += ev.delta;
      }
      break;
    case "reasoning":
      if (streamNodes && typeof ev.delta === "string") {
        ensureReasoningNode(streamNodes);
        streamNodes.reasoningBody.textContent += ev.delta;
      }
      break;
    case "tool": {
      if (!streamNodes) break;
      const row = el("div", `tool-item`);
      const status = el("span", `tool-status ${ev.status || ""}`, ev.status || "");
      const summary = el("span", "tool-summary", ev.summary || ev.name || "工具");
      row.append(status, summary);
      streamNodes.toolsEl.append(row);
      break;
    }
    case "file":
      if (streamNodes && ev.file) streamNodes.files.append(buildFileCard(ev.file));
      break;
    case "done":
      generating = false;
      updateStopButton();
      break;
    case "error":
      generating = false;
      updateStopButton();
      $("chat-detail-error").textContent = ev.message || "生成失败";
      break;
    default:
      break;
  }
}

async function readSSE(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of chunk.split("\n")) {
        if (!line || line.startsWith(":")) continue;
        if (line.startsWith("data: ")) {
          try {
            onEvent(JSON.parse(line.slice(6)));
          } catch {
            // 忽略无法解析的事件行
          }
        }
      }
    }
  }
}

async function sendMessage() {
  const input = $("message-input");
  const content = input.value.trim();
  if (!content || generating || !currentChatId) return;

  appendUserMessage(content);
  const attachmentIds = pendingAttachments.map((a) => a.id);
  input.value = "";
  pendingAttachments = [];
  renderChips();

  generating = true;
  updateStopButton();
  $("chat-detail-error").textContent = "";
  const controller = new AbortController();
  streamAbort = controller;

  const body = {
    content,
    model: selectedModelId,
    reasoning_level: selectedReasoning,
    attachment_ids: attachmentIds,
  };

  let response;
  try {
    response = await fetch(`/api/chats/${encodeURIComponent(currentChatId)}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (error) {
    generating = false;
    updateStopButton();
    $("chat-detail-error").textContent = error.name === "AbortError" ? "已停止" : "网络错误，消息未发出";
    return;
  }

  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const data = await response.json();
      if (data && data.error) message = data.error;
    } catch { /* 非 JSON */ }
    generating = false;
    updateStopButton();
    $("chat-detail-error").textContent = message;
    return;
  }

  try {
    await readSSE(response, handleStreamEvent);
  } catch (error) {
    if (error.name !== "AbortError") {
      $("chat-detail-error").textContent = "连接中断，未收到完整回复";
    }
  } finally {
    generating = false;
    updateStopButton();
    streamAbort = null;
    await loadChats();
  }
}

async function stopGeneration() {
  if (!generating || !currentChatId) return;
  try {
    await api(`/api/chats/${encodeURIComponent(currentChatId)}/stop`, { method: "POST" });
  } catch {
    // 停止请求失败也在前端断开读取
  }
  if (streamAbort) streamAbort.abort();
  generating = false;
  updateStopButton();
}

/* ---------- 附件上传（OWU-007） ---------- */

function renderChips() {
  const wrap = $("attachment-chips");
  wrap.replaceChildren();
  for (const file of pendingAttachments) {
    const chip = el("span", "chip");
    const label = el("span", null, `${file.name} · ${humanSize(file.size)}`);
    const remove = el("button", null, "×");
    remove.type = "button";
    remove.addEventListener("click", () => {
      pendingAttachments = pendingAttachments.filter((f) => f.id !== file.id);
      renderChips();
    });
    chip.append(label, remove);
    wrap.append(chip);
  }
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []);
  for (const file of files) {
    try {
      const form = new FormData();
      form.append("file", file);
      const data = await api("/api/files", { method: "POST", body: form, headers: {} });
      const uploaded = data.file || {};
      pendingAttachments.push({
        id: uploaded.id,
        name: uploaded.name || file.name,
        size: typeof uploaded.size === "number" ? uploaded.size : file.size,
        mime: uploaded.mime || file.type,
        source: "upload",
      });
    } catch (error) {
      $("chat-detail-error").textContent = `附件 ${file.name} 上传失败：${error.message}`;
    }
  }
  renderChips();
}

/* ---------- 额度双横条（OWU-008） ---------- */

function quotaWindowLabel(seconds) {
  if (seconds === 18000) return "5h";
  if (seconds === 604800) return "7d";
  if (typeof seconds === "number" && Number.isFinite(seconds)) {
    if (seconds >= 86400) return `${Math.round(seconds / 86400)}d`;
    return `${Math.round(seconds / 3600)}h`;
  }
  return "--";
}

function renderQuotaUnavailable() {
  quotaData = null;
  $("quota-primary-label").textContent = "5h --";
  $("quota-secondary-label").textContent = "7d --";
  $("quota-primary-fill").style.width = "0";
  $("quota-secondary-fill").style.width = "0";
  $("quota-detail").hidden = true;
}

function renderQuota(data) {
  quotaData = data;
  const primary = data.primary || null;
  const secondary = data.secondary || null;
  const paint = (trackId, labelId, fillId, window) => {
    const fill = $(fillId);
    const label = $(labelId);
    if (!window || typeof window.remaining_percent !== "number") {
      label.textContent = `${quotaWindowLabel(window && window.window_seconds)} --`;
      fill.style.width = "0";
      return;
    }
    const percent = Math.max(0, Math.min(100, window.remaining_percent));
    label.textContent = `${quotaWindowLabel(window.window_seconds)} ${percent}%`;
    fill.style.width = `${percent}%`;
  };
  paint("quota-primary", "quota-primary-label", "quota-primary-fill", primary);
  paint("quota-secondary", "quota-secondary-label", "quota-secondary-fill", secondary);
  $("quota-detail").hidden = false;
}

async function loadQuota() {
  try {
    const data = await api("/api/quota");
    if (!data || data.ok === false) {
      renderQuotaUnavailable();
      return;
    }
    renderQuota(data);
  } catch (error) {
    // 403（非机主）与其他失败一致：显示 --，不弹窗、不泄露额度
    renderQuotaUnavailable();
  }
}

function openQuotaPop() {
  const body = $("quota-pop-body");
  body.replaceChildren();
  if (!quotaData) {
    body.append(el("p", "muted", "额度当前不可用。"));
  } else {
    const dl = el("dl");
    const owner = quotaData.owner_label || "本机 Codex 登录的 ChatGPT 账号";
    dl.append(el("dt", null, "归属"));
    dl.append(el("dd", null, owner));
    const rows = [
      ["5 小时", quotaData.primary],
      ["7 天", quotaData.secondary],
    ];
    for (const [name, window] of rows) {
      if (!window) continue;
      dl.append(el("dt", null, name));
      dl.append(el("dd", null, `剩余 ${window.remaining_percent}%，已用 ${window.used_percent}%`));
      if (window.reset_at) dl.append(el("dd", null, `重置时间：${formatTime(window.reset_at)}`));
    }
    if (quotaData.fetched_at) dl.append(el("dt", null, "数据更新时间"));
    if (quotaData.fetched_at) dl.append(el("dd", null, formatTime(quotaData.fetched_at)));
    body.append(dl);
  }
  $("quota-pop").hidden = false;
}

function closeQuotaPop() {
  $("quota-pop").hidden = true;
}

/* ---------- Codex 页面（OWU-010 / 011） ---------- */

function targetAvailable(target) {
  if (!target) return false;
  if (target.online === false) return false;
  if (target.configured === false) return false;
  if (target.codex_logged_in === false) return false;
  return true;
}

function renderTargets() {
  const wrap = $("codex-targets");
  wrap.replaceChildren();
  if (!codexTargets.length) {
    wrap.append(el("p", "muted", "暂无可选目标"));
    return;
  }
  for (const target of codexTargets) {
    const btn = el("button", "target-item");
    btn.type = "button";
    if (target.id === selectedTargetId) btn.classList.add("selected");
    const available = targetAvailable(target);

    const main = el("div", "target-main");
    const label = el("div", "target-label", target.label || target.id);
    const detail = el("div", "target-detail", target.machine || target.detail || "");
    main.append(label, detail);

    const badges = el("div", "target-badges");
    badges.append(el("span", `badge ${target.online === false ? "offline" : "online"}`, target.online === false ? "离线" : "在线"));
    badges.append(el("span", `badge ${target.codex_logged_in === false ? "offline" : "logged-in"}`, target.codex_logged_in === false ? "未登录" : "已登录"));
    if (target.configured === false) badges.append(el("span", "badge offline", "未配置"));

    btn.append(main, badges);
    btn.addEventListener("click", () => {
      selectedTargetId = target.id;
      renderTargets();
      updateTargetNote();
    });
    wrap.append(btn);
  }
}

function updateTargetNote() {
  const note = $("codex-target-note");
  const target = codexTargets.find((t) => t.id === selectedTargetId);
  if (!target) {
    note.hidden = true;
    return;
  }
  if (target.configured === false) {
    note.textContent = `${target.label || target.id} 尚未部署或未配置，创建会话已禁用。`;
    note.hidden = false;
  } else if (target.online === false) {
    note.textContent = `${target.label || target.id} 当前离线，创建会话已禁用。`;
    note.hidden = false;
  } else if (target.codex_logged_in === false) {
    note.textContent = `${target.label || target.id} 尚未完成 Codex 登录，创建会话已禁用。`;
    note.hidden = false;
  } else {
    note.hidden = true;
  }
  $("codex-create").disabled = !targetAvailable(target);
}

async function loadTargets() {
  try {
    const data = await api("/api/codex/targets");
    codexTargets = Array.isArray(data.targets) ? data.targets : [];
    if (!codexTargets.find((t) => t.id === selectedTargetId)) {
      const preferred = codexTargets.find((t) => t.id === data.default_target) || codexTargets[0];
      selectedTargetId = preferred ? preferred.id : null;
    }
    renderTargets();
    updateTargetNote();
  } catch (error) {
    codexTargets = [];
    renderTargets();
    $("codex-error").textContent = error.message;
  }
}

function renderCodexSessions() {
  const wrap = $("codex-session-list");
  wrap.replaceChildren();
  if (!codexSessions.length) {
    wrap.append(el("li", "muted", "还没有 Codex 会话"));
    return;
  }
  for (const session of codexSessions) {
    const item = el("li");
    const btn = el("button", "chat-item");
    const title = el("div", "chat-title", session.title || `会话 ${session.id}`);
    const meta = el("div", "chat-meta", `${session.target || ""} · ${session.status || ""} · ${formatTime(session.updated_at)}`);
    btn.append(title, meta);
    btn.addEventListener("click", () => loadCodexSession(session.id));
    item.append(btn);
    wrap.append(item);
  }
}

async function loadCodexSessions() {
  try {
    const data = await api(`/api/codex/sessions?target=${encodeURIComponent(selectedTargetId || "")}`);
    codexSessions = Array.isArray(data.sessions) ? data.sessions : [];
    renderCodexSessions();
  } catch (error) {
    // 列表失败不阻塞创建
    if (error.status !== 401) $("codex-error").textContent = error.message;
  }
}

async function createCodexSession() {
  const target = codexTargets.find((t) => t.id === selectedTargetId);
  if (!targetAvailable(target)) {
    updateTargetNote();
    return;
  }
  const workdir = $("codex-workdir").value.trim();
  const prompt = $("codex-prompt").value.trim();
  if (!prompt) {
    $("codex-error").textContent = "请填写任务描述";
    return;
  }
  try {
    const data = await api("/api/codex/sessions", {
      method: "POST",
      body: JSON.stringify({ target: target.id, workdir, prompt }),
    });
    const session = data.session || {};
    $("codex-prompt").value = "";
    await loadCodexSessions();
    if (session.id) await loadCodexSession(session.id);
  } catch (error) {
    $("codex-error").textContent = error.message;
  }
}

async function loadCodexSession(sessionId) {
  lastCodexSessionId = sessionId;
  try {
    const data = await api(`/api/codex/sessions/${encodeURIComponent(sessionId)}`);
    const session = data.session || {};
    $("codex-session-detail").hidden = false;
    $("codex-session-title").textContent = session.title || `会话 ${sessionId}`;
    $("codex-session-meta").textContent =
      `目标：${session.target || "-"}　状态：${session.status || "-"}　目录：${session.workdir || "-"}`;
    const events = $("codex-session-events");
    events.replaceChildren();
    for (const ev of Array.isArray(session.events) ? session.events : []) {
      events.append(el("div", "codex-event", typeof ev === "string" ? ev : JSON.stringify(ev)));
    }
    const output = $("codex-session-output");
    output.textContent = session.output || "";
    output.hidden = !session.output;
    const diff = $("codex-session-diff");
    diff.textContent = session.diff || "";
    diff.hidden = !session.diff;
    const files = $("codex-session-files");
    files.replaceChildren();
    for (const file of Array.isArray(session.files) ? session.files : []) {
      files.append(buildFileCard(file));
    }
    $("codex-stop").disabled = session.status !== "running";
  } catch (error) {
    $("codex-error").textContent = error.message;
  }
}

async function stopCodexSession() {
  if (!lastCodexSessionId) return;
  try {
    await api(`/api/codex/sessions/${encodeURIComponent(lastCodexSessionId)}/stop`, { method: "POST" });
  } catch (error) {
    $("codex-error").textContent = error.message;
  }
}

async function loadCodex() {
  $("codex-error").textContent = "";
  await loadTargets();
  await loadCodexSessions();
}

/* ---------- 状态自检（OWU-014） ---------- */

const STATUS_CLASS = { ok: "ok", warn: "warn", error: "error", disabled: "disabled" };

function renderStatus(data) {
  const items = Array.isArray(data.items) ? data.items : [];
  $("status-summary").textContent = data.summary || "";
  const refreshSeconds = typeof data.refresh_seconds === "number" ? data.refresh_seconds : 30;
  $("status-auto-note").textContent = `每 ${refreshSeconds}s 自动刷新，无需重启服务`;

  const wrap = $("status-items");
  wrap.replaceChildren();
  for (const item of items) {
    const row = el("div", "status-item");
    const head = el("button", "status-row");
    head.type = "button";
    const light = el("span", `status-light ${STATUS_CLASS[item.status] || "disabled"}`);
    const main = el("div", "status-main");
    main.append(el("div", "status-name", item.name || item.id));
    main.append(el("div", "status-message", item.message || ""));
    const time = el("span", "status-time", formatTime(item.checked_at));
    head.append(light, main, time);

    const detail = el("div", "status-detail");
    detail.hidden = true;

    if (item.impact) detail.append(el("div", null, `影响：${item.impact}`));
    if (item.fix) detail.append(el("div", null, `怎么修：${item.fix}`));
    if (item.verify) detail.append(el("div", null, `验证：${item.verify}`));
    if (item.details && typeof item.details === "object") {
      detail.append(el("div", "muted", `详细信息：${JSON.stringify(item.details)}`));
    }
    const logs = el("pre", "status-logs");
    logs.hidden = true;
    detail.append(logs);

    head.addEventListener("click", async () => {
      detail.hidden = !detail.hidden;
      if (!detail.hidden && logs.textContent === "") {
        try {
          const logData = await api(`/api/status/logs/${encodeURIComponent(item.id)}?lines=200`);
          logs.textContent = (Array.isArray(logData.lines) ? logData.lines : []).join("\n");
          logs.hidden = !logs.textContent;
        } catch {
          logs.textContent = "日志暂不可用";
          logs.hidden = false;
        }
      }
    });

    row.append(head, detail);
    wrap.append(row);
  }

  if (statusTimer) clearInterval(statusTimer);
  statusTimer = setInterval(() => loadStatus(true), refreshSeconds * 1000);
}

async function loadStatus(auto = false) {
  if (!authView.hidden && !auto) return;
  try {
    const data = await api("/api/status");
    renderStatus(data);
    $("status-error").textContent = "";
  } catch (error) {
    if (error.status === 401) {
      showAuth();
      return;
    }
    $("status-error").textContent = error.message;
  }
}

async function refreshStatus() {
  try {
    const data = await api("/api/status/check", { method: "POST" });
    renderStatus(data);
  } catch (error) {
    $("status-error").textContent = error.message;
  }
}

function downloadReport() {
  window.location.href = "/api/status/report";
}

/* ---------- 初始化与事件绑定 ---------- */

async function enterApp(username) {
  showApp(username);
  await Promise.all([loadChats(), loadModels(), loadQuota()]);
  await route();
}

function bindEvents() {
  $("auth-form").addEventListener("submit", (event) => {
    event.preventDefault();
    submitAuth("login");
  });
  $("register-btn").addEventListener("click", () => submitAuth("register"));
  $("refresh").addEventListener("click", loadChats);
  $("new-chat").addEventListener("click", createChat);
  $("back-to-list").addEventListener("click", () => {
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    showList();
  });
  $("logout").addEventListener("click", logout);
  $("nav-home").addEventListener("click", () => navigate("#"));

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const routeName = btn.dataset.route;
      if (routeName === "list") navigate("#");
      else navigate(`#${routeName}`);
    });
  });

  $("model-select").addEventListener("change", onModelChange);
  $("reasoning-select").addEventListener("change", onReasoningChange);
  $("send").addEventListener("click", sendMessage);
  $("message-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });
  $("upload-btn").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", () => {
    uploadFiles($("file-input").files);
    $("file-input").value = "";
  });
  $("stop-gen").addEventListener("click", stopGeneration);

  $("quota-detail").addEventListener("click", openQuotaPop);
  $("quota-pop-close").addEventListener("click", closeQuotaPop);
  $("quota-pop").addEventListener("click", (event) => {
    if (event.target === $("quota-pop")) closeQuotaPop();
  });

  $("codex-create").addEventListener("click", createCodexSession);
  $("codex-stop").addEventListener("click", stopCodexSession);

  $("status-refresh").addEventListener("click", refreshStatus);
  $("status-report").addEventListener("click", downloadReport);

  document.querySelectorAll("#settings-list button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const action = btn.dataset.setting;
      if (action === "chats") navigate("#");
      if (action === "model") {
        const first = document.querySelector("#chat-list .chat-item");
        if (first) first.click();
        else createChat();
      }
      if (action === "quota") openQuotaPop();
      if (action === "logout") logout();
    });
  });

  window.addEventListener("hashchange", () => {
    if (!authView.hidden) return;
    route();
  });
}

async function boot() {
  bindEvents();
  try {
    const data = await api("/api/me");
    await enterApp(data.username);
  } catch (error) {
    showAuth(error.status === 401 ? "" : error.message);
  }
}

boot();
