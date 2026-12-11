# -*- coding: utf-8 -*-
"""Точка входа `python -m sysinfo` (и console_scripts из pyproject.toml).

Та же main(), что и computer_info.py (для PyInstaller-сборки).
"""
from sysinfo.app import main

if __name__ == "__main__":
    main()
