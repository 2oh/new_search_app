@echo off
setlocal
set "spec_exe=%~dp0specification_update.exe"
set "spec_config=%~dp0specification_config.json"
if exist "%~dp0db_update_config.json" set "spec_config=%~dp0db_update_config.json"
if not exist "%spec_exe%" (
  echo ERROR: Missing "%spec_exe%"
  exit /b 2
)
if not exist "%spec_config%" (
  echo ERROR: Missing "%spec_config%"
  exit /b 2
)
"%spec_exe%" --config "%spec_config%"
exit /b %errorlevel%
