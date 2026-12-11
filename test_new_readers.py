# -*- coding: utf-8 -*-
"""Быстрый прогон новых ридеров против свежего снимка агента (dev-режим).

Запускает non-elevated агента, ждёт снимок, печатает:
  board_voltages / board_temps / fan_pwm / dram_speed_mts / dram_details
  + gpu_status() (nvidia-smi, такты).
SuperIO и DIMM-детали появятся только если в снимке есть такие строки
(non-elevated — SuperIO/температуры DIMM могут быть; детали SPD — только
elevated). Всё best-effort.
"""
import os, sys, time
DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR)
from sysinfo import agent
from sysinfo import sensors

print("agent exe:", agent.agent_exe_path())
print("json path:", agent.json_path())

# чистый старт
agent.stop_agent()
try:
    os.remove(agent.json_path())
except OSError:
    pass

agent.ensure_agent()
print("agent proc:", agent._proc)

ok = False
rows = []
for i in range(20):
    time.sleep(1)
    rows = agent.read_sensors()
    if rows:
        print(f"[{i+1}s] снимок: {len(rows)} строк")
        ok = True
        break
if not ok:
    print("FAIL: нет снимка за 20 с")
    agent.stop_agent()
    sys.exit(1)

print("\n== типы hw ==")
seen = {}
for hw, hwtype, nm, st, v in rows:
    seen.setdefault(hwtype, 0)
    seen[hwtype] += 1
for k in sorted(seen):
    print(f"  {k}: {seen[k]}")

print("\n== board_voltages() ==")
for nm, v in sensors.board_voltages():
    print(f"  {nm}: {v:.3f} В")

print("\n== board_temps() ==")
for nm, v in sensors.board_temps():
    print(f"  {nm}: {v:.1f} °C")

print("\n== fan_pwm() ==")
for nm, v in sensors.fan_pwm():
    print(f"  {nm}: {v:.0f} %")

print("\n== DRAM-детали ==")
print("  dram_speed_mts():", sensors.dram_speed_mts())
print("  dram_details_by_slot():", sensors.dram_details_by_slot())
# строковый снимок (strval)
strrows = agent.read_sensors_str()
dram_str = [r for r in strrows if r[1] == "DRAM"]
print(f"  строк hwtype DRAM: {len(dram_str)}")
for r in dram_str:
    print("   ", r)

print("\n== gpu_status() ==")
g = sensors.gpu_status()
if g:
    print("  tuple len:", len(g))
    print("  temp,util,memU,memT,power,fan,coreclk,memclk =", g)
else:
    print("  None (NVIDIA недоступен?)")

agent.stop_agent()
print("\nDONE")
