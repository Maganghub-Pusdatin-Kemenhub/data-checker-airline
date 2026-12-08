[CmdletBinding()]
param(
    [ValidateSet('Install','Start','Status','Mode','Stop','Uninstall','Tick')][string]$Action = 'Status',
    [ValidateSet('Docker','Local')][string]$Target = 'Local',
    [ValidateSet('rotate','latest','custom')][string]$Mode = 'rotate',
    [string]$Month,
    [string]$Python = '',
    [ValidateRange(1, 1440)][int]$IntervalMinutes = 5
)
$ErrorActionPreference = 'Stop'
$hasExplicitInterval = $PSBoundParameters.ContainsKey('IntervalMinutes')

$taskName = if ($Target -eq 'Docker') { 'HUBNET-Docker-ETL' } else { 'HUBNET-ETL-Simulation' }
$runtimeDir = Join-Path $PSScriptRoot 'backend\results\simulation'
$dockerConfigPath = Join-Path $runtimeDir 'docker-config.json'
$dockerStatePath = Join-Path $runtimeDir 'docker-state.json'
$dockerLogPath = Join-Path $runtimeDir 'docker-ticks.log'

function New-IntervalTrigger {
    param([int]$Minutes = 5)
    $now = Get-Date
    $next = $now.Date.AddMinutes(([Math]::Floor($now.TimeOfDay.TotalMinutes / $Minutes) + 1) * $Minutes)
    New-ScheduledTaskTrigger -Once -At $next -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
}

function Resolve-IntervalMinutes {
    param([string]$Name, [int]$Requested, [bool]$Explicit)
    if ($Explicit) { return $Requested }
    $task = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if ($task -and $task.Triggers.Count -gt 0 -and $task.Triggers[0].Repetition.Interval) {
        $mins = [int][Math]::Round([System.Xml.XmlConvert]::ToTimeSpan($task.Triggers[0].Repetition.Interval).TotalMinutes)
        if ($mins -ge 1 -and $mins -le 1440) { return $mins }
    }
    return $Requested
}

function Get-DataMonths {
    $dataDir = Join-Path $PSScriptRoot 'backend\data'
    if (-not (Test-Path -LiteralPath $dataDir)) {
        return @()
    }
    $months = @(
        Get-ChildItem -LiteralPath $dataDir -Filter 'hubnet_*.json' -File |
        Sort-Object Name |
        ForEach-Object { $_.BaseName -replace '^hubnet_', '' } |
        Where-Object { $_ -match '^\d{4}-\d{2}$' }
    )
    return $months
}

function Read-JsonFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return (Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json)
}

function Write-JsonFile {
    param([string]$Path, [hashtable]$Data)
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $tmp = "$Path.$([guid]::NewGuid().ToString()).tmp"
    $Data | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Set-DockerMode {
    $months = @(Get-DataMonths)
    if ($months.Count -eq 0) {
        throw 'Tidak ada file hubnet_YYYY-MM.json di backend\data.'
    }
    if ($Mode -eq 'custom' -and ($months -notcontains $Month)) {
        throw "Bulan '$Month' tidak ditemukan di backend\data (tersedia: $($months -join ', '))."
    }
    $cfg = @{
        revision = [guid]::NewGuid().ToString()
        mode     = $Mode
        month    = if ($Mode -eq 'custom') { $Month } else { $null }
        months   = @($months)
    }
    Write-JsonFile -Path $dockerConfigPath -Data $cfg
    return $cfg
}

function Invoke-DockerTick {
    if (-not (Test-Path -LiteralPath $runtimeDir)) {
        New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
    }
    $months = @(Get-DataMonths)
    if ($months.Count -eq 0) {
        "$(Get-Date -Format 's') ERROR: No hubnet_YYYY-MM.json files found in backend\data" | Add-Content -LiteralPath $dockerLogPath -Encoding UTF8
        exit 1
    }

    $cfg = Read-JsonFile -Path $dockerConfigPath
    if ($null -eq $cfg) {
        $cfg = [PSCustomObject]@{ revision = ''; mode = 'rotate'; month = $null }
    }

    $state = Read-JsonFile -Path $dockerStatePath
    $idx = 0
    if ($null -ne $state -and $state.revision -eq $cfg.revision -and $null -ne $state.index) {
        $idx = [int]$state.index
    }

    $selectedMonth = switch ($cfg.mode) {
        'custom' { $cfg.month }
        'latest' { $months[-1] }
        default  { $months[$idx % $months.Count] }
    }
    if ([string]::IsNullOrWhiteSpace($selectedMonth) -or ($months -notcontains $selectedMonth)) {
        "$(Get-Date -Format 's') ERROR: Invalid configured month '$selectedMonth'" | Add-Content -LiteralPath $dockerLogPath -Encoding UTF8
        exit 1
    }

    "$(Get-Date -Format 's') START month=$selectedMonth mode=$($cfg.mode)" | Add-Content -LiteralPath $dockerLogPath -Encoding UTF8

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & docker compose run --rm etl-worker python backend/src/worker.py --month $selectedMonth --hubnet 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevPref
    }

    if ($null -ne $output) {
        $output | ForEach-Object { "$_" } | Add-Content -LiteralPath $dockerLogPath -Encoding UTF8
    }
    "$(Get-Date -Format 's') END month=$selectedMonth exit=$code" | Add-Content -LiteralPath $dockerLogPath -Encoding UTF8

    if ($code -eq 0) {
        $nextIndex = if ($cfg.mode -eq 'rotate') { ($idx + 1) % $months.Count } else { 0 }
        Write-JsonFile -Path $dockerStatePath -Data @{
            index            = $nextIndex
            revision         = $cfg.revision
            last_month       = $selectedMonth
            last_success_utc = (Get-Date).ToUniversalTime().ToString('o')
        }
    }
    exit $code
}

