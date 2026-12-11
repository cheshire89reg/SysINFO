# Валидация минимизации в трей: minimize → withdrawn + иконка трея,
# restore → normal, singleton-иконка, guard при закрытии, выход из трея
import os
import sys
import time
import ctypes
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sysinfo import app as app_mod
from sysinfo.app import App

ok = True
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        ok = False

def wait_state(root, want, timeout=3.0):
    """update() в цикле до достижения нужного состояния окна."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        root.update()
        try:
            if root.state() == want:
                return True
        except Exception:
            return False
        time.sleep(0.05)
    return False

def main():
    check("pystray available", app_mod.pystray is not None)
    if app_mod.pystray is None:
        return

    import tkinter as tk
    root = tk.Tk()
    app = App(root)
    root.update_idletasks()
    root.deiconify()
    root.update()
    check("app started in normal state", root.state() == "normal")

    # ── 1. минимизация → окно скрыто, иконка в трее ──────────────────
    root.state("iconic")
    check("window withdrawn after minimize", wait_state(root, "withdrawn"))
    check("tray icon created", app._tray_icon is not None)
    check("tray thread alive",
          app._tray_thread is not None and app._tray_thread.is_alive())
    first_icon = app._tray_icon

    # ── 2. «Показать окно» — окно возвращается ───────────────────────
    app._show_window()
    root.update()
    check("window restored to normal", root.state() == "normal")
    check("window visible after restore", root.winfo_viewable() == 1)

    # ── 3. повторная минимизация — иконка не пересоздаётся ──────────
    root.state("iconic")
    check("second minimize → withdrawn", wait_state(root, "withdrawn"))
    check("tray icon singleton (same object)", app._tray_icon is first_icon)
    check("tray icon still valid", app._tray_icon is not None)

    # ── 3b. двойной клик по иконке трея — окно разворачивается ────────
    # pystray 0.19 не умеет double_click; на Windows ловим WM_LBUTTONDBLCLK
    # в подклассе (make_tray_icon). Даём той же цепочке, что и от шелла:
    # PostMessage(WM_NOTIFY, lparam=WM_LBUTTONDBLCLK) → _on_notify → _show_window.
    import pystray._util.win32 as p32w
    user32 = ctypes.windll.user32
    WM_NOTIFY = p32w.WM_NOTIFY
    WM_LBUTTONDBLCLK = 0x0203
    check("tray icon is dbl-click subclass",
          type(app._tray_icon).__name__ == "_IconDbl")
    th = app._tray_thread
    check("tray thread alive before dbl-click",
          th is not None and th.is_alive())
    t0 = time.time()
    thw = None
    while time.time() - t0 < 8.0:
        thw = getattr(app._tray_icon, "_hwnd", None)
        if thw:
            break
        root.update()
        time.sleep(0.05)
    check("tray window ready", bool(thw))
    if thw:
        check("withdrawn before dbl-click", root.state() == "withdrawn")
        user32.PostMessageW(thw, WM_NOTIFY, 0, WM_LBUTTONDBLCLK)
        check("dbl-click restores window",
              wait_state(root, "normal", timeout=5.0))
        check("window visible after dbl-click", root.winfo_viewable() == 1)
    # сворачиваем обратно — дальше тест работает со скрытым окном
    root.state("iconic")
    wait_state(root, "withdrawn")

    # ── 4. guard: при закрытии Unmap не должен действовать ──────────
    app._closing = True
    st_before = root.state()
    icon_before = app._tray_icon
    app._on_unmap(None)
    check("on_unmap ignored while closing",
          root.state() == st_before and app._tray_icon is icon_before)
    # guard управляется только флагом _closing — сбрасываем его,
    # чтобы проверить «Выход» из трея (в реальной жизни путь один)
    app._closing = False

    # ── 5. «Выход» из трея — окно уничтожено, трей-поток остановлен ──
    app._quit_from_tray()
    # после destroy() Tcl-интерпретатор гаснет: winfo_exists() может
    # бросить TclError — это и есть «окна больше нет»
    def window_alive(r):
        try:
            return bool(r.winfo_exists())
        except Exception:
            return False
    check("root destroyed", not window_alive(root))
    t = app._tray_thread
    if t is not None:
        t.join(timeout=5)
    check("tray thread stopped", t is None or not t.is_alive())

if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    print("DONE" if ok else "BROKEN")
    sys.exit(0 if ok else 1)
