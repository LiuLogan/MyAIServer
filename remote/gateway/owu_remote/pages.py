"""Server-rendered HTML pages for the gateway's own ceremony UI.

All pages are self-contained: no external resources, inline script/style only,
Chinese copy. The matching CSP is emitted by the application layer.
"""

from __future__ import annotations

import html
import json
from typing import Any

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)

_SHARED_JS = r"""
function b64urlToBuf(b64url){
  var pad='='.repeat((4-(b64url.length%4))%4);
  var bin=atob(b64url.replace(/-/g,'+').replace(/_/g,'/')+pad);
  var buf=new Uint8Array(bin.length);
  for(var i=0;i<bin.length;i++){buf[i]=bin.charCodeAt(i);}
  return buf.buffer;
}
function bufToB64url(buf){
  var bytes=new Uint8Array(buf); var bin='';
  for(var i=0;i<bytes.length;i++){bin+=String.fromCharCode(bytes[i]);}
  return btoa(bin).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}
function prepGet(options){
  options.challenge=b64urlToBuf(options.challenge);
  if(options.allowCredentials){options.allowCredentials.forEach(function(c){c.id=b64urlToBuf(c.id);});}
  return options;
}
function prepCreate(options){
  options.challenge=b64urlToBuf(options.challenge);
  options.user.id=b64urlToBuf(options.user.id);
  if(options.excludeCredentials){options.excludeCredentials.forEach(function(c){c.id=b64urlToBuf(c.id);});}
  return options;
}
function serializeGet(cred){
  var resp=cred.response;
  var out={id:cred.id,rawId:bufToB64url(cred.rawId),type:cred.type,
    response:{clientDataJSON:bufToB64url(resp.clientDataJSON),
      authenticatorData:bufToB64url(resp.authenticatorData),
      signature:bufToB64url(resp.signature)},
    clientExtensionResults:cred.clientExtensionResults||{},
    authenticatorAttachment:cred.authenticatorAttachment||null};
  if(resp.userHandle){out.response.userHandle=bufToB64url(resp.userHandle);}
  return out;
}
function serializeCreate(cred){
  var resp=cred.response;
  var transports=resp.getTransports?resp.getTransports():[];
  return {id:cred.id,rawId:bufToB64url(cred.rawId),type:cred.type,
    response:{clientDataJSON:bufToB64url(resp.clientDataJSON),
      attestationObject:bufToB64url(resp.attestationObject),transports:transports},
    clientExtensionResults:cred.clientExtensionResults||{},
    authenticatorAttachment:cred.authenticatorAttachment||null};
}
async function postJSON(url,body){
  var r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),credentials:'same-origin'});
  var json=await r.json().catch(function(){return {};});
  return {status:r.status,json:json};
}
function showMsg(text){var el=document.getElementById('msg');if(el){el.textContent=text;}}
"""


