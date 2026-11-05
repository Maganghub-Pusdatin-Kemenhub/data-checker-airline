[CmdletBinding()]
param(
    [ValidateSet('Install','Start','Status','Mode','Stop')][string]$Action = 'Status',
    [ValidateSet('rotate','latest','custom')][string]$Mode = 'rotate',
    [string]$Month,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$taskName = 'HUBNET-ETL-Simulation'
$runner = Join-Path $PSScriptRoot 'backend/dev/simulation.py'
$pythonExe = (Get-Command $Python -ErrorAction Stop).Source
function Set-SimulationMode {
    $arguments = @($runner, 'configure', '--mode', $Mode)
    if ($Month) { $arguments += @('--month', $Month) }
    & $pythonExe @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Konfigurasi simulasi gagal.' }
}
function New-FiveMinuteTrigger {
    $now = Get-Date
    $next = $now.Date.AddMinutes(([Math]::Floor($now.TimeOfDay.TotalMinutes / 5) + 1) * 5)
    New-ScheduledTaskTrigger -Once -At $next -RepetitionInterval (New-TimeSpan -Minutes 5)
}
switch ($Action) {
    'Install' {
        if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
            throw 'Tugas sudah ada. Gunakan Mode, Start, atau Stop; pemasangan tidak menimpa tugas.'
        }
        Set-SimulationMode
        $pythonWindowless = Join-Path (Split-Path $pythonExe) 'pythonw.exe'
        if (-not (Test-Path -LiteralPath $pythonWindowless)) { throw 'pythonw.exe tidak ditemukan di samping Python.' }
        $taskAction = New-ScheduledTaskAction -Execute $pythonWindowless -Argument ('"' + $runner + '" tick') -WorkingDirectory $PSScriptRoot
        $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger (New-FiveMinuteTrigger) -Principal $principal -Settings $settings -Description 'Simulasi lokal HUBNET: satu bulan setiap lima menit. Layanan dinyalakan manual.' | Out-Null
        Disable-ScheduledTask -TaskName $taskName | Out-Null
    }
    'Mode' { Set-SimulationMode }
    'Start' {
        Set-ScheduledTask -TaskName $taskName -Trigger (New-FiveMinuteTrigger) | Out-Null
        Enable-ScheduledTask -TaskName $taskName | Out-Null
    }
    'Stop' { Disable-ScheduledTask -TaskName $taskName | Out-Null }
}
& $pythonExe $runner status
if ($LASTEXITCODE -ne 0) { throw 'Status simulasi gagal dibaca.' }
Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue | Select-Object TaskName,State
Get-ScheduledTaskInfo -TaskName $taskName -ErrorAction SilentlyContinue | Select-Object LastRunTime,NextRunTime,LastTaskResult,NumberOfMissedRuns
