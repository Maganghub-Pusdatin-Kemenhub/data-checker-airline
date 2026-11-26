[CmdletBinding()]
param(
    [string]$Python = "python",
    [ValidateRange(1, 65535)][int]$HubnetPort = 8100,
    [ValidateRange(1, 65535)][int]$EtlPort = 8001,
    [ValidateRange(1, 65535)][int]$FrontendPort = 8080,
    [ValidateRange(5, 180)][int]$StartupTimeoutSeconds = 30,
    [string[]]$MonthFile = @("2026-08=backend/data/hubnet_2026-08.json")
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"
$repoRoot = $PSScriptRoot
$processes = New-Object System.Collections.Generic.List[System.Diagnostics.Process]
$savedEnvironment = @{}
$exitCode = 0

function Set-LauncherEnvironment {
    param([string]$Name, [string]$Value)
    if (-not $savedEnvironment.ContainsKey($Name)) {
        $savedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
    }
    [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
}

function Restore-LauncherEnvironment {
    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], "Process")
    }
}

function Quote-ProcessArgument {
    param([string]$Value)
    if ($Value -match '[\s"]') {
        return '"' + $Value.Replace('"', '\"') + '"'
    }
    return $Value
}

function Assert-PortAvailable {
    param([int]$Port, [string]$Name)
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Port)
    try {
        $listener.Start()
    }
    catch {
        throw "$Name cannot use loopback port $Port because it is already in use."
    }
    finally {
        $listener.Stop()
    }
}

function Start-LocalProcess {
    param([string]$Name, [string[]]$Arguments, [string]$LogPrefix, [string]$WorkingDirectory)
    if ([string]::IsNullOrWhiteSpace($WorkingDirectory)) { $WorkingDirectory = $script:repoRoot }
    $argumentLine = (($Arguments | ForEach-Object { Quote-ProcessArgument $_ }) -join " ")
    $outPath = Join-Path $script:logDir "$script:logStamp-$LogPrefix.out.log"
    $errPath = Join-Path $script:logDir "$script:logStamp-$LogPrefix.err.log"
    $process = Start-Process -FilePath $script:pythonExe -ArgumentList $argumentLine `
        -WorkingDirectory $WorkingDirectory -WindowStyle Hidden `
        -RedirectStandardOutput $outPath -RedirectStandardError $errPath -PassThru
    $script:processes.Add($process)
    Write-Host "Started $Name (PID $($process.Id)). Log: backend/results/local-launcher/$($script:logStamp)-$LogPrefix.*.log"
    return $process
}

function Wait-ForHttp {
    param([System.Diagnostics.Process]$Process, [string]$Url, [string]$Name)
    $deadline = [DateTime]::UtcNow.AddSeconds($script:StartupTimeoutSeconds)
    $previousProgressPreference = $ProgressPreference
    $ProgressPreference = "SilentlyContinue"
    try {
        while ([DateTime]::UtcNow -lt $deadline) {
            if ($Process.HasExited) {
                throw "$Name stopped before it became ready. See backend/results/local-launcher logs."
            }
            try {
                $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
                if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 300) { return }
            }
            catch {
                # Retry until the service is ready or the startup deadline expires.
            }
            Start-Sleep -Milliseconds 500
        }
        throw "$Name did not become ready at $Url within $script:StartupTimeoutSeconds seconds."
    }
    finally {
        $ProgressPreference = $previousProgressPreference
    }
}

function Stop-LocalProcess {
    param([System.Diagnostics.Process]$Process)
    if ($null -eq $Process -or $Process.HasExited) { return }
    $closedWindow = $false
    try { $closedWindow = $Process.CloseMainWindow() } catch { }
    if ($closedWindow) {
        try {
            if ($Process.WaitForExit(3000)) { return }
        }
        catch { }
    }
    try {
        $stopInfo = New-Object System.Diagnostics.ProcessStartInfo
        $stopInfo.FileName = Join-Path $env:SystemRoot "System32\taskkill.exe"
        $stopInfo.Arguments = "/PID $($Process.Id) /T /F"
        $stopInfo.UseShellExecute = $false
        $stopInfo.CreateNoWindow = $true
        $stopInfo.RedirectStandardOutput = $true
        $stopInfo.RedirectStandardError = $true
        $stopper = New-Object System.Diagnostics.Process
        $stopper.StartInfo = $stopInfo
        if ($stopper.Start()) { $null = $stopper.WaitForExit(5000) }
        $stopper.Dispose()
        $null = $Process.WaitForExit(3000)
    }
    catch {
        # The process may have exited between the status check and taskkill.
    }
}

