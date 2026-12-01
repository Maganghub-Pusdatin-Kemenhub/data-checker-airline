[CmdletBinding()]
param(
    [string]$MySqlDir = "",
    [string]$Python = "python",
    [string[]]$MonthFile = @("2026-08=backend/tests/fixtures/sample_records.json"),
    [switch]$SeedSampleMonth = $true,
    [switch]$SetupOnly
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"
$repoRoot = $PSScriptRoot
$demoRoot = Join-Path $repoRoot "backend\results\mysql-demo"
$cacheFile = Join-Path $demoRoot "mysql-dir.txt"
$startedInstances = New-Object System.Collections.Generic.List[hashtable]
$seederProcess = $null

function Test-MySqlDirHasExecutables {
    param([string]$Dir)
    if ([string]::IsNullOrWhiteSpace($Dir)) { return $false }
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { return $false }
    foreach ($exe in @("mysqld.exe", "mysql.exe", "mysqladmin.exe")) {
        $exePath = Join-Path (Join-Path $Dir "bin") $exe
        if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
            return $false
        }
    }
    return $true
}

function Resolve-MySqlCandidatePath {
    param([string]$Candidate)
    if ([string]::IsNullOrWhiteSpace($Candidate)) { return $null }
    $trimmed = $Candidate.Trim().Trim('"', "'").Trim()
    if ([string]::IsNullOrWhiteSpace($trimmed)) { return $null }

    if ($trimmed.EndsWith(".exe", [System.StringComparison]::OrdinalIgnoreCase)) {
        $trimmed = Split-Path -Parent $trimmed
        if ([string]::IsNullOrWhiteSpace($trimmed)) { return $null }
    }
    if ((Split-Path -Leaf $trimmed) -ieq "bin") {
        $trimmed = Split-Path -Parent $trimmed
        if ([string]::IsNullOrWhiteSpace($trimmed)) { return $null }
    }

    if (Test-MySqlDirHasExecutables -Dir $trimmed) {
        return (Resolve-Path -LiteralPath $trimmed).Path
    }

    if (Test-Path -LiteralPath $trimmed -PathType Container) {
        $nestedDirs = @(
            Get-ChildItem -LiteralPath $trimmed -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like "mysql*" -or $_.Name -like "MySQL Server*" } |
                Sort-Object Name -Descending
        )
        foreach ($sub in $nestedDirs) {
            if (Test-MySqlDirHasExecutables -Dir $sub.FullName) {
                return (Resolve-Path -LiteralPath $sub.FullName).Path
            }
        }
    }

    return $null
}

function Test-MySqlDir {
    param([string]$Candidate)
    return ($null -ne (Resolve-MySqlCandidatePath -Candidate $Candidate))
}

function Get-MySqlVersionInfo {
    param([string]$MySqlBase)
    $mysqldExe = Join-Path $MySqlBase "bin\mysqld.exe"
    $priorEA = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $output = & $mysqldExe --version 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $priorEA

    if ($code -ne 0) {
        return @{ Valid = $false; Reason = "exec_failed"; Version = ""; Is84 = $false }
    }

    $text = ($output | ForEach-Object { $_.ToString() }) -join " "
    if ($text -imatch "MariaDB") {
        return @{ Valid = $false; Reason = "mariadb"; Version = ""; Is84 = $false }
    }

    if ($text -match "Ver\s+(\d+)\.(\d+)\.(\d+)") {
        $major = [int]$matches[1]
        $minor = [int]$matches[2]
        $patch = [int]$matches[3]
        $ver = "$major.$minor.$patch"
        if ($major -lt 8) {
            return @{ Valid = $false; Reason = "too_old"; Version = $ver; Is84 = $false }
        }
        return @{ Valid = $true; Reason = "ok"; Version = $ver; Is84 = ($major -eq 8 -and $minor -eq 4) }
    }

    return @{ Valid = $false; Reason = "unknown"; Version = ""; Is84 = $false }
}

