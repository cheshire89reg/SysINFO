# Валидация drag-and-drop карточек: клик мышью → смена порядка → снап-бэк → восстановление
# Порядок сохраняется в %APPDATA%\SysINFO\settings.json (поле "order")
import os
import sys
import json
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SETTINGS = os.path.join(os.environ.get("APPDATA", ""), "SysINFO", "settings.json")

import tkinter as tk

from sysinfo.app import App
from sysinfo import storage

ok = True
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        ok = False

def read_saved_order():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f).get("order")
    except Exception:
        return None

def main():
    root = tk.Tk()
    app = App(root)
    root.update_idletasks()
    root.deiconify()
    # ждать постепенного появления карточек (reveal — after-задания по 60 мс):
    # без этого все, кроме первой, остаются place_forget (winfo_x == 0)
    t0 = time.time()
    while time.time() - t0 < 1.0:
        root.update()
        time.sleep(0.02)

    orig = list(app.card_order)
    print("order before:", orig)
    by_t = {c.title: c for c in app.cards}

    a = by_t[orig[0]]          # слот 0
    b = by_t[orig[1]]          # слот 1
    ax, ay = a.cv.winfo_x(), a.cv.winfo_y()
    bx, by = b.cv.winfo_x(), b.cv.winfo_y()
    aw, ah = a.cv.winfo_width(), a.cv.winfo_height()

    # старт: центр карточки A
    sx, sy = aw // 2, ah // 2
    # цель: карточка A должна встать в слот B: ax + (tx - sx) = bx
    tx = sx + (bx - ax)
    ty = sy + (by - ay)

    a.cv.event_generate("<Button-1>", x=sx, y=sy)
    root.update()
    check("drag started (card captured)", app._drag_card is a)

    a.cv.event_generate("<B1-Motion>", x=tx, y=ty)
    root.update()
    check("card moved with pointer", a.cv.winfo_x() != ax)
    check("move flagged", app._drag_moved is True)

    a.cv.event_generate("<ButtonRelease-1>", x=tx, y=ty)
    root.update()
    check("drag finished", app._drag_card is None)
    # layout_cards() пересоздала карточки — перечитываем по заголовкам
    by_t2 = {c.title: c for c in app.cards}
    a2 = by_t2[a.title]
    b2 = by_t2[b.title]
    check("order swapped", list(app.card_order) == [b.title, a.title] + orig[2:])
    check("card snapped to target slot", (a2.cv.winfo_x(), a2.cv.winfo_y()) == (bx, by))
    check("other card snapped to source slot", (b2.cv.winfo_x(), b2.cv.winfo_y()) == (ax, ay))

    check("settings.json exists", os.path.isfile(SETTINGS))
    saved = read_saved_order()
    check("settings.json matches new order",
          saved == [b.title, a.title] + orig[2:])

    # простой клик (без движения) — порядок не меняется
    cur = list(app.card_order)
    cx, cy = a2.cv.winfo_width() // 2, a2.cv.winfo_height() // 2
    a2.cv.event_generate("<Button-1>", x=cx, y=cy)
    root.update()
    a2.cv.event_generate("<ButtonRelease-1>", x=cx, y=cy)
    root.update()
    check("plain click keeps order", list(app.card_order) == cur)

    # восстановление исходного порядка
    app.card_order = list(orig)
    storage.save_order(orig)
    check("settings.json order restored", read_saved_order() == orig)

    root.destroy()

if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
    print("DONE" if ok else "BROKEN")
    sys.exit(0 if ok else 1)
