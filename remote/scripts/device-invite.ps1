#Requires -Version 7
<#
.SYNOPSIS
  在本机生成通用新设备一次性邀请码，并在本机私有可关闭窗口显示，供用户手动复制后自行微信转发。
.DESCRIPTION
  用法：
    pwsh -NoProfile -File remote\scripts\device-invite.ps1

  前置条件：WSL OwuMobile 内网关已配置且 auth_mode=invite。
  邀请码不绑定邮箱，任何已有普通原生账号都可配合自己的账号密码使用。
  脚本通过 wsl.exe --exec 直接调用 /usr/local/sbin/owu-remote-admin，不经过 shell。
  邀请码不在终端显示，仅在本机窗口内显示；脚本不写系统剪贴板、文件、日志，不自动发送消息。
  邀请码有效期 600 秒（10 分钟），仅可使用一次；重新生成新邀请码后旧邀请码失效。
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$Distro = 'OwuMobile'
$AdminBin = '/usr/local/sbin/owu-remote-admin'
$InviteTtlSeconds = 600
$CodePattern = '^[\x21-\x7E]{8,512}\z'
$inviteCode = $null
$form = $null
$codeBox = $null

try {
  $systemRoot = $env:SystemRoot
  if ([string]::IsNullOrWhiteSpace($systemRoot)) {
    Write-Host '无法定位 Windows 系统目录；已取消，未显示邀请码。'
    exit 3
  }
  $wslExe = Join-Path $systemRoot 'System32\wsl.exe'
  if (-not (Test-Path -LiteralPath $wslExe -PathType Leaf)) {
    Write-Host '未找到 wsl.exe；已取消，未显示邀请码。'
    exit 3
  }

  $psi = [System.Diagnostics.ProcessStartInfo]::new()
  $psi.FileName = $wslExe
  $psi.UseShellExecute = $false
  $psi.RedirectStandardInput = $false
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.CreateNoWindow = $true
  $psi.StandardOutputEncoding = [System.Text.UTF8Encoding]::new($false)
  $psi.StandardErrorEncoding = [System.Text.UTF8Encoding]::new($false)
  $psi.Environment['WSL_UTF8'] = '1'
  $invokeArgs = @('-d', $Distro, '-u', 'root', '--exec', $AdminBin, 'device-invite')
  foreach ($item in $invokeArgs) {
    [void]$psi.ArgumentList.Add($item)
  }

  $proc = [System.Diagnostics.Process]::new()
  $proc.StartInfo = $psi
  if (-not $proc.Start()) {
    Write-Host '无法启动 WSL 管理员工具；未显示邀请码。'
    exit 3
  }
  $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
  $stderrTask = $proc.StandardError.ReadToEndAsync()
  if (-not $proc.WaitForExit(30000)) {
    try { $proc.Kill($true) } catch { try { $proc.Kill() } catch {} }
    Write-Host '生成邀请码超时；未显示邀请码。'
    exit 3
  }
  try { $rawOut = $stdoutTask.GetAwaiter().GetResult() } catch { $rawOut = '' }
  try { [void]$stderrTask.GetAwaiter().GetResult() } catch {}
  $exitCode = $proc.ExitCode
  $proc.Dispose()
  $proc = $null
  $psi = $null

  if ($exitCode -ne 0) {
    $rawOut = $null
    if ($exitCode -eq 2) {
      Write-Host '生成失败（退出码 2）：当前网关未配置、未启用 invite 模式，或管理员工具当前不可用。'
    } elseif ($exitCode -eq 1) {
      Write-Host '生成失败（退出码 1）：管理员工具当前不可用。'
    } else {
      Write-Host "生成失败（退出码 $exitCode）。"
    }
    exit $exitCode
  }

  $lines = @($rawOut -split "\r?\n" | Where-Object { $_ -ne '' })
  $rawOut = $null
  if ($lines.Count -ne 1) {
    $lines = $null
    Write-Host '生成结果异常，已停止，未显示邀请码。'
    exit 3
  }
  $inviteCode = $lines[0].Trim()
  $lines = $null
  if ($inviteCode.Length -lt 8 -or $inviteCode.Length -gt 512 -or $inviteCode -notmatch $CodePattern) {
    $inviteCode = $null
    Write-Host '生成结果异常，已停止，未显示邀请码。'
    exit 3
  }

  # 本机私有可关闭窗口；不写剪贴板、不落盘、不记日志、不自动发送。
  try {
    Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
    Add-Type -AssemblyName System.Drawing -ErrorAction Stop
  } catch {
    $inviteCode = $null
    Write-Host '无法加载本机窗口组件；已取消，未在终端显示邀请码。'
    exit 4
  }

  $expiresAt = (Get-Date).AddSeconds($InviteTtlSeconds).ToString('HH:mm:ss')
  $form = [System.Windows.Forms.Form]::new()
  $form.Text = 'LocalGPT 设备邀请码（仅本机）'
  $form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
  $form.TopMost = $true
  $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
  $form.MaximizeBox = $false
  $form.MinimizeBox = $false
  $form.ShowInTaskbar = $true
  $form.ClientSize = [System.Drawing.Size]::new(660, 310)

  $title = [System.Windows.Forms.Label]::new()
  $title.Text = '一次性新设备邀请码（仅在本机此窗口显示）'
  $title.Font = [System.Drawing.Font]::new('Microsoft YaHei UI', 11, [System.Drawing.FontStyle]::Bold)
  $title.AutoSize = $true
  $title.Location = [System.Drawing.Point]::new(20, 18)
  $form.Controls.Add($title)

  $hint = [System.Windows.Forms.Label]::new()
  $hint.Text = '请在下方文本框内手动选中邀请码并按 Ctrl+C 复制，再自行通过微信转发。'
  $hint.AutoSize = $true
  $hint.Location = [System.Drawing.Point]::new(20, 52)
  $form.Controls.Add($hint)

  $codeBox = [System.Windows.Forms.TextBox]::new()
  $codeBox.Text = $inviteCode
  $codeBox.ReadOnly = $true
  $codeBox.ShortcutsEnabled = $true
  $codeBox.HideSelection = $false
  $codeBox.Font = [System.Drawing.Font]::new('Consolas', 12)
  $codeBox.Location = [System.Drawing.Point]::new(20, 82)
  $codeBox.Size = [System.Drawing.Size]::new(620, 32)
  $form.Controls.Add($codeBox)

  $valid = [System.Windows.Forms.Label]::new()
  $valid.Text = "有效期：600 秒（10 分钟），约至今日 $expiresAt；到期后失效，仅可使用一次。"
  $valid.AutoSize = $true
  $valid.Location = [System.Drawing.Point]::new(20, 130)
  $form.Controls.Add($valid)

  $replace = [System.Windows.Forms.Label]::new()
  $replace.Text = '提醒：重新生成新的邀请码后，旧邀请码会失效；请以本次显示为准。'
  $replace.AutoSize = $true
  $replace.Location = [System.Drawing.Point]::new(20, 160)
  $form.Controls.Add($replace)

  $privacy = [System.Windows.Forms.Label]::new()
  $privacy.Text = '请勿截图或转发给他人；脚本不写剪贴板、文件、日志，也不会自动发送消息。'
  $privacy.AutoSize = $true
  $privacy.Location = [System.Drawing.Point]::new(20, 190)
  $form.Controls.Add($privacy)

  $close = [System.Windows.Forms.Button]::new()
  $close.Text = '我已处理，关闭'
  $close.Size = [System.Drawing.Size]::new(150, 34)
  $close.Location = [System.Drawing.Point]::new(490, 245)
  $close.DialogResult = [System.Windows.Forms.DialogResult]::OK
  $form.Controls.Add($close)
  $form.AcceptButton = $close

  try {
    [void]$form.ShowDialog()
  } finally {
    $inviteCode = $null
    $codeBox.Text = ''
    $form.Dispose()
  }
  exit 0
} catch {
  $inviteCode = $null
  Write-Host '生成或显示失败；未在终端显示邀请码。'
  exit 3
}