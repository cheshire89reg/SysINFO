# -*- coding: utf-8 -*-
"""Ручная верификация темы Tahoe (macOS-стекло): живой GUI + PrintWindow.

Запускает приложение с темой Tahoe, ждёт сборки, снимает окно (PrintWindow,
fallback — скриншот области) и сохраняет снимки:
  shot_tahoe.png        — основное окно
  shot_tahoe_dark.png   — тёмная тема (контроль, что не сломали остальное)
В конце возвращает в settings.json исходную тему (до запуска).
"""
import os
import sys
import time
import json
import ctypes

DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR)
THEME_JSON = os.path.join(os.environ.get("APPDATA", ""), "SysINFO", "settings.json")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import tkinter as tk

import verify_theme as vt
import sysinfo.theme as th
from sysinfo import storage
from sysinfo.app import App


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


def shot_of(app, root, name):
    # главное окно — напрямую по id корня (по заголовку мог попасться оверлей)
    img = grab(app.root.winfo_id())
    img.save(os.path.join(DIR, name))
    print(f"[OK] {name} {img.size}", flush=True)
    return img


def main():
    # исходная тема — чтобы вернуть после
    try:
        orig = json.load(open(THEME_JSON, encoding="utf-8")).get("theme")
    except Exception:
        orig = "dark"

    storage.save_settings(theme="tahoe", accent="blue", compact=False)
    root = tk.Tk()
    root.withdraw()
    app = App(root)
    pump(root, 1200)
    root.deiconify()
    pump(root, 1800)

    ok_theme = th.THEME == "tahoe"
    print(f"[{'OK' if ok_theme else 'FAIL'}] theme=tahoe ({th.THEME})", flush=True)
    print(f"[{'OK' if th.card_radius() > 12 else 'FAIL'}] card_radius={th.card_radius()}",
          flush=True)
    print(f"[{'OK' if th.card_toplight() else 'FAIL'}] toplit={th.card_toplight()}",
          flush=True)
    hdr = app.header
    print(f"[{'OK' if getattr(hdr, '_tl_items', None) else 'FAIL'}] traffic-light items",
          flush=True)
    print(f"[{'OK' if getattr(hdr, '_shimmer_job', None) is not None else 'FAIL'}] shimmer running",
          flush=True)

    shot_of(app, root, "shot_tahoe.png")
    pump(root, 400)          # дадим шиммеру дойти до середины луча
    shot_of(app, root, "shot_tahoe_mid.png")

    # смена акцента на зелёный (glass) — контроль цвета
    app.accent = "green"
    th.apply_theme("tahoe", "green")
    app._rebuild()
    pump(root, 1500)
    print(f"[{'OK' if th.ACCENT == '#16A34A' else 'FAIL'}] green glass accent ({th.ACCENT})",
          flush=True)
    shot_of(app, root, "shot_tahoe_green.png")

    # контроль: тёмное стекло (tahoe-dark) — крупные радиусы, приглушённая кромка
    th.apply_theme("tahoe-dark", "blue")
    app.accent = "blue"
    app._rebuild()
    pump(root, 1500)
    td_ok = (th.THEME == "tahoe-dark" and th.card_radius() > 12
             and th.card_toplight() is not None and th.ACCENT == "#2F6BFF")
    print(f"[{'OK' if td_ok else 'FAIL'}] tahoe-dark "
          f"(radius={th.card_radius()}, toplit={th.card_toplight()}, accent={th.ACCENT})",
          flush=True)
    shot_of(app, root, "shot_tahoe_dark.png")

    # контроль: тёмная тема — старые формы, но светофор теперь тоже есть
    th.apply_theme("dark", "blue")
    app.accent = "blue"
    app._rebuild()
    pump(root, 1500)
    dr_ok = (th.THEME == "dark" and th.card_radius() < 16
             and th.card_toplight() is None
             and getattr(app.header, "_tl_items", None) is not None)
    print(f"[{'OK' if dr_ok else 'FAIL'}] dark fallback "
          f"(radius={th.card_radius()}, toplit={th.card_toplight()}, "
          f"traffic={'yes' if getattr(app.header, '_tl_items', None) else 'no'})", flush=True)
    shot_of(app, root, "shot_tahoe_check_dark.png")

    # вернуть исходную тему
    storage.save_theme(orig or "dark")
    try:
        app.on_close()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass
    print("\nDONE", flush=True)
    return 0 if ok_theme else 1


if __name__ == "__main__":
    sys.exit(main())
