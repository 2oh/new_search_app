@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 exit /b 2

call :run_job daily_pdf_index.cmd "PDF index"
set "pdf_exit=%errorlevel%"
call :run_job daily_bom.cmd "BOM"
set "bom_exit=%errorlevel%"
call :run_job daily_specification.cmd "Specification"
set "spec_exit=%errorlevel%"

popd
echo.
echo DB update exit codes: PDF=%pdf_exit% BOM=%bom_exit% Specification=%spec_exit%
if not "%pdf_exit%"=="0" exit /b %pdf_exit%
if not "%bom_exit%"=="0" exit /b %bom_exit%
exit /b %spec_exit%

:run_job
echo.
echo === %~2 ===
if not exist "%~1" (
  echo ERROR: Missing "%~1"
  exit /b 2
)
call "%~1"
exit /b %errorlevel%
