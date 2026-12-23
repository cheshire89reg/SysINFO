# -*- coding: utf-8 -*-
"""Сбор информации о системе: WMI, nvidia-smi, psutil, DXGI.

Все источники защищены от сбоев — недоступное значение → 0/"—".
"""
import csv
import io
import os
import re
import socket
import subprocess
import sys
import time
import threading
import platform

import wmi
import psutil

from sysinfo import APP_TITLE
from sysinfo import agent

# Запускать дочерние процессы (nvidia-smi, powershell) без console-окна:
# иначе у windowed-exe на экран «вылезает» мигающее пустое консольное окно.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ── форматирование ─────────────────────────────────────────
def gb(n):
    return f"{n / 1024**3:.0f} ГБ" if n else "—"

def fmt_temp(t):
    """Температура °C: '46 °C' или '—', если источник недоступен."""
    return f"{t:.0f} °C" if t else "—"

def fmt_freq(mhz):
    """Частота CPU: '4,7 ГГц' или '4700 МГц', или '—'."""
    try:
        m = int(mhz)
    except (TypeError, ValueError):
        return "—"
    if m <= 0:
        return "—"
    if m >= 1000:
        return f"{(m / 1000):.1f}".replace(".", ",") + " ГГц"
    return f"{m} МГц"

def fmt_pct(p):
    """Процент: '46 %' или '—'."""
    return f"{p:.0f} %" if p is not None else "—"

def fmt_rate(bps):
    """Скорость: байт/с → 'КБ/с' / 'МБ/с' / 'ГБ/с'."""
    try:
        b = float(bps)
    except (TypeError, ValueError):
        return "—"
    if b < 0:
        b = 0.0
    if b >= 1024**3:
        return f"{b / 1024**3:.1f}".replace(".", ",") + " ГБ/с"
    if b >= 1024**2:
        return f"{b / 1024**2:.1f}".replace(".", ",") + " МБ/с"
    if b >= 1024:
        return f"{b / 1024:.0f} КБ/с"
    return f"{b:.0f} Б/с"

def fmt_uptime(sec):
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = []
    if d: parts.append(f"{d} дн.")
    if h or d: parts.append(f"{h} ч")
    parts.append(f"{m} мин")
    return " ".join(parts)

# ── WMI (с тайм-аутом) ─────────────────────────────────────
def _with_timeout(fn, timeout, default=None):
    """Выполнить fn() с ограничением времени: дамон-поток + join(timeout).

    В этой связке Python/WMI у SWbemServices нет метода SetTimeout
    (COM-интерфейс его не отдаёт), поэтому ограничиваем ожидание на
    стороне вызывающего: по тайм-ауту возвращаем `default`. Поток —
    daemon, живым приложением не держит.
    """
    box = {}
    def _work():
        try:
            import pythoncom
            pythoncom.CoInitialize()
            box["r"] = fn()
        except Exception:
            pass
        finally:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass
    t = threading.Thread(target=_work, daemon=True, name="wmi-guard")
    t.start()
    t.join(timeout)
    if "r" in box:
        return box["r"]
    return default

def _wmi(**kw):
    """Соединение WMI (ограничено тайм-аутом обёрткой _with_timeout)."""
    return wmi.WMI(**kw)

def _wmi_wmi_ns():
    """Соединение с root\\wmi (на некоторых сборках Windows его нет)."""
    try:
        return _wmi(namespace=r"root\wmi")
    except Exception:
        return None

def _mstemp(ns, cls, keywords):
    """Первая подходящая температура из root\\wmi (°C, 0 при ошибке)."""
    try:
        for t in ns.__getattr__(cls)():
            nm = (getattr(t, "Name", "") or "").lower()
            if any(k in nm for k in keywords):
                v = float(getattr(t, "Temperature", 0) or 0) * 0.1
                if v > 0:
                    return v
    except Exception:
        pass
    return 0

def _lhm_temp(ns, keywords, exclude=()):
    """Температура из LibreHardwareMonitor (°C, 0 при ошибке).

    Класс LibreHardwareMonitor_Temperature: SensorName, Value (уже °C).
    """
    try:
        for t in ns.__getattr__("LibreHardwareMonitor_Temperature")():
            nm = (getattr(t, "SensorName", "") or "").lower()
            if any(k in nm for k in keywords) and not any(x in nm for x in exclude):
                v = float(getattr(t, "Value", 0) or 0)
                if 0 < v < 150:
                    return v
    except Exception:
        pass
    return 0

def _owm_sensor_rows(ns):
    """Инстансы класса сенсоров OpenHardwareMonitor: список или [].

    OWM публикует класс `Sensor` (имена Name, SensorType — строка, Value,
    Parent). `OpenHardwareMonitor_Sensor` — вариант для совместимости.
    HWiNFO64 WMI не публикует (только Shared Memory, Pro),
    LibreHardwareMonitor — тоже без WMI.
    """
    for cls in ("Sensor", "OpenHardwareMonitor_Sensor"):
        try:
            return list(ns.__getattr__(cls)())
        except Exception:
            continue
    return []

def _owm_hw_map(ns):
    """Идентификатор устройства -> (тип, имя) из класса Hardware (OWM)."""
    hw = {}
    try:
        for h in ns.__getattr__("Hardware")():
            hw[str(h.Identifier)] = (str(h.HardwareType), str(h.Name))
    except Exception:
        pass
    return hw

def _owm_short_name(name):
    """Короткое имя устройства: «NVIDIA NVIDIA GeForce…» -> «NVIDIA GeForce…»."""
    toks = (name or "").split()
    if len(toks) > 2 and toks[0].lower() == toks[1].lower():
        toks = toks[1:]
    return " ".join(toks).strip()

def _hwinfo_temp(ns, keywords, exclude=()):
    """Температура из OpenHardwareMonitor (WMI, °C, 0 при ошибке).

    Класс Sensor: Name, SensorType (строка, «Temperature»), Value (°C).
    """
    try:
        for s in _owm_sensor_rows(ns):
            if str(getattr(s, "SensorType", "")) != "Temperature":
                continue
            nm = (getattr(s, "Name", "") or "").lower()
            if any(k in nm for k in keywords) and not any(x in nm for x in exclude):
                v = float(getattr(s, "Value", 0) or 0)
                if 0 < v < 150:
                    return v
    except Exception:
        pass
    return 0

