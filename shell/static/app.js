const $ = (id) => document.getElementById(id);
const authView = $("auth-view");
const appView = $("app-view");
const userBox = $("user-box");
let busy = false;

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

function showAuth(message = "") {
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

async function loadChats() {
  $("chats-error").textContent = "";
  try {
    const data = await api("/api/chats");
    const chats = Array.isArray(data.chats) ? data.chats : [];
    const list = $("chat-list");
    list.replaceChildren();
    for (const chat of chats) {
      const item = document.createElement("li");
      const title = document.createElement("div");
      title.className = "chat-title";
      title.textContent = chat.title || "未命名对话";
      const meta = document.createElement("div");
      meta.className = "chat-meta";
      meta.textContent = formatTime(chat.updated_at || chat.created_at);
      item.append(title, meta);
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
$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST" });
  } catch {
    // 即使请求失败也回到登录页
  }
  $("auth-form").reset();
  showAuth();
});

async function boot() {
  try {
    const data = await api("/api/me");
    await enterApp(data.username);
  } catch (error) {
    showAuth(error.status === 401 ? "" : error.message);
  }
}

boot();