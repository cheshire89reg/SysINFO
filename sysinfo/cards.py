# -*- coding: utf-8 -*-
"""Карточка: канва со скруглением, строки, полоса прогресса (цвет по
нагрузке + плавная анимация), мини-столбики по ядрам CPU, мини-полоски
в строках (процессы/диски), спарклайн с градиентной заливкой, точкой на
последней точке и метками min/max, подсветка при наведении, мигание
при изменении значений и пульсация «горячей» границы."""
import os
import tkinter as tk
import tkinter.font as tkfont

import sysinfo.theme as th
from sysinfo.theme import px, fnt


def _rrect(x0, y0, x1, y1, r):
    """15 точек скруглённого прямоугольника (для smooth-полигона)."""
    mx = (x0 + x1) // 2
    my = (y0 + y1) // 2
    return [x0, y0 + r,
            x0, y0,
            x0 + r, y0,
            mx, y0,
            x1 - r, y0,
            x1, y0,
            x1, y0 + r,
            x1, my,
            x1, y1 - r,
            x1, y1,
            x1 - r, y1,
            mx, y1,
            x0 + r, y1,
            x0, y1,
            x0, y1 - r]


# ── hi-tech детали ─────────────────────────────────────────
def _glow_color(ratio):
    """Акцент, втёртый в фон карточки (канвас без альфы — глов = blend)."""
    return th.blend(th.CARD, th.ACCENT, ratio)


def _corners(cv, x0, y0, x1, y1, size, color, width=2, tags=()):
    """Четыре HUD-уголка (L-метки) по краям карточки — hi-tech акцент."""
    items = []
    s = max(2, size)
    for (cx, cy, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1),
                             (x0, y1, 1, -1), (x1, y1, -1, -1)):
        items.append(cv.create_line(cx, cy + dy * s, cx, cy, cx + dx * s, cy,
                                    fill=color, width=width, capstyle="round",
                                    tags=tags))
    return items