def _third_party_temp(keywords, exclude=()):
    """Температура из WMI-интерфейсов сторонних агентов (°C или 0).

    Источники: LibreHardwareMonitor (root\\LibreHardwareMonitor) и
    OpenHardwareMonitor (root\\OpenHardwareMonitor) — оба бесплатные; на машинах
    без вендорского агента (например, Ryzen без MSTeem) это единственный
    способ получить температуру CPU.
    """
    for nsname in (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"):
        try:
            ns = _wmi(namespace=nsname)
        except Exception:
            continue
        if "Libre" in nsname:
            v = _lhm_temp(ns, keywords, exclude)
        else:
            v = _hwinfo_temp(ns, keywords, exclude)
        if v:
            return v
    return 0

# ── Вентиляторы (LHM / OpenHardwareMonitor) ────────────────
def _lhm_fan(ns):
    """Вентиляторы LibreHardwareMonitor: список (SensorName, обороты).

    Класс LibreHardwareMonitor_Fan: SensorName, Value (об/мин).
    """
    out = []
    try:
        for t in ns.__getattr__("LibreHardwareMonitor_Fan")():
            nm = (getattr(t, "SensorName", "") or "").strip()
            v = float(getattr(t, "Value", 0) or 0)
            if nm and v >= 0:
                out.append((nm, v))
    except Exception:
        pass
    return out

_FAN_NAME_RE = re.compile(r"fan|vent|rpm|оборот", re.I)

def _hwinfo_fan(ns):
    """Вентиляторы OpenHardwareMonitor: список (имя, обороты).

    Класс Sensor; вентилятор — строго SensorType == "Fan" (обороты, об/мин).
    Это надёжно отличает их от шим-контроллеров (SensorType == "Control",
    например «GPU Fan», значение в %). Имя дополняется устройством из
    класса Hardware («NVIDIA GeForce … · GPU»).
    """
    out = []
    try:
        rows = _owm_sensor_rows(ns)
    except Exception:
        return out
    if not rows:
        return out
    hw = _owm_hw_map(ns)
    for s in rows:
        if str(getattr(s, "SensorType", "")) != "Fan":
            continue
        nm = (getattr(s, "Name", "") or "").strip() or "Fan"
        try:
            v = float(getattr(s, "Value", 0) or 0)
        except Exception:
            continue
        if v < 0:
            continue
        dev = hw.get(str(getattr(s, "Parent", "") or ""), ("", ""))[1]
        label = _owm_short_name(dev)
        if label and label != nm:
            nm = f"{label} · {nm}"
        out.append((nm, v))
    return out

def _fans_from_rows(rows):
    """Список (имя, об/мин) из строк снимка агента (Fan-сенсоры)."""
    out = []
    for hw, _hwtype, nm, stype, v in rows:
        if stype != "Fan" or v < 0:
            continue
        label = _owm_short_name(hw)
        if label and label != nm:
            nm = f"{label} · {nm}"
        out.append((nm, v))
    return out

def _embedded_fan():
    """Вентиляторы из встроенного агента OwmAgent.exe: список (имя, об/мин).

    Агент — это OWM-Lib, запущенная SysINFO (скрытый процесс, JSON-файл в
    %TEMP%, без WMI/админа). Читается локально за миллисекунды. Имя дополняется
    устройством («NVIDIA GeForce … · GPU»), как в WMI-варианте.
    Пустой список, если агент не запущен или снимок протух (read_sensors
    проверяет mtime).
    """
    try:
        rows = agent.read_sensors()
    except Exception:
        return []
    return _fans_from_rows(rows)

def _embedded_temp(keywords, exclude=()):
    """Температура из снимка встроенного агента (°C или 0).

    Только в elevated-режиме агента (Ring0) в снимке есть CPU Package и
    Memory Temperature #N; без elevated rows просто не содержат таких строк.
    Берём максимальное подходящее значение (самый горячий датчик).
    """
    try:
        rows = agent.read_sensors()
    except Exception:
        return 0
    best = 0.0
    for _hw, _hwtype, nm, stype, v in rows:
        if stype != "Temperature" or v <= 0 or v >= 150:
            continue
        n = nm.lower()
        if any(k in n for k in keywords) and not any(x in n for x in exclude):
            best = max(best, v)
    return best

# ── Материнская плата: напряжения/температуры из SuperIO (elevated) ──
# ОWM отдаёт «сырые» индексы Voltage #1..#7; маппинг на реальные линии —
# по конкретным делителям SuperIO (референс — карта LHM для IT8696E):
#   #2 ×1.649 = +3.3V, #3 ×6 = +12V, #4 ×2.5 = +5V. Остальные — как есть.
# Без elevated в снимке SuperIO-строк нет → функция вернёт пустой список.
_BOARD_VOLTAGE_MAP = {
    1: ("Vcore", 1.0),
    2: ("+3.3V", 1.649),
    3: ("+12V", 6.0),
    4: ("+5V", 2.5),
    5: ("CPU NB/SoC", 1.0),
    6: ("CPU Misc", 1.0),
    7: ("CPU VDDIO", 1.0),
}

_BOARD_TEMP_MAP = {
    1: "System",
    2: "PCH",
    3: "CPU",
    4: "PCIe x16",
    5: "VRM MOS",
}

def _superio_hw(rows):
    """Имя SuperIO-устройства в снимке (например «ITE IT8696E») или ''."""
    for hw, hwtype, _nm, _st, _v in rows:
        if hwtype == "SuperIO":
            return hw
    return ""

def board_voltages():
    """Напряжения материнской платы: [(имя, В)] (пусто без SuperIO/elevated).

    Индексы #1..#7 маппятся на линии с учётом делителей; Standby/VBat —
    отдельные. Всё best-effort: нет строки → пропускаем.
    """
    try:
        rows = agent.read_sensors()
    except Exception:
        return []
    si = _superio_hw(rows)
    if not si:
        return []
    out = []
    for hw, _hwtype, nm, stype, v in rows:
        if hw != si or stype != "Voltage":
            continue
        if nm == "Standby +3.3V":
            if v > 0:
                out.append(("Standby +3.3V", v))
            continue
        if nm == "VBat":
            if v > 0:
                out.append(("VBat", v))
            continue
        m = re.match(r"Voltage #(\d+)", nm)
        if not m:
            continue
        idx = int(m.group(1))
        label, gain = _BOARD_VOLTAGE_MAP.get(idx, (nm, 1.0))
        if v > 0:
            out.append((label, v * gain))
    return out

def board_temps():
    """Температуры материнской платы: [(имя, °C)] (пусто без SuperIO/elevated)."""
    try:
        rows = agent.read_sensors()
    except Exception:
        return []
    si = _superio_hw(rows)
    if not si:
        return []
    out = []
    for hw, _hwtype, nm, stype, v in rows:
        if hw != si or stype != "Temperature":
            continue
        m = re.match(r"Temperature #(\d+)", nm)
        if not m:
            continue
        idx = int(m.group(1))
        label = _BOARD_TEMP_MAP.get(idx, nm)
        if 0 < v < 150:
            out.append((label, v))
    return out

# ── DRAM-детали (SPD): частота/номер/вендор по слотам (elevated) ────────
# Агент (MemoryModule.ReadDetails) пишет строки hwtype "DRAM" вида
# «DIMM #N PartNumber/Speed/Vendor». Читаем по имени — порядок слотов не
# гарантирован, поэтому собираем словарь по N. Без elevated → пусто.
def _dram_rows_with_str():
    """Возвращает [(hw, hwtype, name, stype, value, strval)] — с строкой."""
    try:
        return agent.read_sensors_str()
    except Exception:
        return []

def _dram_details():
    """{слот N: (part, speed МТ/с, vendor)} из снимка (elevated) или {}."""
    out = {}
    for _hw, hwtype, nm, _st, _v, s in _dram_rows_with_str():
        if hwtype != "DRAM":
            continue
        m = re.match(r"DIMM #(\d+) (PartNumber|Speed|Vendor)$", nm)
        if not m:
            continue
        slot = int(m.group(1))
        d = out.setdefault(slot, ("", 0, ""))
        kind = m.group(2)
        if kind == "Speed":
            try:
                out[slot] = (d[0], int(_v), d[2])
            except Exception:
                pass
        elif kind == "PartNumber" and s:
            out[slot] = (s, d[1], d[2])
        elif kind == "Vendor" and s:
            out[slot] = (d[0], d[1], s)
    return out

def dram_speed_mts():
    """Максимальная скорость DIMM (МТ/с) или 0 — для строки «Частота»."""
    try:
        det = _dram_details()
    except Exception:
        return 0
    if not det:
        return 0
    return max(v[1] for v in det.values())

def dram_details_by_slot():
    """Список (слот, часть-номер) — для мини-строк по планкам (elevated)."""
    try:
        det = _dram_details()
    except Exception:
        return []
    out = []
    for slot in sorted(det):
        part = det[slot][0]
        out.append((slot, part))
    return out

# ── Шим-контроль вентиляторов (Control, %) ──────────────────────────────
# В снимке есть только GPU Fan (NVAPI, оба режима) — SuperIO-PWM в JSON нет
# (у OWM контроллеры в auto-режиме не отдаются, controls null). Это
# ограничение объёма, а не баг: показываем PWM только для GPU.
def fan_pwm():
    """Шим (Control, %) вентиляторов: [(имя, %)] — пусто, если нет.

    Берём только GPU Fan (NVAPI). Best-effort.
    """
    try:
        rows = agent.read_sensors()
    except Exception:
        return []
    out = []
    for hw, hwtype, nm, stype, v in rows:
        if stype != "Control" or hwtype != "GpuNvidia":
            continue
        if nm != "GPU Fan" or v <= 0:
            continue
        out.append((_owm_short_name(hw) or "GPU", v))
    return out

def _third_party_fan():
    """Вентиляторы из WMI внешних агентов: список (имя, об/мин) или []."""
    for nsname in (r"root\LibreHardwareMonitor", r"root\OpenHardwareMonitor"):
        try:
            ns = _wmi(namespace=nsname)
        except Exception:
            continue
        got = _lhm_fan(ns) if "Libre" in nsname else _hwinfo_fan(ns)
        if got:
            return got
    return []

def fan_list():
    """Вентиляторы: список (имя, обороты) — пусто, если источников нет.

    Приоритет: встроенный агент OwmAgent (быстрый, локальный файл, без
    WMI/админа) → WMI внешних агентов (LHM/OWM, медленный, под тайм-аутом).
    Если агент отдаёт свежий снимок, он — источник: есть вентиляторы → они;
    нет → пусто (OWM-Lib — тот же движок, что и LHM: если у него нет
    вентиляторов, их нет ни у кого; медленный WMI-прогон не запускаем).
    Вызывать из фонового потока.
    """
    if agent.available():
        return _embedded_fan()
    return _with_timeout(_third_party_fan, 8.0, []) or []

# ── Температуры по ядрам CPU ───────────────────────────────
def _core_temps_mstemp(ns):
    """Температуры по ядрам из MSTeem: список (номер ядра, °C).

    Имена сенсоров вида "Core 0 Temperature", "Core 1 Temperature", ...
    """
    out = []
    for cls in ("MSTeem.Temperature2", "MSTeem.Temperature1"):
        try:
            for t in ns.__getattr__(cls)():
                nm = (getattr(t, "Name", "") or "").lower()
                m = re.search(r"core\s*(\d+)", nm)
                if not m:
                    continue
                v = float(getattr(t, "Temperature", 0) or 0) * 0.1
                if 0 < v < 150:
                    out.append((int(m.group(1)), v))
        except Exception:
            continue
        if out:
            break
    return out

def _core_temps_lhm(ns):
    """Температуры по ядрам из LibreHardwareMonitor: (номер, °C).

    Сенсоры "CPU Core (0)", "CPU Core (1)", ...
    """
    out = []
    try:
        for t in ns.__getattr__("LibreHardwareMonitor_Temperature")():
            nm = (getattr(t, "SensorName", "") or "").lower()
            m = re.search(r"core\s*\((\d+)\)", nm)
            if not m:
                continue
            v = float(getattr(t, "Value", 0) or 0)
            if 0 < v < 150:
                out.append((int(m.group(1)), v))
    except Exception:
        pass
    return out

def _core_temps_impl():
    """Температуры по ядрам: отсортированный список (номер ядра, °C) или []."""
    pairs = []
    ns = _wmi_wmi_ns()
    if ns:
        pairs = _core_temps_mstemp(ns)
    if not pairs:
        # Ryzen без MSTeem: LibreHardwareMonitor
        try:
            ns = _wmi(namespace=r"root\LibreHardwareMonitor")
            pairs = _core_temps_lhm(ns)
        except Exception:
            pairs = []
    if not pairs:
        return []
    pairs.sort(key=lambda x: x[0])
    seen, out = set(), []
    for idx, v in pairs:
        if idx in seen:
            continue
        seen.add(idx)
        out.append((idx, v))
    return out

def cpu_core_temps():
    """Температуры по ядрам CPU: список (номер ядра, °C) — пусто, если
    источники недоступны. Ограничено тайм-аутом; вызывать из фонового потока."""
    return _with_timeout(_core_temps_impl, 8.0, []) or []

# ── Топ процессов (psutil) ─────────────────────────────────
_top_cache = {}   # pid → Process (для дельты cpu_percent между вызовами)

def top_processes(n=5):
    """Топ-N процессов по CPU (вторично — RAM): список (имя, cpu %, RSS байт).

    Первый вызов «прогревает» psutil (cpu_percent(None) = 0), следующие дают
    реальную дельту. Объекты Process кэшируются, чтобы посчитать дельту.
    Вызывать из фонового потока (process_iter + memory_info небыстрые).
    """
    global _top_cache
    rows, new_cache = [], {}
    try:
        for p in psutil.process_iter():
            pid = p.pid
            try:
                name = p.name() or "—"
                rss = p.memory_info().rss
            except Exception:
                continue
            obj = _top_cache.get(pid)
            if obj is None:
                obj = p
                try:
                    obj.cpu_percent(None)   # прогрев: первая дельта = 0
                except Exception:
                    pass
                new_cache[pid] = obj
                continue                    # при первом появлении дельты нет
            try:
                cpu = obj.cpu_percent(None) # дельта с прошлого вызова
            except Exception:
                continue
            new_cache[pid] = obj
            if cpu > 0 or rss > 0:
                rows.append((name, cpu, rss))
    except Exception:
        pass
    _top_cache = new_cache
    rows.sort(key=lambda r: (r[1], r[2]), reverse=True)
    return rows[:n]

# ── Батарея ────────────────────────────────────────────────
def battery_info():
    """Батарея: dict(percent, power_plugged, secsleft) или None (нет).

    Быстрый вызов psutil (не WMI). На десктопах без АКБ возвращает None.
    """
    try:
        b = psutil.sensors_battery()
    except Exception:
        return None
    if b is None:
        return None
    return {"percent": b.percent, "power_plugged": b.power_plugged,
            "secsleft": b.secsleft}

def batt_time_str(secsleft):
    """Время до разряда: '2 ч 15 мин' / 'N мин' / '—' (неизвестно)."""
    if secsleft is None or secsleft < 0:
        return "—"
    try:
        secsleft = int(secsleft)
    except (TypeError, ValueError):
        return "—"
    h, rem = divmod(secsleft, 3600)
    m = rem // 60
    if h:
        return f"{h} ч {m} мин"
    return f"{m} мин"

def _cpu_temp_impl():
    # Встроенный агент (elevated/Ring0): CPU Package — самый точный источник
    # на AMD (SMN) и Intel; если снимка нет — не тратим время и идём в WMI.
    v = _embedded_temp(("cpu package",),
                       exclude=("gpu", "vcore", "hdd", "ssd", "dim"))
    if v:
        return v
    ns = _wmi_wmi_ns()
    if ns:
        v = _mstemp(ns, "MSTeem.Temperature2", ("package", "cpu", "core"))
        if v:
            return v
        v = _mstemp(ns, "MSTeem.Temperature1", ("cpu", "processor", "core"))
        if v:
            return v
    try:
        for t in _wmi().Win32_TemperatureProbe():
            v = float(getattr(t, "CurrentTemperature", 0) or 0)
            if v > 0:
                return v
    except Exception:
        pass
    # Ryzen/Threadripper без вендорского агента: LibreHardwareMonitor/OpenHardwareMonitor
    return _third_party_temp(("cpu package", "package", "cpu"),
                             exclude=("gpu", "vcore", "hdd", "ssd", "dim"))

def cpu_temp_c():
    """Температура CPU, °C (0, если источник недоступен). Ограничено тайм-аутом."""
    return _with_timeout(_cpu_temp_impl, 8.0, 0) or 0

def cpu_power_w():
    """Потребляемая мощность CPU (пакет), Вт; 0, если данных нет.

    Источник — снимок встроенного агента OwmAgent (AMD: SMU, Intel: RAPL):
    локальный JSON, миллисекунды. Без агента (или без Power-датчика в
    снимке, например Intel без RAPL) возвращается 0 — карточка покажет «—».
    """
    try:
        rows = agent.read_sensors()
    except Exception:
        return 0
    best = 0.0
    for _hw, hwtype, nm, stype, v in rows:
        if stype != "Power" or hwtype != "CPU" or v <= 0:
            continue
        if "package" in nm.lower():
            best = max(best, v)
    return best

def _ram_temp_impl():
    # Встроенный агент (elevated/SPD5): реальные температуры DIMM
    # («Memory Temperature #N»); макс. по всем планкам.
    v = _embedded_temp(("memory temperature", "dimm"),
                       exclude=("gpu", "vcore", "vddio", "hdd", "ssd"))
    if v:
        return v
    ns = _wmi_wmi_ns()
    if ns:
        v = _mstemp(ns, "MSTeem.Temperature2", ("memory", "dimm", "ram"))
        if v:
            return v
    # планки DIMM через LibreHardwareMonitor/OpenHardwareMonitor
    return _third_party_temp(("dimm", "memory"),
                             exclude=("vddio", "gpu", "cpu", "hdd", "ssd"))

def ram_temp_c():
    """Температура ОЗУ, °C (0, если источник недоступен). Ограничено тайм-аутом."""
    return _with_timeout(_ram_temp_impl, 8.0, 0) or 0

def _gpu_fb_impl(gpu_name):
    n = (gpu_name or "").lower()
    if not any(k in n for k in ("radeon", "amd", "arc", "intel")):
        return 0
    ns = _wmi_wmi_ns()
    if ns:
        for cls in ("MSTemp", "MSTeem.Temperature2", "MSTeem.Temperature1"):
            v = _mstemp(ns, cls, ("gpu", "video", "radeon", "amdgpu", "arc"))
            if v:
                return v
    # AMD/Intel: LibreHardwareMonitor/OpenHardwareMonitor (GPU Package / GPU Core)
    return _third_party_temp(("gpu package", "gpu core", "gpu", "radeon",
                              "amdgpu", "arc"),
                             exclude=("hdd", "ssd", "cpu", "dimm"))

def gpu_temp_fallback(gpu_name):
    """Температура GPU без NVIDIA (AMD/Intel): best-effort через WMI root\\wmi.

    Возвращает °C или 0, если классы недоступны (на большинстве AMD-систем
    без вендорского агента WMI-датчиков нет — тогда показываем «—»).
    Ограничено тайм-аутом.
    """
    return _with_timeout(lambda: _gpu_fb_impl(gpu_name), 6.0, 0) or 0

def tray_temp():
    """Температура для иконки трея: (°C, метка источника) — (0, None), если
    источников нет. CPU (WMI) — приоритет; при отсутствии CPU-сенсора
    (например, Ryzen без WMI-классов) — fallback на GPU.
    """
    try:
        t = cpu_temp_c()
    except Exception:
        t = 0
    if t:
        return t, "CPU"
    try:
        g = gpu_status()
    except Exception:
        g = None
    if g and g[0]:
        return g[0], "GPU"
    return 0, None

# ── GPU (NVIDIA) ───────────────────────────────────────────
def _dxgi_vram(name):
    """Выделенная видеопамять через DXGI (байты, 0 при ошибке)."""
    try:
        import ctypes

        class LUID(ctypes.Structure):
            # LUID: пара 32-битных DWORD (8 байт целиком)
            _fields_ = [("LowPart", ctypes.c_ulong), ("HighPart", ctypes.c_ulong)]

        class _GUID(ctypes.Structure):
            # GUID/INTERFACE — стандартное определение (в Python 3.15
            # ctypes.wintypes.GUID не поставляется)
            _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_byte * 8)]

        class DESC1(ctypes.Structure):
            # DXGI_ADAPTER_DESC1: LUID + Revision (BYTE, выравнивание до DWORD)
            _fields_ = [
                ("luid", LUID),
                ("VendorId", ctypes.c_uint32),
                ("DeviceId", ctypes.c_uint32),
                ("SubSysId", ctypes.c_uint32),
                ("Revision", ctypes.c_byte),
                ("DedicatedVideoMemory", ctypes.c_uint64),
                ("DedicatedSystemMemory", ctypes.c_uint64),
                ("SharedSystemMemory", ctypes.c_uint64),
                ("Description", ctypes.c_wchar * 128),
            ]

        # IID_IDXGIFactory1 = {77da53e0-928d-40f9-af6e-61890a4d3140};
        # без валидного IID CreateDXGIFactory1 отдаёт E_INVALIDARG
        iid = _GUID(0x77da53e0, 0x928d, 0x40f9,
                    (ctypes.c_byte * 8)(0xaf, 0x6e, 0x61, 0x89,
                                        0x0a, 0x4d, 0x31, 0x40))
        dxgi = ctypes.windll.dxgi
        factory = ctypes.c_void_p()
        if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)):
            return 0
        vt = ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))
        # IDXGIFactory1 vtable: IUnknown(0–2), GetAdapter(3), EnumAdapters(4),
        # MakeWindowAssociation(5), GetWindowAssociation(6), RegisterDeltaEvent(7),
        # UnregisterDeltaEvent(8), GetAdapter1(9), EnumAdapters1(10)
        enum_adapters = ctypes.cast(
            vt.contents[10],
            ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_int,
                             ctypes.POINTER(ctypes.c_void_p)))
        best, matched = 0, 0
        key = name.split()[0].lower() if name else ""
        for i in range(32):
            adapter = ctypes.c_void_p()
            if enum_adapters(i, ctypes.byref(adapter)) != 0 or not adapter:
                break
            avt = ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p))
            # IDXGIAdapter1 vtable: IUnknown(0–2), GetDesc(3), GetInterface(4),
            # CheckInterfaceExtensionPresent(5), EnumAdapters(6), GetDesc1(7)
            get_desc1 = ctypes.cast(
                avt.contents[7],
                ctypes.CFUNCTYPE(ctypes.c_long, ctypes.POINTER(DESC1)))
            desc = DESC1()
            if get_desc1(ctypes.byref(desc)) != 0:
                continue
            vram = desc.DedicatedVideoMemory
            if vram <= 0:
                continue                     # iGPU — видеопамяти нет
            if vram > best:
                best = vram
            if key and key in desc.Description.lower():
                matched = max(matched, vram)
        return matched or best
    except Exception:
        return 0