def _render(title: str, body: str, script: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  body{{margin:0;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
    background:#f4f5f7;color:#1f2329;display:flex;min-height:100vh;align-items:center;
    justify-content:center;padding:16px;box-sizing:border-box;}}
  .card{{background:#fff;border-radius:12px;box-shadow:0 2px 16px rgba(0,0,0,.08);
    padding:28px;width:100%;max-width:380px;}}
  h1{{font-size:20px;margin:0 0 8px;}}
  p{{font-size:14px;color:#5a6068;line-height:1.6;}}
  button{{width:100%;margin-top:16px;padding:12px;border:0;border-radius:8px;
    background:#2563eb;color:#fff;font-size:15px;cursor:pointer;}}
  button.secondary{{background:#eef1f5;color:#1f2329;}}
  input{{width:100%;margin-top:12px;padding:10px;border:1px solid #d0d5dd;border-radius:8px;
    font-size:14px;box-sizing:border-box;}}
  #msg{{margin-top:12px;font-size:13px;color:#c0392b;min-height:18px;}}
  table{{width:100%;border-collapse:collapse;font-size:13px;margin-top:12px;}}
  th,td{{text-align:left;padding:8px 4px;border-bottom:1px solid #eef1f5;}}
  .muted{{color:#8a919b;font-size:12px;}}
</style>
</head>
<body>
<div class="card">
{body}
</div>
<script>{_SHARED_JS}
{script}
</script>
</body>
</html>"""


def login_page(next_path: str) -> str:
    body = """
<h1>OwuMobile 安全登录</h1>
<p>请使用本机 Passkey（Windows Hello、手机指纹/面容或密码管理器）完成验证。</p>
<button onclick="doLogin()">登录</button>
<div id="msg"></div>
"""
    # A script element is raw text, so HTML entities would corrupt query parameters.
    next_json = json.dumps(next_path).replace("<", "\\u003c")
    script = f"""
async function doLogin(){{
  var next={next_json};
  try{{
    var a=await postJSON('/__owu_remote/auth/options',{{next:next}});
    if(a.status===409){{showMsg('尚未录入 Passkey，请联系管理员生成录入链接。');return;}}
    if(a.status!==200){{showMsg('请求失败，请重试。');return;}}
    var cred=await navigator.credentials.get({{publicKey:prepGet(a.json.options)}});
    var v=await postJSON('/__owu_remote/auth/verify',{{flow:a.json.flow,
      credential:serializeGet(cred),next:next}});
    if(v.status===200){{location.href=v.json.next||'/';}}
    else if(v.status===429){{showMsg('尝试次数过多，请稍后再试。');}}
    else{{showMsg('验证失败，请重试。');}}
  }}catch(e){{showMsg('验证已取消或失败。');}}
}}
"""
    return _render("登录", body, script)


def enroll_page() -> str:
    body = """
<h1>录入新 Passkey</h1>
<p>通过平台认证器生成一个纯浏览器 Passkey，无需安装外部 App。</p>
<label class="muted">备注（可选）</label>
<input id="label" maxlength="64" placeholder="例如：手机 / 笔记本">
<button onclick="doEnroll()">创建 Passkey</button>
<div id="msg"></div>
"""
    script = r"""
const token=new URLSearchParams(location.hash.slice(1)).get('token')||'';
if(location.hash){history.replaceState(null,'',location.pathname);}
async function doEnroll(){
  var label=document.getElementById('label').value.trim();
  try{
    var a=await postJSON('/__owu_remote/enroll/options',{token:token,label:label});
    if(a.status!==200){showMsg('录入链接无效或已过期。');return;}
    var cred=await navigator.credentials.create({publicKey:prepCreate(a.json.options)});
    var v=await postJSON('/__owu_remote/enroll/verify',{flow:a.json.flow,token:token,
      credential:serializeCreate(cred),label:label});
    if(v.status===200){location.href='/__owu_remote/account';}
    else if(v.status===429){showMsg('尝试次数过多，请稍后再试。');}
    else{showMsg('创建失败，请重试。');}
  }catch(e){showMsg('创建已取消或失败。');}
}
"""
    return _render("录入 Passkey", body, script)


def account_page(credentials: list[dict[str, Any]]) -> str:
    rows = []
    for cred in credentials:
        backup = "是" if cred["backed_up"] else "否"
        rows.append(
            "<tr><td>" + html.escape(cred["id_prefix"]) + "</td><td>"
            + html.escape(cred["label"]) + "</td><td>" + backup + "</td></tr>"
        )
    if not rows:
        rows.append('<tr><td colspan="3" class="muted">尚未录入 Passkey</td></tr>')
    body = f"""
<h1>我的 Passkey</h1>
<table>
<tr><th>标识</th><th>备注</th><th>可备份</th></tr>
{''.join(rows)}
</table>
<button onclick="doAdd()">添加 Passkey</button>
<button class="secondary" onclick="doLogout()">登出当前会话</button>
<button class="secondary" onclick="doLogoutAll()">登出全部会话</button>
<div id="msg"></div>
"""
    script = r"""
async function doAdd(){
  var label=prompt('备注（可选）：')||'';
  try{
    var a=await postJSON('/__owu_remote/account/passkey/options',{label:label});
    if(a.status!==200){showMsg('请求失败，请重试。');return;}
    var cred=await navigator.credentials.create({publicKey:prepCreate(a.json.options)});
    var v=await postJSON('/__owu_remote/account/passkey/verify',{flow:a.json.flow,
      credential:serializeCreate(cred),label:label});
    if(v.status===200){location.reload();}
    else if(v.status===429){showMsg('尝试次数过多，请稍后再试。');}
    else{showMsg('添加失败，请重试。');}
  }catch(e){showMsg('创建已取消或失败。');}
}
async function doLogout(){
  var r=await postJSON('/__owu_remote/logout',{});
  if(r.status===200){location.href='/__owu_remote/login';}
}
async function doLogoutAll(){
  var r=await postJSON('/__owu_remote/logout-all',{});
  if(r.status===200){location.href='/__owu_remote/login';}
}
"""
    return _render("账户", body, script)
