#Requires -Version 7
<#
OwuMobile 远程入口（Tailscale Funnel + 自建 Passkey MFA 网关）Windows 侧入口。
所有实际动作在 WSL 发行版内执行；本脚本本身不写密钥/日志文件、不打印任何密钥或令牌。
enroll 打印的 ENROLL_URL 由 WSL 内 admin CLI 输出到终端（token 在 URL fragment），属预期行为。

用法：
  pwsh -NoProfile -File remote\scripts\remote.ps1 setup        # 安装/更新网关 + Tailscale；输出唯一一次浏览器授权链接
  pwsh -NoProfile -File remote\scripts\remote.ps1 status       # 状态与最终 URL
  pwsh -NoProfile -File remote\scripts\remote.ps1 enroll [-Ttl 600]
  pwsh -NoProfile -File remote\scripts\remote.ps1 list-credentials
  pwsh -NoProfile -File remote\scripts\remote.ps1 delete-credential -CredentialPrefix <prefix>
  pwsh -NoProfile -File remote\scripts\remote.ps1 revoke-sessions
  pwsh -NoProfile -File remote\scripts\remote.ps1 funnel-up
  pwsh -NoProfile -File remote\scripts\remote.ps1 funnel-down
  pwsh -NoProfile -File remote\scripts\remote.ps1 reset [-Purge]
  pwsh -NoProfile -File remote\scripts\remote.ps1 configure -PublicOrigin https://<host>.<tailnet>.ts.net
  pwsh -NoProfile -File remote\scripts\remote.ps1 test
  pwsh -NoProfile -File remote\scripts\remote.ps1 selftest
  pwsh -NoProfile -File remote\scripts\remote.ps1 uninstall [-Purge]

参数：
  -Distro           WSL 发行版名（默认 OwuMobile）
  -Upstream         网关上游 Open WebUI 地址（默认 http://127.0.0.1:18080，仅回环）
  -Port             网关回环监听端口（默认 18443）
  -Hostname         Tailscale 节点名（默认 owu-mobile）
  -PublicOrigin     公网 Origin（configure / setup 时可指定）
  -Purge            reset/uninstall 时一并清空 Passkey 或状态目录
  -CredentialPrefix delete-credential 要删除的 Passkey 前缀
  -Ttl              enroll 令牌有效期（秒，默认 600）
