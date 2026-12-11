# -*- coding: utf-8 -*-
"""Быстрая проверка синглтона без GUI: два экземпляра события."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import importlib
# 1) синтаксис всех модулей
import py_compile
for f in ["sysinfo/__init__.py", "sysinfo/app.py", "sysinfo/sensors.py",
          "sysinfo/singleton.py", "sysinfo/theme.py", "sysinfo/storage.py",
          "sysinfo/cards.py", "sysinfo/tray.py", "sysinfo/icons.py",
          "computer_info.py", "verify_theme.py", "test_settings.py",
          "drag_verify.py", "tray_verify.py"]:
    py_compile.compile(f, doraise=True)
    print("compile ok:", f)

# 2) версия из одного места
import sysinfo
print("version:", sysinfo.__version__, "| title:", sysinfo.APP_TITLE)
assert sysinfo.APP_TITLE == "SystemINFO v1.0"

# 3) singleton: первый владеет, второй — нет
from sysinfo.singleton import SingleInstance
with SingleInstance() as owns1:
    print("instance #1 owns:", owns1)
    assert owns1 is True
    with SingleInstance() as owns2:
        print("instance #2 owns:", owns2)
        assert owns2 is False
# после выхода из with первого — событие закрыто, новый может стать владельцем
with SingleInstance() as owns3:
    print("instance #3 (after close) owns:", owns3)
    assert owns3 is True

print("ALL SINGLETON CHECKS PASSED")
