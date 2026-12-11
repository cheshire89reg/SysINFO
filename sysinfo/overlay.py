# -*- coding: utf-8 -*-
"""Плавающий HUD — краткая сводка поверх всех окон.

Compact-режим: безрамочное topmost-окно с ключевыми метриками (CPU, RAM,
GPU, сеть). Тянется мышью, двойной клик — свернуть/развернуть, «×» — скрыть.
Стиль повторяет hi-tech тему (canvas, blend-цвета, акцентная линия).

Класс OverlayHUD независим от App: App держит инстанс и зовёт .refresh()
с dict данных из главного потока Tk (через App._post).
"""
import tkinter as tk

from sysinfo import theme as th
from sysinfo.theme import px, fnt, blend
from sysinfo.sensors import fmt_rate


def _bar_color(pct):
    """Цвет полосы по порогу нагрузки (совпадает с load_color)."""
    if pct is None:
        return th.SUB
    if pct < 60:
        return th.TEMP_OK
    if pct < 85:
        return th.TEMP_WARN
    return th.TEMP_HOT


def _temp_color(t):
    return th.temp_color(t) if t else th.SUB


class _Row:
    """Одна строка метрики: метка слева + полоса нагрузки справа."""

    def __init__(self, cv, y, name, bx0, bx1):
        self.y = y
        self.bx0 = bx0
        self.bx1 = bx1
        self.label = cv.create_text(px(10), y, anchor="w", text=name,
                                    fill=th.SUB, font=fnt(9))
        self.bg = cv.create_rectangle(bx0, y - px(4), bx1, y + px(4),
                                      fill=th.BAR_BG, outline="")
        self.fg = cv.create_rectangle(bx0, y - px(4), bx0, y + px(4),
                                      fill=th.ACCENT, outline="")

    def paint(self, cv, pct, col):
        """Перерисовать полосу (pct None → пустая)."""
        if pct is None:
            try:
                cv.coords(self.fg, self.bx0, self.y - px(4),
                          self.bx0, self.y + px(4))
            except tk.TclError:
                pass
            return
        p = max(0.0, min(100.0, pct))
        w = int((self.bx1 - self.bx0) * p / 100.0)
        try:
            cv.coords(self.fg, self.bx0, self.y - px(4),
                      self.bx0 + (w if p > 0.5 else 0), self.y + px(4))
            cv.itemconfig(self.fg, fill=col or _bar_color(pct))
        except tk.TclError:
            pass


