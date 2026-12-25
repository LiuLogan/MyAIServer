#Requires -Version 7
[CmdletBinding()]
param([string]$Location='D:\WSL\OwuMobile', [switch]$ContinueInstall)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$distro='OwuMobile'
$cache=Join-Path $PSScriptRoot '../.local'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
function Invoke-MobileLinux {
    & wsl.exe -d $distro -u root --cd / -- @args
    if ($LASTEXITCODE -ne 0) {throw "WSL command failed ($LASTEXITCODE)"}
}
if (!$ContinueInstall) {
    if (Test-Path -LiteralPath $Location) {throw "Location in use: $Location"}
    $names = wsl.exe --list --quiet | ForEach-Object { ($_ -replace "`0","").Trim() }
    if ($names -contains $distro) {throw "Distribution already exists: $distro"}
    $base='https://releases.ubuntu.com/24.04'
    $name='ubuntu-24.04.5-wsl-amd64.wsl'
    $file=Join-Path $cache $name
    $sums=[string](Invoke-RestMethod "$base/SHA256SUMS")
    $pattern='(?m)^([a-f0-9]{64})\s+\*?'+[regex]::Escape($name)+'\s*$'
    if ($sums -notmatch $pattern) {throw 'No published SHA256'}
    $expected=$Matches[1]
    Write-Output "Ubuntu $name SHA256 $expected"
    if (!(Test-Path -LiteralPath $file) -or (Get-FileHash -LiteralPath $file).Hash -ne $expected) {
        curl.exe --fail --show-error --silent --location --retry 2 --max-time 480 "$base/$name" -o $file
        if ($LASTEXITCODE -ne 0) {throw 'Ubuntu download failed'}
    }
    if ((Get-FileHash -LiteralPath $file).Hash -ne $expected) {throw 'Ubuntu checksum mismatch'}
    New-Item -ItemType Directory -Path $Location | Out-Null
    wsl.exe --import $distro $Location $file --version 2
    if ($LASTEXITCODE -ne 0) {throw 'WSL import failed'}
    Invoke-MobileLinux touch /etc/owu-mobile-host
}
Invoke-MobileLinux test -f /etc/owu-mobile-host
$script=(Get-Content -Raw -LiteralPath "$PSScriptRoot/install-docker.sh").Replace("`r","")
$script | wsl.exe -d $distro -u root --cd / -- bash -se
if ($LASTEXITCODE -ne 0) {throw "Installation interrupted. After resolving the issue use -ContinueInstall."}
