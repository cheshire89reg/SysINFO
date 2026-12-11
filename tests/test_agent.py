# -*- coding: utf-8 -*-
"""Unit-тесты agent: разбор JSON-снимков (без запуска .NET-процесса).

Запускается только _fetch_rows/read_sensors/read_sensors_str — они читают
готовый JSON-файл. ensure_agent/stop_agent (Popen, UAC) — интеграция,
тестируются вручную test_agent_fan.py в корне.
"""
import json
import os
import time

import pytest

from sysinfo import agent


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """Переопределяет пути обоих JSON-файлов на tmp-каталог."""
    normal = tmp_path / "normal.json"
    elev = tmp_path / "elev.json"
    monkeypatch.setattr(agent, "json_path", lambda: str(normal))
    monkeypatch.setattr(agent, "json_path_elevated", lambda: str(elev))
    monkeypatch.setattr(agent, "_maybe_recover", lambda: None)
    return {"normal": normal, "elev": elev}


def _write(path, sensors):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"sensors": sensors}, f)


def test_no_file_empty(snapshot):
    assert agent.read_sensors() == []
    assert agent.read_sensors_str() == []
    assert agent.available() is False


def test_parses_rows(snapshot):
    _write(snapshot["normal"], [
        {"hw": "NVIDIA", "hwtype": "GpuNvidia", "name": "Fan Speed",
         "type": "Fan", "value": 2500.5},
        {"hw": "Memory", "hwtype": "DRAM", "name": "DIMM #1 PartNumber",
         "type": "String", "value": 0, "strval": "KSA6RF8W0B"},
    ])
    rows = agent.read_sensors()
    assert len(rows) == 2
    hw, hwtype, name, stype, value = rows[0]
    assert hw == "NVIDIA" and stype == "Fan"
    assert value == pytest.approx(2500.5)
    # strval-строка: value = 0
    assert rows[1][4] == 0
    # read_sensors_str сохраняет 6-е поле
    strrows = agent.read_sensors_str()
    assert strrows[1][5] == "KSA6RF8W0B"


def test_stale_file_ignored(snapshot):
    _write(snapshot["normal"], [
        {"hw": "X", "hwtype": "Y", "name": "n", "type": "t", "value": 1.0}])
    # устарелый mtime (20 с назад) — снимок невалиден
    old = time.time() - 20
    os.utime(snapshot["normal"], (old, old))
    assert agent.read_sensors() == []


def test_fresh_wins_over_stale(snapshot):
    """Свежий снимок (из двух файлов) берётся, а не старший по пути."""
    _write(snapshot["normal"], [
        {"hw": "old", "hwtype": "Y", "name": "n", "type": "t", "value": 1.0}])
    old = time.time() - 10
    os.utime(snapshot["normal"], (old, old))
    _write(snapshot["elev"], [
        {"hw": "new", "hwtype": "Y", "name": "n", "type": "t", "value": 2.0}])
    rows = agent.read_sensors()
    assert len(rows) == 1
    assert rows[0][0] == "new"


def test_bad_json_ignored(snapshot):
    with open(snapshot["normal"], "w", encoding="utf-8") as f:
        f.write("{not json")
    assert agent.read_sensors() == []


def test_bad_rows_skipped(snapshot):
    _write(snapshot["normal"], [
        {"hw": "ok", "hwtype": "Y", "name": "n", "type": "t", "value": 1.0},
        {"hw": "bad", "value": "oops"},   # нет полей → пропускается
        {"hw": "bad2", "hwtype": "Y", "name": "n", "type": "t",
         "value": "not-a-number"},
    ])
    rows = agent.read_sensors()
    assert len(rows) == 1
    assert rows[0][0] == "ok"