class OverlayHUD:
    """Безрамочное всегда-сверху окно-сводка.

    data = dict (все ключи опциональные, None → '—' / пустая полоса):
        cpu:    float 0–100     загрузка CPU
        ram:    float 0–100     загрузка RAM
        gpu_t:  float °C        температура GPU
        gpu_u:  float 0–100     нагрузка GPU
        disk:   float 0–100     загруженность диска сейчас (I/O busy, %)
        net_up: float байт/с    отдача
        net_dn: float байт/с    приём
    """

    W = 250
    H = 154
    HEAD = 26   # высота шапки (зона перетаскивания)

    def __init__(self, parent, on_close, on_toggle):
        self.parent = parent
        self.on_close = on_close
        self.on_toggle = on_toggle
        self._drag_off = (0, 0)
        self._collapsed = True
        self._last_data = {}

        self.win = tk.Toplevel(parent)
        self.win.overrideredirect(True)      # безрамочное
        self.win.attributes("-topmost", True)
        self.win.configure(bg=th.CARD)
        self._place()

        self.cv = tk.Canvas(self.win, width=self.W, height=self.H,
                            bg=th.CARD, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)

        self.rows = {}
        self._net_txt = None
        self._close_zone = (0, 0, 0, 0)
        self._build()

        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<Double-Button-1>", lambda e: self.on_toggle())

    # ── позиция: правый нижний угол экрана ──
    def _place(self):
        sw = self.parent.winfo_screenwidth()
        sh = self.parent.winfo_screenheight()
        x = sw - self.W - px(24)
        y = sh - self.H - px(60)
        self.win.geometry(f"{self.W}x{self.H}+{max(0, x)}+{max(0, y)}")

    def _build(self):
        cv = self.cv
        cv.delete("all")
        cv.configure(width=self.W, height=self.H, bg=th.CARD)
        # рамка + акцентная линия сверху
        cv.create_rectangle(0, 0, self.W - 1, self.H - 1,
                            fill=th.CARD, outline=th.BORDER, width=1)
        cv.create_line(px(10), 1, self.W - px(10), 1,
                       fill=blend(th.CARD, th.ACCENT, 0.5),
                       width=2, capstyle="round")
        # заголовок
        cv.create_text(px(10), self.HEAD // 2, anchor="w", text="СИСТЕМА",
                       fill=th.SUB, font=fnt(8, True))
        # кнопка «×»
        cx = self.W - px(14)
        cy = self.HEAD // 2
        cv.create_oval(cx - px(8), cy - px(8), cx + px(8), cy + px(8),
                       fill=blend(th.CARD, th.ACCENT, 0.10),
                       outline=blend(th.CARD, th.ACCENT, 0.35), width=1)
        cv.create_text(cx, cy, text="×", fill=th.SUB, font=fnt(9, True))
        self._close_zone = (cx - px(10), cy - px(10), cx + px(10), cy + px(10))
        cv.create_line(px(10), self.HEAD, self.W - px(10), self.HEAD,
                       fill=th.DIVIDER, width=1)
        # строки метрик (Сеть последняя — её текст идёт под полосой;
        # у Диска текст — справа, полосу укорачиваем под него)
        bx0, bx1 = px(78), self.W - px(14)
        y0 = self.HEAD + px(10)
        names = {"cpu": "CPU", "ram": "RAM", "gpu": "GPU",
                 "disk": "Диск", "net": "Сеть"}
        self.rows = {}
        self._net_txt = None
        self._disk_txt = None
        for i, key in enumerate(names):
            row_bx1 = bx1 - px(76) if key == "disk" else bx1
            self.rows[key] = _Row(cv, y0 + i * px(24), names[key], bx0, row_bx1)

    # ── данные ──
    def refresh(self, data):
        self._last_data = data
        if self._collapsed:
            return
        cv = self.cv
        try:
            self.rows["cpu"].paint(cv, data.get("cpu"), None)
            self.rows["ram"].paint(cv, data.get("ram"), None)
            # GPU: температура в метке, нагрузка — полоса
            gpu_t, gpu_u = data.get("gpu_t"), data.get("gpu_u")
            g = self.rows["gpu"]
            if gpu_t:
                cv.itemconfig(g.label, text=f"GPU  {gpu_t:.0f}°",
                              fill=_temp_color(gpu_t))
            else:
                cv.itemconfig(g.label, text="GPU", fill=th.SUB)
            g.paint(cv, gpu_u, _bar_color(gpu_u) if gpu_u is not None else None)
            # Диски: полоса — загруженность сейчас (% времени I/O),
            # значение «NN %» справа
            d = self.rows["disk"]
            d.paint(cv, data.get("disk"), None)
            if self._disk_txt is None:
                self._disk_txt = cv.create_text(
                    self.W - px(14), d.y, anchor="e", fill=th.SUB,
                    font=fnt(8))
            dval = data.get("disk")
            cv.itemconfig(self._disk_txt,
                          text=(f"{dval:.0f} %" if dval is not None else ""))
            # Сеть: полоса — доля от 25 МБ/с, значение текстом под ней
            up, dn = data.get("net_up"), data.get("net_dn")
            peak = max(up or 0, dn or 0)
            net_pct = min(100.0, peak / (25 * 1024**2) * 100) if peak else 0
            self.rows["net"].paint(cv, net_pct, th.ACCENT)
            if self._net_txt is None:
                self._net_txt = cv.create_text(
                    self.W - px(14), self.rows["net"].y + px(17), anchor="e",
                    fill=th.SUB, font=fnt(8))
            cv.itemconfig(self._net_txt,
                          text=f"↑{fmt_rate(up)}  ↓{fmt_rate(dn)}"
                          if (up or dn) else "")
        except tk.TclError:
            pass

    # ── перетаскивание / кнопки ──
    def _press(self, e):
        self._drag_off = (e.x_root - self.win.winfo_x(),
                          e.y_root - self.win.winfo_y())
        x0, y0, x1, y1 = self._close_zone
        if x0 <= e.x <= x1 and y0 <= e.y <= y1:
            self.hide()
            self.on_close()

    def _drag(self, e):
        self.win.geometry(f"+{e.x_root - self._drag_off[0]}+"
                          f"{e.y_root - self._drag_off[1]}")

    def toggle(self):
        if self._collapsed:
            self.show()
        else:
            self.hide()

    def show(self):
        self._collapsed = False
        try:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.lift()
            self.refresh(self._last_data)
        except tk.TclError:
            pass

    def hide(self):
        self._collapsed = True
        try:
            self.win.withdraw()
        except tk.TclError:
            pass

    @property
    def visible(self):
        return not self._collapsed

    def restyle(self):
        """Пересобрать под новую тему (после th.apply_theme)."""
        try:
            self.win.configure(bg=th.CARD)
            self._build()
            self.refresh(self._last_data)
        except tk.TclError:
            pass

    def destroy(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass
