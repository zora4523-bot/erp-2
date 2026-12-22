@echo off
setlocal
chcp 65001 >nul
if not defined DEVECO_HOME set "DEVECO_HOME=%ProgramFiles%\Huawei\DevEco Studio"
set "DEVECO_SDK_HOME=%DEVECO_HOME%\sdk"
set "JAVA_HOME=%DEVECO_HOME%\jbr"
set "NODE_HOME=%DEVECO_HOME%\tools\node"
set "PATH=%NODE_HOME%;%JAVA_HOME%\bin;%DEVECO_HOME%\tools\ohpm\bin;%DEVECO_HOME%\tools\hvigor\bin;%PATH%"
set "MODE=debug"
if "%1"=="release" set "MODE=release"
if not "%1"=="%MODE%" exit /b 1
if not "%2"=="" if not "%2"=="--compile-only" exit /b 1
node tools\check-build.mjs %MODE% %2
if errorlevel 1 exit /b 1
call ohpm.bat install --all
if errorlevel 1 exit /b 1
call hvigorw.bat --mode module -p module=entry@default -p product=default -p buildMode=%MODE% assembleHap --no-daemon
exit /b %errorlevel%
