# -*- coding: utf-8 -*-
"""Unit-тесты singleton: именованное событие Win32 (один экземпляр).

Лёгкие тесты без GUI: CreateEventW/GetLastError/CloseHandle — не требуют
окна. bring_existing_to_front отсюда не тестируется (нужен живой процесс
с окном — это интеграционный test_singleton_integration.py в корне).
"""
from sysinfo.singleton import SingleInstance, _event_name, ERROR_ALREADY_EXISTS


def test_event_name_is_unique_and_stable():
    n = _event_name()
    # без дубля «SysINFO-SystemINFO», без Global\\ (изоляция по сессии)
    assert n == "SystemINFO-single"
    assert "Global\\" not in n


def test_first_instance_owns():
    with SingleInstance() as owns:
        assert owns is True


def test_second_instance_does_not_own():
    with SingleInstance() as first:
        assert first is True
        with SingleInstance() as second:
            assert second is False


def test_handle_closed_after_exit():
    """После выхода из with событие освободжено → можно завладеть снова."""
    with SingleInstance() as owns:
        assert owns is True
    # первый владелец ушёл (CloseHandle) — новое событие создаётся успешно
    with SingleInstance() as owns2:
        assert owns2 is True


def test_error_already_exists_constant():
    assert ERROR_ALREADY_EXISTS == 183
