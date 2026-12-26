#Requires -Version 7
# OwuMobile 一键体检包装（OWU-014）：优先使用仓库内 venv，否则回退系统 python。
# 用法：pwsh -File scripts\doctor.ps1 [--json] [--report PATH] [--component ID]
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$venvPy = Join-Path $repo '.local\shell-venv\Scripts\python.exe'
$py = if (Test-Path $venvPy) { $venvPy } else { 'python' }
& $py (Join-Path $PSScriptRoot 'doctor.py') @args
exit $LASTEXITCODE
