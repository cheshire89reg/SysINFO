# -*- coding: utf-8 -*-
"""Синглтон: одна иконка в трее на сессию.

Защита от двойного запуска через именованное событие Win32. Имя без
префикса «Global\\» — область имён уже изолирована по сессии (fast user
switching = разные сессии = разные события). Первый процесс владеет
событием; второй получает ERROR_ALREADY_EXISTS и должен выйти.

Второй запуск не «молча умирает»: он приводит существующее окно
на передний план (если оно в трее — показывает) и завершается.
"""
import ctypes
import os
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183

from sysinfo import APP_NAME, APP_TITLE

def _event_name():
    return APP_NAME + "-single"   # "SystemINFO-single" — одно событие на сессию

def bring_existing_to_front():
    """Подсветить уже запущенное SystemINFO (вызывать из второго экземпляра).

    Ищем окно по заголовку (APP_TITLE) в чужом процессе. Свёрнутое в трей
    (withdrawn) ShowWindow(SW_RESTORE) развернёт; на экране — поднимем
    и дадим фокус.
    """
    try:
        u = ctypes.windll.user32
        me = os.getpid()
        found = []
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, _):
            n = u.GetWindowTextLengthW(h)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, buf, n + 1)
                if buf.value.startswith(APP_TITLE):
                    p = wintypes.DWORD()
                    u.GetWindowThreadProcessId(h, ctypes.byref(p))
                    if p.value != me:
                        found.append(h)
            return True

        u.EnumWindows(CB(cb), None)
        for h in found:
            try:
                u.ShowWindow(h, 9)            # SW_RESTORE: покажет, если в трее
                u.BringWindowToTop(h)
                u.SetForegroundWindow(h)
            except Exception:
                pass
            break
    except Exception:
        pass

class SingleInstance:
    """Контекст-менеджер: owns = True — мы первый экземпляр (владеем событием).

    Использование:
        with SingleInstance() as owns:
            if not owns:
                bring_existing_to_front()
                sys.exit(0)
    """
    def __init__(self):
        self.handle = None
        self.owns = False

    def __enter__(self):
        self.handle = ctypes.windll.kernel32.CreateEventW(
            None, True, False, _event_name())
        if self.handle:
            err = ctypes.windll.kernel32.GetLastError()
            self.owns = (err != ERROR_ALREADY_EXISTS)
        return self.owns

    def __exit__(self, *exc):
        if self.handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self.handle)
            except Exception:
                pass
        return False