function Show-TaskStatus {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($null -eq $task) {
        Write-Output "Task '$taskName' is not installed."
        return
    }
    $task | Select-Object TaskName, State
    Get-ScheduledTaskInfo -TaskName $taskName | Select-Object LastRunTime, NextRunTime, LastTaskResult, NumberOfMissedRuns
}

if ($Target -eq 'Docker') {
    switch ($Action) {
        'Tick' { Invoke-DockerTick }
        'Install' {
            if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
                throw "Task '$taskName' sudah ada. Gunakan Mode, Start, Stop, atau Uninstall terlebih dahulu."
            }
            Set-DockerMode | Out-Null
            $taskAction = New-ScheduledTaskAction `
                -Execute 'powershell.exe' `
                -Argument '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File simulation.ps1 -Action Tick -Target Docker' `
                -WorkingDirectory $PSScriptRoot
            $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
            $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
            Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger (New-IntervalTrigger -Minutes $IntervalMinutes) -Principal $principal -Settings $settings -Description "Simulasi Docker HUBNET: satu bulan setiap $IntervalMinutes menit." | Out-Null
            Disable-ScheduledTask -TaskName $taskName | Out-Null
        }
        'Mode' { Set-DockerMode | Out-Null }
        'Start' {
            if (-not (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue)) {
                throw "Task '$taskName' belum terpasang. Jalankan -Action Install -Target Docker terlebih dahulu."
            }
            $mins = Resolve-IntervalMinutes -Name $taskName -Requested $IntervalMinutes -Explicit $hasExplicitInterval
            Set-ScheduledTask -TaskName $taskName -Trigger (New-IntervalTrigger -Minutes $mins) | Out-Null
            Enable-ScheduledTask -TaskName $taskName | Out-Null
        }
        'Stop' {
            if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
                Disable-ScheduledTask -TaskName $taskName | Out-Null
            }
        }
        'Uninstall' {
            if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
                Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
            }
        }
    }

    $statusPayload = @{
        target        = 'Docker'
        months        = @(Get-DataMonths)
        configuration = Read-JsonFile -Path $dockerConfigPath
        state         = Read-JsonFile -Path $dockerStatePath
        log_file      = $dockerLogPath
    }
    $statusPayload | ConvertTo-Json -Depth 5
    Show-TaskStatus
    exit 0
}

# --- LOCAL WINDOWS TARGET ---

if ($Action -eq 'Tick') {
    throw 'Action Tick hanya untuk -Target Docker; target Local dijalankan langsung oleh pythonw.exe backend/dev/simulation.py tick.'
}

if ($Action -eq 'Uninstall') {
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    }
    Show-TaskStatus
    exit 0
}

if ([string]::IsNullOrWhiteSpace($Python)) {
    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { 'python' }
}

$runner = Join-Path $PSScriptRoot 'backend/dev/simulation.py'
$pythonExe = (Get-Command $Python -ErrorAction Stop).Source

function Set-LocalSimulationMode {
    $arguments = @($runner, 'configure', '--mode', $Mode)
    if ($Month) { $arguments += @('--month', $Month) }
    & $pythonExe @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Konfigurasi simulasi gagal.' }
}

switch ($Action) {
    'Install' {
        if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
            throw "Task '$taskName' sudah ada. Gunakan Mode, Start, Stop, atau Uninstall terlebih dahulu."
        }
        Set-LocalSimulationMode
        $pythonWindowless = Join-Path (Split-Path $pythonExe) 'pythonw.exe'
        if (-not (Test-Path -LiteralPath $pythonWindowless)) { throw 'pythonw.exe tidak ditemukan di samping Python.' }
        $taskAction = New-ScheduledTaskAction -Execute $pythonWindowless -Argument ('"' + $runner + '" tick') -WorkingDirectory $PSScriptRoot
        $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger (New-IntervalTrigger -Minutes $IntervalMinutes) -Principal $principal -Settings $settings -Description "Simulasi lokal HUBNET: satu bulan setiap $IntervalMinutes menit. Layanan dinyalakan manual." | Out-Null
        Disable-ScheduledTask -TaskName $taskName | Out-Null
    }
    'Mode' { Set-LocalSimulationMode }
    'Start' {
        $mins = Resolve-IntervalMinutes -Name $taskName -Requested $IntervalMinutes -Explicit $hasExplicitInterval
        Set-ScheduledTask -TaskName $taskName -Trigger (New-IntervalTrigger -Minutes $mins) | Out-Null
        Enable-ScheduledTask -TaskName $taskName | Out-Null
    }
    'Stop' {
        if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
            Disable-ScheduledTask -TaskName $taskName | Out-Null
        }
    }
}

& $pythonExe $runner status
if ($LASTEXITCODE -ne 0) { throw 'Status simulasi gagal dibaca.' }
Show-TaskStatus
