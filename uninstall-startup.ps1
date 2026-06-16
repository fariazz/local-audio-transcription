# Remove Local Dictation from startup (and stop the running instance).
#
#     powershell -ExecutionPolicy Bypass -File .\uninstall-startup.ps1

$ErrorActionPreference = "Stop"

$startup = [Environment]::GetFolderPath("Startup")
$lnkPath = Join-Path $startup "Local Dictation.lnk"

if (Test-Path $lnkPath) {
    Remove-Item $lnkPath -Force
    Write-Host "Removed startup shortcut: $lnkPath"
} else {
    Write-Host "No startup shortcut found at: $lnkPath"
}

# Stop any running instance (pythonw processes running run.pyw).
$procs = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" |
    Where-Object { $_.CommandLine -like "*run.pyw*" }

if ($procs) {
    foreach ($p in $procs) {
        Write-Host "Stopping running instance (PID $($p.ProcessId))..."
        Stop-Process -Id $p.ProcessId -Force
    }
} else {
    Write-Host "No running instance found."
}

Write-Host "Done."
