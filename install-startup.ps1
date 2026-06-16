# Install Local Dictation so it starts automatically when you log in.
#
# This creates a shortcut in your per-user Startup folder that launches the app
# with pythonw.exe (no console window). Run from PowerShell:
#
#     powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
#
# To remove it later, run uninstall-startup.ps1.

$ErrorActionPreference = "Stop"

# Folder containing this script == the project root.
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$runScript  = Join-Path $projectDir "run.pyw"

if (-not (Test-Path $runScript)) {
    throw "run.pyw not found next to this script ($runScript)."
}

# Locate pythonw.exe next to the python.exe on PATH.
$pythonCmd = Get-Command python -ErrorAction Stop
$pythonDir = Split-Path -Parent $pythonCmd.Source
$pythonw   = Join-Path $pythonDir "pythonw.exe"
if (-not (Test-Path $pythonw)) {
    throw "pythonw.exe not found at $pythonw"
}

$startup = [Environment]::GetFolderPath("Startup")
$lnkPath = Join-Path $startup "Local Dictation.lnk"

$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnkPath)
$sc.TargetPath       = $pythonw
$sc.Arguments        = "`"$runScript`""
$sc.WorkingDirectory = $projectDir
$sc.WindowStyle      = 7                      # minimized / no window
$sc.IconLocation     = "$pythonw,0"
$sc.Description       = "Local Dictation - background push-to-talk Whisper"
$sc.Save()

Write-Host "Installed startup shortcut:"
Write-Host "  $lnkPath"
Write-Host "  -> $pythonw `"$runScript`""
Write-Host ""
Write-Host "Starting it now..."
Start-Process -FilePath $pythonw -ArgumentList "`"$runScript`"" -WorkingDirectory $projectDir
Write-Host "Done. Look for the microphone icon in your system tray."