def gpu_vram(wmi_bytes, name):
    """Выделенная видеопамять, байты: WMI → nvidia-smi → DXGI."""
    if wmi_bytes > 0:
        return wmi_bytes
    n = (name or "").lower()
    if "nvidia" in n:
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
                creationflags=NO_WINDOW).stdout.strip()
            return int(re.findall(r"\d+", out)[0]) * 1024**2
        except Exception:
            pass
    return _dxgi_vram(n)

def gpu_list():
    """[(idx, name), ...] для выбора GPU.

    NVIDIA: строки nvidia-smi (idx = порядковый номер, как для --id).
    Не-NVIDIA: один элемент (главная карта по WMI) — селектор скрыт.
    """
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=5,
            creationflags=NO_WINDOW).stdout
        names = [l.strip() for l in out.splitlines() if l.strip()]
        if names:
            return [(i, n[:40]) for i, n in enumerate(names)]
    except Exception:
        pass
    # не-NVIDIA: одна "главная" (селектор не показываем)
    try:
        c = wmi.WMI(namespace=r"root\cimv2")
        vcs = list(c.Win32_VideoController())
        if vcs:
            n = (vcs[0].Name or "GPU").strip()
            return [(0, n[:40])]
    except Exception:
        pass
    return []

def gpu_status(idx=None):
    """nvidia-smi: (temp °C, util %, VRAM занято МБ, VRAM всего МБ,
    мощность Вт, вентилятор %, такт ядра МГц, такт памяти МГц) или None.

    power/fan/clocks = 0, если карта их не отдаёт ([N/A]).
    idx — порядковый номер NVIDIA GPU (nvidia-smi --id N).
    """
    try:
        pre = ["nvidia-smi"] + (["--id", str(idx)] if idx is not None else [])
        out = subprocess.run(
            pre + ["--query-gpu=temperature.gpu,utilization.gpu,"
                  "memory.used,memory.total,power.draw,fan.speed,clocks.current.graphics,clocks.current.memory",
                  "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=NO_WINDOW).stdout
        first = out.splitlines()[0] if out.strip() else ""
        cells = [c.strip() for c in first.split(",")]
        def _num(idx2, cast=float):
            if idx2 >= len(cells):
                return 0
            m = re.findall(r"\d+(?:\.\d+)?", cells[idx2])
            return cast(m[0]) if m else 0
        temp = int(_num(0))
        util = int(_num(1))
        mu = int(_num(2)); mt = int(_num(3))
        power = _num(4)
        fan = int(_num(5))
        core_clk = int(_num(6))
        mem_clk = int(_num(7))
        if temp or util or mu:
            # util — честный 0 % (а не None), иначе бар/спарклайн «застревают»
            # на последнем ненулевом значении при простой GPU
            return (temp, util, mu, mt, power, fan, core_clk, mem_clk)
    except Exception:
        pass
    return None

# ── Живые метрики (быстрые, psutil) ─────────────────────────
# net и disk — независимые таймстампы: оба вызова идут подряд в одном тике,
# общий _last["t"] давал disk-интервал ~1 мс и «сумасшедшие» скорости
_last = {"net": None, "net_t": 0.0, "disk": None, "disk_t": 0.0,
         "disk_busy": None, "disk_busy_t": 0.0}

def net_speed():
    """(up, dn) — байт/с за интервал с прошлого вызова (0,0 — первый)."""
    try:
        n = psutil.net_io_counters()
    except Exception:
        return (0, 0)
    t = time.time()
    up = dn = 0.0
    p = _last["net"]
    if p and t > _last["net_t"]:
        dt = t - _last["net_t"]
        up = max(0.0, (n.bytes_sent - p[0]) / dt)
        dn = max(0.0, (n.bytes_recv - p[1]) / dt)
    _last["net"] = (n.bytes_sent, n.bytes_recv)
    _last["net_t"] = t
    return (up, dn)

def disk_speed():
    """(read, write) — байт/с за интервал с прошлого вызова (0,0 — первый)."""
    try:
        n = psutil.disk_io_counters()
    except Exception:
        return (0, 0)
    if n is None:
        return (0, 0)
    t = time.time()
    r = w = 0.0
    p = _last["disk"]
    if p and t > _last["disk_t"]:
        dt = t - _last["disk_t"]
        r = max(0.0, (n.read_bytes - p[0]) / dt)
        w = max(0.0, (n.write_bytes - p[1]) / dt)
    _last["disk"] = (n.read_bytes, n.write_bytes)
    _last["disk_t"] = t
    return (r, w)

_pdh = None   # (pdh, query, counter) — PDH % Disk Time (счётчик Диспетчера задач)


def _pdh_disk_time():
    """Загруженность диска по PDH-счётчику «% Disk Time» — тот же, что
    показывает Диспетчер задач. Первый вызов возвращает None (нет дельты).

    Возвращает float 0–100 или None (счётчик недоступен).
    """
    global _pdh
    try:
        import ctypes
        if _pdh is None:
            pdh = ctypes.WinDLL("pdh")
            q, c = ctypes.c_void_p(), ctypes.c_void_p()
            if pdh.PdhOpenQueryW(r"\PhysicalDisk(_Total)\% Disk Time",
                                 None, ctypes.byref(q)):
                return None
            if pdh.PdhAddCounterW(q, r"\PhysicalDisk(_Total)\% Disk Time",
                                  0, ctypes.byref(c)):
                return None
            pdh.PdhCollectQueryDataW(q)   # первое значение ещё нет
            _pdh = (pdh, q, c)
            return None
        pdh, q, c = _pdh
        # rate-счётчик: значение — доля времени за интервал с прошлого сбора
        pdh.PdhCollectQueryDataW(q)
        val = ctypes.c_double()
        ctype = ctypes.c_uint32()
        if pdh.PdhGetFormattedCounterValueW(c, 1, ctypes.byref(ctype),
                                            ctypes.byref(val)):
            return None
        return max(0.0, min(100.0, val.value))
    except Exception:
        return None


def disk_busy():
    """Загруженность диска сейчас: доля времени, когда диск занят —
    как колонка «Диски» в Диспетчере задач.

    Windows: PDH-счётчик «% Disk Time» (счётчики времени psutil на некоторых
    NVMe почти не тикают). Остальные ОС: дельта read_time+write_time.

    Возвращает 0–100 % (0.0 — первый вызов, если нет дельты).
    """
    if os.name == "nt":
        v = _pdh_disk_time()
        if v is not None:
            return v
    try:
        n = psutil.disk_io_counters()
    except Exception:
        return 0.0
    if n is None:
        return 0.0
    # единица read_time/write_time: Windows — мс, POSIX — jiffies (100/с)
    unit = 1000.0 if os.name == "nt" else (100.0 *
                getattr(os.sysconf, "SC_CLK_TCK", lambda: 100)())
    t = time.time()
    p = _last["disk_busy"]
    pct = 0.0
    if p and t > _last["disk_busy_t"]:
        dt = t - _last["disk_busy_t"]
        busy_ms = (n.read_time + n.write_time) - p
        pct = max(0.0, min(100.0, busy_ms / (dt * unit) * 100.0))
    _last["disk_busy"] = n.read_time + n.write_time
    _last["disk_busy_t"] = t
    return pct

# ── Статичная информация ───────────────────────────────────
def _wmi_info_wmi():
    """Статика WMI: ОС, процессор, GPU, планки, диски, плата, BIOS, IP.

    Без медленных сенсоров (температуры CPU/RAM, nvidia-smi) — они идут
    отдельным шагом, чтобы не растягивать первый показ данных.
    """
    info = {}
    try:
        c = _wmi()
        op = c.Win32_OperatingSystem()[0]
        cp = c.Win32_Processor()[0]
        info["os_name"] = op.Caption.strip()
        info["os_ver"] = f"{op.Version}  (сборка {op.BuildNumber})"
        info["arch"] = str(platform.machine())
        info["cpu_name"] = cp.Name.strip()
        phys = cp.NumberOfCores or "—"
        info["cpu_cores"] = f"{phys} ядер / {os.cpu_count()} потоков"
        try:
            info["cpu_freq"] = int(cp.CurrentClockSpeed or 0)  # МГц
        except Exception:
            info["cpu_freq"] = 0
        # видеокарта: приоритет дискретной, иначе встроенная
        vcs = list(c.Win32_VideoController())

        def vc_ram(v):
            try:
                return int(v.AdapterRAM or 0)
            except Exception:
                return 0

        def vc_px(v):
            try:
                return int(v.CurrentHorizontalResolution or 0) * int(v.CurrentVerticalResolution or 0)
            except Exception:
                return 0

        def vc_score(v):
            n = (v.Name or "").lower()
            discrete = 1 if any(h in n for h in
                                ("radeon rx", "radeon (tm) rx", "geforce", "nvidia", "gtx", "rtx")) else 0
            return (discrete, vc_ram(v))

        if vcs:
            main = max(vcs, key=vc_score)          # дискретная, если есть
            active = max(vcs, key=vc_px)           # та, что выводит изображение
            info["gpu_name"] = main.Name
            info["gpu_ram"] = gb(gpu_vram(vc_ram(main), main.Name))
            try:
                info["screen"] = f"{active.CurrentHorizontalResolution} × {active.CurrentVerticalResolution}"
            except Exception:
                info["screen"] = "—"
            try:
                info["refresh"] = f"{int(active.CurrentRefreshRate)} Гц"
            except Exception:
                info["refresh"] = "—"
        else:
            info["gpu_name"], info["gpu_ram"] = "—", "—"
            info["screen"], info["refresh"] = "—", "—"
        # планки ОЗУ: тип, частота, количество
        try:
            pms = list(c.Win32_PhysicalMemory())
            if pms:
                info["ram_sticks"] = f"{len(pms)} шт."
                speeds = [int(p.Speed or 0) for p in pms if p.Speed]
                spd = max(set(speeds), key=speeds.count) if speeds else 0
                info["ram_freq"] = f"{spd} МТ/с" if spd else "—"
                pn = " ".join((p.PartNumber or "") for p in pms).lower()
                if "ddr5" in pn:      mtype = "DDR5"
                elif "ddr4" in pn:    mtype = "DDR4"
                elif "ddr3" in pn:    mtype = "DDR3"
                elif spd >= 4000:    mtype = "DDR5"
                elif spd >= 800:     mtype = "DDR4"
                else:                mtype = "—"
                info["ram_type"] = mtype
            else:
                info["ram_type"] = info["ram_freq"] = info["ram_sticks"] = "—"
        except Exception:
            info["ram_type"] = info["ram_freq"] = info["ram_sticks"] = "—"
        # диски: тип (SSD/HDD), интерфейс (Get-Disk/Get-Partition) и
        # здоровье (Get-PhysicalDisk) — в одном вызове powershell.
        # Секции разделены строками-маркерами (CSV-заголовки у двух
        # команд совпадают по первой колонке — по числу полей не распознать).
        letter2kind = {}
        letter2temp = {}
        phys_disks = []
        try:
            ps = ('"DISK";'
                  "Get-Disk | Select Number,FriendlyName,BusType,MediaType | ConvertTo-Csv -NoTypeInformation; "
                  '"PART";'
                  "Get-Partition | Where-Object DriveLetter | Select DriveLetter,DiskNumber | ConvertTo-Csv -NoTypeInformation; "
                  '"PHYS";'
                  "Get-PhysicalDisk | Select Number,FriendlyName,HealthStatus,PredictiveFailure | ConvertTo-Csv -NoTypeInformation")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=30,
                                 creationflags=NO_WINDOW).stdout
            diskinfo, part2num, physinfo, mode = {}, {}, {}, None
            for row in csv.reader(io.StringIO(out)):
                if not row or not any(row):
                    continue
                c0 = row[0].strip().strip('"')
                if c0 == "DISK":
                    mode = "disk"; continue
                if c0 == "PART":
                    mode = "part"; continue
                if c0 == "PHYS":
                    mode = "phys"; continue
                if mode == "disk" and row[0] != "Number" and len(row) >= 4:
                    try:
                        diskinfo[int(row[0])] = (row[1].strip(), row[2].strip(), row[3].strip())
                    except ValueError:
                        pass
                elif mode == "phys" and row[0] != "Number" and len(row) >= 4:
                    physinfo[row[1].strip().lower()] = (row[2].strip(), row[3].strip())
                elif mode == "part" and row[0] != "DriveLetter" and len(row) >= 2:
                    try:
                        part2num[row[0].strip().upper()] = int(row[1])
                    except ValueError:
                        pass
            phys_disks = [(nm, health, fail) for nm, (health, fail) in physinfo.items()]
            for letter, num in part2num.items():
                name, bus, media = diskinfo.get(num, ("", "", ""))
                nm = name.lower()
                kind = "SSD" if (media.lower() in ("ssd", "flash") or "ssd" in nm
                                 or "nvme" in bus.lower() or "flash" in nm) else "HDD"
                label = (bus + ", " if bus else "") + kind
                letter2kind[letter] = label
            try:  # температуры дисков (Kelvin → °C); отдельно, чтобы не терять данные выше
                out_t = subprocess.run(["powershell", "-NoProfile", "-Command",
                                       "Get-PhysicalDisk | Select Number,FriendlyName,Temperature | ConvertTo-Csv -NoTypeInformation"],
                                      capture_output=True, text=True, timeout=20,
                                      creationflags=NO_WINDOW).stdout
                tmap, name2t, seen = {}, {}, False
                for row in csv.reader(io.StringIO(out_t)):
                    if not row or not any(row):
                        continue
                    if row[0] == "Number":
                        seen = True
                    elif seen and len(row) >= 2:
                        try:
                            t = float(row[2]) if len(row) >= 3 else 0.0
                        except ValueError:
                            continue
                        if not 250 < t < 473:   # Kelvin, разумный диапазон
                            continue
                        tc = t - 273.15
                        try:
                            tmap[int(row[0])] = tc
                        except ValueError:
                            pass                 # Number пуст (частый случай)
                        nm = row[1].strip().lower()
                        if nm:
                            name2t[nm] = tc
                for letter, num in part2num.items():
                    if num in tmap:
                        letter2temp[letter] = tmap[num]
                        continue
                    # Number пуст у Get-PhysicalDisk — сопоставляем по имени
                    nm = diskinfo.get(num, ("",))[0].lower()
                    if nm in name2t:
                        letter2temp[letter] = name2t[nm]
            except Exception:
                pass
        except Exception:
            pass
        disks = []
        for d in c.Win32_LogicalDisk(DriveType=3):
            lt = (d.DeviceID or "")[:1]
            disks.append((d.DeviceID, int(d.Size or 0), int(d.FreeSpace or 0),
                          letter2kind.get(lt, "—"), letter2temp.get(lt, 0)))
        info["disks"] = disks
        # здоровье физических дисков (Get-PhysicalDisk): список
        # (FriendlyName, HealthStatus, PredictiveFailure) — пусто, если
        # powershell не отдал данных; значения «—» подставляются при показе
        info["disk_health"] = [(nm, h, f) for (nm, h, f) in phys_disks] or None
        # материнская плата
        try:
            bb = c.Win32_BaseBoard()[0]
            manuf = (bb.Manufacturer or "").strip()
            prod = (bb.Product or "").strip()
            if manuf.lower() in ("to be filled by o.e.m.", "system manufacturer", "unknown", ""):
                manuf = "—"
            if prod.lower() in ("to be filled by o.e.m.", "base board", "unknown", ""):
                prod = "—"
            info["board_manuf"] = manuf
            info["board_product"] = prod
        except Exception:
            info["board_manuf"] = info["board_product"] = "—"
        try:
            bios = c.Win32_BIOS()[0]
            bv = (bios.SMBIOSBIOSVersion or "").strip()
            rd = bios.ReleaseDate or ""
            bd = f"{rd[6:8]}.{rd[4:6]}.{rd[0:4]}" if len(rd) >= 8 and rd[:8].isdigit() else ""
            info["board_bios"] = (bv + (f"  ({bd})" if bd else "")).strip() or "—"
        except Exception:
            info["board_bios"] = "—"
        # сеть
        ip = socket.gethostbyname(socket.gethostname())
        info["ip"] = ip
    except Exception as e:
        info.setdefault("os_name", platform.platform())
        info.setdefault("error", str(e))
    return info

def _wmi_info():
    """Полная стартовая статика: WMI + медленные сенсоры (у каждого свой тайм-аут)."""
    info = _wmi_info_wmi()
    # температуры / частота / GPU-статистика — каждый источник отдельно защищён
    try:
        info["cpu_temp"] = cpu_temp_c() or 0
    except Exception:
        info["cpu_temp"] = 0
    try:
        fl = fan_list()
    except Exception:
        fl = []
    if fl:
        info["fans"] = fl
    try:
        info["ram_temp"] = ram_temp_c() or 0
    except Exception:
        info["ram_temp"] = 0
    if not info.get("cpu_freq"):
        try:
            cf = psutil.cpu_freq()
            info["cpu_freq"] = int(cf.current or 0)
        except Exception:
            info["cpu_freq"] = 0
    try:
        st = gpu_status()
    except Exception:
        st = None
    if st is not None:
        info["gpu_temp"] = st[0] or 0
        info["gpu_load"] = st[1]
        info["gpu_vram_used"] = int(st[2]) * 1024 ** 2
        info["gpu_vram_total"] = int(st[3]) * 1024 ** 2
    return info

def get_info():
    """Полная информация о системе (с тайм-аутом на WMI-секцию).

    Быстрые статичные данные (psutil) всегда на месте; WMI-секция
    (ОС, плата, диски, планки, температуры, GPU) ограничена 30 с —
    при зависании показываем частичные данные с «—».
    """
    info = {
        "host": socket.gethostname(),
        "user": os.environ.get("USERNAME", os.getlogin()),
        "ram_total": psutil.virtual_memory().total,
        "ram_used": psutil.virtual_memory().used,
        "uptime": time.time() - psutil.boot_time(),
    }
    try:
        cf = psutil.cpu_freq()
        info["cpu_freq"] = int(cf.current or 0)
    except Exception:
        info["cpu_freq"] = 0
    try:
        w = _with_timeout(_wmi_info, 30.0, {})
        if isinstance(w, dict):
            info.update(w)
    except Exception:
        pass
    return info

def fast_info():
    """Быстрый старт: psutil-метрики + WMI-статика (свой тайм-аут).

    Без медленных сенсоров (CPU/RAM-температуры, nvidia-smi) — они
    подтягиваются фоном после старта (App._slow_update), чтобы первые
    карточки не ждали десятки секунд.
    """
    info = {
        "host": socket.gethostname(),
        "user": os.environ.get("USERNAME", os.getlogin()),
        "ram_total": psutil.virtual_memory().total,
        "ram_used": psutil.virtual_memory().used,
        "uptime": time.time() - psutil.boot_time(),
    }
    try:
        cf = psutil.cpu_freq()
        info["cpu_freq"] = int(cf.current or 0)
    except Exception:
        info["cpu_freq"] = 0
    info["cpu_temp"] = 0   # подтянется фоном
    info["ram_temp"] = 0
    try:
        w = _with_timeout(_wmi_info_wmi, 30.0, {})
        if isinstance(w, dict):
            info.update(w)
    except Exception:
        pass
    return info

# ── Текстовый отчёт ────────────────────────────────────────
def report_text(info, live=None):
    """Полный текстовый отчёт (буфер обмена / окно «Сводка»)."""
    L = live or {}
    i = info
    lines = []
    lines.append(APP_TITLE + " — отчёт")
    lines.append("Дата и время: " + time.strftime("%d.%m.%Y %H:%M:%S"))
    lines.append("Компьютер: " + str(i.get("host", "—"))
                 + "    Пользователь: " + str(i.get("user", "—")))
    lines.append("")
    lines.append("Система")
    lines.append("  ОС: " + str(i.get("os_name", "—")))
    lines.append("  Версия: " + str(i.get("os_ver", "—")))
    lines.append("  Аптайм: " + fmt_uptime(time.time() - psutil.boot_time()))
    lines.append("  Python: " + platform.python_version())
    bt = L.get("battery") or i.get("battery")
    if bt:
        src = "сеть" if bt.get("power_plugged") else "батарея"
        s = f"  Батарея: {bt['percent']:.0f} % (питание: {src})"
        tt = batt_time_str(bt.get("secsleft"))
        if tt != "—":
            s += f", до разряда {tt}"
        lines.append(s)
    lines.append("")
    lines.append("Материнская плата")
    lines.append("  " + str(i.get("board_manuf", "—")) + "   " + str(i.get("board_product", "—")))
    lines.append("  BIOS: " + str(i.get("board_bios", "—")))
    lines.append("")
    lines.append("Процессор")
    lines.append("  " + str(i.get("cpu_name", "—")))
    lines.append("  " + str(i.get("cpu_cores", "—")))
    if L.get("cpu") is not None:
        lines.append("  Нагрузка: " + f"{L['cpu']:.0f} %")
    lines.append("  Частота: " + fmt_freq(i.get("cpu_freq", 0)))
    lines.append("  Температура: " + fmt_temp(i.get("cpu_temp", 0)))
    cp = i.get("cpu_power") or L.get("cpu_power")
    if cp:
        lines.append("  Мощность: " + f"{cp:.0f} Вт")
    ct = L.get("cpu_core_temps") or i.get("cpu_core_temps")
    if ct:
        lines.append("  Ядра: " + ", ".join(f"J{n}: {t:.0f} °C" for n, t in ct))
        lines.append("  Макс. по ядрам: " + fmt_temp(max(t for _, t in ct)))
    lines.append("")
    lines.append("Видеокарта")
    lines.append("  " + str(i.get("gpu_name", "—")))
    lines.append("  Видеопамять: " + str(i.get("gpu_ram", "—")))
    if L.get("gpu") is not None:
        g = L["gpu"]
        t, u, vu, vt, pw, fn = g[0], g[1], g[2], g[3], g[4], g[5]
        cclk = g[6] if len(g) > 6 else 0
        mclk = g[7] if len(g) > 7 else 0
        lines.append("  Нагрузка: " + (f"{u:.0f} %" if u is not None else "—"))
        lines.append("  Температура: " + fmt_temp(t))
        if cclk:
            lines.append("  Частота ядра: " + f"{cclk:.0f} МГц")
        if mclk:
            lines.append("  Частота памяти: " + f"{mclk:.0f} МГц")
        if pw:
            lines.append("  Мощность: " + f"{pw:.0f} Вт")
        if fn:
            lines.append("  Вентилятор: " + f"{fn:.0f} %")
        if vu:
            # vu/vt из nvidia-smi — в МБ (байты → gb())
            lines.append("  VRAM: " + f"{gb(vu * 1024**2)} из {gb(vt * 1024**2)}")
    else:
        lines.append("  Температура: " + fmt_temp(i.get("gpu_temp", 0)))
    lines.append("")
    lines.append("Память")
    rt = i.get("ram_total", 0); ru = i.get("ram_used", 0)
    s = "  " + gb(ru) + " из " + gb(rt)
    if L.get("ram_pct") is not None:
        s += f"  ({L['ram_pct']:.0f} %)"
    lines.append(s)
    extra = " · ".join(x for x in (i.get("ram_type"), i.get("ram_freq"),
                                   i.get("ram_sticks")) if x and x != "—")
    if extra:
        lines.append("  " + extra)
    lines.append("  Температура: " + fmt_temp(i.get("ram_temp", 0)))
    lines.append("")
    lines.append("Диски")
    for d in i.get("disks", []):
        line = f"  {d[0]}: {gb(d[2])} свободно из {gb(d[1])} · {d[3]}"
        if d[4] and d[4] > 0:
            line += f" · {d[4]:.0f} °C"
        if L.get("disk_in") is not None:
            line += " · " + fmt_rate(L.get("disk_in", 0)) + " / " + fmt_rate(L.get("disk_out", 0))
        lines.append(line)
    dh = i.get("disk_health")
    if dh:
        lines.append("  Здоровье (физические диски):")
        for nm, h, f in dh:
            line = f"    {nm}: {h or '—'}"
            if f and f != "—":
                line += f" · риск отказа: {f}"
            lines.append(line)
    lines.append("")
    lines.append("Топ процессов (по CPU)")
    tp = L.get("top_procs")
    if tp:
        for name, cpu, rss in tp:
            lines.append(f"  {name}: CPU {cpu:.0f} % · RAM {gb(rss)}")
    else:
        lines.append("  —")
    lines.append("")
    lines.append("Вентиляторы")
    fl = i.get("fans")
    if fl:
        for name, rpm in fl:
            lines.append(f"  {name}: {rpm:.0f} об/мин")
    else:
        lines.append("  —")
    lines.append("")
    lines.append("Экран")
    lines.append("  " + str(i.get("screen", "—")) + " @ " + str(i.get("refresh", "—")))
    lines.append("")
    lines.append("Сеть")
    lines.append("  IP: " + str(i.get("ip", "—")))
    if L.get("net_up") is not None:
        lines.append("  ↑ " + fmt_rate(L.get("net_up", 0)) + "    ↓ " + fmt_rate(L.get("net_dn", 0)))
    return "\n".join(lines)
