# -*- coding: utf-8 -*-
"""Встроенный сенсорный агент OwmAgent.exe (OWM-Lib, без WMI).

SysINFO самодостаточен: обороты вентиляторов (и другие сенсоры) снимаются
маленьким .NET-хелпером OwmAgent.exe, собранным из OpenHardwareMonitor-Lib
(MPL 2.0). Агент:
  * запускается SysINFO скрытым (без окна) и живёт, пока жив родитель
    (watchdog по PID родителя — агент завершается сам);
  * не требует прав администратора — каждый 2 с пишет снимок сенсоров в
    JSON-файл в %TEMP%; GPU-сенсоры (вентилятор, температура, питание)
    читает через NVAPI, поэтому работает и без драйвера Ring0;
  * в elevated-режиме (UAC) поднимает Ring0-драйвер и отдаёт дополнительно
    CPU-температуры (SMN/MSR), SuperIO (материнская плата) и температуры
    DIMM (SPD5-хабы).

Особенности elevated-режима:
  * elevated-процесс имеет высокий IL: Medium-IL SysINFO не может его
    завершить напрямую, поэтому остановка — через stop-файл, который агент
    проверяет каждый цикл (≤2 с) и сам завершается;
  * elevated-процесс НЕ наследует переменные окружения (ShellExecuteExW),
    поэтому параметры (PID родителя, путь JSON, stop-файл) передаются
    аргументами командной строки;
  * во время ожидания UAC-диалога обычный (non-elevated) агент продолжает
    работать — вентиляторы (NVAPI) не пропадают; при «Нет» elevated-агент
    не запускается вовсе, обычный остаётся;
  * если elevated-агент упал — автоматический откат на non-elevated.

Python-часть не знает деталей .NET: здесь только запуск/остановка процесса
и чтение JSON. Всё best-effort — агента нет/сбой → пустые списки, как и без него.
"""
import json
import os
import subprocess
import sys
import time

# Запуск без console-окна (windowed-exe: иначе «вылезает» мигающее окно).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_proc = None          # Popen агента (non-elevated)
_proc_handle = 0      # HANDLE агента (elevated)
_elevated = False     # запущен ли агент elevated (UAC)
_stop_file = ""       # путь к stop-файлу (только elevated)
_last_elev_attempt = 0.0  # время последней elevated-попытки (анти-UAC-spam)

ELEV_COOLDOWN_S = 30.0    # не более одного elevated-запуска (UAC) за N секунд


def _temp_path(name):
    return os.path.join(os.environ.get("TEMP")
                        or os.environ.get("TMP")
                        or os.path.expanduser("~"), name)


def json_path():
    """Путь к JSON-снимку обычного (non-elevated) агента."""
    p = os.environ.get("SYSINFO_OWM_JSON")
    return p if p else _temp_path("SysINFO_owm_sensors.json")


def json_path_elevated():
    """Путь к JSON-снимку elevated-агента (отдельный файл, чтобы при
    переключении режимов два агента не затёрли друг друга)."""
    return _temp_path("SysINFO_owm_sensors_elev.json")


def agent_exe_path():
    """Куда положен OwmAgent.exe: рядом с SysINFO.exe (бандл PyInstaller)
    или в дереве проекта (режим разработки). None, если агента нет."""
    b = getattr(sys, "_MEIPASS", None)
    if b:
        p = os.path.join(b, "OwmAgent.exe")
        return p if os.path.isfile(p) else None
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(here, "owm", "Bin", "Release", "OwmAgent.exe")
    return p if os.path.isfile(p) else None


