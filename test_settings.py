# -*- coding: utf-8 -*-
"""Живой тест окна «Настройки»: 3 темы, 4 акцента, компактный режим.

Сценарий:
  1. приложение стартует (тёмная/синий/некомпакт — как в settings.json);
  2. открывается диалог настроек (снимок — визуально);
  3. кликаем: тема «OLED» + акцент «Зелёный» + «Компактный режим» + «Применить»;
  4. проверяем: th.THEME/app.accent/app.compact, settings.json,
     размер окна ≈ ×0.85, акцентный пиксель иконок — зелёный;
  5. возвращаем: «Тёмная» + «Синий» + снять компактность + «Применить»;
  6. проверяем, что окно снова в исходном размере.
"""
import os
import sys
import time
import ctypes
import json

DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR)
THEME_JSON = os.path.join(os.environ.get("APPDATA", ""), "SysINFO", "settings.json")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import tkinter as tk

import verify_theme as vt          # grab_printwindow, RECT, user32 ...
import sysinfo.theme as th
from sysinfo import storage
from sysinfo.app import App

TITLE_SETTINGS = "Настройки — SystemINFO"

FAILS = []

def check(name, cond, extra=""):
    tag = "OK  " if cond else "FAIL"
    print(f"[{tag}] {name}" + (f"  ({extra})" if extra else ""), flush=True)
    if not cond:
        FAILS.append(name)

def grab(hwnd):
    img = None
    try:
        img = vt.grab_printwindow(hwnd)
    except Exception:
        img = None
    if img is None:
        x0, y0, x1, y1 = vt.client_box(hwnd)
        from PIL import ImageGrab
        img = ImageGrab.grab((x0, y0, x1, y1))
    return img

def pump(root, ms=600):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        root.update()
        time.sleep(0.02)

def find_wins(title):
    return vt.all_windows(title)

def walk(widget, out):
    try:
        for ch in widget.winfo_children():
            out.append(ch)
            walk(ch, out)
    except tk.TclError:
        pass
    return out

def click_radio(win, value):
    """Кликнуть радиокнопку с нужным value (invoke = клик)."""
    for w in walk(win, []):
        if isinstance(w, tk.Radiobutton):
            try:
                if w.cget("value") == value:
                    w.invoke()
                    return True
            except tk.TclError:
                pass
    return False

def click_button(win, text):
    for w in walk(win, []):
        if isinstance(w, tk.Button) and w.cget("text") == text:
            w.invoke()
            return True
    return False