function Get-AutoMySqlCandidates {
    $candidates = New-Object System.Collections.Generic.List[string]

    if (Test-Path -LiteralPath $script:cacheFile -PathType Leaf) {
        $cached = (Get-Content -LiteralPath $script:cacheFile -TotalCount 1 -ErrorAction SilentlyContinue)
        if (-not [string]::IsNullOrWhiteSpace($cached)) { $candidates.Add($cached) }
    }

    $mysqldCmd = Get-Command "mysqld.exe" -ErrorAction SilentlyContinue
    if ($null -ne $mysqldCmd -and -not [string]::IsNullOrWhiteSpace($mysqldCmd.Source)) {
        $candidates.Add($mysqldCmd.Source)
    }

    foreach ($svcKey in @(Get-ChildItem "HKLM:\SYSTEM\CurrentControlSet\Services" -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -like "MySQL*" })) {
        try {
            $img = [string]$svcKey.GetValue("ImagePath")
            if ($img -match '^\s*"([^"]+\.exe)"') {
                $candidates.Add($matches[1])
            }
            elseif ($img -match '^\s*([^\s]+\.exe)\b') {
                $candidates.Add($matches[1])
            }
        }
        catch {
        }
    }

    foreach ($regPath in @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
    )) {
        if (-not (Test-Path -LiteralPath $regPath)) { continue }
        foreach ($entryKey in @(Get-ChildItem -LiteralPath $regPath -ErrorAction SilentlyContinue)) {
            try {
                $displayName = $entryKey.GetValue("DisplayName")
                if ($null -ne $displayName -and [string]$displayName -like "MySQL Server*") {
                    $loc = $entryKey.GetValue("InstallLocation")
                    if ($null -ne $loc -and -not [string]::IsNullOrWhiteSpace([string]$loc)) {
                        $candidates.Add([string]$loc)
                    }
                }
            }
            catch {
            }
        }
    }

    $drives = @([System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady })
    foreach ($drive in $drives) {
        $driveRoot = $drive.RootDirectory.FullName

        foreach ($pfDir in @("Program Files\MySQL", "Program Files (x86)\MySQL")) {
            $mysqlParent = Join-Path $driveRoot $pfDir
            if (Test-Path -LiteralPath $mysqlParent -PathType Container) {
                if ($pfDir -eq "Program Files\MySQL") {
                    Get-ChildItem -LiteralPath $mysqlParent -Directory -Filter "MySQL Server 8.4*" -ErrorAction SilentlyContinue |
                        Sort-Object Name -Descending |
                        ForEach-Object { $candidates.Add($_.FullName) }
                }
                Get-ChildItem -LiteralPath $mysqlParent -Directory -Filter "MySQL Server *" -ErrorAction SilentlyContinue |
                    Sort-Object Name -Descending |
                    ForEach-Object { $candidates.Add($_.FullName) }
            }
        }

        Get-ChildItem -LiteralPath $driveRoot -Directory -Filter "mysql*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object { $candidates.Add($_.FullName) }

        foreach ($stackRel in @("laragon\bin\mysql", "wamp64\bin\mysql", "wamp\bin\mysql", "tools")) {
            $stackDir = Join-Path $driveRoot $stackRel
            if (Test-Path -LiteralPath $stackDir -PathType Container) {
                Get-ChildItem -LiteralPath $stackDir -Directory -Filter "mysql*" -ErrorAction SilentlyContinue |
                    Sort-Object Name -Descending |
                    ForEach-Object { $candidates.Add($_.FullName) }
            }
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
        foreach ($userSub in @("Downloads", "Desktop")) {
            $userDir = Join-Path $env:USERPROFILE $userSub
            if (Test-Path -LiteralPath $userDir -PathType Container) {
                Get-ChildItem -LiteralPath $userDir -Directory -Filter "mysql*" -ErrorAction SilentlyContinue |
                    Sort-Object Name -Descending |
                    ForEach-Object { $candidates.Add($_.FullName) }
            }
        }
        $scoopMysql = Join-Path $env:USERPROFILE "scoop\apps\mysql\current"
        if (Test-Path -LiteralPath $scoopMysql -PathType Container) {
            $candidates.Add($scoopMysql)
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $localMysql = Join-Path $env:LOCALAPPDATA "Programs\MySQL"
        if (Test-Path -LiteralPath $localMysql -PathType Container) {
            Get-ChildItem -LiteralPath $localMysql -Directory -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending |
                ForEach-Object { $candidates.Add($_.FullName) }
        }
    }

    if (Test-Path -LiteralPath $script:repoRoot -PathType Container) {
        Get-ChildItem -LiteralPath $script:repoRoot -Directory -Filter "mysql*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object { $candidates.Add($_.FullName) }
    }

    return $candidates
}

function Find-BestMySqlDir {
    param([string[]]$Candidates)
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $fallback = $null

    foreach ($candidate in $Candidates) {
        $resolved = Resolve-MySqlCandidatePath -Candidate $candidate
        if ($null -eq $resolved) { continue }
        if (-not $seen.Add($resolved)) { continue }

        $info = Get-MySqlVersionInfo -MySqlBase $resolved
        if ($info.Valid -and $info.Is84) {
            return @{ Path = $resolved; Info = $info }
        }
        if ($info.Valid -and $null -eq $fallback) {
            $fallback = @{ Path = $resolved; Info = $info }
        }
    }

    return $fallback
}

function Save-ResolvedMySqlDir {
    param([string]$ResolvedPath)
    New-Item -ItemType Directory -Force -Path $script:demoRoot | Out-Null
    [System.IO.File]::WriteAllText($script:cacheFile, $ResolvedPath, (New-Object System.Text.UTF8Encoding($false)))
}

function Resolve-MySqlDir {
    param([string]$Requested)

    $explicitList = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($Requested)) { $explicitList.Add($Requested) }
    if (-not [string]::IsNullOrWhiteSpace($env:MYSQL_DEMO_DIR)) { $explicitList.Add($env:MYSQL_DEMO_DIR) }
    if ($explicitList.Count -gt 0) {
        $explicitMatch = Find-BestMySqlDir -Candidates $explicitList.ToArray()
        if ($null -ne $explicitMatch) {
            Save-ResolvedMySqlDir -ResolvedPath $explicitMatch.Path
            if (-not $explicitMatch.Info.Is84) {
                Write-Warning "MySQL 8.4 tidak ditemukan; menggunakan MySQL $($explicitMatch.Info.Version) di $($explicitMatch.Path)."
            }
            return $explicitMatch.Path
        }
        Write-Warning "Path MySQL yang diberikan tidak valid atau tidak kompatibel ($($explicitList -join ', ')); mencoba deteksi otomatis."
    }

    $autoCandidates = @(Get-AutoMySqlCandidates)
    $autoMatch = Find-BestMySqlDir -Candidates $autoCandidates
    if ($null -ne $autoMatch) {
        Save-ResolvedMySqlDir -ResolvedPath $autoMatch.Path
        if (-not $autoMatch.Info.Is84) {
            Write-Warning "MySQL 8.4 tidak ditemukan; menggunakan MySQL $($autoMatch.Info.Version) di $($autoMatch.Path)."
        }
        return $autoMatch.Path
    }

    Write-Host ""
    Write-Host "MySQL 8.4 tidak ditemukan secara otomatis di sistem ini." -ForegroundColor Yellow
    Write-Host "Unduh Oracle MySQL 8.4: https://dev.mysql.com/downloads/mysql/8.4.html"
    Write-Host "Tempel path folder MySQL yang sudah ada (mis. C:\mysql-8.4.13-winx64), atau tekan Ctrl+C untuk keluar."

    while ($true) {
        $inputPath = Read-Host "Tempel path folder MySQL 8.4 yang berisi bin (mis. C:\mysql-8.4.13-winx64)"

        $resolved = Resolve-MySqlCandidatePath -Candidate $inputPath
        if ($null -eq $resolved) {
            Write-Warning "Folder tidak berisi bin\mysqld.exe, bin\mysql.exe, dan bin\mysqladmin.exe. Coba lagi."
            continue
        }

        $info = Get-MySqlVersionInfo -MySqlBase $resolved
        if ($info.Valid) {
            Save-ResolvedMySqlDir -ResolvedPath $resolved
            if (-not $info.Is84) {
                Write-Warning "MySQL 8.4 tidak ditemukan; menggunakan MySQL $($info.Version) di $resolved."
            }
            return $resolved
        }

        if ($info.Reason -eq "mariadb") {
            Write-Warning "MariaDB / XAMPP tidak kompatibel. Diperlukan Oracle MySQL 8.4 (atau minimal 8.0+)."
        }
        elseif ($info.Reason -eq "too_old") {
            Write-Warning "Versi MySQL $($info.Version) terlalu lama. Diperlukan MySQL 8.0+ / 8.4+."
        }
        else {
            Write-Warning "Gagal menjalankan atau membaca versi dari bin\mysqld.exe di $resolved. Coba lagi."
        }
    }
}