# ── elevated-запуск через PowerShell (verb "runas") ───────────────
def _shell_runas(exe, params, cwd):
    """Запустить exe с UAC. Возвращает (ok, handle).

    ShellExecuteExW("runas") на этой машине мгновенно падает с
    ERROR_ACCESS_DENIED(5) и без диалога (проверено на всех комбинациях
    параметров), поэтому elevation идёт через короткий PowerShell-скрипт:
    ``Start-Process -FilePath ... -Verb RunAs`` — тот же verb, но он
    поднимает elevated-процесс (проверено: 108 сенсоров, Ring0-температуры).
    PowerShell запускается скрытым (CREATE_NO_WINDOW), не наследует окно.
    Возвращает (True, HANDLE elevated-процесса) — PowerShell печатает
    PID, мы открываем по нему обработок; при сбое (нет powershell.exe,
    UAC-отказ, таймаут) — (False, 0).
    """
    import subprocess

    ps = (
        r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        if os.path.isfile(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
        else None)
    if not ps:
        return False, 0
    script = (
        "$ErrorActionPreference='Stop';\n"
        f"$exe = '{exe}';\n"
        f"$args = @('{params}');\n"
        "$p = Start-Process -FilePath $exe -ArgumentList $args "
        "-Verb RunAs -WindowStyle Hidden -PassThru;\n"
        "if ($p) { Write-Output ('PID=' + $p.Id) }\n"
    )
    tmp = _temp_path("SysINFO_runas.ps1")
    try:
        with open(tmp, "w", encoding="ascii") as f:
            f.write(script)
    except Exception:
        return False, 0
    try:
        r = subprocess.run(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp],
            capture_output=True, timeout=180,
            creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except Exception:
        return False, 0
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    raw = r.stdout
    if isinstance(raw, str):
        out = raw
    else:
        out = raw.decode("utf-8", errors="ignore") if raw else ""
    pid = None
    for line in out.splitlines():
        line = str(line).strip()
        if line.startswith("PID="):
            try:
                pid = int(line[4:].strip())
            except ValueError:
                pass
    if not pid:
        return False, 0
    return True, _open_process_handle(pid)


def _open_process_handle(pid):
    """HANDLE процесса по PID (для WAIT_FOR_SINGLE_OBJECT / CloseHandle).

    WaitForSingleObject требует право SYNCHRONIZE, а _handle_alive как раз
    им пользуется (нулевой тайм-аут), поэтому открываем с ним же. Нижний IL
    может открыть высокий IL-процесс с ограниченными правами (завершить —
    нет, опросить — да).
    """
    try:
        import ctypes
        ACCESS = 0x00100000 | 0x00001000  # SYNCHRONIZE | QUERY_LIMITED
        h = ctypes.windll.kernel32.OpenProcess(ACCESS, False, pid)
        return h or 0
    except Exception:
        return 0


def _handle_alive(h):
    """Жив ли процесс с HANDLE h (WAIT_FOR_SINGLE_OBJECT с нулевым тайм-аутом)."""
    if not h:
        return False
    import ctypes
    WAIT_OBJECT_0 = 0
    r = ctypes.windll.kernel32.WaitForSingleObject(h, 0)
    return r != WAIT_OBJECT_0


def _close_handle(h):
    if not h:
        return
    try:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        pass


def _running():
    """Запущен ли агент сейчас (в любом режиме)."""
    if _elevated:
        return _handle_alive(_proc_handle)
    return _proc is not None and _proc.poll() is None


def _start_non_elevated(exe):
    """Запуск обычного (non-elevated) агента через Popen (наследует env)."""
    global _proc, _elevated, _stop_file
    env = os.environ.copy()
    env["SYSINFO_PARENT_PID"] = str(os.getpid())
    env["SYSINFO_OWM_JSON"] = json_path()
    try:
        _proc = subprocess.Popen(
            [exe], env=env, cwd=os.path.dirname(exe),
            creationflags=NO_WINDOW,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        _proc = None
    _elevated = False
    _stop_file = ""


def _stop_non_elevated():
    global _proc
    if _proc is not None:
        try:
            _proc.terminate()
            _proc.wait(3)
        except Exception:
            try:
                _proc.kill()
            except Exception:
                pass
    _proc = None


def _stop_elevated():
    """Остановить elevated-агента через stop-файл (не может taskkill: IL)."""
    global _proc_handle, _elevated, _stop_file
    if _stop_file:
        try:
            with open(_stop_file, "w") as f:
                f.write("stop")
        except Exception:
            pass
    if _proc_handle:
        _close_handle(_proc_handle)
        _proc_handle = 0
    _elevated = False
    _stop_file = ""


def ensure_agent(elevated=False):
    """Запустить агента в нужном режиме, если он ещё не запущен в таком.

    `elevated` — поднимать ли с UAC (Ring0 → CPU/SuperIO/DIMM-температуры).
    * elevated=False — быстрая операция (Popen);
    * elevated=True — БЛОКИРУЕТ на время диалога UAC, вызывать только из
      фонового потока. Во время ожидания обычный агент не останавливается
      (вентиляторы из NVAPI продолжают приходить); при «Нет» elevated-агент
      не запускается, обычный остаётся.
    Если OwmAgent.exe не найден — молча пропускаем (SysINFO работает как раньше).
    """
    global _proc, _proc_handle, _elevated, _stop_file, _last_elev_attempt

    exe = agent_exe_path()
    if not exe:
        return

    if not elevated:
        # Уже работает обычный агент — ничего не делаем.
        if _proc is not None and _proc.poll() is None:
            return
        # Elevated-агент работает — сначала его остановить (stop-файл),
        # иначе два агента будут конфликтовать за ISA-шина/Ring0.
        if _elevated and _running():
            _stop_elevated()
            for _ in range(25):   # агент проверяет файл каждые ≤2 с
                if not _handle_alive(_proc_handle):
                    break
                time.sleep(0.2)
        _proc = None
        _start_non_elevated(exe)
        return

    # ── elevated: UAC ──
    if agent_elevated():
        return

    # Анти-spam: если elevated-попытка была недавно (в т.ч. «Нет»), не
    # бомбим UAC-диалогами — пусть работает обычный агент.
    now = time.time()
    if 0 < _last_elev_attempt and now - _last_elev_attempt < ELEV_COOLDOWN_S:
        _ensure_non_elevated_fallback(exe)
        # Если после UAC-отклонения агента нет вовсе (fallback тоже не
        # поднял — например, процесс умер) — снимаем «штрафное время»:
        # иначе следующая elevated-попытка застрянет в кулдауне и
        # подробные датчики (CPU/DIMM/плата) так и не включатся.
        if not _running():
            _last_elev_attempt = 0.0
        return
    _last_elev_attempt = now

    _stop_file = _temp_path("SysINFO_owm_agent_stop")
    # Убираем устаревший stop-файл: иначе новый elevated-агент увидит его
    # и мгновенно завершится.
    try:
        if os.path.exists(_stop_file):
            os.remove(_stop_file)
    except Exception:
        pass

    # На время ожидания UAC обычный агент держит вентиляторы (NVAPI).
    _ensure_non_elevated_fallback(exe)

    params = (f"--parent {os.getpid()} "
              f"--json \"{json_path_elevated()}\" "
              f"--stop-file \"{_stop_file}\"")
    try:
        ok, h = _shell_runas(exe, params, os.path.dirname(exe))
    except Exception:
        ok, h = False, 0

    if ok:
        # elevated-агент работает: обычный больше не нужен (дублирует
        # Ring0-безопасные сенсоры, а два Ring0-клиента мешают друг другу).
        _stop_non_elevated()
        _proc_handle = h
        _elevated = True
    else:
        # UAC отклонён: обычный агент (уже работает из-за fallback выше)
        # остаётся единственным; elevated-состояние не заднём.
        _proc_handle = 0
        _elevated = False
        _stop_file = ""


def _ensure_non_elevated_fallback(exe):
    """Обычный агент работает? Нет — запустить (тихо, без смены состояния)."""
    global _proc
    if _proc is None or _proc.poll() is not None:
        env = os.environ.copy()
        env["SYSINFO_PARENT_PID"] = str(os.getpid())
        env["SYSINFO_OWM_JSON"] = json_path()
        try:
            _proc = subprocess.Popen(
                [exe], env=env, cwd=os.path.dirname(exe),
                creationflags=NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            _proc = None


def _maybe_recover():
    """Автооткат: если elevated-агент умер (краш), вернуть non-elevated.

    Дёшево (один WAIT_FOR_SINGLE_OBJECT с нулевым тайм-аутом); вызывается из
    read_sensors (цикл вентиляторов, ~2 с), чтобы обороты не пропали.
    """
    global _proc, _proc_handle, _elevated, _stop_file
    if not _elevated or not _proc_handle:
        return
    if _handle_alive(_proc_handle):
        return
    _close_handle(_proc_handle)
    _proc_handle = 0
    _elevated = False
    _stop_file = ""
    exe = agent_exe_path()
    if exe:
        _ensure_non_elevated_fallback(exe)


def stop_agent():
    """Завершить агента (выход SysINFO, смена режима).

    * non-elevated — terminate/kill (Popen);
    * elevated — stop-файл: высокий IL не даёт Medium-IL SysINFO завершить
      elevated-процесс напрямую; агент увидит файл в своём цикле (≤2 с) и
      завершится сам.
    """
    global _proc, _proc_handle, _elevated, _stop_file
    if _elevated:
        _stop_elevated()
    _stop_non_elevated()
    _proc = None
    _elevated = False
    _stop_file = ""


def agent_elevated():
    """Запущен ли агент сейчас в elevated-режиме (Ring0 поднят)."""
    return _elevated and _running()


def available():
    """Агент реально отдаёт свежие данные (есть снимок моложе 15 с).

    Дёшево (стат файла + парс); цикл вентиляторов использует его, чтобы
    выбирать быстрый интервал опроса, а не бить по WMI.
    """
    return bool(read_sensors())


def _fetch_rows():
    """Внутр. чтение свежайшего снимка: (rows6, mtime) или ([], 0).

    rows6 — список 6-кортежей (hw, hwtype, name, type, value, strval).
    Смотрит ОБА файла (обычный и elevated) и берёт самый свежий — так режим
    переключения (один агент ещё не остановился, второй уже пишет) не даёт
    «смешанного» снимка. Снимок старше 15 с — невалиден → пусто. Best-effort.
    """
    _maybe_recover()
    now = time.time()
    best = []
    best_mtime = -1.0
    for p in (json_path(), json_path_elevated()):
        try:
            mt = os.stat(p).st_mtime
        except Exception:
            continue
        if now - mt > 15.0 or mt <= best_mtime:
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            continue
        rows = []
        for s in d.get("sensors", []) or []:
            try:
                rows.append((str(s.get("hw", "")), str(s.get("hwtype", "")),
                             str(s.get("name", "")), str(s.get("type", "")),
                             float(s.get("value", 0) or 0),
                             str(s.get("strval", "") or "")))
            except (TypeError, ValueError):
                continue
        if rows:
            best = rows
            best_mtime = mt
    return best, best_mtime

def read_sensors(max_age=15.0):
    """Свежий снимок сенсоров: список (hw, hwtype, name, type, value) или [].

    Смотрите _fetch_rows. Возвращает 5-кортежи (без строки strval) —
    совместимо со всеми существующими вызовами. Best-effort.
    """
    rows, _ = _fetch_rows()
    return [r[:5] for r in rows]

def read_sensors_str(max_age=15.0):
    """Свежий снимок с строковыми значениями:
    список (hw, hwtype, name, type, value, strval) или [].

    Как read_sensors, но с 6-м полем — строковым значением (DIMM-детали из
    SPD: номер/вендор). value для таких строк — 0. Best-effort.
    """
    rows, _ = _fetch_rows()
    return rows