def main():
    # детерминированный старт: тёмная/синий/некомпакт (иначе чек «initial
    # state» зависел бы от того, что уже записано в settings.json)
    storage.save_settings(theme="dark", accent="blue", compact=False)
    root = tk.Tk()
    root.withdraw()
    app = App(root)
    pump(root, 1200)
    root.deiconify()
    pump(root, 1500)

    w0, h0 = app.W, app.H
    print(f"initial: {w0}x{h0}  theme={th.THEME} accent={app.accent} compact={app.compact}", flush=True)
    check("initial state", th.THEME == "dark" and app.accent == "blue" and not app.compact,
          f"{th.THEME}/{app.accent}/{app.compact}")

    # ── открываем настройки ──
    app._open_settings()
    pump(root, 900)
    swin = app._settings_win
    wins = find_wins(TITLE_SETTINGS)
    check("settings dialog open", bool(wins and swin is not None), str(len(wins)))
    if not wins or swin is None:
        root.destroy()
        sys.exit(1)
    sshot = grab(swin.winfo_id())
    sshot.save(os.path.join(DIR, "shot_settings.png"))
    print(f"settings dialog captured: {sshot.size}", flush=True)

    # ── применяем: OLED + зелёный + компактный ──
    click_radio(swin, "oled")
    click_radio(swin, "green")
    # галочка компактности: начальное состояние = app.compact, доводим до True
    def set_check(val):
        for w in walk(swin, []):
            if isinstance(w, tk.Checkbutton):
                if bool(app.compact) != val:
                    w.invoke()
                return True
        return False
    check("set compact checkbox", set_check(True))
    pump(root, 300)
    check("apply click", click_button(swin, "Применить"))
    pump(root, 1800)

    check("theme applied", th.THEME == "oled", th.THEME)
    check("accent applied", app.accent == "green", app.accent)
    check("compact applied", bool(app.compact))
    check("ACCENT hex", th.ACCENT == "#4ADE80", th.ACCENT)

    try:
        sj = json.load(open(THEME_JSON, encoding="utf-8"))
    except Exception as e:
        sj = {}
        print("settings.json read error:", e, flush=True)
    check("settings.json theme", sj.get("theme") == "oled", str(sj.get("theme")))
    check("settings.json accent", sj.get("accent") == "green", str(sj.get("accent")))
    check("settings.json compact", bool(sj.get("compact")) is True, str(sj.get("compact")))

    w1, h1 = app.W, app.H
    ratio = (w1 / w0, h1 / h0)
    print(f"compact size: {w1}x{h1}  ratios=({ratio[0]:.3f}, {ratio[1]:.3f})", flush=True)
    check("compact size ~0.85", 0.82 < ratio[0] < 0.88 and 0.82 < ratio[1] < 0.88,
          f"{ratio[0]:.3f}/{ratio[1]:.3f}")

    # окно на экране — снимок (акцент должен быть зелёным).
    # Главное окно берём напрямую по id корня: find_wins(TITLE)[0] мог
    # вернуть плавающий HUD-оверлей (у него нет акцента в шапке).
    mshot = grab(app.root.winfo_id())
    if mshot:
        mshot.save(os.path.join(DIR, "shot_compact_green.png"))
        px = mshot.load()
        green = (74, 222, 128)
        W, H = mshot.size
        hits = 0
        ytop = int(H * 0.16)
        for y in range(0, ytop, 2):
            for x in range(0, W, 2):
                c = px[x, y][:3]
                if (abs(c[0] - green[0]) <= 40 and abs(c[1] - green[1]) <= 40
                        and abs(c[2] - green[2]) <= 40):
                    hits += 1
        check("green accent pixels in header", hits > 20, f"hits={hits}")
    else:
        check("main window found for shot", False)

    # ── возвращаем исходное состояние ──
    app._open_settings()
    pump(root, 800)
    swin = app._settings_win
    wins = find_wins(TITLE_SETTINGS)
    check("settings reopen", bool(wins and swin is not None))
    if wins and swin is not None:
        click_radio(swin, "dark")
        click_radio(swin, "blue")
        def set_check2(val):
            for w in walk(swin, []):
                if isinstance(w, tk.Checkbutton):
                    if bool(app.compact) != val:
                        w.invoke()
                    return True
            return False
        set_check2(False)
        pump(root, 300)
        check("apply click 2", click_button(swin, "Применить"))
        pump(root, 1800)

    check("theme restored", th.THEME == "dark", th.THEME)
    check("accent restored", app.accent == "blue", app.accent)
    check("compact restored", not app.compact)
    w2, h2 = app.W, app.H
    check("size restored", abs(w2 - w0) <= 2 and abs(h2 - h0) <= 2, f"{w2}x{h2} vs {w0}x{h0}")

    try:
        sj = json.load(open(THEME_JSON, encoding="utf-8"))
    except Exception:
        sj = {}
    check("settings.json restored",
          sj.get("theme") == "dark" and sj.get("accent") == "blue" and not sj.get("compact"),
          str({k: sj.get(k) for k in ("theme", "accent", "compact")}))

    # чистый выход
    try:
        app.on_close()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass

    if FAILS:
        print(f"\n{len(FAILS)} FAIL(S):", FAILS, flush=True)
        return 1
    print("\nALL SETTINGS CHECKS PASSED", flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
