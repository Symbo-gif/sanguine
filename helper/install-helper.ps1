<#
.SYNOPSIS
Installs Sanguine's administrator helper: hardware sensors plus fan, GPU and network controls.
Run as administrator. To remove it: .\install-helper.ps1 -Remove
#>
#Requires -RunAsAdministrator
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$task = 'Sanguine Helper'
$dir = Join-Path $env:ProgramFiles 'Sanguine Helper'   # only administrators can write here
$log = Join-Path $env:PUBLIC 'sanguine-helper-install.log'

function Stop-Helper {
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Get-Process SanguineHelper -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Milliseconds 800
}

try {
    Stop-Helper
    if ($Remove) {
        Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
        if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
        'REMOVED' | Set-Content $log
        return
    }

    # The console user, even if someone else typed the administrator password.
    $user = (Get-CimInstance Win32_ComputerSystem).UserName
    $sid = ([Security.Principal.NTAccount]$user).Translate([Security.Principal.SecurityIdentifier]).Value
    $home_ = (Get-CimInstance Win32_UserProfile -Filter "SID='$sid'").LocalPath

    $lib = @("$env:ProgramFiles\LibreHardwareMonitor",
             "$home_\AppData\Local\Microsoft\WinGet\Packages\LibreHardwareMonitor*") |
        ForEach-Object { Get-Item "$_\LibreHardwareMonitorLib.dll" -ErrorAction SilentlyContinue } |
        Select-Object -First 1
    if (-not $lib) { throw 'LibreHardwareMonitor is not installed. Run: winget install --id LibreHardwareMonitor.LibreHardwareMonitor -e' }

    New-Item -ItemType Directory -Force $dir | Out-Null
    Copy-Item "$($lib.DirectoryName)\*.dll" $dir -Force
    Copy-Item "$($lib.DirectoryName)\LibreHardwareMonitor.exe.config" "$dir\SanguineHelper.exe.config" -Force

    $csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    $built = & $csc -nologo -target:winexe -platform:x64 -optimize+ "-out:$dir\SanguineHelper.exe" `
        "-r:$dir\LibreHardwareMonitorLib.dll" -r:System.Management.dll -r:System.Web.Extensions.dll `
        -r:System.Core.dll "$PSScriptRoot\SanguineHelper.cs" "$PSScriptRoot\Cooling.cs" "$PSScriptRoot\Tuning.cs"
    if ($LASTEXITCODE) { throw "Compile failed: $built" }

    # LibreHardwareMonitor's web server lets any web page change fan speeds. The helper
    # replaces it, so retire the sign-in task Sanguine 1.0 suggested and turn the server off.
    $old = 'LibreHardwareMonitor (Sanguine)'
    if (Get-ScheduledTask -TaskName $old -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $old
        Disable-ScheduledTask -TaskName $old | Out-Null
        Get-Process LibreHardwareMonitor -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Sleep 1
        $config = "$env:ProgramFiles\LibreHardwareMonitor\LibreHardwareMonitor.config"
        if (Test-Path $config) {
            (Get-Content $config -Raw) -replace '(key="runWebServerMenuItem" value=)"true"', '$1"false"' | Set-Content $config -Encoding UTF8
        }
    }

    $set = @{
        TaskName  = $task
        Action    = New-ScheduledTaskAction -Execute "$dir\SanguineHelper.exe" -WorkingDirectory $dir
        Trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
        Principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
        Settings  = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    }
    Register-ScheduledTask @set -Force | Out-Null
    Start-ScheduledTask -TaskName $task
    "INSTALLED using $($lib.FullName)" | Set-Content $log
    Write-Host 'The Sanguine helper is installed and running.'
}
catch { "FAILED $_" | Set-Content $log; throw }
