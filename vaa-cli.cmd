@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "PYTHONPATH=%~dp0src"
python -X utf8 -m vaa.diagnostics %*
set "vaa_exit=%ERRORLEVEL%"
popd
exit /b %vaa_exit%
