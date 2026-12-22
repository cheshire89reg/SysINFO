# -*- coding: utf-8 -*-
"""Синглтон: одна иконка в трее на сессию.

Windows: именованное событие Win32 (CreateEventW). Область имён уже
изолирована по сессии (fast user switching = разные сессии). Первый
процесс владеет событием; второй получает ERROR_ALREADY_EXISTS и выходит.

Linux: lock-файл в /tmp с pid (O_CREAT|O_EXCL). Второй запуск видит
живой lock — приводит существующее окно на передний план (wmctrl)
и завершается.

API общий: `with SingleInstance() as owns:` + `bring_existing_to_front()`.
"""
import os
import sys

from sysinfo import APP_NAME, APP_TITLE

IS_WIN = os.name == "nt"

# ── Windows ──────────────────────────────────────────────────────────
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    ERROR_ALREADY_EXISTS = 183

    def _event_name():
        return APP_NAME + "-single"   # "SystemINFO-single" — одно событие на сессию

    def bring_existing_to_front():
        """Подсветить уже запущенное SystemINFO (окно по APP_TITLE)."""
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

# ── Linux ────────────────────────────────────────────────────────────
else:
    import subprocess

    def _lock_path():
        d = os.environ.get("XDG_RUNTIME_DIR") or \
            os.path.join("/tmp", "sysinfo-" + str(os.getuid()))
        return os.path.join(d, APP_NAME.lower() + "-single.lock")

    def _pid_alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def bring_existing_to_front():
        """wmctrl: развернуть/поднять окно по заголовку APP_TITLE."""
        try:
            subprocess.run(
                ["wmctrl", "-R", APP_TITLE],
                capture_output=True, timeout=3)
        except Exception:
            pass

    class SingleInstance:
        """Lock-файл с pid: O_CREAT|O_EXCL. Старый lock от мёртвого
        процесса — удаляется и lock берётся заново."""
        def __init__(self):
            self._lock_fd = None
            self.owns = False

        def __enter__(self):
            for _ in range(2):
                try:
                    path = _lock_path()
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                    os.write(fd, str(os.getpid()).encode())
                    os.close(fd)
                    self._lock_fd = path
                    self.owns = True
                    return self.owns
                except FileExistsError:
                    # существующий lock — проверить, жив ли владелец
                    try:
                        with open(_lock_path(), encoding="utf-8") as f:
                            old_pid = int(f.read().strip() or 0)
                    except Exception:
                        old_pid = 0
                    if old_pid and _pid_alive(old_pid):
                        self.owns = False
                        return self.owns
                    # мёртвый владелец → удалить и повторить
                    try:
                        os.remove(_lock_path())
                    except Exception:
                        pass
                except Exception:
                    # lock-механизм не должен мешать запуску
                    self.owns = True
                    return self.owns
            self.owns = False
            return self.owns

        def __exit__(self, *exc):
            if self.owns and self._lock_fd:
                try:
                    os.remove(self._lock_fd)
                except Exception:
                    pass
            return False
