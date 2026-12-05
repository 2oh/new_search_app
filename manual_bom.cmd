@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 exit /b 2
set "result="
if not exist daily_bom.cmd (
  echo ERROR: Missing daily_bom.cmd
  set "result=2"
) else (
  call daily_bom.cmd %*
)
if not defined result set "result=%errorlevel%"
popd
echo.
echo Finished. Exit code: %result%
pause
exit /b %result%
