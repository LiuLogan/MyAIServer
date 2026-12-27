"""Self-contained administrator page for the LocalGPT mobile gateway.

Runs under the gateway CSP in ``pages.py``.  The page verifies the pinned
administrator credential ONCE when it is entered; the gateway then opens a
short-lived administrator-only session and the three peer-level tabs (issue an
invite, list unused invites, list ordinary users) call session-authenticated
endpoints without prompting again.  Until that one verification succeeds the
page only renders the gate, and an expired, revoked or failed session falls
back to the gate.  No ordinary login session is accepted as authorization.
"""

from __future__ import annotations

from .pages import _SHARED_JS, _render

_PAGE_CSS = """
<style>
#gatePanel{margin-top:8px;}
.topbar{display:flex;justify-content:space-between;align-items:center;gap:8px;margin:0 0 12px;}
.topbar button{width:auto;margin-top:0;padding:6px 10px;font-size:13px;}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 16px;}
.tab-btn{flex:1 1 30%;min-width:88px;padding:10px 6px;margin-top:0;font-size:14px;
  background:#eef1f5;color:#1f2329;}
.tab-btn.active{background:#2563eb;color:#fff;}
.panel{margin-top:4px;}
#codeBox{margin-top:12px;padding:12px;border:1px solid #d0d5dd;border-radius:8px;background:#f8fafc;}
#codeInput{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:15px;}
#activeBox,#usersBox,#historyBox{margin-top:16px;padding-top:12px;border-top:1px solid #e5e7eb;}
#activeTable,#historyTable,#usersTable{width:100%;border-collapse:collapse;font-size:12.5px;}
#activeTable th,#activeTable td,#historyTable th,#historyTable td,#usersTable th,#usersTable td{padding:6px 4px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top;word-break:break-word;}
#activeTable th,#historyTable th,#usersTable th{color:#667085;font-weight:600;white-space:nowrap;}
.actions{display:flex;gap:8px;flex-wrap:wrap;}
.actions button{width:auto;flex:1 1 auto;}
.permUser{border:1px solid #e5e7eb;border-radius:8px;padding:10px;margin-top:10px;}
.permUser h3{font-size:14px;margin:0 0 4px;}
.permModels{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0;}
.permModels label{display:flex;align-items:center;gap:4px;font-size:12.5px;background:#f4f6f8;border-radius:6px;padding:4px 6px;cursor:pointer;}
.permModels input{width:auto;margin:0;padding:0;}
[hidden]{display:none !important;}
</style>
"""