class Card:
    def __init__(self, parent, x, y, w, h, title, icon, rows,
                 bar=None, cores=False, spark=False, hidden=False):
        self.title = title
        self.tx, self.ty = x, y
        self._lay_pos = 0   # позиция в сетке раскладки (задаёт layout_cards)
        self.cv = tk.Canvas(parent, width=w, height=h, bg=th.BG, highlightthickness=0)
        if hidden:
            # покажем позже (постепенное появление карточек)
            self.cv.place_forget()
        else:
            self.cv.place(x=x, y=y)
        # скруглённый прямоугольник (smooth-полигон: 15 точек);
        # в Tahoe — крупный радиус (мак-стекло)
        r = th.card_radius()
        mx = (w - 2) // 2
        my = (h - 2) // 2
        pts = [1, 1 + r,
               1, 1,
               1 + r, 1,
               mx, 1,
               w - 1 - r, 1,
               w - 1, 1,
               w - 1, 1 + r,
               w - 1, my,
               w - 1, h - 1 - r,
               w - 1, h - 1,
               w - 1 - r, h - 1,
               mx, h - 1,
               1 + r, h - 1,
               1, h - 1,
               1, h - 1 - r]
        self.poly = self.cv.create_polygon(pts, smooth=True, fill=th.CARD,
                                           outline=th.BORDER, width=1)
        # верхний край: в Tahoe — светлая «стеклянная» кромка (свет сверху),
        # в прочих темах — hi-tech акцентная «световая» линия
        _top = th.card_toplight()
        if _top:
            self.topline = self.cv.create_line(px(10), 1, w - px(10), 1,
                                               fill=_top, width=2,
                                               capstyle="round")
        else:
            self.topline = self.cv.create_line(px(10), 1, w - px(10), 1,
                                               fill=_glow_color(0.5),
                                               width=2, capstyle="round")
        # иконка в «плитке» — скруглённый квадрат акцентного тона
        # + свечение (кольцо) вокруг плитки
        ts = px(32)
        tx, ty = px(10), px(7)
        self.tile_glow = self.cv.create_polygon(
            _rrect(tx - px(3), ty - px(3), tx + ts + px(3), ty + ts + px(3),
                   px(13)),
            smooth=True, fill=_glow_color(0.16), outline="")
        self.tile = self.cv.create_polygon(_rrect(tx, ty, tx + ts, ty + ts, px(9)),
                                           smooth=True, fill=th.ACCENT_BG, outline="")
        icon(self.cv, tx + px(2), ty + px(2), th.ACCENT)
        f_title = fnt(11, bold=True)
        self.cv.create_text(tx + ts + px(8), ty + ts // 2, text=title,
                            anchor="w", fill=th.TEXT, font=f_title)

        # состояние: наведение / пульсация / анимации
        self._pulsing = False
        self._pulse_on = False
        self._pulse_job = None
        self._bar_job = None
        self._bar_anim = None
        self._bar_target = 0.0
        self._bar_suffix = ""
        self._flash_item = None
        self._flash_job = None
        self.row_ids = {}
        self.row_geom = {}
        self.row_bars = {}   # key → (bg_id, fg_id, x0, x1, y0, y1)
        self.core_ids = []
        self.core_geom = []
        self._last_cores = None
        self.spark_strips = []
        self._spark_xc = []
        self._spark_xl = []
        self._spark_xr = []
        self.spark_line = None
        self.spark_dot = None
        self.spark_max = None
        self.spark_min = None
        self._last_spark = None

        # строки: (ключ, значение[, цвет[, мини-полоска]])
        f_key = fnt(9)
        f_val = fnt(9)
        f_sub = fnt(8)
        self._f_val = tkfont.Font(font=f_val)
        self._f_sub = tkfont.Font(font=f_sub)
        self.row_subs = {}    # key → item подстроки (мини-строки) или None
        self.row_maxw = {}    # key → макс. ширина значения (перестройка при update)
        self.sub_maxw = w - px(32)
        yy = px(46)
        for item in rows:
            key, val = str(item[0]), str(item[1])
            col = item[2] if len(item) > 2 and item[2] else th.TEXT
            mini = bool(len(item) > 3 and item[3])
            # свободное место для значения: от края метки до правого края карточки
            maxw = w - px(16) - self._f_val.measure(key) - px(24)
            self.row_maxw[key] = maxw
            self.cv.create_text(px(16), yy + px(8), text=key, anchor="w",
                                fill=th.SUB, font=f_key)
            # значение в одну строку, выровненное по правому краю
            vid = self.cv.create_text(w - px(16), yy + px(8),
                                      text=self._fit(val, maxw),
                                      anchor="e", fill=col, font=f_val)
            self.row_ids[key] = vid
            if mini:
                # подстрока (2-я строка): доп. данные, напр. скорость диска
                self.row_subs[key] = self.cv.create_text(
                    px(16), yy + px(19), text="", anchor="w",
                    fill=th.SUB, font=f_sub)
                by0, by1 = yy + px(25), yy + px(30)
                bbg = self.cv.create_rectangle(px(16), by0, w - px(16), by1,
                                               fill=th.BAR_BG, outline="")
                bfg = self.cv.create_rectangle(px(16), by0, px(16), by1,
                                               fill=th.ACCENT, outline="")
                self.row_bars[key] = (bbg, bfg, px(16), w - px(16), by0, by1)
                self.row_geom[key] = (px(8), yy - px(2), w - px(8), by1 + px(2))
                yy += px(36)
            else:
                self.row_subs[key] = None
                self.row_geom[key] = (px(8), yy - px(2), w - px(8), yy + px(24))
                yy += px(26)
        # полоса прогресса
        if bar:
            yy += px(4)
            bw = w - px(32)
            self.bar_x0 = px(16)
            self.bar_y0, self.bar_y1 = yy + px(4), yy + px(16)
            self.bar_bg = self.cv.create_rectangle(self.bar_x0, self.bar_y0,
                                                   self.bar_x0 + bw, self.bar_y1,
                                                   fill=th.BAR_BG, outline="")
            self.bar_fg = self.cv.create_rectangle(self.bar_x0, self.bar_y0,
                                                   self.bar_x0, self.bar_y1,
                                                   fill=th.ACCENT, outline="")
            # hi-tech: «светящийся» правый край полосы
            self.bar_glow = self.cv.create_rectangle(self.bar_x0, self.bar_y0,
                                                     self.bar_x0, self.bar_y0,
                                                     fill=th.ACCENT, outline="")
            self.bar_txt = self.cv.create_text(self.bar_x0 + bw, yy + px(10),
                                               text="0%", anchor="e",
                                               fill=th.TEXT, font=fnt(9))
            self.bar_w_total = bw
            # секция занимает px(34) — как заделанно в card_h (иначе спарклайн
            # начинается в пределах полосы, и «%» полосы накладывается на
            # метку max спарклайна — то же самое на карточках с ядрами)
            yy += px(30)
        else:
            self.bar_bg = None
            self.bar_fg = None
            self.bar_glow = None
            self.bar_txt = None
            self.bar_w_total = 0
        # мини-столбики по ядрам CPU
        if cores:
            n = max(2, os.cpu_count() or 4)
            self.core_x0 = px(16)
            self.core_w = w - px(32)
            self.core_y0 = yy + px(6)
            self.core_h = px(18)
            gap = max(1, px(1))
            cw = max(px(2), (self.core_w - (n - 1) * gap) // n)
            for k in range(n):
                x0 = self.core_x0 + k * (cw + gap)
                self.core_geom.append((x0, x0 + cw))
                self.core_ids.append(self.cv.create_rectangle(
                    x0, self.core_y0 + self.core_h, x0 + cw, self.core_y0 + self.core_h,
                    fill=th.BAR_BG, outline=""))
            yy += px(24)
        # спарклайн (история 0–100 %): градиентные полоски под линией,
        # линия, точка на последнем значении, метки max/min справа
        if spark:
            reserve = px(40)
            self.spark_x0 = px(16)
            self.spark_w = max(px(20), w - px(32) - reserve)
            self.spark_y0 = yy + px(6)
            self.spark_h = px(24)
            bot = self.spark_y0 + self.spark_h
            n_st = 40
            step = self.spark_w / n_st
            for i in range(n_st):
                xl = self.spark_x0 + i * step
                xr = xl + step + 1
                xc = (xl + xr) / 2
                self._spark_xl.append(xl)
                self._spark_xr.append(xr)
                self._spark_xc.append(xc)
                self.spark_strips.append(self.cv.create_rectangle(
                    xl, bot, xr, bot,
                    fill=th.blend(th.CARD, th.ACCENT, 0.06), outline=""))
            flat = [self.spark_x0, bot, self.spark_x0 + self.spark_w, bot]
            # hi-tech: широкая полупрозрачная «подсветка» под линией (glow)
            self.spark_glow = self.cv.create_line(*flat,
                                                  fill=th.blend(th.CARD,
                                                                th.ACCENT, 0.28),
                                                  width=max(3, px(3)),
                                                  smooth=True, capstyle="round")
            self.spark_line = self.cv.create_line(*flat, fill=th.ACCENT,
                                                  width=max(1, px(1)))
            self.spark_r = px(3)
            self.spark_dot = self.cv.create_oval(
                self.spark_x0 - self.spark_r, bot - self.spark_r,
                self.spark_x0 + self.spark_r, bot + self.spark_r,
                fill=th.ACCENT, outline="")
            self.spark_max = self.cv.create_text(w - px(16), self.spark_y0 + px(1),
                                                 text="", anchor="e", fill=th.SUB,
                                                 font=fnt(7))
            self.spark_min = self.cv.create_text(w - px(16), bot - px(1),
                                                 text="", anchor="e", fill=th.SUB,
                                                 font=fnt(7))
            yy += px(30)

        # подсветка карточки при наведении курсора.
        # Бинды на САМУЮ канву (widget-level), а не на тег "all":
        # tag_bind("all", "<Enter>") шлёт Enter/Leave на КАЖДЫЙ элемент
        # (фон, бары, строки, спарк — десятки штук). При активации окна
        # Tk пере-вычисляет hover по всем элементам, а перерисовка в tick
        # меняет «горячий» элемент → шквал событий на главном потоке →
        # 100% CPU и «Не отвечает» при переключении на окно.
        self.cv.bind("<Enter>", self._hover_on)
        self.cv.bind("<Leave>", self._hover_off)
        self._corner_items = None
        self._hovered = False

    def reveal(self):
        """Показать канву (после place_forget при постепенном появлении)."""
        try:
            self.cv.place(x=self.tx, y=self.ty)
        except tk.TclError:
            pass

    def reframe(self, w, h):
        """Быстрое растяжение канвы во время drag-ресайза: рамка и
        «стеклянная» кромка — по новому размеру, контент НЕ
        пересоздаётся (полная пересборка — в layout_cards, когда окно
        отпустят)."""
        if w < 2 or h < 2:
            return
        try:
            self.cv.configure(width=w, height=h)
            self.cv.coords(self.poly,
                           _rrect(1, 1, w - 1, h - 1, th.card_radius()))
            if getattr(self, "topline", None) is not None:
                self.cv.coords(self.topline, px(10), 1, w - px(10), 1)
            # HUD-уголки (hover) остались по старой ширине — уберём,
            # при следующем наведении нарисуются заново
            corner = getattr(self, "_corner_items", None)
            if corner:
                self.cv.delete(*corner)
                self._corner_items = None
        except tk.TclError:
            pass

    def move(self, x, y, w, h):
        """Сместить и растянуть канву (быстрый проход ресайза)."""
        self.tx, self.ty = x, y
        try:
            if self.cv.place_info():
                self.cv.place(x=x, y=y)
            self.reframe(w, h)
        except tk.TclError:
            pass

    # ── границы: наведение и пульсация ──
    def _set_border(self, color, width):
        try:
            self.cv.itemconfig(self.poly, outline=color, width=width)
        except tk.TclError:
            pass

    def _hover_on(self, e=None):
        if self._pulsing or self._hovered:
            return
        self._hovered = True
        self._set_border(th.ACCENT, px(2))
        # hi-tech: HUD-уголки при наведении (тег задаётся при создании)
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        if w < 2 or h < 2:
            return  # канва ещё не отображена — углы появятся при следующем входе
        if self._corner_items is None:
            self._corner_items = _corners(self.cv, 3, 3,
                                          w - 3,
                                          h - 3,
                                          px(10), th.ACCENT, width=2,
                                          tags=("hcorner",))
            try:
                self.cv.tag_raise("hcorner")
            except tk.TclError:
                pass

    def _hover_off(self, e=None):
        if self._pulsing or not self._hovered:
            return
        self._hovered = False
        self._set_border(th.BORDER, 1)
        if self._corner_items is not None:
            try:
                self.cv.delete(*self._corner_items)
            except tk.TclError:
                pass
            self._corner_items = None

    def set_pulse(self, on):
        """Пульсирующая красная граница (GPU горячий)."""
        on = bool(on)
        if on == self._pulsing:
            return
        self._pulsing = on
        if self._pulse_job is not None:
            try:
                self.cv.after_cancel(self._pulse_job)
            except Exception:
                pass
            self._pulse_job = None
        if not on:
            self._pulse_on = False
            self._set_border(th.BORDER, 1)
            return
        self._pulse_on = True
        self._pulse_tick()

    def _pulse_tick(self):
        if not self._pulsing:
            return
        if self._pulse_on:
            self._set_border(th.TEMP_HOT, px(2))
        else:
            self._set_border(th.BORDER, 1)
        self._pulse_on = not self._pulse_on
        try:
            self._pulse_job = self.cv.after(500, self._pulse_tick)
        except Exception:
            self._pulse_job = None

    # ── полоса прогресса (цвет по нагрузке, плавная анимация) ──
    def _paint_bar(self, v):
        w = int(self.bar_w_total * v / 100.0)
        col = th.load_color(v) or th.ACCENT
        try:
            # hi-tech: скруглённый бар + «светящийся» правый край
            x_end = self.bar_x0 + (max(w, px(8)) if v > 0.5 else 0)
            self.cv.coords(self.bar_fg, self.bar_x0, self.bar_y0, x_end,
                           self.bar_y1)
            self.cv.itemconfig(self.bar_fg, fill=col)
            if v > 0.5:
                self.cv.coords(self.bar_glow, x_end - px(1), self.bar_y0 - px(2),
                               x_end + px(1), self.bar_y1 + px(2))
                self.cv.itemconfig(self.bar_glow,
                                   fill=th.blend(th.CARD, col, 0.55))
            else:
                self.cv.coords(self.bar_glow, self.bar_x0, self.bar_y0,
                               self.bar_x0, self.bar_y0)
            txt = f"{v:.0f}%" + self._bar_suffix
            self.cv.itemconfig(self.bar_txt, text=txt)
        except tk.TclError:
            pass

    def set_bar(self, pct, suffix=""):
        if self.bar_fg is None:
            return
        self._bar_suffix = suffix or ""
        try:
            tgt = float(pct)
        except Exception:
            return
        tgt = max(0.0, min(100.0, tgt))
        self._bar_target = tgt
        if self._bar_job is not None:
            try:
                self.cv.after_cancel(self._bar_job)
            except Exception:
                pass
            self._bar_job = None
        cur = self._bar_anim if self._bar_anim is not None else 0.0
        if abs(cur - tgt) < 0.4:
            self._bar_anim = tgt
            self._paint_bar(tgt)
            return
        self._bar_anim = cur
        def step():
            cur = self._bar_anim
            tgt = self._bar_target
            if abs(cur - tgt) < 0.5:
                self._bar_anim = tgt
                self._bar_job = None
                self._paint_bar(tgt)
                return
            self._bar_anim = cur + (tgt - cur) * 0.35
            self._paint_bar(self._bar_anim)
            try:
                self._bar_job = self.cv.after(18, step)
            except Exception:
                self._bar_job = None
        try:
            self._bar_job = self.cv.after(18, step)
        except Exception:
            self._bar_job = None

    # ── строки ──
    def _fit(self, text, maxw):
        """Уложим значение в maxw px, иначе обрежем с многоточием."""
        text = str(text)
        if self._f_val.measure(text) <= maxw:
            return text
        while text and self._f_val.measure(text + "…") > maxw:
            text = text[:-1]
        return (text + "…") if text else "…"

    def _fit_sub(self, text):
        """Подстрока — в ширину карточки, с обрезкой."""
        text = str(text)
        if self._f_sub.measure(text) <= self.sub_maxw:
            return text
        while text and self._f_sub.measure(text + "…") > self.sub_maxw:
            text = text[:-1]
        return (text + "…") if text else "…"

    def _flash(self, key):
        """Короткая подсветка строки при смене значения."""
        g = self.row_geom.get(key)
        if g is None:
            return
        x0, y0, x1, y1 = g
        try:
            if self._flash_item is not None:
                self.cv.delete(self._flash_item)
            self._flash_item = self.cv.create_rectangle(
                x0 + 2, y0 + 1, x1 - 2, y1 - 1,
                fill=th.blend(th.CARD, th.ACCENT, 0.20), outline="")
            self.cv.tag_raise(self._flash_item, self.poly)
        except tk.TclError:
            self._flash_item = None
            return
        steps = 5
        def tick(i):
            if self._flash_item is None:
                return
            if i >= steps:
                try:
                    self.cv.delete(self._flash_item)
                except tk.TclError:
                    pass
                self._flash_item = None
                return
            try:
                self.cv.itemconfig(self._flash_item,
                                   fill=th.blend(th.CARD, th.ACCENT,
                                                 0.20 * (steps - i) / steps))
            except tk.TclError:
                self._flash_item = None
                return
            try:
                self._flash_job = self.cv.after(70, lambda: tick(i + 1))
            except Exception:
                pass
        try:
            self._flash_job = self.cv.after(70, lambda: tick(0))
        except Exception:
            pass

    def set_row(self, key, text, color=None, sub=None, bar_pct=None,
                bar_color=None, flash=True):
        """Обновить значение строки по ключу.

        color  — цвет значения; sub — подстрока (2-я строка мини-строки);
        bar_pct/bar_color — мини-полоска; flash — подсветка при смене текста.
        """
        it = self.row_ids.get(key)
        if it is None:
            return
        new = self._fit(text, self.row_maxw.get(key, 10**9))
        try:
            old = self.cv.itemcget(it, "text")
        except tk.TclError:
            return
        if old != new:
            try:
                self.cv.itemconfig(it, text=new)
            except tk.TclError:
                return
            if flash:
                self._flash(key)
        if color:
            try:
                self.cv.itemconfig(it, fill=color)
            except tk.TclError:
                pass
        subit = self.row_subs.get(key)
        if subit is not None and sub is not None:
            sub_new = self._fit_sub(sub)
            try:
                if self.cv.itemcget(subit, "text") != sub_new:
                    self.cv.itemconfig(subit, text=sub_new)
            except tk.TclError:
                pass
        if bar_pct is not None and key in self.row_bars:
            self._paint_row_bar(key, bar_pct, bar_color)

    def _paint_row_bar(self, key, pct, color=None):
        bbg, bfg, x0, x1, y0, y1 = self.row_bars[key]
        try:
            pct = max(0.0, min(100.0, float(pct)))
            if pct > 0.5:
                self.cv.coords(bfg, x0, y0, x0 + (x1 - x0) * pct / 100.0, y1)
            else:
                self.cv.coords(bfg, x0, y0, x0, y1)
            self.cv.itemconfig(bfg, fill=color or th.ACCENT)
        except (tk.TclError, ValueError):
            pass

    # ── ядра ──
    def set_cores(self, pcts):
        """Загрузить значения по ядрам (список процентов 0–100)."""
        if not self.core_ids or not pcts:
            return
        if list(pcts) == self._last_cores:
            return
        self._last_cores = list(pcts)
        yb = self.core_y0 + self.core_h
        for i, it in enumerate(self.core_ids):
            p = pcts[i % len(pcts)]
            try:
                p = float(p)
            except Exception:
                continue
            p = max(0.0, min(100.0, p))
            h = int(self.core_h * p / 100.0)
            x0, x1 = self.core_geom[i]
            try:
                self.cv.coords(it, x0, yb - max(h, px(1)), x1, yb)
                self.cv.itemconfig(it, fill=th.load_color(p) or th.ACCENT)
            except tk.TclError:
                pass

    # ── спарклайн ──
    @staticmethod
    def _line_y_at(xs, ys, x):
        """Линейная интерполяция y(x) по точкам спарклайна."""
        n = len(xs)
        if n == 1:
            return ys[0]
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        lo, hi = 0, n - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if xs[mid] <= x:
                lo = mid
            else:
                hi = mid
        t = (x - xs[lo]) / max(1e-9, xs[hi] - xs[lo])
        return ys[lo] + (ys[hi] - ys[lo]) * t

    def set_spark(self, vals):
        """Написать историю (0–100 %) в спарклайн: градиент + точка + min/max."""
        if not self.spark_strips:
            return
        try:
            vals = [float(v) for v in vals]
        except Exception:
            return
        if not vals or vals == self._last_spark:
            return
        self._last_spark = vals
        stride = max(1, len(vals) // 240)
        vals = vals[::stride]
        x0, w = self.spark_x0, self.spark_w
        y0, h = self.spark_y0, self.spark_h
        bot = y0 + h
        n = len(vals)
        xs, ys = [], []
        for i, v in enumerate(vals):
            v = max(0.0, min(100.0, v))
            xs.append(x0 + (w * i / max(1, n - 1)))
            ys.append(bot - (h * v / 100.0))
        flat = []
        for a, b in zip(xs, ys):
            flat.extend((a, b))
        try:
            self.cv.coords(self.spark_glow, *flat)
            self.cv.coords(self.spark_line, *flat)
            lx, ly = xs[-1], ys[-1]
            self.cv.coords(self.spark_dot, lx - self.spark_r, ly - self.spark_r,
                           lx + self.spark_r, ly + self.spark_r)
        except (tk.TclError, IndexError):
            pass
        # градиентные полоски: интенсивность следует за линией
        base, acc = th.CARD, th.ACCENT
        for i, sid in enumerate(self.spark_strips):
            yl = self._line_y_at(xs, ys, self._spark_xc[i])
            try:
                if yl < bot - 0.5:
                    self.cv.coords(sid, self._spark_xl[i], yl,
                                   self._spark_xr[i], bot)
                    rel = max(0.0, min(1.0, (bot - yl) / h))
                    self.cv.itemconfig(sid, fill=th.blend(base, acc, 0.05 + 0.24 * rel))
                else:
                    self.cv.coords(sid, self._spark_xl[i], bot,
                                   self._spark_xr[i], bot)
            except tk.TclError:
                pass
        try:
            mn, mx = min(vals), max(vals)
            self.cv.itemconfig(self.spark_max, text=f"{mx:.0f}%",
                               fill=th.load_color(mx) or th.SUB)
            self.cv.itemconfig(self.spark_min, text=f"{mn:.0f}%", fill=th.SUB)
        except (tk.TclError, ValueError):
            pass