function Test-VenvPythonHealth {
    param([string]$PythonPath)
    if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) { return $false }
    $priorEA = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $PythonPath -c "import ctypes, ssl, pip" 2>$null
    $code = $LASTEXITCODE
    $ErrorActionPreference = $priorEA
    return ($code -eq 0)
}

function Ensure-PythonVenv {
    param([string]$BasePython)
    $localVenvDir = Join-Path $script:repoRoot ".venv"
    $localPy = Join-Path $localVenvDir "Scripts\python.exe"
    $fallbackVenvDir = Join-Path $env:LOCALAPPDATA "data-checker-airline\venv"
    $fallbackPy = Join-Path $fallbackVenvDir "Scripts\python.exe"
    $venvPy = $null

    if (Test-VenvPythonHealth -PythonPath $localPy) {
        $venvPy = $localPy
    }
    elseif (Test-VenvPythonHealth -PythonPath $fallbackPy) {
        Write-Warning "Using fallback virtual environment at $fallbackVenvDir."
        $venvPy = $fallbackPy
    }
    else {
        Write-Host "Creating Python virtual environment at .venv..."
        $priorEA = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $BasePython -m venv $localVenvDir 2>&1 | Out-Host
        $venvExit = $LASTEXITCODE
        $ErrorActionPreference = $priorEA
        if ($venvExit -eq 0 -and (Test-VenvPythonHealth -PythonPath $localPy)) {
            $venvPy = $localPy
        }
        else {
            Remove-Item -LiteralPath $localVenvDir -Recurse -Force -ErrorAction SilentlyContinue
            Write-Warning "Local .venv could not run cleanly (for example under a Low-MIC folder); creating venv at $fallbackVenvDir..."
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $fallbackVenvDir) | Out-Null
            $priorEA = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            & $BasePython -m venv $fallbackVenvDir 2>&1 | Out-Host
            $fallbackExit = $LASTEXITCODE
            $ErrorActionPreference = $priorEA
            if ($fallbackExit -ne 0 -or -not (Test-VenvPythonHealth -PythonPath $fallbackPy)) {
                throw "Failed to create working virtual environment at .venv or $fallbackVenvDir."
            }
            $venvPy = $fallbackPy
        }
    }

    $verStr = (& $venvPy -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
    $parts = $verStr -split '\.'
    $major = [int]$parts[0]
    $minor = [int]$parts[1]
    if ($major -lt 3 -or ($major -eq 3 -and $minor -lt 12)) {
        throw "Python >= 3.12 is required (detected Python $verStr)."
    }
    if ($major -gt 3 -or $minor -gt 12) {
        Write-Warning "Detected Python $verStr. This project is tested on Python 3.12; running on > 3.12 is allowed at your own risk."
    }

    $priorEA = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $venvPy -c "import fastapi, uvicorn, mysql.connector, pandas, httpx, pycountry" 2>$null
    $importExit = $LASTEXITCODE
    $ErrorActionPreference = $priorEA

    if ($importExit -ne 0) {
        Write-Host "Installing runtime dependencies into .venv..."
        $reqFile = Join-Path $script:repoRoot "backend\requirements-runtime.txt"
        $priorEA = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & $venvPy -m pip --isolated install --no-cache-dir --only-binary=:all: -r $reqFile 2>&1 | Out-Host
        $pipExit = $LASTEXITCODE
        if ($pipExit -ne 0 -and ($major -gt 3 -or $minor -gt 12)) {
            Write-Warning "Exact Python 3.12 wheel pins failed on Python $verStr; falling back to unpinned binary wheels..."
            & $venvPy -m pip --isolated install --no-cache-dir --only-binary=:all: fastapi uvicorn mysql-connector-python numpy pandas pycountry pydantic httpx 2>&1 | Out-Host
            $pipExit = $LASTEXITCODE
        }
        $ErrorActionPreference = $priorEA
        if ($pipExit -ne 0) {
            throw "pip install failed for backend\requirements-runtime.txt."
        }
    }
    return [string]$venvPy
}