_BODY = """
<h1>设备邀请码</h1>
<p>仅用于普通账号。进入管理页需用已固定绑定的手机管理员凭据验证一次；验证通过后 30 分钟内在页内操作无需重复验证。</p>

<section id="gatePanel">
  <p class="muted">尚未验证。点击下方按钮完成一次管理员凭据验证后，即可使用“生成邀请码 / 未使用邀请码 / 查看用户”。验证过期、退出管理或验证失效后需重新验证。</p>
  <div class="actions">
    <button id="enterBtn" onclick="doEnter()">验证并进入管理页</button>
  </div>
</section>

<section id="console" hidden>
  <div class="topbar">
    <span class="muted" id="sessionInfo">已验证（页内操作无需重复验证）</span>
    <button class="secondary" id="logoutBtn" onclick="doExit()">退出管理</button>
  </div>
  <nav class="tabs" role="tablist" aria-label="管理员功能">
    <button type="button" id="tab-issue" class="tab-btn active" role="tab" aria-controls="panel-issue" onclick="switchTab('issue')">生成邀请码</button>
    <button type="button" id="tab-active" class="tab-btn" role="tab" aria-controls="panel-active" onclick="switchTab('active')">未使用邀请码</button>
    <button type="button" id="tab-users" class="tab-btn" role="tab" aria-controls="panel-users" onclick="switchTab('users')">查看用户</button>
    <button type="button" id="tab-models" class="tab-btn" role="tab" aria-controls="panel-models" onclick="switchTab('models')">用户模型权限</button>
  </nav>

  <section id="panel-issue" class="panel" role="tabpanel" aria-labelledby="tab-issue">
    <p class="muted">通用一次性邀请码：不绑定邮箱；新用户在前台自行指定用户名和密码，凭邀请码注册并登录；已有普通账号也可用账号密码配合邀请码登录。10 分钟内有效，新码替代旧码，使用一次即作废。</p>
    <label class="muted" for="remark">备注（给谁用，可选）</label>
    <input id="remark" type="text" maxlength="64" autocomplete="off" spellcheck="false" placeholder="例如：张三">
    <div class="actions">
      <button onclick="doIssue()">生成邀请码</button>
    </div>
    <div id="codeBox" hidden>
      <p class="muted" style="margin:0 0 6px;">通用一次性邀请码：10 分钟内有效，新码会替代旧码，使用一次即作废。</p>
      <input id="codeInput" readonly>
      <button class="secondary" onclick="doCopy()">复制邀请码</button>
      <p class="muted" style="margin:8px 0 0;">请由机主手工转发；禁止截图、群发或自动发送。</p>
    </div>
  </section>

  <section id="panel-active" class="panel" role="tabpanel" aria-labelledby="tab-active" hidden>
    <h2 style="font-size:16px;margin:0 0 8px;">未使用邀请码</h2>
    <p class="muted">仅显示当前未使用且未过期的邀请码。邀请码原文仅在生成时显示一次，如需重发请重新生成，新码会替代旧码。</p>
    <div class="actions">
      <button class="secondary" onclick="doRefresh()">刷新未使用邀请码</button>
    </div>
    <div id="activeBox">
      <table id="activeTable">
        <thead><tr><th>备注</th><th>生成时间</th><th>有效期至</th><th>剩余时间</th><th>状态</th></tr></thead>
        <tbody id="activeBody"></tbody>
      </table>
    </div>
  </section>

  <section id="panel-users" class="panel" role="tabpanel" aria-labelledby="tab-users" hidden>
    <h2 style="font-size:16px;margin:0 0 8px;">普通用户列表</h2>
    <p class="muted">通过本页邀请码注册的普通用户，显示用户名与你发码时填写的备注。</p>
    <div class="actions">
      <button class="secondary" onclick="doRefresh()">刷新用户列表</button>
    </div>
    <div id="usersBox">
      <table id="usersTable">
        <thead><tr><th>用户名</th><th>备注</th><th>注册时间</th></tr></thead>
        <tbody id="usersBody"></tbody>
      </table>
    </div>
    <div id="historyBox">
      <h2 style="font-size:16px;margin:0 0 8px;">最近发码与使用记录</h2>
      <p class="muted" style="margin:0 0 8px;">备注由你填写；使用账号显示实际使用该邀请码的用户名（或旧原生邮箱）。</p>
      <table id="historyTable">
        <thead><tr><th>备注</th><th>使用账号</th><th>状态</th><th>生成时间</th></tr></thead>
        <tbody id="historyBody"></tbody>
      </table>
    </div>
  </section>

  <section id="panel-models" class="panel" role="tabpanel" aria-labelledby="tab-models" hidden>
    <h2 style="font-size:16px;margin:0 0 8px;">用户模型权限（仅前端不可选）</h2>
    <p class="muted">默认全开：未设置的用户可使用全部模型。为某用户勾选允许的模型并点保存后，该用户前端只能看到并选择这些模型；全部取消勾选=该用户无可用模型（保存时会再确认）。刷新页面后保持。注意：本轮只做前端不可选，未授权模型的直接调用拦截属下一步。</p>
    <div class="actions">
      <button class="secondary" onclick="doRefresh()">刷新用户与模型列表</button>
    </div>
    <div id="modelsBox"></div>
  </section>
</section>
<div id="msg"></div>
"""

