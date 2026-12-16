# -*- coding: utf-8 -*-
"""Искусственная нагрузка CPU и GPU (кнопки «Нагрузка» в карточках).

Назначение — тест температур и энергопотребления:
  * CPU — busy-поток на каждый логическое ядро (чистый Python, ноль
    зависимостей): ядра уходят в 100 %, TDP-лимит и кулеры включаются
    на полную. Остановка — флаг, потоки завершаются за <1 с.
  * GPU — маленький внешний бинарник GPUStress.exe (D3D11 compute-шадер,
    собран MSVC x64, бандлится в PyInstaller рядом с OwmAgent): 4096x4096
    потоков float-операций, честная нагрузка на вычислительные ядра.
    Запуск скрытый, остановка — stop-файл (проверяется каждые <1 с)
    + TerminateProcess как страховка.

Всё best-effort: нет GPUStress.exe / нет GPU → gpu_active() False,
кнопка в UI просто не активна. Закрытие приложения — stop_all().
"""
import os
import subprocess
import sys
import threading
import time

# Запуск без console-окна (GPUStress — console-subsystem exe).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_proc = None            # Popen GPUStress.exe
_stop_file = ""         # путь к stop-файлу GPU
_cpu_threads = []       # busy-потоки CPU
_cpu_stop = threading.Event()
_lock = threading.Lock()
_cpu_start_ts = 0.0     # время старта CPU-нагрузки
_gpu_start_ts = 0.0     # время старта GPU-нагрузки


# ── пути к бинарнику ─────────────────────────────────────────────
def _gpu_exe_path():
    """Куда положен GPUStress.exe: рядом с SysINFO.exe (бандл PyInstaller)
    или в дереве проекта (режим разработки). None, если его нет."""
    b = getattr(sys, "_MEIPASS", None)
    if b:
        p = os.path.join(b, "GPUStress.exe")
        return p if os.path.isfile(p) else None
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(here, "gpustress", "Bin", "GPUStress.exe")
    return p if os.path.isfile(p) else None


def _fxo_path():
    b = getattr(sys, "_MEIPASS", None)
    if b:
        p = os.path.join(b, "stress.fxo")
        return p if os.path.isfile(p) else None
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(here, "gpustress", "Bin", "stress.fxo")
    return p if os.path.isfile(p) else None


def _temp_path(name):
    return os.path.join(os.environ.get("TEMP")
                        or os.environ.get("TMP")
                        or os.path.expanduser("~"), name)


# ── CPU ──────────────────────────────────────────────────────────
def _cpu_worker():
    """Busy-цикл: sqrt-цепочка (FPU не спит), редкая уступка кванта."""
    x = 1.000001
    end = _cpu_stop.wait(0.05)
    while not _cpu_stop.is_set():
        for _ in range(20000):
            x = (x * 1.0000001 + 0.5) ** 0.5
        # микросон: не душить UI/агент, 100 % на ядре держится
        time.sleep(0.0001)
    # x нужен «куда-то», чтобы оптимизаторы (и мы) не сомневались
    if x < 0:
        print(x)


def cpu_start():
    """Запустить busy-поток на каждое логическое ядро. Идempotent."""
    global _cpu_threads, _cpu_start_ts
    with _lock:
        if _cpu_threads:
            return True
        _cpu_stop.clear()
        n = os.cpu_count() or 4
        _cpu_threads = []
        for _ in range(n):
            t = threading.Thread(target=_cpu_worker, daemon=True)
            t.start()
            _cpu_threads.append(t)
        _cpu_start_ts = time.time()
        return True


def cpu_stop():
    """Остановить CPU-нагрузку (флаг → потоки выйдут за <1 с)."""
    global _cpu_threads, _cpu_start_ts
    with _lock:
        if not _cpu_threads:
            return
        _cpu_stop.set()
        for t in _cpu_threads:
            t.join(timeout=2.0)
        _cpu_threads = []
        _cpu_start_ts = 0.0


def cpu_active():
    return bool(_cpu_threads)


def cpu_uptime():
    """Секунд с момента старта (0, если нагрузка не активна)."""
    if not _cpu_threads:
        return 0.0
    return time.time() - _cpu_start_ts


# ── GPU ──────────────────────────────────────────────────────────
def gpu_start():
    """Запустить GPUStress.exe (скрытый) со stop-файлом.

    True — процесс стартовал (или уже активен), False — бинарника нет
    или запуск не удался (кнопка в UI не станет активной).
    """
    global _proc, _stop_file, _gpu_start_ts
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return True
        exe = _gpu_exe_path()
        fxo = _fxo_path()
        if not exe or not fxo:
            return False
        _stop_file = _temp_path("SysINFO_gpu_stress_stop.txt")
        try:
            if os.path.exists(_stop_file):
                os.remove(_stop_file)
        except OSError:
            pass
        try:
            _proc = subprocess.Popen(
                [exe, fxo, "--stop", _stop_file],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW, close_fds=True)
        except (OSError, ValueError):
            _proc = None
            return False
        # даём процессу миг стартовать (создание D3D-устройства)
        time.sleep(0.4)
        if _proc.poll() is not None:
            # умер сразу (нет D3D11-устройства / битый fxo)
            _proc = None
            return False
        _gpu_start_ts = time.time()
        return True


def gpu_stop():
    """Остановить GPU-нагрузку: stop-файл (процесс заметит за <1 с),
    потом TerminateProcess как страховка."""
    global _proc, _stop_file
    with _lock:
        p, _proc = _proc, None
        if p is None:
            return
        # 1) вежливо: stop-файл
        if _stop_file:
            try:
                with open(_stop_file, "w") as f:
                    f.write(str(int(time.time())))
            except OSError:
                pass
            try:
                p.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                pass
        # 2) страховка: всё ещё жив — завершаем
        if p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass
            try:
                p.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        # 3) убрать stop-файл (чистый старт в следующий раз)
        if _stop_file:
            try:
                if os.path.exists(_stop_file):
                    os.remove(_stop_file)
            except OSError:
                pass


def gpu_active():
    """Процесс GPUStress.exe жив?"""
    with _lock:
        return _proc is not None and _proc.poll() is None


def gpu_uptime():
    """Секунд с момента старта (0, если нагрузка не активна)."""
    if not gpu_active():
        return 0.0
    return time.time() - _gpu_start_ts


# ── общее ────────────────────────────────────────────────────────
def stop_all():
    """Остановить всё (вызывается при закрытии приложения)."""
    try:
        cpu_stop()
    except Exception:
        pass
    try:
        gpu_stop()
    except Exception:
        pass
