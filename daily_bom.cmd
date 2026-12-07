@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "bom_exe=%~dp0parts_name_ingest_v0.1.4.exe"
set "bom_config=%~dp0batch_config.json"
if exist "%~dp0db_update_config.json" set "bom_config=%~dp0db_update_config.json"
if not exist "%bom_exe%" (
  echo ERROR: Missing "%bom_exe%"
  exit /b 2
)
if not exist "%bom_config%" (
  echo ERROR: Missing "%bom_config%"
  exit /b 2
)
"%bom_exe%" --config "%bom_config%" %*
set "bom_exit=%errorlevel%"
echo BOM exit code: %bom_exit%
exit /b %bom_exit%
