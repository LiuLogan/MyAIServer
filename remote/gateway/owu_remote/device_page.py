"""Self-contained device login page for LocalGPT (no external dependencies).

The page is designed to run under the gateway CSP in ``pages.py``:
``default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline';
connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self';
frame-ancestors 'none'``.

``next_path`` is accepted only for route-layer compatibility and is deliberately
never rendered or used for redirects; successful login always replaces the
location with the fixed home path ``/``.
"""

# ruff: noqa: E501

_DEVICE_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store, no-cache, must-revalidate, max-age=0">
<meta http-equiv="Pragma" content="no-cache">
<meta http-equiv="Expires" content="0">
<title>LocalGPT</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f3f6fa;
    --glow: rgba(37, 99, 235, .12);
    --card: #ffffff;
    --card-border: rgba(15, 23, 42, .08);
    --text: #111827;
    --muted: #5f6b7a;
    --label: #273244;
    --input-bg: #ffffff;
    --input-border: #cdd6e3;
    --placeholder: #8a96a8;
    --focus: #2563eb;
    --ring: rgba(37, 99, 235, .16);
    --btn-bg: #111827;
    --btn-text: #ffffff;
    --btn-hover: #1f2937;
    --note-bg: #f6f8fc;
    --note-border: #e2e8f2;
    --note-text: #4b5768;
    --err: #b42318;
    --err-bg: #fef3f2;
    --err-border: #fecdca;
    --warn: #92400e;
    --warn-bg: #fffbeb;
    --warn-border: #fde68a;
    --shadow: 0 12px 32px rgba(15, 23, 42, .08);
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0a0e14;
      --glow: rgba(96, 165, 250, .14);
      --card: #131a23;
      --card-border: rgba(255, 255, 255, .08);
      --text: #f3f6fa;
      --muted: #93a1b5;
      --label: #d7e0ec;
      --input-bg: #0e141c;
      --input-border: #2b3747;
      --placeholder: #6d7d92;
      --focus: #7db4ff;
      --ring: rgba(125, 180, 255, .22);
      --btn-bg: #f3f6fa;
      --btn-text: #0a0e14;
      --btn-hover: #ffffff;
      --note-bg: #0f161f;
      --note-border: #233041;
      --note-text: #a7b4c6;
      --err: #ffb4ab;
      --err-bg: #3b1714;
      --err-border: #6f2a24;
      --warn: #fcd34d;
      --warn-bg: #33260d;
      --warn-border: #5c4512;
      --shadow: 0 16px 40px rgba(0, 0, 0, .35);
    }
  }
  * { box-sizing: border-box; }
  html { min-height: 100%; }
  body {
    margin: 0;
    min-height: 100vh;
    min-height: 100svh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px 16px;
    background:
      radial-gradient(640px 320px at 50% -90px, var(--glow), transparent 72%),
      var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI",
      "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    -webkit-font-smoothing: antialiased;
    text-rendering: optimizeLegibility;
  }
  .card {
    width: 100%;
    max-width: 392px;
    padding: 24px 20px 20px;
    border: 1px solid var(--card-border);
    border-radius: 20px;
    background: var(--card);
    box-shadow: var(--shadow);
  }
  .head {
    display: flex;
    align-items: center;
    gap: 11px;
    margin-bottom: 18px;
  }
  .mark {
    width: 38px;
    height: 38px;
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 12px;
    background: linear-gradient(145deg, #2563eb, #1d4ed8);
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
    letter-spacing: -.03em;
    box-shadow: 0 6px 16px rgba(37, 99, 235, .25);
  }
  h1 {
    margin: 0;
    font-size: 20px;
    line-height: 1.2;
    letter-spacing: -.02em;
  }
  .sub {
    margin: 3px 0 0;
    font-size: 12.5px;
    line-height: 1.3;
    color: var(--muted);
  }
  .field { margin-bottom: 12px; }
  label {
    display: block;
    margin-bottom: 6px;
    font-size: 13px;
    line-height: 1.3;
    font-weight: 600;
    color: var(--label);
  }
  .help {
    margin: 5px 0 0;
    font-size: 11.5px;
    line-height: 1.4;
    color: var(--muted);
  }
  input {
    display: block;
    width: 100%;
    height: 44px;
    padding: 0 12px;
    border: 1px solid var(--input-border);
    border-radius: 11px;
    outline: none;
    background: var(--input-bg);
    color: var(--text);
    font: inherit;
    font-size: 16px;
    line-height: 1.3;
    transition: border-color .15s ease, box-shadow .15s ease;
  }
  input::placeholder { color: var(--placeholder); opacity: 1; }
  input:focus {
    border-color: var(--focus);
    box-shadow: 0 0 0 3px var(--ring);
  }
  .invite-note {
    margin: 12px 0 14px;
    padding: 9px 11px;
    border: 1px solid var(--note-border);
    border-radius: 10px;
    background: var(--note-bg);
    color: var(--note-text);
    font-size: 12px;
    line-height: 1.55;
  }
  button {
    display: block;
    width: 100%;
    height: 44px;
    border: 0;
    border-radius: 11px;
    background: var(--btn-bg);
    color: var(--btn-text);
    font: inherit;
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
    transition: background-color .15s ease, transform .1s ease, opacity .15s ease;
  }
  button:hover { background: var(--btn-hover); }
  button:active { transform: translateY(1px); }
  button:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
  button:disabled { opacity: .65; cursor: default; transform: none; }
  button.secondary {
    margin-top: 8px;
    border: 1px solid var(--input-border);
    background: transparent;
    color: var(--text);
  }
  button.secondary:hover { background: var(--note-bg); }
  .step-title {
    margin: 0 0 4px;
    font-size: 16px;
    line-height: 1.3;
  }
  .step[hidden] { display: none; }
  .msg {
    margin: 11px 0 0;
    padding: 9px 11px;
    border: 1px solid var(--err-border);
    border-radius: 10px;
    background: var(--err-bg);
    color: var(--err);
    font-size: 12.5px;
    line-height: 1.45;
  }
  .msg.rate {
    border-color: var(--warn-border);
    background: var(--warn-bg);
    color: var(--warn);
  }
  .msg.network {
    border-color: var(--note-border);
    background: var(--note-bg);
    color: var(--note-text);
  }
  .msg[hidden] { display: none; }
  .tabs {
    display: flex;
    gap: 6px;
    margin: 0 0 14px;
    padding: 4px;
    border: 1px solid var(--note-border);
    border-radius: 12px;
    background: var(--note-bg);
  }
  .tab {
    flex: 1 1 0;
    height: 36px;
    border: 0;
    border-radius: 9px;
    background: transparent;
    color: var(--muted);
    font: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  .tab.active {
    background: var(--card);
    color: var(--text);
    box-shadow: 0 1px 4px rgba(15, 23, 42, .10);
  }
  .tab:hover { color: var(--text); }
  .pane[hidden] { display: none; }
  .cache-note {
    margin: 14px 0 0;
    padding-top: 12px;
    border-top: 1px solid var(--note-border);
    font-size: 11.5px;
    line-height: 1.55;
    color: var(--muted);
  }
  @media (min-width: 480px) {
    .card { padding: 28px 26px 24px; }
    .head { margin-bottom: 20px; }
  }
  @media (prefers-reduced-motion: reduce) {
    * { transition: none !important; }
  }
</style>
</head>
<body>
<main class="card">
  <header class="head">
    <div class="mark" aria-hidden="true">L</div>
    <div>
      <h1>LocalGPT</h1>
      <p class="sub">新设备注册 / 登录</p>
    </div>
  </header>
  <div class="tabs" role="tablist" aria-label="新设备入口">
    <button id="tab-register" class="tab active" type="button" role="tab" aria-selected="true">新用户注册</button>
    <button id="tab-login" class="tab" type="button" role="tab" aria-selected="false">已有账号登录</button>
  </div>
  <form id="register-form" class="pane" method="post" action="/__owu_remote/device/register" novalidate>
    <div class="field">
      <label for="reg-username">用户名</label>
      <input id="reg-username" name="username" type="text" autocomplete="username"
        autocapitalize="none" spellcheck="false" maxlength="32"
        placeholder="例如：张三 或 zhangsan" required>
      <p class="help">用户名自己定，2–32 位，可用中文、字母、数字、下划线、点、短横线；不需要邮箱。</p>
    </div>
    <div class="field">
      <label for="reg-password">设置密码</label>
      <input id="reg-password" name="password" type="password"
        autocomplete="new-password" placeholder="至少 8 位" required>
    </div>
    <div class="field">
      <label for="reg-code">新设备邀请码</label>
      <input id="reg-code" name="code" type="text" autocomplete="off"
        autocapitalize="none" autocorrect="off" spellcheck="false"
        placeholder="输入一次性邀请码" required>
    </div>
    <p class="invite-note">凭管理员发的一次性邀请码注册并登录。邀请码 10 分钟内有效，只能用一次，新码会替代旧码。</p>
    <button id="reg-submit" type="submit">注册并登录</button>
    <p id="reg-msg" class="msg" role="alert" aria-live="assertive" hidden></p>
  </form>
  <form id="login-form" class="pane" method="post" action="/__owu_remote/device/login" novalidate hidden>
    <div id="login-step-credentials" class="step">
      <div class="field">
        <label for="account">用户名或原生邮箱</label>
        <input id="account" name="account" type="text" autocomplete="username"
          autocapitalize="none" spellcheck="false"
          placeholder="用户名，或原生账号邮箱" required>
        <p class="help">已注册用户直接填用户名；旧普通账号可填原生邮箱。</p>
      </div>
      <div class="field">
        <label for="password">密码</label>
        <input id="password" name="password" type="password"
          autocomplete="current-password" placeholder="输入密码" required>
      </div>
      <button id="submit-btn" type="submit">登录</button>
      <p id="msg" class="msg" role="alert" aria-live="assertive" hidden></p>
    </div>
    <div id="login-step-invite" class="step" hidden>
      <h2 class="step-title">新设备验证</h2>
      <p class="invite-note" id="invite-note">当前浏览器还没有这个账号的设备登录信任。请输入管理员提供的新设备邀请码，验证通过后本浏览器会记住该账号的设备信任，下次登录无需再输入邀请码。</p>
      <div class="field">
        <label for="code">新设备邀请码</label>
        <input id="code" name="code" type="text" autocomplete="off"
          autocapitalize="none" autocorrect="off" spellcheck="false"
          placeholder="输入一次性邀请码">
      </div>
      <button id="invite-submit" type="submit">验证并登录</button>
      <button id="invite-back" type="button" class="secondary">返回上一步</button>
      <p id="invite-msg" class="msg" role="alert" aria-live="assertive" hidden></p>
    </div>
  </form>
  <p class="cache-note">同一浏览器会记住设备信任；清理缓存、使用无痕模式或更换浏览器后，任何账号（包括新注册用户）首次登录都需要管理员提供的新设备邀请码。登录成功后请勿使用无痕模式。</p>
</main>
<script>
(function () {
  'use strict';
  var REQUEST_TIMEOUT_MS = 25000;
  var tabRegister = document.getElementById('tab-register');
  var tabLogin = document.getElementById('tab-login');
  var registerForm = document.getElementById('register-form');
  var loginForm = document.getElementById('login-form');
  var regUsername = document.getElementById('reg-username');
  var regPassword = document.getElementById('reg-password');
  var regCode = document.getElementById('reg-code');
  var regSubmit = document.getElementById('reg-submit');
  var regMsg = document.getElementById('reg-msg');
  var account = document.getElementById('account');
  var password = document.getElementById('password');
  var code = document.getElementById('code');
  var submit = document.getElementById('submit-btn');
  var msg = document.getElementById('msg');
  var loginStepCredentials = document.getElementById('login-step-credentials');
  var loginStepInvite = document.getElementById('login-step-invite');
  var inviteSubmit = document.getElementById('invite-submit');
  var inviteBack = document.getElementById('invite-back');
  var inviteMsg = document.getElementById('invite-msg');
  var busy = false;
  var loginStep = 'credentials';
  var pendingAccount = '';
  var pendingPassword = '';

  function showMessage(el, text, kind) {
    el.textContent = text;
    el.className = 'msg' + (kind ? ' ' + kind : '');
    el.hidden = false;
  }

  function clearMessage(el) {
    el.textContent = '';
    el.hidden = true;
  }

  function isTimeoutError(err) {
    return !!err && (err.name === 'AbortError' || err.code === 20);
  }

  function resetLoginFlow() {
    pendingAccount = '';
    pendingPassword = '';
    loginStep = 'credentials';
    loginStepCredentials.hidden = false;
    loginStepInvite.hidden = true;
    clearMessage(inviteMsg);
    code.value = '';
  }

  function selectTab(which) {
    var isReg = which === 'register';
    tabRegister.classList.toggle('active', isReg);
    tabLogin.classList.toggle('active', !isReg);
    tabRegister.setAttribute('aria-selected', isReg ? 'true' : 'false');
    tabLogin.setAttribute('aria-selected', isReg ? 'false' : 'true');
    registerForm.hidden = !isReg;
    loginForm.hidden = isReg;
    clearMessage(regMsg);
    clearMessage(msg);
    resetLoginFlow();
    (isReg ? regUsername : account).focus();
  }

  async function postDevice(path, payload) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS);
    try {
      var response = await fetch(path, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json'
        },
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'manual',
        body: JSON.stringify(payload),
        signal: controller.signal
      });
      var text = await response.text();
      var data = {};
      if (text) {
        try { data = JSON.parse(text); } catch (e) { data = {}; }
      }
      return { status: response.status, data: data };
    } finally {
      clearTimeout(timer);
    }
  }

  function setRegisterBusy(next) {
    busy = next;
    regSubmit.disabled = next;
    regSubmit.textContent = next ? '注册中…' : '注册并登录';
  }

  function setLoginBusy(next) {
    busy = next;
    submit.disabled = next;
    inviteSubmit.disabled = next;
    inviteBack.disabled = next;
    submit.textContent = (next && loginStep === 'credentials') ? '登录中…' : '登录';
    inviteSubmit.textContent = (next && loginStep === 'invite') ? '验证中…' : '验证并登录';
  }

  function showInviteStep() {
    loginStep = 'invite';
    loginStepCredentials.hidden = true;
    loginStepInvite.hidden = false;
    clearMessage(msg);
    clearMessage(inviteMsg);
    code.value = '';
    code.focus();
  }

  function backToCredentials() {
    pendingAccount = '';
    pendingPassword = '';
    loginStep = 'credentials';
    loginStepInvite.hidden = true;
    loginStepCredentials.hidden = false;
    clearMessage(inviteMsg);
    clearMessage(msg);
    code.value = '';
    password.focus();
  }

  async function onRegister(event) {
    event.preventDefault();
    if (busy) return;
    clearMessage(regMsg);
    var usernameValue = regUsername.value.trim();
    var passwordValue = regPassword.value;
    var codeValue = regCode.value.trim();
    if (!usernameValue || !passwordValue || !codeValue) {
      showMessage(regMsg, '请完整填写用户名、密码和新设备邀请码。', 'error');
      if (!usernameValue) regUsername.focus();
      else if (!passwordValue) regPassword.focus();
      else regCode.focus();
      return;
    }
    if (passwordValue.length < 8) {
      showMessage(regMsg, '密码至少 8 位，请重新设置。', 'error');
      regPassword.focus();
      return;
    }
    setRegisterBusy(true);
    try {
      var result = await postDevice('/__owu_remote/device/register', {
        username: usernameValue,
        password: passwordValue,
        code: codeValue
      });
      if (result.status === 200) {
        registerForm.reset();
        location.replace('/');
        return;
      }
      var detail = (result.data && result.data.detail) || '';
      if (result.status === 429) {
        showMessage(regMsg, '尝试次数过多，请稍后再试。', 'rate');
      } else if (result.status === 409 || detail === 'username_taken') {
        showMessage(regMsg, '这个用户名已被使用，请换一个。', 'error');
      } else if (result.status === 422 || detail === 'password_invalid') {
        showMessage(regMsg, '密码不符合要求（至少 8 位，且不要过于简单）。', 'error');
      } else if (result.status === 400 || detail === 'invalid_request') {
        showMessage(regMsg, '用户名格式不符合要求（2–32 位，仅中文、字母、数字、下划线、点、短横线，不含 @ 和空格）。', 'error');
      } else if (result.status === 401 || detail === 'invite_invalid') {
        showMessage(regMsg, '邀请码无效、已过期或已使用，请向管理员重新获取。', 'error');
      } else {
        showMessage(regMsg, '注册服务暂时不可用，请稍后重试。', 'network');
      }
    } catch (err) {
      if (isTimeoutError(err)) {
        showMessage(regMsg, '网络超时，请重试。', 'network');
      } else {
        showMessage(regMsg, '连接失败，请检查网络后重试。', 'network');
      }
    } finally {
      setRegisterBusy(false);
    }
  }

  async function submitInvite() {
    clearMessage(inviteMsg);
    var codeValue = code.value.trim();
    if (!codeValue) {
      showMessage(inviteMsg, '请输入管理员提供的新设备邀请码。', 'error');
      code.focus();
      return;
    }
    if (!pendingAccount || !pendingPassword) {
      resetLoginFlow();
      showMessage(msg, '请重新输入账号和密码。', 'error');
      account.focus();
      return;
    }
    setLoginBusy(true);
    try {
      var result = await postDevice('/__owu_remote/device/login', {
        account: pendingAccount,
        password: pendingPassword,
        code: codeValue
      });
      if (result.status === 200) {
        pendingAccount = '';
        pendingPassword = '';
        loginForm.reset();
        location.replace('/');
        return;
      }
      var detail = (result.data && result.data.detail) || '';
      if (result.status === 401 && detail === 'invite_invalid') {
        showMessage(inviteMsg, '邀请码无效、已过期或已使用，请向管理员重新获取。', 'error');
      } else if (result.status === 403 && detail === 'invite_required') {
        showMessage(inviteMsg, '请输入管理员提供的新设备邀请码。', 'error');
      } else if (result.status === 429) {
        showMessage(inviteMsg, '尝试次数过多，请稍后再试。', 'rate');
      } else if (result.status === 401) {
        showMessage(inviteMsg, '账号或密码校验失败，请返回上一步重新输入后再试。', 'error');
      } else if (result.status === 400) {
        showMessage(inviteMsg, '邀请码格式不符合要求，请检查后重试。', 'error');
      } else {
        showMessage(inviteMsg, '登录服务暂时不可用，请稍后重试。', 'network');
      }
    } catch (err) {
      if (isTimeoutError(err)) {
        showMessage(inviteMsg, '网络超时，请重试。', 'network');
      } else {
        showMessage(inviteMsg, '连接失败，请检查网络后重试。', 'network');
      }
    } finally {
      setLoginBusy(false);
    }
  }

  async function onLogin(event) {
    event.preventDefault();
    if (busy) return;
    if (loginStep === 'invite') {
      await submitInvite();
      return;
    }
    clearMessage(msg);
    var accountValue = account.value.trim();
    var passwordValue = password.value;
    if (!accountValue || !passwordValue) {
      showMessage(msg, '请填写用户名（或原生邮箱）和密码。', 'error');
      if (!accountValue) account.focus();
      else password.focus();
      return;
    }
    pendingAccount = accountValue;
    pendingPassword = passwordValue;
    setLoginBusy(true);
    try {
      var result = await postDevice('/__owu_remote/device/login', {
        account: accountValue,
        password: passwordValue
      });
      if (result.status === 200) {
        pendingAccount = '';
        pendingPassword = '';
        loginForm.reset();
        location.replace('/');
        return;
      }
      var detail = (result.data && result.data.detail) || '';
      if (result.status === 403 && detail === 'invite_required') {
        showInviteStep();
        return;
      }
      if (result.status === 429) {
        showMessage(msg, '尝试次数过多，请稍后再试。', 'rate');
      } else if (result.status === 401) {
        showMessage(msg, '账号或密码不正确，请重试。', 'error');
      } else if (result.status === 400) {
        showMessage(msg, '账号格式不符合要求，请检查后重试。', 'error');
      } else {
        showMessage(msg, '登录服务暂时不可用，请稍后重试。', 'network');
      }
    } catch (err) {
      pendingAccount = '';
      pendingPassword = '';
      if (isTimeoutError(err)) {
        showMessage(msg, '网络超时，请重试。', 'network');
      } else {
        showMessage(msg, '连接失败，请检查网络后重试。', 'network');
      }
    } finally {
      setLoginBusy(false);
    }
  }

  tabRegister.addEventListener('click', function () {
    if (busy) return;
    selectTab('register');
  });
  tabLogin.addEventListener('click', function () {
    if (busy) return;
    selectTab('login');
  });
  inviteBack.addEventListener('click', function () {
    if (busy) return;
    backToCredentials();
  });
  registerForm.addEventListener('submit', onRegister);
  loginForm.addEventListener('submit', onLogin);
})();
</script>
</body>
</html>"""


_SESSION_NOTICE_PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Cache-Control" content="no-store, no-cache, must-revalidate, max-age=0">
<title>当前浏览器已登录普通账号 · LocalGPT</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f3f6fa;
    --card: #ffffff;
    --card-border: rgba(15, 23, 42, .08);
    --text: #111827;
    --muted: #5f6b7a;
    --note-bg: #f6f8fc;
    --note-border: #e2e8f2;
    --note-text: #4b5768;
    --btn-bg: #111827;
    --btn-text: #ffffff;
    --btn-hover: #1f2937;
    --focus: #2563eb;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0a0e14;
      --card: #131a23;
      --card-border: rgba(255, 255, 255, .08);
      --text: #f3f6fa;
      --muted: #93a1b5;
      --note-bg: #0f161f;
      --note-border: #233041;
      --note-text: #a7b4c6;
      --btn-bg: #f3f6fa;
      --btn-text: #0a0e14;
      --btn-hover: #ffffff;
      --focus: #7db4ff;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px 16px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI",
      "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  }
  .card {
    width: 100%;
    max-width: 440px;
    padding: 24px 20px 20px;
    border: 1px solid var(--card-border);
    border-radius: 20px;
    background: var(--card);
    box-shadow: 0 12px 32px rgba(15, 23, 42, .08);
  }
  .mark {
    width: 38px;
    height: 38px;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 12px;
    background: linear-gradient(145deg, #2563eb, #1d4ed8);
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
    margin-bottom: 14px;
  }
  h1 { margin: 0 0 10px; font-size: 20px; line-height: 1.3; }
  p { margin: 0 0 12px; font-size: 13.5px; line-height: 1.65; color: var(--text); }
  .hint {
    padding: 9px 11px;
    border: 1px solid var(--note-border);
    border-radius: 10px;
    background: var(--note-bg);
    color: var(--note-text);
    font-size: 12.5px;
  }
  button {
    display: block;
    width: 100%;
    height: 44px;
    border: 0;
    border-radius: 11px;
    background: var(--btn-bg);
    color: var(--btn-text);
    font: inherit;
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
  }
  button:hover { background: var(--btn-hover); }
  button:disabled { opacity: .65; cursor: default; }
  .msg {
    margin: 11px 0 0;
    padding: 9px 11px;
    border: 1px solid #fecdca;
    border-radius: 10px;
    background: #fef3f2;
    color: #b42318;
    font-size: 12.5px;
    line-height: 1.45;
  }
  .msg[hidden] { display: none; }
  .back { margin: 14px 0 0; font-size: 13px; }
  .back a { color: var(--focus); text-decoration: none; }
  .back a:hover { text-decoration: underline; }
</style>
</head>
<body>
<main class="card">
  <div class="mark" aria-hidden="true">L</div>
  <h1>当前浏览器已登录普通账号</h1>
  <p>当前浏览器已登录普通账号，请点击退出或使用无痕窗口 / 另一浏览器打开管理员页。</p>
  <p class="hint">管理员页需要管理员 Passkey 验证，普通账号登录态不会通过管理员验证。退出普通账号后，本浏览器仍会保留该账号的设备登录信任。</p>
  <button id="logout-btn" type="button">退出当前账号</button>
  <p id="notice-msg" class="msg" role="alert" aria-live="assertive" hidden></p>
  <p class="back"><a href="/">进入 LocalGPT</a></p>
</main>
<script>
(function () {
  'use strict';
  var btn = document.getElementById('logout-btn');
  var msg = document.getElementById('notice-msg');
  function show(text) {
    msg.textContent = text;
    msg.hidden = false;
  }
  btn.addEventListener('click', async function () {
    btn.disabled = true;
    var original = btn.textContent;
    btn.textContent = '退出中…';
    try {
      var response = await fetch('/__owu_remote/logout', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store',
        body: '{}'
      });
      if (response.ok) {
        location.replace('/__owu_remote/manage');
        return;
      }
      show('退出失败，请刷新页面后重试。');
    } catch (err) {
      show('连接失败，请检查网络后重试。');
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  });
})();
</script>
</body>
</html>"""


def device_login_page(next_path: str = "/") -> str:
    """Return the self-contained LocalGPT device login page HTML."""
    # Keep the parameter in the public signature for route compatibility, but
    # never embed it: redirects are always the fixed home path via location.replace('/').
    del next_path
    return _DEVICE_PAGE


def session_notice_page() -> str:
    """HTML notice for an ordinary logged-in browser opening the admin page."""
    return _SESSION_NOTICE_PAGE