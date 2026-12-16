# -*- coding: utf-8 -*-
"""Unit-тесты стресс-нагрузки (CPU — busy-потоки, GPU — best-effort).

GPUStress.exe здесь НЕ запускается (нагрузка на реальную GPU — не
объект unit-теста): проверяем только логику путей и graceful-отказ,
когда бинарника нет.
"""
import time

from sysinfo import stress


def _clean():
    stress.stop_all()


def test_cpu_start_stop_roundtrip():
    _clean()
    assert not stress.cpu_active()
    assert stress.cpu_start() is True
    assert stress.cpu_active()
    # поток на каждое логическое ядро
    import os
    assert len(stress._cpu_threads) == (os.cpu_count() or 4)
    # идемпотентность: повторный старт не плодит потоки
    n = len(stress._cpu_threads)
    assert stress.cpu_start() is True
    assert len(stress._cpu_threads) == n
    # uptime растёт
    u1 = stress.cpu_uptime()
    assert u1 >= 0
    time.sleep(0.05)
    assert stress.cpu_uptime() >= u1
    # стоп: потоки завершаются, состояние сбрасывается
    stress.cpu_stop()
    assert not stress.cpu_active()
    assert stress.cpu_uptime() == 0.0
    assert stress._cpu_threads == []


def test_cpu_stop_when_idle_is_noop():
    _clean()
    stress.cpu_stop()  # не должно бросать
    assert not stress.cpu_active()


def test_gpu_start_without_binary_returns_false(monkeypatch):
    _clean()
    monkeypatch.setattr(stress, "_gpu_exe_path", lambda: None)
    assert stress.gpu_start() is False
    assert not stress.gpu_active()
    assert stress.gpu_uptime() == 0.0
    stress.gpu_stop()  # noop, не падает
    _clean()


def test_gpu_stop_when_idle_is_noop():
    _clean()
    stress.gpu_stop()  # не должно бросать
    assert not stress.gpu_active()


def test_gpu_exe_path_finds_dev_binary():
    """В дереве проекта bin лежит рядом — путь резолвится (или None,
    если сборка не выполнялась — оба варианта валидны)."""
    p = stress._gpu_exe_path()
    if p is not None:
        import os
        assert os.path.isfile(p)


def test_stop_all_is_safe_repeated():
    _clean()
    stress.stop_all()
    stress.stop_all()
    assert not stress.cpu_active()
    assert not stress.gpu_active()