try {
    if (-not (Test-Path -LiteralPath (Join-Path $repoRoot "backend/.env"))) {
        throw "backend/.env is missing. Copy backend/.env.example and configure it first."
    }
    if ($MonthFile.Count -eq 0) { throw "Pass at least one explicit -MonthFile YYYY-MM=PATH mapping." }
    $dataDir = Join-Path $repoRoot "backend\data"
    $legacyExportPath = Join-Path $dataDir "dummy_passanger_airlines_export_202508.json"
    $standardExportPath = Join-Path $dataDir "hubnet_2026-08.json"
    if ((Test-Path -LiteralPath $legacyExportPath -PathType Leaf) -and -not (Test-Path -LiteralPath $standardExportPath -PathType Leaf)) {
        Copy-Item -LiteralPath $legacyExportPath -Destination $standardExportPath
        Write-Host "Migrasi nama ekspor: menyalin dummy_passanger_airlines_export_202508.json ke hubnet_2026-08.json"
    }
    foreach ($legacySim in (Get-ChildItem -LiteralPath $dataDir -Filter "simulation_*.json" -File -ErrorAction SilentlyContinue)) {
        $standardSimName = "hubnet_" + $legacySim.Name.Substring("simulation_".Length)
        $standardSimPath = Join-Path $dataDir $standardSimName
        if (-not (Test-Path -LiteralPath $standardSimPath -PathType Leaf)) {
            Copy-Item -LiteralPath $legacySim.FullName -Destination $standardSimPath
            Write-Host "Migrasi nama ekspor: menyalin $($legacySim.Name) ke $standardSimName"
        }
    }
    foreach ($mapping in $MonthFile) {
        $separator = $mapping.IndexOf("=")
        if ($separator -lt 1 -or $separator -eq ($mapping.Length - 1)) {
            throw "Each -MonthFile value must use YYYY-MM=PATH."
        }
        $sourcePath = $mapping.Substring($separator + 1)
        if (-not [System.IO.Path]::IsPathRooted($sourcePath)) {
            $sourcePath = Join-Path $repoRoot $sourcePath
        }
        if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) {
            throw "A monthly source file from -MonthFile does not exist."
        }
    }

    $pythonCommand = Get-Command $Python -ErrorAction Stop
    $pythonExe = $pythonCommand.Source
    $probe = @'
import os
import sys
sys.path.insert(0, os.path.join(os.getcwd(), "backend", "src"))
try:
    import config
except Exception:
    raise SystemExit(6)
if not config.ETL_CONTROL_TOKEN:
    raise SystemExit(3)
try:
    import mysql.connector
    from store.connection import connect, split_enabled, DatabaseConfigurationError
except ImportError:
    raise SystemExit(4)
if split_enabled():
    print("split")
else:
    try:
        connection = connect()
        connection.close()
        print("legacy")
    except mysql.connector.Error:
        raise SystemExit(1)
    except (DatabaseConfigurationError, ValueError, TypeError):
        raise SystemExit(6)
    except Exception:
        raise SystemExit(7)
