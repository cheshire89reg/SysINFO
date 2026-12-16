@echo off
rem SysINFO GPU Stress build (MSVC + Windows SDK, x64)
setlocal
call "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul 2>&1
cd /d "D:\projects\SysINFO\gpustress"
set "SDKINC=C:\Program Files (x86)\Windows Kits\10\Include\10.0.26100.0"
set "SDKLIB=C:\Program Files (x86)\Windows Kits\10\Lib\10.0.26100.0"
if not exist Bin mkdir Bin
cl /nologo /O2 /DUNICODE /DWIN32_LEAN_AND_MEAN /I "%SDKINC%\um" /I "%SDKINC%\shared" GPUStress.cpp /Fe:Bin\GPUStress.exe /link /LIBPATH:"%SDKLIB%\um\x64" /SUBSYSTEM:CONSOLE
echo CL_EXIT=%errorlevel%
endlocal
