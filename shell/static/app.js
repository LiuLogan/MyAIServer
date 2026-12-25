const $ = (id) => document.getElementById(id);
const authView = $("auth-view");
const appView = $("app-view");
const userBox = $("user-box");
const listView = $("list-view");
const chatView = $("chat-view");
let busy = false;
let currentChatId = null;
let detailSeq = 0;
let detailAbort = null;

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

function clearHash() {
  if (location.hash) {
    history.replaceState(null, "", location.pathname + location.search);
  }
}

function parseChatIdFromHash() {
  const prefix = "#chat=";
  if (!location.hash.startsWith(prefix)) return null;
  const raw = location.hash.slice(prefix.length);
  if (!raw) return null;
  try {
    return decodeURIComponent(raw);
  } catch {
    return null;
  }
}

function cancelDetail() {
  detailSeq += 1;
  if (detailAbort) {
    detailAbort.abort();
    detailAbort = null;
  }
  currentChatId = null;
}

function showAuth(message = "") {
  cancelDetail();
  clearHash();
  appView.hidden = true;
  authView.hidden = false;
  userBox.hidden = true;
  $("chats-error").textContent = "";
  $("auth-error").textContent = message;
}

function showApp(username) {
  authView.hidden = true;
  appView.hidden = false;
  userBox.hidden = false;
  $("current-user").textContent = username;
}

function showList() {
  cancelDetail();
  listView.hidden = false;
  chatView.hidden = true;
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

function roleLabel(role) {
  if (role === "user") return "我";
  if (role === "assistant") return "助手";
  if (role === "system") return "系统";
  if (role === "tool") return "工具";
  return role || "消息";
}

function renderChat(chat) {
  const messages = Array.isArray(chat.messages) ? chat.messages : [];
  $("chat-view-title").textContent = chat.title || "未命名对话";
  const list = $("message-list");
  list.replaceChildren();
  for (const message of messages) {
    const item = document.createElement("li");
    item.className = "message";
    const role = document.createElement("div");
    role.className = "message-role";
    role.textContent = roleLabel(message.role);
    const body = document.createElement("div");
    body.className = "message-body";
    body.textContent = message.content || "";
    item.append(role, body);
    list.append(item);
  }
  $("chat-empty").hidden = messages.length !== 0;
}

async function openChat(chatId) {
  cancelDetail();
  currentChatId = chatId;
  const seq = detailSeq;
  const controller = new AbortController();
  detailAbort = controller;

  listView.hidden = true;
  chatView.hidden = false;
  $("chat-detail-error").textContent = "";
  $("chat-empty").hidden = true;
  $("message-list").replaceChildren();
  $("chat-view-title").textContent = "对话";
  $("chat-loading").hidden = false;

  try {
    const data = await api(`/api/chats/${encodeURIComponent(chatId)}`, {
      signal: controller.signal,
    });
    if (seq !== detailSeq || currentChatId !== chatId) return;
    renderChat(data.chat || {});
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
}

async function loadChats() {
  $("chats-error").textContent = "";
  try {
    const data = await api("/api/chats");
    const chats = Array.isArray(data.chats) ? data.chats : [];
    const list = $("chat-list");
    list.replaceChildren();
    for (const chat of chats) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "chat-item";
      const title = document.createElement("div");
      title.className = "chat-title";
      title.textContent = chat.title || "未命名对话";
      const meta = document.createElement("div");
      meta.className = "chat-meta";
      meta.textContent = formatTime(chat.updated_at || chat.created_at);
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

async function enterApp(username) {
  showApp(username);
  await loadChats();
  const chatId = parseChatIdFromHash();
  if (chatId) {
    await openChat(chatId);
  } else {
    showList();
  }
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

$("auth-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitAuth("login");
});
$("register-btn").addEventListener("click", () => submitAuth("register"));
$("refresh").addEventListener("click", loadChats);
$("back-to-list").addEventListener("click", () => {
  clearHash();
  showList();
});
$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST" });
  } catch {
    // 即使请求失败也回到登录页
  }
  $("auth-form").reset();
  showAuth();
});
window.addEventListener("hashchange", () => {
  if (authView.hidden) handleHashChange();
});

function handleHashChange() {
  const chatId = parseChatIdFromHash();
  if (!chatId) {
    showList();
    return;
  }
  openChat(chatId);
}

async function boot() {
  try {
    const data = await api("/api/me");
    await enterApp(data.username);
  } catch (error) {
    showAuth(error.status === 401 ? "" : error.message);
  }
}

boot();