#>
param(
  [ValidateSet('setup','status','enroll','list-credentials','delete-credential','revoke-sessions',
    'funnel-up','funnel-down','reset','configure','test','selftest','uninstall')]
  [string]$Action = 'status',
  [string]$Distro = 'OwuMobile',
  [string]$Upstream = 'http://127.0.0.1:18080',
  [int]$Port = 18443,
  [string]$Hostname = 'owu-mobile',
  [string]$PublicOrigin = '',
  [switch]$Purge,
  [string]$CredentialPrefix = '',
  [int]$Ttl = 600
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$env:WSL_UTF8 = '1'

function Convert-ToWslPath([string]$WinPath) {
  $full = [IO.Path]::GetFullPath($WinPath)
  if ($full -match '^([A-Za-z]):\\(.*)$') {
    $d = $Matches[1].ToLowerInvariant()
    $rest = $Matches[2] -replace '\\', '/'
    return "/mnt/$d/$rest"
  }
  return ($full -replace '\\', '/')
}

function Invoke-Ctl {
  param([string[]]$CtlArgs)
  $script = Join-Path $PSScriptRoot 'remote-ctl.sh'
  $wslScript = Convert-ToWslPath $script
  # stdout/stderr 直接进控制台，不进函数返回值；返回值只带 WSL 侧退出码。
  & wsl.exe -d $Distro -u root -- bash $wslScript @CtlArgs | Out-Host
  return $LASTEXITCODE
}

if ($Port -lt 1 -or $Port -gt 65535) {
  Write-Host "invalid -Port: $Port (1..65535)"
  exit 2
}
if ($Ttl -lt 1) {
  Write-Host "invalid -Ttl: $Ttl (>=1 second)"
  exit 2
}

switch ($Action) {
  'setup' {
    Write-Host "[1/3] 安装/更新 remote 网关（仅回环监听 127.0.0.1:$Port；不改 Open WebUI compose/卷/隔离）..."
    $a = @('install', '--upstream', $Upstream, '--listen', "127.0.0.1:$Port")
    if ($PublicOrigin) { $a += @('--public-origin', $PublicOrigin) }
    $rc = Invoke-Ctl $a
    if ($rc -ne 0) { exit $rc }

    Write-Host "[2/3] 安装 Tailscale（WSL 内；此步不登录、不改变流量路径）..."
    $rc = Invoke-Ctl @('tailscale-install')
    if ($rc -ne 0) { exit $rc }

    Write-Host "[3/3] Tailscale 登录与 Funnel..."
    $rc = Invoke-Ctl @('tailscale-up', '--hostname', $Hostname)
    if ($rc -eq 10) {
      Write-Host ''
      Write-Host '=== 唯一需要机主本人完成的一次浏览器授权 ==='
      Write-Host '1) 打开上面打印的 Tailscale 登录链接并同意（一次性授权链接，不要分享或贴进聊天）。'
      Write-Host '2) 授权完成后回到这里重新运行：pwsh -NoProfile -File remote\scripts\remote.ps1 setup'
      exit 0
    }
    if ($rc -ne 0) { exit $rc }

    $rc = Invoke-Ctl @('funnel-up')
    if ($rc -eq 10 -or $rc -eq 11) {
      Write-Host ''
      Write-Host '=== 需要机主本人完成的一次浏览器批准（启用 Funnel） ==='
      Write-Host '若上面的输出给出了 Tailscale 控制台链接，请在浏览器打开并批准启用 Funnel；然后重新运行：'
      Write-Host '  pwsh -NoProfile -File remote\scripts\remote.ps1 setup'
      exit 0
    }
    if ($rc -ne 0) { exit $rc }

    Write-Host ''
    Write-Host '=== 下一步：首次 Passkey 注册（一次性链接，默认 10 分钟有效）==='
    Write-Host '  pwsh -NoProfile -File remote\scripts\remote.ps1 enroll'
    Write-Host '用手机或电脑浏览器打开打印出的 ENROLL_URL，按提示用浏览器/系统内置 Passkey 完成注册（无需安装外部 App）。'
    Write-Host '注册后直接打开上面打印的 REMOTE_URL：先通过 Passkey 网关，再进入 Open WebUI 自己的登录页。'
    exit 0
  }
  'status'            { exit (Invoke-Ctl @('status')) }
  'enroll'            { exit (Invoke-Ctl @('enroll', '--ttl', $Ttl)) }
  'list-credentials'  { exit (Invoke-Ctl @('list-credentials')) }
  'delete-credential' {
    if (-not $CredentialPrefix) {
      Write-Host 'delete-credential 需要 -CredentialPrefix <prefix>'
      exit 2
    }
    exit (Invoke-Ctl @('delete-credential', $CredentialPrefix))
  }
  'revoke-sessions'   { exit (Invoke-Ctl @('revoke-sessions')) }
  'funnel-up'         { exit (Invoke-Ctl @('funnel-up')) }
  'funnel-down'       { exit (Invoke-Ctl @('funnel-down')) }
  'reset' {
    $a = @('reset')
    if ($Purge) { $a += '--purge-credentials' }
    exit (Invoke-Ctl $a)
  }
  'configure' {
    if (-not $PublicOrigin) {
      Write-Host 'configure 需要 -PublicOrigin https://<host>.<tailnet>.ts.net'
      exit 2
    }
    exit (Invoke-Ctl @('configure', '--public-origin', $PublicOrigin))
  }
  'test'      { exit (Invoke-Ctl @('test')) }
  'selftest'  { exit (Invoke-Ctl @('selftest')) }
  'uninstall' {
    $a = @('uninstall')
    if ($Purge) { $a += '--purge' }
    exit (Invoke-Ctl $a)
  }
}