_SCRIPT = r"""
var TABS={issue:'panel-issue',active:'panel-active',users:'panel-users',models:'panel-models'};
var state={authenticated:false,busy:false,sessionTimer:null};
function clearMsg(){var el=document.getElementById('msg');if(el){el.textContent='';}}
function msg(text){var el=document.getElementById('msg');if(el){el.textContent=text;}}
function fmtTime(ts){
  if(!ts){return '—';}
  try{return new Date(ts*1000).toLocaleString();}catch(e){return String(ts);}
}
function fmtRemaining(expiresAt){
  if(!expiresAt){return '—';}
  var left=expiresAt*1000-Date.now();
  if(left<=0){return '已过期';}
  var totalMin=Math.floor(left/60000);
  var h=Math.floor(totalMin/60), m=totalMin%60;
  if(h>0){return h+' 小时 '+m+' 分';}
  return m+' 分钟';
}
function statusLabel(status){
  return ({active:'未使用',used:'已使用',replaced:'已被新码替代',expired:'已过期'}[status]||status||'—');
}
function switchTab(name){
  Object.keys(TABS).forEach(function(key){
    var panel=document.getElementById(TABS[key]);
    var btn=document.getElementById('tab-'+key);
    if(panel){panel.hidden=(key!==name);}
    if(btn){btn.classList.toggle('active',key===name);}
  });
}
function renderActive(list){
  var box=document.getElementById('activeBox');
  var body=document.getElementById('activeBody');
  body.textContent='';
  var active=[];
  if(Array.isArray(list)){
    list.forEach(function(item){
      if(item&&item.status==='active'){active.push(item);}
    });
  }
  if(active.length){
    active.forEach(function(item){
      var tr=document.createElement('tr');
      var cells=[
        (item.remark||'（未备注）'),
        fmtTime(item.created_at),
        fmtTime(item.expires_at),
        fmtRemaining(item.expires_at),
        statusLabel(item.status)
      ];
      cells.forEach(function(text){
        var td=document.createElement('td');
        td.textContent=text;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }else{
    var tr=document.createElement('tr');
    var td=document.createElement('td');
    td.colSpan=5;
    td.textContent='暂无未使用邀请码';
    tr.appendChild(td);
    body.appendChild(tr);
  }
  box.hidden=false;
}
function renderHistory(list){
  var box=document.getElementById('historyBox');
  var body=document.getElementById('historyBody');
  body.textContent='';
  if(Array.isArray(list)&&list.length){
    list.forEach(function(item){
      var tr=document.createElement('tr');
      var cells=[
        (item.remark||'（未备注）'),
        (item.used_account||'—'),
        statusLabel(item.status),
        fmtTime(item.used_at||item.created_at)
      ];
      cells.forEach(function(text){
        var td=document.createElement('td');
        td.textContent=text;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }else{
    var tr=document.createElement('tr');
    var td=document.createElement('td');
    td.colSpan=4;
    td.textContent='暂无记录';
    tr.appendChild(td);
    body.appendChild(tr);
  }
  box.hidden=false;
}
function mkBtn(text,cls,handler){
  var b=document.createElement('button');
  b.type='button';
  b.textContent=text;
  if(cls){b.className=cls;}
  b.addEventListener('click',handler);
  return b;
}
function setAllChecks(block,checked){
  var items=block.querySelectorAll('.perm-cb');
  for(var i=0;i<items.length;i++){items[i].checked=checked;}
}
function collectModels(block){
  var out=[];
  var items=block.querySelectorAll('.perm-cb');
  for(var i=0;i<items.length;i++){if(items[i].checked){out.push(items[i].value);}}
  return out;
}
function renderModels(data){
  var box=document.getElementById('modelsBox');
  if(!box){return;}
  var users=(data&&Array.isArray(data.users))?data.users:[];
  var catalog=(data&&Array.isArray(data.models))?data.models:[];
  var perms=(data&&data.model_permissions&&typeof data.model_permissions==='object')?data.model_permissions:{};
  box.textContent='';
  if(!users.length){
    var p=document.createElement('p');
    p.className='muted';
    p.textContent='暂无注册用户';
    box.appendChild(p);
    box.hidden=false;
    return;
  }
  users.forEach(function(u){
    var name=u.username||'';
    var perm=perms[name]||{mode:'all',models:catalog.map(function(m){return m.id;})};
    var allowed={};
    (Array.isArray(perm.models)?perm.models:[]).forEach(function(id){allowed[id]=true;});
    var block=document.createElement('div');
    block.className='permUser';
    var h=document.createElement('h3');
    h.textContent=name+(u.remark?'（'+u.remark+'）':'');
    block.appendChild(h);
    var tag=document.createElement('p');
    tag.className='muted';
    tag.style.margin='0 0 4px';
    if(perm.mode==='restricted'){
      var n=(perm.models&&perm.models.length)?perm.models.length:0;
      tag.textContent=(n===0)?'已限制：无可用模型':('已限制：'+n+' / '+catalog.length+' 个模型');
    }else{
      tag.textContent='默认全开：可使用全部模型';
    }
    block.appendChild(tag);
    var grid=document.createElement('div');
    grid.className='permModels';
    catalog.forEach(function(m){
      var lab=document.createElement('label');
      var cb=document.createElement('input');
      cb.type='checkbox';
      cb.className='perm-cb';
      cb.value=m.id;
      cb.checked=(perm.mode==='all')?true:!!allowed[m.id];
      var span=document.createElement('span');
      span.textContent=m.name||m.id;
      lab.appendChild(cb);
      lab.appendChild(span);
      grid.appendChild(lab);
    });
    block.appendChild(grid);
    var acts=document.createElement('div');
    acts.className='actions';
    acts.appendChild(mkBtn('全选','secondary',function(){setAllChecks(block,true);}));
    acts.appendChild(mkBtn('清空','secondary',function(){setAllChecks(block,false);}));
    acts.appendChild(mkBtn('保存','',function(){saveUserModels(name,block);}));
    acts.appendChild(mkBtn('恢复默认全开','secondary',function(){resetUserModels(name);}));
    block.appendChild(acts);
    box.appendChild(block);
  });
  box.hidden=false;
}
async function saveUserModels(name,block){
  clearMsg();
  var models=collectModels(block);
  if(models.length===0){
    if(!confirm('该用户将没有任何可用模型（前端无模型可选），确定保存？')){return;}
  }
  try{
    var r=await postJSON('/__owu_remote/manage/models',{username:name,mode:'restricted',models:models});
    if(handleAuthError(r)){return;}
    if(r.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(r.status===400){msg('保存失败：请求无效（用户或模型不存在）。');return;}
    if(r.status!==200){msg('保存失败，请重试。');return;}
    applyData(r.json);
    if(r.json&&typeof r.json.session_expires_in==='number'){setSessionTimer(r.json.session_expires_in);}
    msg('已保存 '+name+' 的模型权限。');
  }catch(e){
    msg('请求失败，请重试。');
  }
}
async function resetUserModels(name){
  clearMsg();
  try{
    var r=await postJSON('/__owu_remote/manage/models',{username:name,mode:'all'});
    if(handleAuthError(r)){return;}
    if(r.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(r.status!==200){msg('操作失败，请重试。');return;}
    applyData(r.json);
    if(r.json&&typeof r.json.session_expires_in==='number'){setSessionTimer(r.json.session_expires_in);}
    msg('已恢复 '+name+' 为默认全开。');
  }catch(e){
    msg('请求失败，请重试。');
  }
}
function renderUsers(list){
  var box=document.getElementById('usersBox');
  var body=document.getElementById('usersBody');
  body.textContent='';
  if(Array.isArray(list)&&list.length){
    list.forEach(function(item){
      var tr=document.createElement('tr');
      var cells=[
        (item.username||'—'),
        (item.remark||'（未备注）'),
        fmtTime(item.created_at)
      ];
      cells.forEach(function(text){
        var td=document.createElement('td');
        td.textContent=text;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }else{
    var tr=document.createElement('tr');
    var td=document.createElement('td');
    td.colSpan=3;
    td.textContent='暂无注册用户';
    tr.appendChild(td);
    body.appendChild(tr);
  }
  box.hidden=false;
}
function showResult(code){
  var box=document.getElementById('codeBox');
  var input=document.getElementById('codeInput');
  input.value=code;
  box.hidden=false;
  input.focus();
  input.select();
}
function applyData(data){
  var history=(data&&Array.isArray(data.history))?data.history:[];
  var users=(data&&Array.isArray(data.users))?data.users:[];
  renderActive(history);
  renderUsers(users);
  renderHistory(history);
  renderModels(data);
}
function clearData(){
  var box=document.getElementById('codeBox');
  var input=document.getElementById('codeInput');
  if(box){box.hidden=true;}
  if(input){input.value='';}
  ['activeBox','usersBox','historyBox','modelsBox'].forEach(function(id){
    var el=document.getElementById(id);if(el){el.hidden=true;}
  });
  ['activeBody','usersBody','historyBody','modelsBox'].forEach(function(id){
    var el=document.getElementById(id);if(el){el.textContent='';}
  });
}
function setSessionTimer(seconds){
  if(state.sessionTimer){clearTimeout(state.sessionTimer);state.sessionTimer=null;}
  if(typeof seconds!=='number'||seconds<=0){return;}
  state.sessionTimer=setTimeout(function(){
    resetToGate('验证已过期，请重新验证。');
  }, seconds*1000);
}
function resetToGate(text){
  if(state.sessionTimer){clearTimeout(state.sessionTimer);state.sessionTimer=null;}
  state.authenticated=false;
  clearData();
  var consoleEl=document.getElementById('console');
  var gate=document.getElementById('gatePanel');
  if(consoleEl){consoleEl.hidden=true;}
  if(gate){gate.hidden=false;}
  clearMsg();
  if(text){msg(text);}
}
function enterConsole(seconds){
  state.authenticated=true;
  var consoleEl=document.getElementById('console');
  var gate=document.getElementById('gatePanel');
  if(gate){gate.hidden=true;}
  if(consoleEl){consoleEl.hidden=false;}
  setSessionTimer(seconds);
}
function handleAuthError(r){
  if(!r){return false;}
  if(r.status===401){resetToGate('验证已过期或已失效，请重新验证。');return true;}
  if(r.status===403){resetToGate('当前浏览器已登录普通账号，请先退出普通账号或使用无痕窗口后再打开管理页。');return true;}
  return false;
}
async function doEnter(){
  if(state.busy){return;}
  clearMsg();
  state.busy=true;
  var btn=document.getElementById('enterBtn');
  if(btn){btn.disabled=true;}
  try{
    var a=await postJSON('/__owu_remote/manage/options',{});
    if(a.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(a.status===403){msg('当前浏览器已登录普通账号，请先退出普通账号或使用无痕窗口后再打开管理页。');return;}
    if(a.status!==200){msg('管理功能未启用或请求无效。');return;}
    var cred=await navigator.credentials.get({publicKey:prepGet(a.json.options)});
    var v=await postJSON('/__owu_remote/manage/verify',{flow:a.json.flow,
      credential:serializeGet(cred)});
    if(v.status===200){
      applyData(v.json);
      enterConsole(v.json.session_expires_in);
      msg('验证通过，已进入管理页。');
      return;
    }
    if(v.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(v.status===403){msg('当前浏览器已登录普通账号，请先退出普通账号或使用无痕窗口后再打开管理页。');return;}
    msg('验证失败，请重试。');
  }catch(e){
    msg('验证已取消或失败。');
  }finally{
    state.busy=false;
    if(btn){btn.disabled=false;}
  }
}
async function doRefresh(){
  clearMsg();
  try{
    var r=await postJSON('/__owu_remote/manage/data',{});
    if(handleAuthError(r)){return;}
    if(r.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(r.status!==200){msg('刷新失败，请重试。');return;}
    applyData(r.json);
    if(r.json&&typeof r.json.session_expires_in==='number'){setSessionTimer(r.json.session_expires_in);}
    msg('已刷新。');
  }catch(e){
    msg('请求失败，请重试。');
  }
}
async function doIssue(){
  clearMsg();
  var remark=document.getElementById('remark').value.trim();
  var box=document.getElementById('codeBox');
  var input=document.getElementById('codeInput');
  input.value='';
  box.hidden=true;
  try{
    var r=await postJSON('/__owu_remote/manage/issue',{remark:remark});
    if(handleAuthError(r)){return;}
    if(r.status===429){msg('尝试次数过多，请稍后再试。');return;}
    if(r.status!==200){msg('生成失败，请重试。');return;}
    applyData(r.json);
    if(r.json&&r.json.code){
      showResult(r.json.code);
      msg('通用一次性邀请码已生成。');
    }
    if(r.json&&typeof r.json.session_expires_in==='number'){setSessionTimer(r.json.session_expires_in);}
  }catch(e){
    msg('请求失败，请重试。');
  }
}
async function doExit(){
  clearMsg();
  try{
    await postJSON('/__owu_remote/manage/logout',{});
  }catch(e){}
  resetToGate('已退出管理，需重新验证。');
}
async function doCopy(){
  var el=document.getElementById('codeInput');
  if(!el.value){return;}
  try{
    await navigator.clipboard.writeText(el.value);
    msg('已复制邀请码。');
  }catch(e){
    try{
      el.focus(); el.select();
      document.execCommand('copy');
      msg('已复制邀请码。');
    }catch(_){
      msg('请长按输入框手动复制。');
    }
  }
}
async function boot(){
  try{
    var r=await fetch('/__owu_remote/manage/session',{credentials:'same-origin',cache:'no-store'});
    var j=await r.json().catch(function(){return {};});
    if(r.status===200&&j&&j.authenticated){
      var d=await postJSON('/__owu_remote/manage/data',{});
      if(handleAuthError(d)){return;}
      if(d.status===200){
        applyData(d.json);
        enterConsole(j.session_expires_in);
        return;
      }
      resetToGate('');
      return;
    }
    resetToGate('');
    if(r.status===403){
      msg('当前浏览器已登录普通账号，请先退出普通账号或使用无痕窗口后再打开管理页。');
    }
  }catch(e){
    resetToGate('');
  }
}
boot();
"""


def manage_page() -> str:
    """Return the self-contained admin page gated by one verification."""
    html = _render("设备邀请码", _BODY, _SCRIPT)
    return html.replace("</head>", _PAGE_CSS + "</head>", 1)