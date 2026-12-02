@echo off
setlocal
if not exist "%~dp0daily_specification.cmd" (
  echo ERROR: Missing "%~dp0daily_specification.cmd"
  pause
  exit /b 2
)
call "%~dp0daily_specification.cmd"
set "spec_exit=%errorlevel%"
echo.
echo Finished. Exit code: %spec_exit%
pause
exit /b %spec_exit%
