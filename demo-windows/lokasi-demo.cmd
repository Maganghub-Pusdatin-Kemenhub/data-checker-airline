@echo off
rem Keep these settings in the current Command Prompt and its child processes.
set "demoMySqlFolder=%~1"
if not defined demoMySqlFolder set /p "demoMySqlFolder=Tempel path folder MySQL yang berisi bin: "
if not defined demoMySqlFolder goto missing-mysql
set "demoMySqlFolder=%demoMySqlFolder:"=%"
if not defined demoMySqlFolder goto missing-mysql
for %%D in ("%demoMySqlFolder%") do set "demoMySqlFolder=%%~fD"
if not exist "%demoMySqlFolder%\bin\mysqld.exe" goto missing-mysql
if not exist "%demoMySqlFolder%\bin\mysql.exe" goto missing-mysql
if not exist "%demoMySqlFolder%\bin\mysqladmin.exe" goto missing-mysql
if not exist "%~dp0DB1\my.ini" goto missing-options
if not exist "%~dp0DB2\my.ini" goto missing-options

rem Discard inherited application settings before choosing the two local servers.
for %%P in (MYSQL_ SOURCE_DB_ DASHBOARD_DB_ HUBNET_ FAKE_HUBNET_ ETL_) do (
    for /f "tokens=1 delims==" %%V in ('set %%P 2^>nul') do set "%%V="
)
set "DATA_FILE="
set "PYTHONHOME="
set "PYTHONPATH="
set "FRONTEND_ORIGINS=http://localhost:8080,http://127.0.0.1:8080"
set "SIMULATION_MODE=true"
set "SOURCE_DB_HOST=127.0.0.1"
set "SOURCE_DB_PORT=3307"
set "SOURCE_DB_DATABASE=airline_source"
set "DASHBOARD_DB_HOST=127.0.0.1"
set "DASHBOARD_DB_PORT=3308"
set "DASHBOARD_DB_DATABASE=airline_dashboard"
set "HUBNET_BASE_URL=http://127.0.0.1:8100"
set "ETL_BASE_URL=http://127.0.0.1:8001"

for %%D in ("%~dp0..\backend\results") do set "RESULTS_DIR=%%~fD"
set "TEMP=%RESULTS_DIR%\mysql-demo\tmp"
set "TMP=%TEMP%"
set "MYSQL_DEMO_BIN=%demoMySqlFolder%\bin"
set DB1=--defaults-file="%~dp0DB1\my.ini" --basedir="%demoMySqlFolder%" --datadir="%RESULTS_DIR%\mysql-demo\DB1\data" --log-error="%RESULTS_DIR%\mysql-demo\DB1\mysql.log"
set DB2=--defaults-file="%~dp0DB2\my.ini" --basedir="%demoMySqlFolder%" --datadir="%RESULTS_DIR%\mysql-demo\DB2\data" --log-error="%RESULTS_DIR%\mysql-demo\DB2\mysql.log"
set "demoMySqlFolder="

echo Program MySQL "%MYSQL_DEMO_BIN%"
echo DB1 pada port 3307
echo   Pengaturan "%~dp0DB1\my.ini"
echo   Data "%RESULTS_DIR%\mysql-demo\DB1\data"
echo   Log "%RESULTS_DIR%\mysql-demo\DB1\mysql.log"
echo DB2 pada port 3308
echo   Pengaturan "%~dp0DB2\my.ini"
echo   Data "%RESULTS_DIR%\mysql-demo\DB2\data"
echo   Log "%RESULTS_DIR%\mysql-demo\DB2\mysql.log"
exit /b 0

:missing-mysql
set "demoMySqlFolder="
echo Pilih folder MySQL yang berisi bin\mysqld.exe, bin\mysql.exe, dan bin\mysqladmin.exe. 1>&2
exit /b 1

:missing-options
set "demoMySqlFolder="
echo Folder demo-windows harus berisi DB1\my.ini dan DB2\my.ini. 1>&2
exit /b 1
