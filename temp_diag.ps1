$ErrorActionPreference = "SilentlyContinue"
Write-Output '=== CPU ==='
(Get-CimInstance Win32_Processor | Select-Object -First 1).Name

Write-Output '=== namespaces (wmi/ohm/lhm) ==='
Get-CimNamespace | Where-Object { $_.Name -match 'wmi|OpenHardware|LibreHardware|ASUS|Intel|AMD' } |
    ForEach-Object { $_.Name }

Write-Output '=== root/wmi temperature classes ==='
Get-CimClass -Namespace root/wmi |
    Where-Object { $_.Name -match 'Temperature|Thermal' } |
    ForEach-Object { $_.Name }

Write-Output '=== Win32_TemperatureProbe ==='
$p = Get-CimInstance Win32_TemperatureProbe
if ($p) { $p | ForEach-Object { "$($_.Name) = $($_.CurrentTemperature)" } } else { 'none' }

Write-Output '=== root/wmi MSTeem.Temperature2 instances ==='
$m2 = Get-CimInstance -Namespace root/wmi -ClassName 'MSTeem.Temperature2'
if ($m2) { $m2 | Select-Object -First 8 InstanceName, Temperature, InstanceHealth | Format-Table | Out-String } else { 'none/error' }

Write-Output '=== root/wmi MSTeem.Temperature1 instances ==='
$m1 = Get-CimInstance -Namespace root/wmi -ClassName 'MSTeem.Temperature1'
if ($m1) { $m1 | Select-Object -First 8 InstanceName, Temperature | Format-Table | Out-String } else { 'none/error' }

Write-Output '=== OpenHardwareMonitor ==='
try {
    (Get-CimClass -Namespace root/OpenHardwareMonitor -ErrorAction Stop |
        Select-Object -First 5 -ExpandProperty Name) -join ", "
} catch { 'no OHM namespace' }

Write-Output '=== nvidia-smi ==='
try { nvidia-smi --query-gpu=temperature.gpu --format=csv,noheader 2>&1 | Out-String } catch { 'no nvidia-smi' }
