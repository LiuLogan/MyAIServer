#Requires -Version 7
<#
OwuMobile 远程入口（Tailscale Funnel + 自建 Passkey MFA 网关）Windows 侧入口。
所有实际动作在 WSL 发行版内执行。授权和录入链接仅供机主在本机交互终端使用。

用法：
  pwsh -NoProfile -File remote\scripts\remote.ps1 install      # 仅安装/更新本机网关
  pwsh -NoProfile -File remote\scripts\remote.ps1 setup        # 安装网关、连接 Tailscale、启用 Funnel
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
  -TrustFunnelProxy  仅 setup/funnel-up，确认本机 1.106.6 的 Funnel 覆写来源头后启用
#>
param(
  [ValidateSet('setup','install','status','enroll','list-credentials','delete-credential','revoke-sessions',
    'funnel-up','funnel-down','reset','configure','test','selftest','uninstall')]
  [string]$Action = 'status',
  [string]$Distro = 'OwuMobile',
  [string]$Upstream = 'http://127.0.0.1:18080',
  [int]$Port = 18443,
  [string]$Hostname = 'owu-mobile',
  [string]$PublicOrigin = '',
  [switch]$Purge,
  [switch]$TrustFunnelProxy,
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
  & wsl.exe -d $Distro -u root --exec bash $wslScript @CtlArgs | Out-Host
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

$installArgs = @('install')
if ($PSBoundParameters.ContainsKey('Upstream')) { $installArgs += @('--upstream', $Upstream) }
if ($PSBoundParameters.ContainsKey('Port')) { $installArgs += @('--listen', "127.0.0.1:$Port") }
if ($PublicOrigin) { $installArgs += @('--public-origin', $PublicOrigin) }
$funnelArgs = @('funnel-up')
if ($TrustFunnelProxy) { $funnelArgs += '--trust-funnel-proxy' }

switch ($Action) {
  'install' { exit (Invoke-Ctl $installArgs) }
  'setup' {
    Write-Host "[1/3] 安装或更新仅监听回环地址的 remote 网关..."
    $rc = Invoke-Ctl $installArgs
    if ($rc -ne 0) { exit $rc }

    Write-Host "[2/3] 安装 Tailscale（WSL 内；此步不登录、不改变流量路径）..."
    $rc = Invoke-Ctl @('tailscale-install')
    if ($rc -ne 0) { exit $rc }

    Write-Host "[3/3] Tailscale 登录与 Funnel..."
    $rc = Invoke-Ctl @('tailscale-up', '--hostname', $Hostname)
    if ($rc -eq 10) {
      Write-Host ''
      Write-Host '请机主在本机完成 Tailscale 登录或批准设备。勿分享链接，完成后重跑同一条 setup 命令。'
      exit 10
    }
    if ($rc -ne 0) { exit $rc }

    $rc = Invoke-Ctl $funnelArgs
    if ($rc -eq 10 -or $rc -eq 11) {
      Write-Host ''
      Write-Host '请在本机完成上方提示的授权，然后重跑同一条 setup 命令。'
      exit $rc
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
  'funnel-up'         { exit (Invoke-Ctl $funnelArgs) }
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
