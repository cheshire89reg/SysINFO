# -*- coding: utf-8 -*-
"""Слой сенсоров: Windows → _sensors_win (WMI/PDH/DXGI/OwmAgent),
Linux → _sensors_linux (hwmon/thermal/DMI/RAPL/psutil/nvidia-smi).

Оба бэкенда реализуют один и тот же публичный контракт (30 функций).
UI-модули импортируют из sysinfo.sensors — здесь мы реэкспортируем
все имена из нужного бэкенда.
"""
import os as _os

if _os.name == "nt":
    from sysinfo._sensors_win import *       # noqa: F401 F403
    from sysinfo._sensors_win import (
        gb, fmt_temp, fmt_freq, fmt_pct, fmt_rate, fmt_uptime,
        batt_time_str, board_voltages, board_temps,
        dram_speed_mts, dram_details_by_slot, fan_list, fan_pwm,
        cpu_core_temps, cpu_temp_c, cpu_power_w, ram_temp_c,
        gpu_vram, gpu_temp_fallback, gpu_status, gpu_list, net_speed,
        disk_speed, disk_busy, top_processes, battery_info,
        tray_temp, get_info, fast_info, report_text,
    )
else:
    from sysinfo._sensors_linux import *     # noqa: F401 F403
    from sysinfo._sensors_linux import (
        gb, fmt_temp, fmt_freq, fmt_pct, fmt_rate, fmt_uptime,
        batt_time_str, board_voltages, board_temps,
        dram_speed_mts, dram_details_by_slot, fan_list, fan_pwm,
        cpu_core_temps, cpu_temp_c, cpu_power_w, ram_temp_c,
        gpu_vram, gpu_temp_fallback, gpu_status, gpu_list, net_speed,
        disk_speed, disk_busy, top_processes, battery_info,
        tray_temp, get_info, fast_info, report_text,
    )