function Test-MySqlPing {
    param([string]$MySqlAdminExe, [string]$DefaultsFile)
    $priorEA = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $null = & $MySqlAdminExe "--defaults-file=$DefaultsFile" --no-login-paths --skip-password ping 2>$null
    $code = $LASTEXITCODE
    $ErrorActionPreference = $priorEA
    return ($code -eq 0)
}

function Invoke-MySqlQuery {
    param([string]$MySqlExe, [string]$DefaultsFile, [string]$Sql)
    $errFile = [System.IO.Path]::GetTempFileName()
    try {
        $priorEA = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $output = $Sql | & $MySqlExe "--defaults-file=$DefaultsFile" --no-login-paths --skip-password --batch --skip-column-names 2>$errFile
        $code = $LASTEXITCODE
        $ErrorActionPreference = $priorEA
        if ($code -ne 0) {
            $errText = (Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue)
            throw "MySQL command failed ($DefaultsFile): $($output -join ' ') $errText"
        }
        return ($output -join "`n").Trim()
    }
    finally {
        Remove-Item -LiteralPath $errFile -ErrorAction SilentlyContinue
    }
}

function Test-MySqlDatadirMatch {
    param([string]$MySqlExe, [string]$DefaultsFile, [string]$ExpectedDataDir)
    $rawDataDir = (Invoke-MySqlQuery -MySqlExe $MySqlExe -DefaultsFile $DefaultsFile -Sql "SELECT @@datadir;").Replace("\\", "\")
    $actualNormalized = ([System.IO.Path]::GetFullPath($rawDataDir)).TrimEnd('\', '/')
    $expectedNormalized = ([System.IO.Path]::GetFullPath($ExpectedDataDir)).TrimEnd('\', '/')
    return ($actualNormalized -ieq $expectedNormalized)
}

function Ensure-MySqlInstance {
    param(
        [string]$Name,
        [int]$Port,
        [string]$MySqlBase,
        [string]$DefaultsRel,
        [string]$DataRel,
        [string]$LogRel
    )
    $mysqldExe = Join-Path $MySqlBase "bin\mysqld.exe"
    $mysqlExe = Join-Path $MySqlBase "bin\mysql.exe"
    $mysqlAdminExe = Join-Path $MySqlBase "bin\mysqladmin.exe"
    $defaultsFull = Join-Path $script:repoRoot $DefaultsRel
    $dataDir = Join-Path $script:repoRoot $DataRel
    $logFull = Join-Path $script:repoRoot $LogRel
    $mysqlSystemDir = Join-Path $dataDir "mysql"
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null

    if (-not (Test-Path -LiteralPath $mysqlSystemDir)) {
        Write-Host "Initializing $Name data directory ($DataRel)..."
        & $mysqldExe "--defaults-file=$defaultsFull" "--datadir=$dataDir" "--log-error=$logFull" --initialize-insecure
        if ($LASTEXITCODE -ne 0) {
            throw "mysqld --initialize-insecure failed for $Name. Check $LogRel."
        }
    }

    if (Test-MySqlPing -MySqlAdminExe $mysqlAdminExe -DefaultsFile $DefaultsRel) {
        if (-not (Test-MySqlDatadirMatch -MySqlExe $mysqlExe -DefaultsFile $DefaultsRel -ExpectedDataDir $dataDir)) {
            throw "Port $Port is already used by a different MySQL instance (expected datadir: $dataDir). Stop the conflicting MySQL service before running start-windows.ps1."
        }
        Write-Host "$Name is already running on 127.0.0.1:$Port."
        return
    }

    Write-Host "Starting $Name on 127.0.0.1:$Port..."
    $argLine = ('--defaults-file="{0}" --datadir="{1}" --log-error="{2}"' -f $defaultsFull, $dataDir, $logFull)
    $proc = Start-Process -FilePath $mysqldExe -ArgumentList $argLine -WorkingDirectory $script:repoRoot -WindowStyle Hidden -PassThru
    $script:startedInstances.Add(@{ IniRel = $DefaultsRel; DataDir = $dataDir; Process = $proc })

    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($proc.HasExited) {
            throw "$Name exited during startup. Check $LogRel."
        }
        if (Test-MySqlPing -MySqlAdminExe $mysqlAdminExe -DefaultsFile $DefaultsRel) {
            $matched = $false
            try {
                $matched = Test-MySqlDatadirMatch -MySqlExe $mysqlExe -DefaultsFile $DefaultsRel -ExpectedDataDir $dataDir
            }
            catch {
                $matched = $false
            }
            if ($matched) {
                Write-Host "$Name is ready on 127.0.0.1:$Port (PID $($proc.Id))."
                return
            }
        }
        Start-Sleep -Milliseconds 500
    }
    throw "$Name did not become ready on port $Port within 30 seconds. Check $LogRel."
}

function Ensure-MySqlSchemas {
    param([string]$MySqlBase)
    $mysqlExe = Join-Path $MySqlBase "bin\mysql.exe"
    $db1Ini = "demo-windows\DB1\my.ini"
    $db2Ini = "demo-windows\DB2\my.ini"

    $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db1Ini -Sql "CREATE DATABASE IF NOT EXISTS airline_source CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;"
    $db1Count = [int](Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db1Ini -Sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='airline_source' AND table_name IN ('source_runs', 'source_records');")
    if ($db1Count -lt 2) {
        Write-Host "Applying db1_source.sql to DB1 (airline_source)..."
        $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db1Ini -Sql "USE airline_source;`nSOURCE backend/src/store/sql/split/db1_source.sql;"
    }
    $db1UsersSql = @"
CREATE USER IF NOT EXISTS 'airline_ingest'@'127.0.0.1' IDENTIFIED BY 'demo_ingest';
CREATE USER IF NOT EXISTS 'airline_ingest'@'localhost' IDENTIFIED BY 'demo_ingest';
CREATE USER IF NOT EXISTS 'airline_source_reader'@'127.0.0.1' IDENTIFIED BY 'demo_source_reader';
CREATE USER IF NOT EXISTS 'airline_source_reader'@'localhost' IDENTIFIED BY 'demo_source_reader';
GRANT SELECT, INSERT, UPDATE, DELETE ON airline_source.* TO 'airline_ingest'@'127.0.0.1', 'airline_ingest'@'localhost';
GRANT SELECT ON airline_source.* TO 'airline_source_reader'@'127.0.0.1', 'airline_source_reader'@'localhost';
FLUSH PRIVILEGES;
"@
    $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db1Ini -Sql $db1UsersSql

    $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql "CREATE DATABASE IF NOT EXISTS airline_dashboard CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;"
    $db2Count = [int](Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='airline_dashboard' AND table_name IN ('runs', 'flights', 'summaries');")
    if ($db2Count -lt 3) {
        Write-Host "Applying db2_dashboard.sql to DB2 (airline_dashboard)..."
        $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql "USE airline_dashboard;`nSOURCE backend/src/store/sql/split/db2_dashboard.sql;"
    }
    $builderCount = [int](Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='airline_dashboard' AND table_name='builder_checkpoints';")
    if ($builderCount -lt 1) {
        Write-Host "Applying db2_builder.sql to DB2 (airline_dashboard)..."
        $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql "USE airline_dashboard;`nSOURCE backend/src/store/sql/split/db2_builder.sql;"
    }
    $db2UsersSql = @"
CREATE USER IF NOT EXISTS 'airline_dashboard_reader'@'127.0.0.1' IDENTIFIED BY 'demo_dashboard_reader';
CREATE USER IF NOT EXISTS 'airline_dashboard_reader'@'localhost' IDENTIFIED BY 'demo_dashboard_reader';
CREATE USER IF NOT EXISTS 'airline_builder'@'127.0.0.1' IDENTIFIED BY 'demo_builder';
CREATE USER IF NOT EXISTS 'airline_builder'@'localhost' IDENTIFIED BY 'demo_builder';
GRANT SELECT ON airline_dashboard.* TO 'airline_dashboard_reader'@'127.0.0.1', 'airline_dashboard_reader'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON airline_dashboard.* TO 'airline_builder'@'127.0.0.1', 'airline_builder'@'localhost';
FLUSH PRIVILEGES;
"@
    $null = Invoke-MySqlQuery -MySqlExe $mysqlExe -DefaultsFile $db2Ini -Sql $db2UsersSql
}

function Assert-DemoBackendEnv {
    $envPath = Join-Path $script:repoRoot "backend\.env"
    $envExists = Test-Path -LiteralPath $envPath -PathType Leaf
    $fileSettings = @{}
    if ($envExists) {
        foreach ($line in (Get-Content -LiteralPath $envPath -Encoding UTF8)) {
            $trimmed = $line.Trim()
            if (-not $trimmed -or $trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) { continue }
            $idx = $trimmed.IndexOf("=")
            $key = $trimmed.Substring(0, $idx).Trim()
            $val = $trimmed.Substring($idx + 1).Trim()
            if (-not $fileSettings.ContainsKey($key)) {
                $fileSettings[$key] = $val
            }
        }
    }
    $expected = [ordered]@{
        "SOURCE_DB_HOST"        = "127.0.0.1"
        "SOURCE_DB_PORT"        = "3307"
        "SOURCE_DB_DATABASE"    = "airline_source"
        "DASHBOARD_DB_HOST"     = "127.0.0.1"
        "DASHBOARD_DB_PORT"     = "3308"
        "DASHBOARD_DB_DATABASE" = "airline_dashboard"
    }
    foreach ($key in $expected.Keys) {
        $procVal = [Environment]::GetEnvironmentVariable($key, "Process")
        if ($null -ne $procVal) {
            if ($procVal -ne $expected[$key]) {
                throw "Process environment variable $key='$procVal' overrides the Windows demo setting (expected '$($expected[$key])'). Unset non-demo database environment variables before running start-windows.ps1."
            }
        }
        elseif ($envExists) {
            $actual = if ($fileSettings.ContainsKey($key)) { $fileSettings[$key] } else { "" }
            if ($actual -ne $expected[$key]) {
                throw "Existing backend\.env does not target the Windows demo databases ($key='$actual', expected '$($expected[$key])'). Back up or update backend\.env before running start-windows.ps1."
            }
        }
    }
}

function Ensure-BackendEnv {
    param([string]$VenvPython)
    $envPath = Join-Path $script:repoRoot "backend\.env"
    if (Test-Path -LiteralPath $envPath -PathType Leaf) {
        Assert-DemoBackendEnv
        Write-Host "Using existing backend\.env."
        return
    }
    Write-Host "Generating backend\.env with a fresh ETL_CONTROL_TOKEN..."
    $token = (& $VenvPython -c "import secrets; print(secrets.token_hex(32))").Trim()
    $envLines = @(
        "SOURCE_DB_HOST=127.0.0.1",
        "SOURCE_DB_PORT=3307",
        "SOURCE_DB_DATABASE=airline_source",
        "SOURCE_DB_USER=airline_ingest",
        "SOURCE_DB_PASSWORD=demo_ingest",
        "SOURCE_DB_READER_USER=airline_source_reader",
        "SOURCE_DB_READER_PASSWORD=demo_source_reader",
        "",
        "DASHBOARD_DB_HOST=127.0.0.1",
        "DASHBOARD_DB_PORT=3308",
        "DASHBOARD_DB_DATABASE=airline_dashboard",
        "DASHBOARD_DB_USER=airline_dashboard_reader",
        "DASHBOARD_DB_PASSWORD=demo_dashboard_reader",
        "DASHBOARD_DB_WRITER_USER=airline_builder",
        "DASHBOARD_DB_WRITER_PASSWORD=demo_builder",
        "",
        "HUBNET_BASE_URL=http://127.0.0.1:8100",
        "HUBNET_USER=simulasi",
        "HUBNET_PASS=simulasi",
        "FRONTEND_ORIGINS=http://localhost:8080,http://127.0.0.1:8080",
        "SIMULATION_MODE=true",
        "ETL_BASE_URL=http://127.0.0.1:8001",
        "ETL_CONTROL_TOKEN=$token"
    ) -join "`r`n"
    [System.IO.File]::WriteAllText($envPath, $envLines + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
}

function Start-SampleMonthSeeder {
    param([string]$VenvPython, [string]$Month)
    $seederCode = @"
import json, os, subprocess, sys, time, urllib.request
deadline = time.time() + 45
while time.time() < deadline:
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/api/months', timeout=2) as r:
            data = json.loads(r.read().decode('utf-8'))
        urllib.request.urlopen('http://127.0.0.1:8001/docs', timeout=2).close()
        published_months = {item.get('month') for item in (data.get('months') or []) if isinstance(item, dict)}
        if '$Month' in published_months:
            sys.exit(0)
        trigger_env = dict(os.environ)
        trigger_env['ETL_BASE_URL'] = 'http://127.0.0.1:8001'
        result = subprocess.run(
            [sys.executable, 'backend/src/trigger_etl.py', '--month', '$Month'],
            check=False,
            env=trigger_env,
        )
        if result.returncode != 0:
            print(f'Sample month seeding failed for $Month (trigger_etl.py exited with {result.returncode}).', file=sys.stderr, flush=True)
            sys.exit(result.returncode)
        sys.exit(0)
    except SystemExit:
        raise
    except Exception:
        time.sleep(0.5)
print('Sample month seeding timed out after 45s waiting for local services on ports 8000 and 8001.', file=sys.stderr, flush=True)
sys.exit(1)
"@
    $encoded = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($seederCode))
    $argLine = "-c `"import base64; exec(base64.b64decode('$encoded').decode('utf-8'))`""
    return (Start-Process -FilePath $VenvPython -ArgumentList $argLine -WorkingDirectory $script:repoRoot -NoNewWindow -PassThru)
}

Push-Location $repoRoot
try {
    Assert-DemoBackendEnv
    New-Item -ItemType Directory -Force -Path (Join-Path $demoRoot "tmp") | Out-Null
    $resolvedMySql = Resolve-MySqlDir -Requested $MySqlDir
    Write-Host "Using MySQL at: $resolvedMySql"

    $venvPython = Ensure-PythonVenv -BasePython $Python

    Ensure-MySqlInstance -Name "DB1" -Port 3307 -MySqlBase $resolvedMySql `
        -DefaultsRel "demo-windows\DB1\my.ini" `
        -DataRel "backend\results\mysql-demo\DB1\data" `
        -LogRel "backend\results\mysql-demo\DB1\mysql.log"

    Ensure-MySqlInstance -Name "DB2" -Port 3308 -MySqlBase $resolvedMySql `
        -DefaultsRel "demo-windows\DB2\my.ini" `
        -DataRel "backend\results\mysql-demo\DB2\data" `
        -LogRel "backend\results\mysql-demo\DB2\mysql.log"

    Ensure-MySqlSchemas -MySqlBase $resolvedMySql
    Ensure-BackendEnv -VenvPython $venvPython

    if ($SetupOnly) {
        Write-Host "Windows setup is ready (.venv, DB1:3307, DB2:3308, schemas, backend\.env)."
        return
    }

    if ($SeedSampleMonth -and $MonthFile.Count -gt 0) {
        $firstMonth = ($MonthFile[0] -split "=")[0]
        if (-not [string]::IsNullOrWhiteSpace($firstMonth)) {
            $seederProcess = Start-SampleMonthSeeder -VenvPython $venvPython -Month $firstMonth
        }
    }

    & (Join-Path $repoRoot "start-local.ps1") -Python $venvPython -MonthFile $MonthFile
}
finally {
    if ($null -ne $seederProcess -and -not $seederProcess.HasExited) {
        try { Stop-Process -Id $seederProcess.Id -Force -ErrorAction SilentlyContinue } catch { }
    }
    if (-not $SetupOnly -and $startedInstances.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace($resolvedMySql)) {
        $mysqlExe = Join-Path $resolvedMySql "bin\mysql.exe"
        $mysqlAdminExe = Join-Path $resolvedMySql "bin\mysqladmin.exe"
        for ($i = $startedInstances.Count - 1; $i -ge 0; $i--) {
            $item = $startedInstances[$i]
            if ($null -eq $item.Process -or $item.Process.HasExited) { continue }
            $owned = $false
            try {
                $owned = Test-MySqlDatadirMatch -MySqlExe $mysqlExe -DefaultsFile $item.IniRel -ExpectedDataDir $item.DataDir
            }
            catch {
                $owned = $false
            }
            if (-not $owned) {
                Write-Warning "Skipping shutdown for $($item.IniRel): active MySQL datadir does not match $($item.DataDir)."
                continue
            }
            Write-Host "Shutting down MySQL instance ($($item.IniRel))..."
            $priorEA = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $null = & $mysqlAdminExe "--defaults-file=$($item.IniRel)" --no-login-paths --skip-password shutdown 2>$null
            $ErrorActionPreference = $priorEA
        }
    }
    Pop-Location
}
