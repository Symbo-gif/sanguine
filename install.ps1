<#
.SYNOPSIS
Installs Sanguine for the current user: a desktop and Start menu shortcut.
Run it again after moving the folder. Add -WithHelper for fan, GPU and network controls and all sensors (asks for administrator
approval). To remove the shortcuts: .\install.ps1 -Remove
#>
param([switch]$Remove, [switch]$WithHelper)
$ErrorActionPreference = 'Stop'

$links = @(
    Join-Path ([Environment]::GetFolderPath('Desktop')) 'Sanguine.lnk'
    Join-Path ([Environment]::GetFolderPath('Programs')) 'Sanguine.lnk'
)

if ($Remove) {
    $links | Where-Object { Test-Path $_ } | ForEach-Object { Remove-Item $_ }
    Write-Host 'Sanguine shortcuts removed. You can now delete this folder.'
    return
}

$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { throw 'Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/' }
& $python -c "import sys; sys.exit(sys.version_info < (3, 10))"
if ($LASTEXITCODE) { throw 'Python 3.10 or newer is needed.' }

# Ask Python where it really is: "python" on PATH may be a launcher or Store alias.
$exe = & $python -c "import sys; print(sys.executable)"
& $exe -c "import psutil" 2>$null
if ($LASTEXITCODE) {
    Write-Host 'Installing psutil...'
    & $exe -m pip install --user -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE) { throw 'Could not install psutil.' }
}

# pythonw.exe runs without a console window.
$pythonw = Join-Path (Split-Path $exe) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { $pythonw = $exe }

$shell = New-Object -ComObject WScript.Shell
foreach ($path in $links) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = '"{0}"' -f (Join-Path $PSScriptRoot 'app.py')
    $link.WorkingDirectory = $PSScriptRoot
    $link.IconLocation = '{0},0' -f (Join-Path $PSScriptRoot 'sanguine.ico')
    $link.Description = 'Watch temperatures and usage, and control CPU speed and power mode'
    $link.Save()
}
if ($WithHelper) {
    $script = Join-Path $PSScriptRoot 'helper\install-helper.ps1'
    Start-Process powershell -Verb RunAs -Wait -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $script)
    Get-Content (Join-Path $env:PUBLIC 'sanguine-helper-install.log')
}
Write-Host 'Sanguine is installed. Open it from the desktop or the Start menu.'
