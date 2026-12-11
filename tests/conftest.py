# -*- coding: utf-8 -*-
"""Общие фикстуры тестов: изоляция APPDATA + путь к корню проекта."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture
def appdata(tmp_path, monkeypatch):
    """Изолированный %APPDATA% (settings.json не трогает реальные настройки)."""
    d = tmp_path / "AppData"
    d.mkdir()
    monkeypatch.setenv("APPDATA", str(d))
    return d
