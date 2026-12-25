#Requires -Version 7
param([ValidateSet('start','stop','status')] [string]$Action='status')
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$false
$env:WSL_UTF8='1'
$wsl=@('-d','OwuMobile','-u','root')
$base=@('-d','OwuMobile','-u','root','--cd','/opt/owu-mobile','--')
$health='http://127.0.0.1:18080/health'

function Step([string[]]$WslArgs,[string]$Fail) {
    & wsl.exe @WslArgs
    if ($LASTEXITCODE) {throw "$Fail ($LASTEXITCODE)"}
}

if ($Action -eq 'stop') {
    Step ($base + @('docker','compose','stop')) 'Stop failed'
    Step ($wsl + @('--','rm','-f','/run/owu-mobile-active')) 'Deactivate marker failed'
    & wsl.exe @base docker compose ps -a --format '{{.Service}} {{.Status}} {{.Ports}}'
    exit $LASTEXITCODE
}

if ($Action -eq 'start') {
    # WSL 内 systemd 会随发行版启动 Docker；这里再兜底等待/拉起一次，避免手工停过 docker 后直接报错。
    & wsl.exe @base docker info *> $null
    if ($LASTEXITCODE) {
        & wsl.exe @wsl -- service docker start *> $null
        for ($i=0; $i -lt 30; $i++) {
            Start-Sleep -Seconds 1
            & wsl.exe @base docker info *> $null
            if (!$LASTEXITCODE) {break}
        }
        if ($LASTEXITCODE) {throw 'Docker daemon is not ready in WSL OwuMobile'}
    }
    Step ($base + @('docker','compose','up','-d','--pull','never','webui','terminal')) 'Startup failed'
    Step ($base + @('touch','/run/owu-mobile-active')) 'Activate marker failed'

    # 保活进程只传简单参数，脚本固定在 /usr/local/sbin/owu-mobile-keepalive；flock 防止重复。
    Start-Process -FilePath 'wsl.exe' -ArgumentList @('-d','OwuMobile','-u','root','--cd','/','--','flock','-n','/run/owu-mobile.lock','/usr/local/sbin/owu-mobile-keepalive') -WindowStyle Hidden

    $ok=$false
    $deadline=(Get-Date).AddSeconds(180)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp=Invoke-RestMethod -Uri $health -NoProxy -TimeoutSec 3
            if ($resp.status) {$ok=$true; break}
        } catch {}
        Start-Sleep -Seconds 3
    }
    if (!$ok) {
        & wsl.exe @base docker compose ps -a
        throw 'WebUI health check failed within 180 seconds'
    }
    $term=(& wsl.exe @base docker compose ps --status running -q terminal | Out-String).Trim()
    if ($LASTEXITCODE -or !$term) {throw 'terminal service is not running'}

    # 核实保活驻留进程确实在跑（flock -n 抢锁失败会静默退出，start 不等待其退出码）。
    $ka=$false
    for ($i=0; $i -lt 5; $i++) {
        $p=(& wsl.exe -d OwuMobile -u root -- sh -c 'if pgrep -f "[o]wu-mobile-keepalive" >/dev/null; then echo running; else echo stopped; fi' | Out-String).Trim()
        if ($p -eq 'running') {$ka=$true; break}
        Start-Sleep -Seconds 1
    }
    if (!$ka) {Write-Warning 'keepalive not running: WSL may idle-close; run service.ps1 status to inspect'}
    Write-Output 'Ready http://127.0.0.1:18080'
}

& wsl.exe @base docker compose ps -a --format '{{.Service}} {{.Status}} {{.Ports}}'
if ($LASTEXITCODE) {throw "Status query failed ($LASTEXITCODE)"}

if ($Action -eq 'status') {
    try {
        $resp=Invoke-RestMethod -Uri $health -NoProxy -TimeoutSec 3
        Write-Output ("health.status=" + $resp.status)
    } catch {
        Write-Output 'health.status=unreachable'
    }
    & wsl.exe -d OwuMobile -u root -- sh -c 'printf "active-marker=%s " "$(test -f /run/owu-mobile-active && echo present || echo absent)"; if pgrep -f "[o]wu-mobile-keepalive" >/dev/null; then echo keepalive=running; else echo keepalive=stopped; fi'
}