$ErrorActionPreference = "Continue"
Set-Location D:\projects\SysINFO

# 1) Компиляция
& C:\Python315\python.exe -m py_compile computer_info.py
if ($LASTEXITCODE -ne 0) { Write-Output "COMPILE FAIL"; exit 1 }
Write-Output "COMPILE OK"

# 2) Проверка хелпера tray_temp() вне GUI
& C:\Python315\python.exe -c "from sysinfo.sensors import tray_temp; print('RESULT:', tray_temp())"
if ($LASTEXITCODE -ne 0) { Write-Output "HELPER RUN FAIL"; exit 1 }
Write-Output "HELPER RUN OK"
