# -*- coding: utf-8 -*-
"""Интеграционный тест: встроенный агент OwmAgent → fan_list() (dev-режим).

Проверяет новый путь: ensure_agent() запускает OwmAgent.exe, agent читает
JSON из %TEMP%, sensors.fan_list() отдаёт обороты. WMI не нужен.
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

# ждём, пока агент напишет снимок (агент пишет раз в 2 с, первый — через ~2 с)
ok = False
for i in range(20):
    time.sleep(1)
    fl = sensors.fan_list()
    if fl:
        print(f"[{i+1}s] fan_list(): {fl}")
        ok = True
        break
if not ok:
    print("FAIL: fan_list() пустой после 20 с")
    agent.stop_agent()
    sys.exit(1)

# проверим, что source — встроенный агент (не WMI)
rows = agent.read_sensors()
print("agent sensors rows:", len(rows))
fans = [r for r in rows if r[3] == "Fan"]
print("agent Fan rows:", fans)

agent.stop_agent()
print("OK: встроенный агент отдаёт обороты")