print("\n".join(config.FRONTEND_ORIGINS))
'@
    $probePath = Join-Path ([System.IO.Path]::GetTempPath()) ("airline-launcher-" + [Guid]::NewGuid().ToString("N") + ".py")
    [System.IO.File]::WriteAllText($probePath, $probe, (New-Object System.Text.UTF8Encoding($false)))
    Push-Location $repoRoot
    try {
        $priorErrorAction = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $probeOutput = & $pythonExe $probePath 2>$null
        $probeResult = $LASTEXITCODE
        $ErrorActionPreference = $priorErrorAction
    }
    finally {
        Pop-Location
        Remove-Item -LiteralPath $probePath -ErrorAction SilentlyContinue
    }
    if ($probeResult -eq 3) { throw "ETL_CONTROL_TOKEN is empty in backend/.env or the process environment." }
    if ($probeResult -eq 4) { throw "Required Python dependencies are unavailable to the selected interpreter. Check backend/requirements.txt." }
    if ($probeResult -eq 6) { throw "MySQL settings are incomplete or invalid in backend/.env or the process environment." }
    if ($probeResult -eq 1) { throw "MySQL did not accept the connection. Start MySQL separately and check the connection settings." }
    if ($probeResult -ne 0) { throw "The local configuration preflight failed. Check Python and backend/.env." }
    $probeLines = @($probeOutput | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    $splitMode = $probeLines.Count -gt 0 -and $probeLines[0] -eq "split"
    $configuredOrigins = @($probeLines | Select-Object -Skip 1)
    if ($splitMode) {
        Write-Host "Split database mode detected. Database connections are checked by their own services."
    }
    else {
        Write-Host "MySQL connection is ready. No database rows were changed."
    }

    Assert-PortAvailable -Port $HubnetPort -Name "Fake HUBNET"
    Assert-PortAvailable -Port $EtlPort -Name "ETL control service"
    Assert-PortAvailable -Port 8000 -Name "Read API"
    Assert-PortAvailable -Port $FrontendPort -Name "Static frontend"

    $logDir = Join-Path $repoRoot "backend/results/local-launcher"
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $logStamp = [DateTime]::Now.ToString("yyyyMMdd-HHmmss")

    Set-LauncherEnvironment -Name "HUBNET_BASE_URL" -Value "http://127.0.0.1:$HubnetPort"
    Set-LauncherEnvironment -Name "HUBNET_USER" -Value "simulasi"
    Set-LauncherEnvironment -Name "HUBNET_PASS" -Value "simulasi"
    Set-LauncherEnvironment -Name "FAKE_HUBNET_USER" -Value "simulasi"
    Set-LauncherEnvironment -Name "FAKE_HUBNET_PASS" -Value "simulasi"
    Set-LauncherEnvironment -Name "ETL_LISTEN_HOST" -Value "127.0.0.1"
    Set-LauncherEnvironment -Name "ETL_LISTEN_PORT" -Value "$EtlPort"
    Set-LauncherEnvironment -Name "ETL_BASE_URL" -Value "http://127.0.0.1:$EtlPort"
    if ($FrontendPort -ne 8080) {
        $extraOrigins = "http://localhost:$FrontendPort,http://127.0.0.1:$FrontendPort"
        Set-LauncherEnvironment -Name "FRONTEND_ORIGINS" -Value "$(($configuredOrigins -join ',')),$extraOrigins"
    }

    $fakeArguments = @("backend/dev/fake_hubnet.py", "--host", "127.0.0.1", "--port", "$HubnetPort")
    foreach ($mapping in $MonthFile) { $fakeArguments += @("--month-file", $mapping) }
    $fake = Start-LocalProcess -Name "fake HUBNET" -Arguments $fakeArguments -LogPrefix "fake-hubnet"
    Wait-ForHttp -Process $fake -Url "http://127.0.0.1:$HubnetPort/" -Name "Fake HUBNET"

    $etl = Start-LocalProcess -Name "ETL control service" `
        -Arguments @("-m", "uvicorn", "api.etl_app:app", "--app-dir", "backend/src", "--host", "127.0.0.1", "--port", "$EtlPort") `
        -LogPrefix "etl-control"
    Wait-ForHttp -Process $etl -Url "http://127.0.0.1:$EtlPort/docs" -Name "ETL control service"

    if ($splitMode) {
        $builder = Start-LocalProcess -Name "dashboard builder" `
            -Arguments @("-m", "builder") -LogPrefix "dashboard-builder" `
            -WorkingDirectory (Join-Path $repoRoot "backend/src")
    }

    $api = Start-LocalProcess -Name "read API" `
        -Arguments @("-m", "uvicorn", "api.app:app", "--app-dir", "backend/src", "--host", "127.0.0.1", "--port", "8000") `
        -LogPrefix "read-api"
    if ($splitMode) {
        Wait-ForHttp -Process $api -Url "http://127.0.0.1:8000/docs" -Name "Read API process"
    }
    else {
        Wait-ForHttp -Process $api -Url "http://127.0.0.1:8000/api/months" -Name "Read API and MySQL"
    }

    $frontend = Start-LocalProcess -Name "static frontend" `
        -Arguments @("-m", "http.server", "$FrontendPort", "--bind", "127.0.0.1", "--directory", "frontend") `
        -LogPrefix "frontend"
    Wait-ForHttp -Process $frontend -Url "http://127.0.0.1:$FrontendPort/" -Name "Static frontend"

    Write-Host "Local services are ready. Dashboard: http://127.0.0.1:$FrontendPort/"
    if ($splitMode) { Write-Host "Dashboard builder is running separately and retries database errors. Apply backend/src/store/sql/split/db2_builder.sql to the dashboard database before using split mode." }
    Write-Host "No ETL run was started. In a second terminal, run python backend/src/trigger_etl.py --month YYYY-MM when ready."
    Write-Host "Press Ctrl+C to stop only this launcher's services."
    while ($true) {
        foreach ($process in $processes) {
            if ($process.HasExited) { throw "A launched service exited. See backend/results/local-launcher logs." }
        }
        Start-Sleep -Seconds 1
    }
}
catch {
    $exitCode = 1
    [Console]::Error.WriteLine("Local launcher stopped: " + $_.Exception.Message)
}
finally {
    if ($processes.Count -gt 0) { Write-Host "Stopping services launched by this script..." }
    for ($index = $processes.Count - 1; $index -ge 0; $index--) {
        Stop-LocalProcess -Process $processes[$index]
    }
    Restore-LauncherEnvironment
}

if ($exitCode -ne 0) { exit $exitCode }
