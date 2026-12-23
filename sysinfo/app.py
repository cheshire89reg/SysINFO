# -*- coding: utf-8 -*-
"""Окно приложения: шапка, карточки, живое обновление, трей, настройки."""
import os
import re
import time
import platform
import threading
import queue
import collections
import ctypes
import tkinter as tk
import tkinter.font as tkfont

import psutil

import sysinfo.theme as th
from sysinfo import storage
from sysinfo.theme import px, fnt
from sysinfo.icons import (icon_cpu, icon_ram, icon_gpu, icon_disk,
                           icon_screen, icon_net, icon_sys, icon_board,
                           icon_fan, icon_proc, icon_sun, icon_moon)
from sysinfo import APP_TITLE
from sysinfo.singleton import SingleInstance, bring_existing_to_front
from sysinfo.cards import Card, _rrect
from sysinfo.loops import BackgroundLoops
from sysinfo.overlay import OverlayHUD
from sysinfo import agent
from sysinfo import stress
from sysinfo.sensors import (gb, fmt_temp, fmt_freq, fmt_pct, fmt_uptime,
                             fmt_rate, get_info, fast_info, tray_temp, gpu_status,
                             gpu_temp_fallback, gpu_list, net_speed, disk_speed,
                             disk_busy,
                             report_text,
                              top_processes, fan_list,
                              battery_info, batt_time_str)
from sysinfo.tray import (tray_temp_image, tray_title,
                          tray_alert_image, tray_alert_title)

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

try:
    import pystray
except ImportError:
    pystray = None

W0 = th.W0

def make_tray_icon(name, image, title, menu, double_click=None):
    """Создать иконку трея; на Windows — с поддержкой двойного клика.

    pystray 0.19 не имеет параметра double_click, а win32-бэкенд в
    ``_on_notify`` обрабатывает только WM_LBUTTONUP (левый клик → дефолтный
    пункт меню; у нас его нет — левый клик ничего не делает) и WM_RBUTTONUP
    (меню). WM_LBUTTONDBLCLK просто игнорируется. Подклассиваем win32-иконку
    и ловим его сами; на прочих бэкендах — обычная иконка (фолбэк).
    """
    if double_click is not None:
        try:
            import pystray._win32 as _p32
            _WM_LBUTTONDBLCLK = 0x0203

            class _IconDbl(_p32.Icon):
                def _on_notify(self, wparam, lparam):
                    if lparam == _WM_LBUTTONDBLCLK:
                        try:
                            self._dbl_cb()
                        except Exception:
                            pass
                    else:
                        super()._on_notify(wparam, lparam)

            icon = _IconDbl(name, image, title, menu)
            icon._dbl_cb = double_click
            return icon
        except Exception:
            pass
    return pystray.Icon(name, image, title, menu)

# ── Геометрия ─────────────────────────────────────────────
def layout_size(scale, n_disks, n_health=0):
    """Точный размер окна (W, H) при заданном масштабе.

    n_health — число физических дисков (строки здоровья на «Дисках»):
    без них карточка недооценена, и на машинах с кучей дисков окно
    открывается короче содержимого.
    """
    m = int(round(24 * scale))
    top = int(round(140 * scale))
    rh = int(round(26 * scale))
    def card_h(n, bar, cores=False, spark=False, mini=0):
        h = int(round(46 * scale)) + n * rh + int(round(12 * scale))
        if mini:
            h += int(round(mini * 10 * scale))
        if bar:
            h += int(round(34 * scale))
        if cores:
            h += int(round(30 * scale))
        if spark:
            h += int(round(30 * scale))
        return h
    # все карточки — одинаковой высоты (по самой «высокой»)
    n_diskrows = n_disks + n_health          # диски + строки здоровья
    cards = [card_h(9, False),                 # Система (+ батарея)
             card_h(10, False),                # Материнская плата
             card_h(4, True, True, True, mini=1),  # Процессор (бар + ядра + спарк + мини)
             card_h(9, True, False, True),     # Видеокарта
             card_h(7, True, False, True),     # Память
             card_h(max(1, n_diskrows), False, mini=max(1, n_diskrows)),   # Диски (+ здоровье)
             card_h(5, False),                 # Топ процессов (5 мини-строк)
             card_h(2, False),                 # Экран
             card_h(4, False),                 # Сеть
             card_h(2, False)]                 # Вентиляторы
    h = max(cards)
    W = int(round(W0 * scale))
    n_rows = (len(cards) + 4) // 5              # 5 карточек в ряд
    total = top + n_rows * (h + m) + m   # + нижний отступ от края окна
    return W, total

# ── Шапка ─────────────────────────────────────────────────
class Header:
    """Шапка окна: логотип, название, кнопка смены темы.

    Самостоятельный блок — первый элемент раскладки. Держит свою канву,
    состояние hover кнопки темы и ссылку на изображение логотипа.
    Состояние перетаскивания (self._dx/_dy, self.x/self.y) — у App.
    """
    def __init__(self, app):
        self.app = app
        self.h = px(140)    # высота шапки (под логотип 120x120)
        w = app.root.winfo_width()
        if w < 2:           # окно ещё не отображено
            w = app.W
        self.cv = tk.Canvas(app.root, width=w, height=self.h, bg=th.BG, highlightthickness=0)
        self.cv.place(x=0, y=0)

        self._logo_img = None
        self._theme_items = None
        self._title_item = None
        self._theme_hover = False
        self._chip_items = []
        self._divider_items = []

        # логотип — слева, 120x120 px, чуть ниже центра
        logo = self._load_logo()
        if logo:
            dy = px(9)
            self.cv.create_image(px(12), self.h // 2 + dy, anchor="w",
                                 image=logo)

        # название — по центру (чуть выше середины, под ним луч акцента,
        # затем чипы состояния)
        self._title_item = self.cv.create_text(w // 2, int(self.h * 0.34),
                             text=APP_TITLE, anchor="center",
                             fill=th.TEXT, font=fnt(16, bold=True))

        # hi-tech: «луч» под названием (яркий центр + гаснущие бока)
        bx, by = w // 2, int(self.h * 0.52)
        half = px(70)
        self._beam = (
            self.cv.create_line(bx - half, by, bx - px(20), by,
                                fill=th.blend(th.BG, th.ACCENT, 0.25),
                                width=1, capstyle="round"),
            self.cv.create_line(bx - px(20), by, bx + px(20), by,
                                fill=th.ACCENT, width=2, capstyle="round"),
            self.cv.create_line(bx + px(20), by, bx + half, by,
                                fill=th.blend(th.BG, th.ACCENT, 0.25),
                                width=1, capstyle="round"),
        )
        # геометрия луча для «шиммера» (Tahoe)
        self._beam_cx, self._beam_y, self._beam_half = bx, by, half
        self._shimmer = None
        self._shimmer_x = bx - half
        self._shimmer_job = None
        if th.is_glass():
            self._start_shimmer()
        self._draw_divider(w)
        self._draw_chips()

        # перетаскивание за шапку (состояние — у App)
        self.cv.bind("<Button-1>", app._drag_start, add="+")
        self.cv.bind("<B1-Motion>", app._drag, add="+")

        # кнопка смены темы (справа в шапке); передаём реальную ширину шапки,
        # т.к. у ещё не отображённой канвы winfo_width() == 1
        self._draw_theme_toggle(w)

        # hover/клик — один раз: биндинги живут на канве и действуют на новые теги
        self.cv.tag_bind("tbtn", "<Enter>", self._hover_on)
        self.cv.tag_bind("tbtn", "<Leave>", self._hover_off)
        self.cv.tag_bind("tbtn", "<Button-1>", app.toggle_theme)

    def _load_logo(self):
        """Загрузить логотип evglab.png, размер 120x120 px.

        Исходный логотип — чёрный рисунок на прозрачном фоне, поэтому для
        контраста на фоне шапки перекрашиваем его в основной цвет текста
        активной темы: белый на тёмном фоне, тёмный на светлом
        (прозрачность и сглаживание краёв сохраняются).
        """
        try:
            if Image is None:
                return None
            logo_path = os.path.join(th.base_dir(), "evglab.png")
            if not os.path.exists(logo_path):
                return None
            img = Image.open(logo_path).convert("RGBA")
            t = th.TEXT.lstrip("#")
            tint = (int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16))
            colored = Image.new("RGBA", img.size, tint + (255,))
            colored.putalpha(img.getchannel("A"))
            img = colored.resize((120, 120), Image.LANCZOS)
            self._logo_img = ImageTk.PhotoImage(img)   # сохранить ссылку (иначе GC удалит)
            return self._logo_img
        except Exception:
            return None

    def _draw_theme_toggle(self, w=None):
        """Кнопка темы справа в шапке; перерисовывается при resize.

        В Tahoe — горизонтальная «пилюля» (мак-скругление); в остальных
        темах — прежний квадратный тайл.
        """
        cv = self.cv
        # winfo_width() до отображения канвы возвращает 1 — не доверяем ему
        if not w or w < 2:
            w = self.app.W
        if self._theme_items:
            try:
                cv.delete(*self._theme_items)
            except tk.TclError:
                pass
        glass = th.is_glass()
        if glass:
            tw, thh = px(66), px(30)
        else:
            tw, thh = px(40), px(40)
        hx = w - px(16) - tw
        hy = (self.h - thh) // 2
        base_fill = th.blend(th.BG, th.ACCENT, 0.05) if glass else th.BG
        if glass:
            r = thh // 2
            pts = self._pill_pts(hx, hy, tw, thh, r)
            rect = cv.create_polygon(pts, smooth=True,
                                     fill=base_fill,
                                     outline=th.BORDER, width=max(1, px(1)),
                                     tags=("tbtn",))
        else:
            rect = cv.create_rectangle(hx, hy, hx + tw, hy + thh,
                                       fill=base_fill, outline="", width=0,
                                       tags=("tbtn",))
        before = set(cv.find_all())
        ix = hx + (tw - px(28)) // 2
        iy = hy + (thh - px(28)) // 2
        if th.THEME == "dark":
            icon_sun(cv, ix, iy, th.ACCENT, tags=("tbtn",))
        else:
            icon_moon(cv, ix, iy, th.ACCENT, tags=("tbtn",))
        self._theme_items = [rect] + [i for i in cv.find_all() if i not in before]
        self._theme_base_fill = base_fill
        self._theme_hover = False

    @staticmethod
    def _pill_pts(x, y, w, h, r):
        """Точки smooth-полигона «пилюли» (r = h/2).

        8 точек: три на верхнем крае, по одной на каждом «полушарии»
        (как в карточках — плавное скругление через smooth=True).
        """
        x2, y2 = x + w, y + h
        mx = x + w // 2
        my = y + h // 2
        return [x + r, y,
                mx, y,
                x2 - r, y,
                x2, my,
                x2 - r, y2,
                mx, y2,
                x + r, y2,
                x, my]

    def _hover_on(self, e=None):
        if self._theme_hover:
            return
        self._theme_hover = True
        if self._theme_items:
            self.cv.itemconfigure(self._theme_items[0], fill=th.BTN_HOVER)

    def _hover_off(self, e=None):
        self._theme_hover = False
        if self._theme_items:
            self.cv.itemconfigure(self._theme_items[0],
                                  fill=getattr(self, "_theme_base_fill", th.BG))

    # ── «шиммер-луч» (Tahoe): пробегающий по линии под названием ───────
    def _start_shimmer(self):
        """Запустить анимацию «блика» по лучу (только Tahoe)."""
        if getattr(self, "_shimmer_job", None) is not None:
            return
        if getattr(self, "_beam_half", 0) <= 0:
            return
        self._shimmer_x = getattr(self, "_beam_cx", 0) - self._beam_half
        self._tick_shimmer()

    def _tick_shimmer(self):
        try:
            cv = self.cv
            if getattr(self, "_shimmer", None) is not None:
                cv.delete(self._shimmer)
            cx = getattr(self, "_beam_cx", 0)
            cy = getattr(self, "_beam_y", 0)
            half = getattr(self, "_beam_half", px(70))
            span = px(26)                       # «хвост» блика
            x0 = self._shimmer_x - span
            x1 = self._shimmer_x
            if x0 < cx - half:
                x0 = cx - half
            if x1 > cx + half:
                x1 = cx + half
            if x1 > x0:
                # градиент: три сегмента (гаснущий хвост → яркая голова)
                cv.create_line(x0, cy, (x0 + x1) // 2, cy,
                               fill=th.blend(th.BG, th.ACCENT, 0.20),
                               width=2, capstyle="round")
                self._shimmer = cv.create_line(
                    (x0 + x1) // 2, cy, x1, cy,
                    fill=th.blend(th.BG, th.ACCENT, 0.60),
                    width=3, capstyle="round")
            else:
                self._shimmer = None
            # продвигаем голову блика вправо
            self._shimmer_x += px(2)
            if self._shimmer_x > cx + half:
                self._shimmer_x = cx - half    # сброс в начало
            self._shimmer_job = cv.after(16, self._tick_shimmer)
        except tk.TclError:
            self._shimmer_job = None

    def _stop_shimmer(self):
        if getattr(self, "_shimmer_job", None) is not None:
            try:
                self.cv.after_cancel(self._shimmer_job)
            except Exception:
                pass
        self._shimmer_job = None
        if getattr(self, "_shimmer", None) is not None:
            try:
                self.cv.delete(self._shimmer)
            except tk.TclError:
                pass
        self._shimmer = None

    def resize(self, w):
        """Перерисовать при изменении ширины окна."""
        if w < 2:
            w = self.app.W
        if self._theme_items:
            try:
                cv = self.cv
                cv.delete(*self._theme_items)
            except tk.TclError:
                pass
        self._theme_items = None
        self.cv.configure(width=w)
        # название перецентрировать (нарисовано по старой ширине)
        if self._title_item is not None:
            try:
                self.cv.coords(self._title_item, w // 2, int(self.h * 0.34))
            except tk.TclError:
                pass
        # луч и разделитель — по новой ширине
        try:
            self.cv.delete(*self._beam)
        except tk.TclError:
            pass
        bx, by = w // 2, int(self.h * 0.52)
        half = px(70)
        self._beam = (
            self.cv.create_line(bx - half, by, bx - px(20), by,
                                fill=th.blend(th.BG, th.ACCENT, 0.25),
                                width=1, capstyle="round"),
            self.cv.create_line(bx - px(20), by, bx + px(20), by,
                                fill=th.ACCENT, width=2, capstyle="round"),
            self.cv.create_line(bx + px(20), by, bx + half, by,
                                fill=th.blend(th.BG, th.ACCENT, 0.25),
                                width=1, capstyle="round"),
        )
        # геометрия луча для шиммера — по новой ширине
        self._beam_cx, self._beam_y, self._beam_half = bx, by, half
        self._stop_shimmer()
        if th.is_glass():
            self._start_shimmer()
        self._draw_divider(w)
        self._draw_theme_toggle(w)
        self._draw_chips()

    def destroy(self):
        self._stop_shimmer()
        try:
            self.cv.destroy()
        except tk.TclError:
            pass
        self._logo_img = None
        self._theme_items = None
        self._title_item = None
        self._chip_items = []
        self._divider_items = []
        self._beam = ()
        self._shimmer = None
        self._shimmer_job = None

    # ── чипы состояния (CPU / RAM / GPU) ──
    def _chip_state(self):
        """Последние значения чипов (хранятся у App, переживают пересборку)."""
        st = getattr(self.app, "_chips", None) or {}
        return st.get("cpu"), st.get("ram"), st.get("gpu")

    def _draw_divider(self, w):
        """hi-tech: линия-разделитель под шапкой (акцент гаснет к краям)."""
        if self._divider_items:
            try:
                self.cv.delete(*self._divider_items)
            except tk.TclError:
                pass
            self._divider_items = []
        y = self.h - 1
        third = w // 3
        self._divider_items = [
            self.cv.create_line(0, y, third, y,
                                fill=th.blend(th.BG, th.ACCENT, 0.08), width=1),
            self.cv.create_line(third, y, 2 * third, y,
                                fill=th.blend(th.BG, th.ACCENT, 0.35), width=1),
            self.cv.create_line(2 * third, y, w, y,
                                fill=th.blend(th.BG, th.ACCENT, 0.08), width=1),
        ]

    def _draw_chips(self):
        """Чипы-«пилюли» CPU/RAM/GPU по центру шапки, под названием.

        Каждая пилюля: скруглённая плашка (акцент втёрт в фон + тонкая
        акцентная граница), слева — индикаторная точка цвета по порогу,
        справа — значение. Держимся левее правых 15 % шапки (там кнопка темы).
        """
        cv = self.cv
        if self._chip_items:
            try:
                cv.delete(*self._chip_items)
            except tk.TclError:
                pass
            self._chip_items = []
        w = self.app.root.winfo_width()
        if w < 2:
            w = self.app.W
        cpu, ram, gpu = self._chip_state()
        f = fnt(9)
        _fm = tkfont.Font(font=f)
        segs = [
            ("CPU", f"{cpu:.0f} %" if cpu is not None else "—",
             th.load_color(cpu) or th.SUB),
            ("RAM", f"{ram:.0f} %" if ram is not None else "—",
             th.load_color(ram) or th.SUB),
            ("GPU", f"{gpu:.0f} °C" if gpu is not None else "—",
             th.temp_color(gpu) or th.SUB),
        ]
        gap = px(10)
        pill_h = px(22)
        pw = [_fm.measure(s[0] + "  " + s[1]) + px(26) for s in segs]
        total = sum(pw) + gap * (len(segs) - 1)
        x = w // 2 - total // 2
        y = int(self.h * 0.78)
        for (name, val, c), pwid in zip(segs, pw):
            if th.is_glass():
                # «стекло»: почти белая (или тёмно-серая) полупрозрачная
                # плашка + светлая кромка
                white = "#FFFFFF" if th.THEME == "tahoe" else "#3A4152"
                pill_bg = th.blend(th.BG, white, 0.75)
                pill_bord = th.blend(th.BG, th.ACCENT, 0.22)
            else:
                pill_bg = th.blend(th.BG, th.ACCENT, 0.07)
                pill_bord = th.blend(th.BG, th.ACCENT, 0.30)
            self._chip_items.append(cv.create_polygon(
                _rrect(x, y - pill_h // 2, x + pwid, y + pill_h // 2,
                       pill_h // 2),
                smooth=True, fill=pill_bg, outline=pill_bord, width=1))
            # индикаторная точка (статус по порогам)
            dr = px(3)
            dx = x + px(10)
            self._chip_items.append(cv.create_oval(
                dx - dr, y - dr, dx + dr, y + dr, fill=c, outline=""))
            self._chip_items.append(cv.create_text(
                x + px(18), y, text=name, anchor="w", fill=th.SUB, font=f))
            self._chip_items.append(cv.create_text(
                x + pwid - px(8), y, text=val, anchor="e", fill=c,
                font=fnt(9, bold=True)))
            x += pwid + gap

    def update_chips(self, cpu=None, ram=None, gpu=None):
        """Обновить чипы: положить значения в состояние App и перерисовать."""
        st = getattr(self.app, "_chips", None)
        if st is None:
            st = {}
            self.app._chips = st
        for k, v in (("cpu", cpu), ("ram", ram), ("gpu", gpu)):
            if v is not None:
                st[k] = v
        try:
            self._draw_chips()
        except tk.TclError:
            pass


# ── Окно ──────────────────────────────────────────────────
class App(BackgroundLoops):
    def __init__(self, root):
        self.root = root
        # применяем сохранённый вид ДО сборки окна:
        # тема (тёмная/светлая/OLED), акцент, компактный режим
        self.accent = storage.load_accent()
        self.compact = storage.load_compact()
        # «Подробные датчики (UAC)»: elevated-агент (Ring0) → температуры
        # CPU (SMN), DIMM (SPD5) и материнской платы (SuperIO).
        self.detailed_sensors = storage.load_detailed_sensors()
        self.alerts = storage.load_alerts()  # пороговые оповещения (трей)
        self.alert_cpu_temp = storage.load_alert_cpu_temp()
        self.alert_gpu_temp = storage.load_alert_gpu_temp()
        self.alert_fan_stop = storage.load_alert_fan_stop()
        self._agent_elev_starting = False   # elevated-старт (UAC) уже в фоне
        th.apply_theme(storage.load_theme(), self.accent)
        self.root.title(APP_TITLE)
        self.root.configure(bg=th.BG)
        self.root.resizable(True, True)
        self._closing = False
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        # состояние иконки трея (создаётся при первом сворачивании)
        self._tray_icon = None
        self._tray_thread = None
        self._tray_starting = False
        self._tray_temp_stop = threading.Event()
        self._tray_temp_last = None   # последняя пара (t, src) — для сравнения в цикле
        self._settings_win = None
        self._report_win = None
        self._overlay = None   # плавающая сводка (поверх всех окон)


        # очередь команд из фоновых потоков (колбэки трея, воркер старта):
        # Tk не тред-безопасен, root.after() из чужого потока — риск краша
        self._cmd_q = queue.Queue()

        # интервал обновления (из настроек, 1–10 с)
        self.refresh_ms = storage.load_refresh_ms()

        self._base_scale = th.get_scale(root)
        # компактный режим — общий масштаб уменьшаем на ~15 %
        th.SCALE = self._base_scale * (0.85 if self.compact else 1.0)
        # окно показываем сразу: медленная статика (WMI, температуры,
        # nvidia-smi) соберётся фоном и наложится на карточки позже
        self.info = fast_info()
        self.W, self.H = layout_size(th.SCALE, len(self.info.get("disks", [])),
                                     self._n_health())

        # центрирование; если окно с заголовком не влезает в экран —
        # притягиваем к верхнему краю (нижняя строка карточек у таскбара)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        frame = int(round(40 * th.SCALE))   # заголовок + рамка, ~40 px @96dpi
        self.x = max(0, (sw - self.W) // 2)
        self.y = max(0, (sh - self.H - frame) // 2)
        self.root.geometry(f"{self.W}x{self.H}+{self.x}+{self.y}")
        # чтобы winfo_width() уже знал целевую ширину к моменту layout_cards()
        self.root.update_idletasks()

        # кэш GPU (t, u, vu, vt, pw, fn) — ДО _rows_data(): карточки читают
        # его для стартовых строк «Мощность/Вентилятор/Занято памяти/Температура»
        self._gpu_last = None
        self._gpu_busy = False

        # порядок карточек (из settings.json, слитый с дефолтным)
        self.card_order = storage.load_order([r[0] for r in self._rows_data()])

        # живые данные + история (спарклайны: до ~60 мин при 2 с)
        self._live = None
        self._prev_live = None          # значения предыдущего тика (стрелки тренда)
        self._gpu_prev_load = None      # нагрузка GPU предыдущего чтения
        self._chips = {"cpu": None, "ram": None, "gpu": None}
        self.hist_cpu = collections.deque(maxlen=1800)
        self.hist_ram = collections.deque(maxlen=1800)
        self.hist_gpu = collections.deque(maxlen=1800)
        self._gpu_name = str(self.info.get("gpu_name", "")).lower()
        # Выбор видеокарты для мониторинга (только если GPU > 1):
        # self._gpu_list = [(idx, name), ...] из sensors.gpu_list();
        # self._gpu_sel = выбранный idx (int) или None (главная/авто).
        try:
            self._gpu_list = gpu_list()
        except Exception:
            self._gpu_list = []
        saved = None
        try:
            saved = storage.load_gpu_sel()
        except Exception:
            pass
        if len(self._gpu_list) > 1:
            if saved is not None and any(ix == saved for ix, _ in self._gpu_list):
                self._gpu_sel = saved
            else:
                # по умолчанию — «главная» (первый в списке = primary/idx 0),
                # чтобы карта не «перескакивала» относительно предыдущего вида
                self._gpu_sel = self._gpu_list[0][0]
        else:
            self._gpu_sel = None
        # имя активной карты для строки «Модель» (и мапа idx→имя)
        self._gpu_names = {ix: nm for ix, nm in self._gpu_list}
        self._gpu_active_name = (
            self._gpu_names.get(self._gpu_sel) if self._gpu_sel is not None
            else self.info.get("gpu_name", "—"))
        # новые медленные данные (фон): кэш + флаги занятости воркеров
        self._core_t = []          # (номер ядра, °C)
        self._top_procs = []       # (имя, cpu %, rss)
        self._top_busy = False
        self._fan_data = []        # (имя, об/мин)
        self._fan_seen = False     # один раз: есть агенты LHM/OWM?
        self._fan_busy = False
        # новые данные агента: плата (SuperIO) + DRAM-детали + PWM
        self._board_data = None    # (voltages, temps) — (имя, значение) списки
        self._board_seen = False   # один раз: есть SuperIO в снимке?
        self._dram_data = None     # (freq_mts, [(слот, part)])
        self._dram_seen = False
        self._dram_temp = {}       # {слот: °C} — температуры датчиков DIMM
        self._pwm_data = []        # [(имя, %)] — шим GPU
        self._battery = battery_info()
        self._apply_battery(self._battery)
        self._tick_n = 0
        # пороговые оповещения (трей): состояние + анти-spam интервал
        self._alert_state = ("", 0.0)  # (текст оповещения, время показа)

        self.build()
        self.root.minsize(px(900), self.H)    # 5 карточек в ряд: 5*160 + 6*24;
        # высота — минимум полная: иначе нижняя строка карточек обрезается
        self.root.bind("<Configure>", self.on_resize)
        # сворачивание в панель задач → скрыть окно и показать иконку в трее
        self.root.bind("<Unmap>", self._on_unmap)
        # горячая клавиша краткой сводки (поверх всех окон)
        self.root.bind_all("<Control-Shift-L>", self._toggle_overlay)

        # автообновление: прогрев psutil (первый cpu_percent = 0) + тик
        try:
            psutil.cpu_percent(interval=None, percpu=True)
        except Exception:
            pass
        self._tick_job = self.root.after(self.refresh_ms, self.tick)
        # опрос команды из фоновых потоков (тик не обязателен, свой интервал)
        self._poll_cmds()

        # Встроенный сенсорный агент OwmAgent (скрытый, JSON-файл в %TEMP%,
        # без WMI). Стартуем до _start_bg, чтобы стартовая полная сборка
        # (get_info) успела поймать его снимок. «Подробные датчики» —
        # elevated-агент (UAC в фоне, не блокирует GUI). Если OwmAgent.exe
        # нет (не собран/не бандлится) — агент не стартует, SysINFO работает
        # как раньше (внешние WMI-агенты).
        self._ensure_agent()

        # фоновая сборка полного объёма данных (медленные сенсоры + WMI):
        # не блокирует показ окна
        t = threading.Thread(target=self._start_bg, daemon=True,
                             name="slow-info")
        t.start()
        self._start_thread = t

        # температуры CPU/RAM — фоновый сенсорный цикл (WMI медленный):
        # пока окно открыто, эти строки были статичными
        self._temp_stop = threading.Event()
        tt = threading.Thread(target=self._temp_loop, name="cpu-ram-temp",
                              daemon=True)
        tt.start()
        self._temp_thread = tt

        # вентиляторы — свой цикл: быстрый опрос, пока жив встроенный агент,
        # иначе медленный WMI (LHM/OWM) best-effort
        self._fan_stop = threading.Event()
        ft = threading.Thread(target=self._fan_loop, name="fans", daemon=True)
        ft.start()
        self._fan_thread = ft

        # датчики платы (SuperIO: напряжения/температуры) + DRAM-детали (SPD)
        # + шим GPU: из снимка встроенного агента (быстро, локальный JSON).
        # Без elevated → пусто, строки остаются «—».
        self._board_stop = threading.Event()
        bt = threading.Thread(target=self._board_loop, name="board-dram",
                              daemon=True)
        bt.start()
        self._board_thread = bt

        # стресс-нагрузка: лёгкий after()-цикл — таймер «Стресс» на карточках
        # живёт даже при редком главном тике (настройки: интервал обновления)
        self.root.after(500, self._stress_loop)

        # краткая сводка: автопоказ, если включена в настройках (с задержкой
        # — чтобы первый тик уже дал живые данные)
        if storage.load_overlay():
            self.root.after(1500, lambda: self._set_overlay(True))

    def _start_bg(self):
        """Полная статика (WMI + температуры + nvidia-smi) вне главного потока."""
        try:
            info = get_info()
        except Exception:
            info = {}
        self._post(lambda: self._apply_slow_info(info))

    def _apply_battery(self, b):
        """Батарея: строки карточки «Система» (только если батарея есть)."""
        if self._closing:
            return
        if b:
            self.info["batt_txt"] = f"{b['percent']:.0f} %"
            src = "сеть" if b.get("power_plugged") else "батарея"
            tt = batt_time_str(b.get("secsleft"))
            self.info["batt_src"] = src + (f" · {tt}" if tt != "—" else "")
        else:
            self.info["batt_txt"] = self.info["batt_src"] = "—"
        try:
            if self.card_sys:
                self.card_sys.set_row("Батарея", self.info["batt_txt"], flash=False)
                self.card_sys.set_row("Питание", self.info["batt_src"], flash=False)
        except Exception:
            pass

    def _apply_top(self, rows):
        """Топ процессов из воркера (выполняется в главном потоке)."""
        if self._closing:
            return
        self._top_busy = False
        self._paint_top(rows)

    def _paint_top(self, rows):
        """Нарисовать топ процессов в мини-строках (без смены флагов).

        Полоска — доля CPU процесса; подстрока — RAM.
        CPU нормализуем на потоки (как в Диспетчере задач): сырой psutil
        даёт сумму по всем ядрам (до 100* потоков %), а полоса — 0..100.
        """
        maxc = max(1, os.cpu_count() or 1)
        rows = [(n, min(100.0, c / maxc), r) for (n, c, r) in (rows or [])]
        self._top_procs = rows
        self.info["top_procs"] = rows
        if self.card_top is None:
            return
        try:
            for k in range(5):
                key = f"Процесс {k + 1}"
                if k < len(rows):
                    name, cpu, rss = rows[k]
                    self.card_top.set_row(key, f"{cpu:.0f} % · {name}",
                                          sub="RAM " + gb(rss),
                                          bar_pct=cpu, bar_color=th.load_color(cpu))
                else:
                    self.card_top.set_row(key, "—", flash=False)
        except Exception:
            pass

    def _post(self, fn):
        """Встать в очередь на исполнение в главном потоке (Tk-безопасно)."""
        try:
            self._cmd_q.put(fn)
        except Exception:
            pass

    # ── сборка UI ──
    def build(self):
        # фон окна (зона между карточками) тоже перекрашиваем при смене темы
        self.root.configure(bg=th.BG)

        # ── шапка ──
        self.header = Header(self)

        # ── карточки ──
        self.layout_cards(stagger=True)

        # чипы шапки — после раскладки (карточки уже держат GPU-кэш)
        self._refresh_chip_state()

    def _refresh_chip_state(self):
        """Свежие значения чипов: RAM и GPU-температура (карточки могут не быть)."""
        try:
            if self.info.get("ram_total"):
                self._chips["ram"] = self.info["ram_used"] / self.info["ram_total"] * 100
            gt = (self._gpu_last[0] if getattr(self, "_gpu_last", None) else None) \
                or self.info.get("gpu_temp", 0) or None
            if gt:
                self._chips["gpu"] = gt
        except Exception:
            pass
        try:
            self.header.update_chips()
        except Exception:
            pass

    def _apply_slow_info(self, info):
        """Наложить полную статику (фоновая сборка) и пересобрать карточки."""
        if self._closing or not isinstance(info, dict):
            return
        self.info.update(info)
        # диски/здоровье могли появиться (WMI завершился) — высота и пересборка
        n_disks = len(self.info.get("disks", []))
        self.W, self.H = layout_size(th.SCALE, n_disks, self._n_health())
        try:
            self.root.minsize(px(900), self.H)
        except Exception:
            pass
        try:
            self.header.destroy()
        except tk.TclError:
            pass
        self.build()
        self._last_w = self.root.winfo_width()
        # восстановить данные, собранные фоном до пересборки
        try:
            if self.info.get("top_procs"):
                self._paint_top(self.info["top_procs"])
            if self.info.get("fans"):
                self._fan_seen = True
                self._fan_data = self.info["fans"]
                self._paint_fans(self.info["fans"])
        except Exception:
            pass

    # ── пересборка окна (смена темы/акцента/компактности) ──
    def _rebuild(self, resize=False):
        self._dx = None
        if resize:
            # компактный режим: новый масштаб → новый размер окна и мин. размер
            try:
                th.SCALE = self._base_scale * (0.85 if self.compact else 1.0)
                n_disks = len(self.info.get("disks", []))
                self.W, self.H = layout_size(th.SCALE, n_disks, self._n_health())
                sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
                frame = int(round(40 * th.SCALE))   # заголовок + рамка
                self.x = max(0, (sw - self.W) // 2)
                self.y = max(0, (sh - self.H - frame) // 2)
                self.root.minsize(px(900), self.H)   # 5 карточек в ряд: 5*160 + 6*24
                self.root.geometry(f"{self.W}x{self.H}+{self.x}+{self.y}")
                self.root.update_idletasks()
            except Exception:
                pass
        try:
            self.header.destroy()
        except tk.TclError:
            pass
        self.build()
        # ширина уже целевая — не даём _do_resize пересобрать повторно
        self._last_w = self.root.winfo_width()
        # плавающая сводка — под новую тему (если показана)
        if self._overlay is not None:
            self._overlay.restyle()

    # ── смена темы ──
    def toggle_theme(self, e=None):
        """Смена темы (тёмная → светлая → OLED → тёмная) с сохранением."""
        order = th.THEMES
        new = order[(order.index(th.THEME) + 1) % len(order)]
        th.apply_theme(new, self.accent)
        storage.save_theme(new)
        self._rebuild()

    # ── данные карточек ──
    def _rows_data(self):
        i = self.info
        # GPU из кэша (nvidia-smi фон — честнее стартовой статики)
        g = self._gpu_last
        gtemp = (g[0] if g else None) or i.get("gpu_temp", 0) or 0
        gload = g[1] if g else i.get("gpu_load")
        gvu = g[2] if g else (i.get("gpu_vram_used", 0) // 1024**2)
        gvt = g[3] if g else (i.get("gpu_vram_total", 0) // 1024**2)
        gpw = g[4] if g else 0
        gfn = g[5] if g else 0
        return [
            # (заголовок, иконка, строки, бар?, ядра?, спарк?)
            ("Система", icon_sys, [
                ("Имя", i.get("os_name", "—")),
                ("Версия", i.get("os_ver", "—")),
                ("Архитектура", i.get("arch", "—")),
                ("Компьютер", i.get("host", "—")),
                ("Пользователь", i.get("user", "—")),
                ("Аптайм", fmt_uptime(i.get("uptime", 0))),
                ("Python", platform.python_version()),
                ("Батарея", i.get("batt_txt", "—")),
                ("Питание", i.get("batt_src", "—")),
            ], False, False, False),
            ("Материнская плата", icon_board, [
                ("Производитель", i.get("board_manuf", "—")),
                ("Модель", i.get("board_product", "—")),
                ("BIOS", i.get("board_bios", "—")),
            ], False, False, False),
            ("Процессор", icon_cpu, [
                ("Модель", i.get("cpu_name", "—")),
                ("Ядра", i.get("cpu_cores", "—")),
                ("Частота", fmt_freq(i.get("cpu_freq", 0))),
                ("Температура", fmt_temp(i.get("cpu_temp", 0)), th.temp_color(i.get("cpu_temp", 0))),
                ("Мощность", "—"),
                ("Стресс", "—"),
                # мини-строка: температуры по ядрам (полоса = hottest core)
                ("Ядра (температура)", "—", None, True),
            ], True, True, True),
            ("Видеокарта", icon_gpu, [
                ("Модель", self._gpu_active_name if len(self._gpu_list) > 1
                 else i.get("gpu_name", "—")),
                ("Видеопамять", i.get("gpu_ram", "—")),
                ("Температура", fmt_temp(gtemp), th.temp_color(gtemp)),
                ("Нагрузка", fmt_pct(gload)),
                ("Мощность", f"{gpw:.0f} Вт" if gpw else "—"),
                ("Вентилятор", f"{gfn:.0f} %" if gfn else "—"),
                ("Занято памяти",
                 (f"{gb(gvu * 1024**2)} из {gb(gvt * 1024**2)}" if gvu else "—")),
                ("Стресс", "—"),
            ], True, False, True),
            ("Память", icon_ram, [
                ("Всего", gb(i.get("ram_total", 0))),
                ("Использовано", gb(i.get("ram_used", 0))),
                ("Тип", i.get("ram_type", "—")),
                ("Частота", i.get("ram_freq", "—")),
                ("Планки", i.get("ram_sticks", "—")),
                ("Температура", fmt_temp(i.get("ram_temp", 0)), th.temp_color(i.get("ram_temp", 0))),
            ], True, False, True),
            ("Диски", icon_disk, [
                (d[0], self._disk_val(d), None, True)
                for d in i.get("disks", [("—", 0, 0, "—", 0)])
            ] + self._disk_health_rows(), False, False, False),
            ("Топ процессов", icon_proc, [
                (f"Процесс {k + 1}", "—", None, True) for k in range(5)
            ], False, False, False),
            ("Экран", icon_screen, [
                ("Разрешение", i.get("screen", "—")),
                ("Частота обновления", i.get("refresh", "—")),
            ], False, False, False),
            ("Сеть", icon_net, [
                ("IP-адрес", i.get("ip", "—")),
                ("Имя узла", i.get("host", "—")),
                ("↑ Отдача", "—"),
                ("↓ Приём", "—"),
            ], False, False, False),
            ("Вентиляторы", icon_fan, self._fan_rows(),
             False, False, False),
        ]

    def _disk_val(self, d):
        """Значение строки диска: свободное место, тип, температура."""
        txt = f"{gb(d[2])} из {gb(d[1])} · {d[3]}"
        if d[4] and d[4] > 0:
            txt += f" · {d[4]:.0f} °C"
        return txt

    @staticmethod
    def _health_color(h):
        """Цвет строки здоровья диска по HealthStatus."""
        h = (h or "").lower()
        if "healthy" in h:
            return th.TEMP_OK
        if "pred" in h:
            return th.TEMP_WARN
        return th.TEMP_HOT

    def _n_health(self):
        """Число строк здоровья дисков (для layout_size, до построения строк)."""
        return len(self.info.get("disk_health") or [])

    def _disk_health_rows(self):
        """Строки здоровья физических дисков (Get-PhysicalDisk) или [].

        Имя ключа = FriendlyName; при дубликатах — суффикс 2, 3...
        """
        rows, seen = [], {}
        for nm, h, f in (self.info.get("disk_health") or []):
            key = nm if nm else "Диск"
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{nm} {seen[key]}"
            txt = h if h else "—"
            if f:
                txt += f" · риск отказа: {f}"
            rows.append((key, txt, self._health_color(h), True))
        return rows

    def _fan_rows(self):
        """Строки вентиляторов: по числу известных (2..3) или заглушка.

        Данные придут из фонового цикла (fan_list) — до этого строки пустые.
        """
        n = len(self.info.get("fans") or [])
        if n:
            return [(f"Вентилятор {k + 1}", "—", None, True) for k in range(n)]
        return [("Вентилятор 1", "—", None, True)]

    def _disk_sub(self, L, prev=None):
        """Подстрока строки диска: скорости ↑/↓ + стрелки тренда к тике."""
        if L is None or L.get("disk_in") is None:
            return ""
        di = L.get("disk_in", 0)
        do = L.get("disk_out", 0)
        s = "↑ " + fmt_rate(di) + self._arr(di, prev and prev.get("disk_in"))
        s += "   ↓ " + fmt_rate(do) + self._arr(do, prev and prev.get("disk_out"))
        return s

    @staticmethod
    def _arr(cur, prev, eps=1024.0):
        """Стрелка тренда к предыдущему тике: ▲ / ▼ / пусто (нет изменения)."""
        if prev is None:
            return ""
        try:
            cur, prev = float(cur), float(prev)
        except Exception:
            return ""
        if cur > prev + eps:
            return " ▲"
        if cur < prev - eps:
            return " ▼"
        return ""

    # ── раскладка карточек (переиспользуется при resize) ──
    def layout_cards(self, stagger=False):
        m = px(24)
        w = self.root.winfo_width() or self.W
        cw = max(px(160), (w - 6 * m) // 5)     # 5 карточек в ряд
        gap = m
        top = self.header.h
        rows_data = self._rows_data()

        # высота карточки по числу строк и доп. блокам
        def card_h(n_rows, bar, cores=False, spark=False, mini=0):
            base = px(46) + n_rows * px(26) + px(12)
            if mini:
                base += mini * px(10)
            if bar: base += px(34)
            if cores: base += px(30)
            if spark: base += px(30)
            return base

        # все карточки — одного размера (по высоте самой «высокой»)
        h = max(card_h(len(r[2]), r[3], r[4], r[5],
                       sum(1 for it in r[2] if len(it) > 3 and it[3]))
                for r in rows_data)

        for c in getattr(self, "cards", []):
            c.cv.destroy()
        self.cards = []
        self.card_cpu = None
        self.card_ram = None
        self.card_gpu = None
        self.card_net = None
        self.card_disks = None
        self.card_sys = None
        self.card_fans = None
        self.card_top = None
        self.card_board = None
        # NOTE: self._gpu_last здесь НЕ сбрасываем — кэш GPU переживает
        # пересборку (resize/drag/смена темы), на нём живы отчёт и чипы

        by_title = {r[0]: r for r in rows_data}
        # порядок карточек — из self.card_order (переставляется drag-and-drop)
        for pos, t in enumerate(self.card_order):
            row, col = divmod(pos, 5)
            x = m + col * (cw + gap)
            y = top + row * (h + gap)
            if t not in by_title:
                continue
            c = Card(self.root, x, y, cw, h, *by_title[t], hidden=stagger)
            c._lay_pos = pos          # позиция в сетке — для _quick_layout
            self.cards.append(c)
            # бинды drag-and-drop на канве карточки
            c.cv._card = c
            c.cv.bind("<Button-1>", self._card_drag_start, add="+")
            c.cv.bind("<B1-Motion>", self._card_drag_move, add="+")
            c.cv.bind("<ButtonRelease-1>", self._card_drag_end, add="+")
            # клик по строке «Стресс» (CPU/GPU) — старт/стоп нагрузки;
            # после drag-end: при перетаскивании пересборка уже прошла
            c.cv.bind("<ButtonRelease-1>", self._card_stress_click, add="+")
            # ссылки на живые карточки — по заголовку, а не по позиции
            if c.title == "Процессор":
                self.card_cpu = c
            elif c.title == "Видеокарта":
                self.card_gpu = c
            elif c.title == "Память":
                self.card_ram = c
            elif c.title == "Сеть":
                self.card_net = c
            elif c.title == "Диски":
                self.card_disks = c
            elif c.title == "Система":
                self.card_sys = c
            elif c.title == "Вентиляторы":
                self.card_fans = c
            elif c.title == "Топ процессов":
                self.card_top = c
        # метрики раскладки — для drag-обработчика
        self._lay = {"m": m, "cw": cw, "gap": gap, "top": top, "h": h}

        # стартовые значения баров
        try:
            if self.card_cpu:
                self.card_cpu.set_bar(psutil.cpu_percent(interval=None))
        except Exception:
            pass
        try:
            if self.card_ram and self.info.get("ram_total"):
                self.card_ram.set_bar(self.info["ram_used"] / self.info["ram_total"] * 100)
        except Exception:
            pass
        # стартовое значение бара GPU — из кэша (без блокирующего вызова)
        if self.card_gpu and self._gpu_last and self._gpu_last[1] is not None:
            try:
                self.card_gpu.set_bar(self._gpu_last[1])
            except Exception:
                pass
        # восстановить спарклайны/ядра после пересборки (смена темы, resize)
        L = self._live
        try:
            if self.card_cpu:
                if self.hist_cpu:
                    self.card_cpu.set_spark(list(self.hist_cpu))
                if L and L.get("cores"):
                    self.card_cpu.set_cores(L["cores"])
            if self.card_ram and self.hist_ram:
                self.card_ram.set_spark(list(self.hist_ram))
            if self.card_gpu and self.hist_gpu:
                self.card_gpu.set_spark(list(self.hist_gpu))
        except Exception:
            pass
        # восстановить строки новых датчиков (пересборка обнуляет их) —
        # по кэшу, без повторных вызовов медленных сенсоров
        try:
            if self.card_cpu and self._core_t:
                self._apply_core_temps(self._core_t)
            if self.card_top and self._top_procs:
                self._paint_top(self._top_procs)
            if self._fan_data:
                self._paint_fans(self._fan_data)
        except Exception:
            pass
        # восстановить пульсацию «горячей» GPU-карточки
        try:
            if (self.card_gpu and self._gpu_last and self._gpu_last[0]
                    and self._gpu_last[0] > 85):
                self.card_gpu.set_pulse(True)
        except Exception:
            pass
        # постепенное появление карточек (~60 мс на карточку)
        if stagger:
            for i, c in enumerate(self.cards):
                try:
                    self.root.after(i * 60, c.reveal)
                except Exception:
                    c.reveal()

    # ── drag ──
    def _drag_start(self, e):
        # клик по кнопке темы не должен запускать перетаскивание
        hdr = self.header
        guarded = []
        items = getattr(hdr, "_theme_items", None)
        if items:
            guarded.extend(items)
        if guarded:
            try:
                hit = set(hdr.cv.find_overlapping(e.x, e.y, e.x, e.y))
                if hit & set(guarded):
                    return
            except tk.TclError:
                pass
        self._dx = e.x_root - self.x
        self._dy = e.y_root - self.y
    def _drag(self, e):
        if getattr(self, "_dx", None) is None:
            return
        self.x = e.x_root - self._dx
        self.y = e.y_root - self._dy
        self.root.geometry(f"+{self.x}+{self.y}")

    # ── drag-and-drop карточек (смена порядка) ──
    def _card_drag_start(self, e):
        try:
            cv = e.widget
            c = cv._card
        except Exception:
            return
        self._drag_card = c
        self._drag_base = (cv.winfo_x(), cv.winfo_y())
        self._drag_ptr = (e.x_root, e.y_root)
        self._drag_moved = False
        try:
            cv.lift()
            cv.grab_set()
        except tk.TclError:
            pass

    def _card_drag_move(self, e):
        c = self._drag_card
        if c is None:
            return
        try:
            dx = e.x_root - self._drag_ptr[0]
            dy = e.y_root - self._drag_ptr[1]
        except Exception:
            return
        if abs(dx) > 3 or abs(dy) > 3:
            self._drag_moved = True
        try:
            c.cv.place(x=self._drag_base[0] + dx, y=self._drag_base[1] + dy)
        except tk.TclError:
            pass

    def _card_drag_end(self, e):
        c = self._drag_card
        self._drag_card = None
        if c is None:
            return
        moved = self._drag_moved
        try:
            c.cv.grab_release()
        except tk.TclError:
            pass
        if not moved:
            # простой клик — без пересборки раскладки
            return
        try:
            L = self._lay
            x, y = c.cv.winfo_x(), c.cv.winfo_y()
            col = max(0, min(4, int(round((x - L["m"]) / (L["cw"] + L["gap"])))))
            n_rows = (len(self.card_order) + 4) // 5
            row = max(0, min(n_rows - 1,
                             int(round((y - L["top"]) / (L["h"] + L["gap"])))))
            target = row * 5 + col
            title = c.title
            cur = self.card_order.index(title)
            if target != cur:
                self.card_order.pop(cur)
                self.card_order.insert(target, title)
                storage.save_order(self.card_order)
        except Exception:
            pass
        try:
            self.layout_cards()
        except Exception:
            pass

    # ── стресс-нагрузка (кнопки «Стресс» в карточках CPU/GPU) ─────────
    def _stress_loop(self):
        """Лёгкий after()-цикл (0.5 с): живой таймер стресса на карточках.

        Отдельно от главного тика: интервал обновления настраивается, а
        таймер должен тикать; сам по себе — два set_row, дёшево.
        """
        if self._closing:
            return
        self._paint_stress()
        self.root.after(500, self._stress_loop)

    @staticmethod
    def _stress_txt(sec):
        m, s = divmod(int(sec), 60)
        h, m = divmod(m, 60)
        return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:d}:{s:02d}"

    def _paint_stress(self):
        """Строки «Стресс»: «выкл» / таймер + цвет, клик — старт/стоп."""
        try:
            if self.card_cpu is not None:
                if stress.cpu_active():
                    self.card_cpu.set_row(
                        "Стресс", self._stress_txt(stress.cpu_uptime()),
                        th.TEMP_HOT, flash=False)
                else:
                    self.card_cpu.set_row("Стресс", "выкл", th.SUB,
                                          flash=False)
            if self.card_gpu is not None:
                if stress.gpu_active():
                    self.card_gpu.set_row(
                        "Стресс", self._stress_txt(stress.gpu_uptime()),
                        th.TEMP_HOT, flash=False)
                else:
                    self.card_gpu.set_row("Стресс", "выкл", th.SUB,
                                          flash=False)
        except Exception:
            pass

    def _stress_toggle(self, kind):
        """Клик по строке «Стресс»: старт/стоп нагрузки (CPU или GPU).

        GPUStress.exe стартует в фоне (создание D3D-устройства ~0.5 с) —
        не блокируем GUI; состояние отразится через _stress_loop.
        """
        def _work():
            try:
                if kind == "cpu":
                    if stress.cpu_active():
                        stress.cpu_stop()
                    else:
                        stress.cpu_start()
                else:
                    if stress.gpu_active():
                        stress.gpu_stop()
                    else:
                        stress.gpu_start()
            except Exception:
                pass
            self._post(self._paint_stress)
        threading.Thread(target=_work, daemon=True,
                         name=f"stress-{kind}").start()

    def _card_stress_click(self, e):
        """Клик (не drag) по строке «Стресс» — старт/стоп нагрузки;
        клик по «Модель» в «Видеокарте» — выбор GPU (если >1).

        Срабатывает после drag-end: при перетаскивании карточка уже
        пересобрана (layout_cards), геометрия строк новая — клик мимо.
        """
        if getattr(self, "_drag_moved", False):
            return
        try:
            cv = e.widget
            c = cv._card
            # «Модель» в «Видеокарте»: переключение GPU (только если >1)
            if c.title == "Видеокарта" and len(self._gpu_list) > 1:
                x0, y0, x1, y1 = c.row_geom.get("Модель", (0, 0, 0, 0))
                if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                    self._gpu_cycle()
                    return
            if c.title not in ("Процессор", "Видеокарта"):
                return
            x0, y0, x1, y1 = c.row_geom.get("Стресс", (0, 0, 0, 0))
            if not (x0 <= e.x <= x1 and y0 <= e.y <= y1):
                return
            self._stress_toggle("cpu" if c.title == "Процессор" else "gpu")
        except Exception:
            pass

    def _gpu_cycle(self):
        """Клик по «Модель» — следующая видеокарта; сброс живых данных."""
        if len(self._gpu_list) < 2:
            return
        cur = self._gpu_sel
        order = [ix for ix, _ in self._gpu_list]
        try:
            pos = order.index(cur) + 1
        except ValueError:
            pos = 0
        nxt = order[pos % len(order)]
        self._gpu_sel = nxt
        try:
            storage.save_gpu_sel(nxt)
        except Exception:
            pass
        self._gpu_active_name = self._gpu_names.get(nxt, "—")
        if self.card_gpu is not None:
            self.card_gpu.set_row("Модель", self._gpu_active_name, flash=True)
            # сброс кэша/спарклайна, чтобы не показывать данные другой карты
            self._gpu_last = None
            self._gpu_prev_load = None
            self.hist_gpu.clear()
            self.card_gpu.set_spark([])

    # ── живое обновление (тик) ──
    def _drain_cmds(self):
        """Команды из фоновых потоков — исполняем в главном (Tk-безопасно)."""
        try:
            while True:
                fn = self._cmd_q.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        except Exception:
            pass

    def _poll_cmds(self):
        self._drain_cmds()
        self.root.after(80, self._poll_cmds)

    def tick(self):
        if self._closing:
            return
        self._drain_cmds()
        self._tick_n += 1
        L = None
        try:
            cores = psutil.cpu_percent(interval=None, percpu=True) or []
            cpu = (sum(cores) / len(cores)) if cores else 0.0
            vm = psutil.virtual_memory()
            ram_pct = (vm.used / vm.total * 100) if vm.total else 0.0
            net = net_speed()
            dsk = disk_speed()
            dbz = disk_busy()
            L = {"cpu": cpu, "cores": cores, "ram_pct": ram_pct,
                 "net_up": net[0], "net_dn": net[1],
                 "disk_in": dsk[0], "disk_out": dsk[1],
                 "disk_busy": dbz}
            self._live = L
        except Exception:
            L = None
        prev = self._prev_live
        self._prev_live = L
        if L:
            try:
                if self.card_cpu:
                    self.card_cpu.set_bar(L["cpu"], self._arr(L["cpu"], prev and prev.get("cpu"), 0.5))
                    self.card_cpu.set_cores(L["cores"])
                if self.card_ram:
                    self.card_ram.set_bar(L["ram_pct"], self._arr(L["ram_pct"], prev and prev.get("ram_pct"), 0.5))
                self.hist_cpu.append(L["cpu"])
                self.hist_ram.append(L["ram_pct"])
                if self.card_cpu:
                    self.card_cpu.set_spark(self.hist_cpu)
                if self.card_ram:
                    self.card_ram.set_spark(self.hist_ram)
                if self.card_net:
                    up, dn = L["net_up"], L["net_dn"]
                    self.card_net.set_row("↑ Отдача",
                                          fmt_rate(up) + self._arr(up, prev and prev.get("net_up")))
                    self.card_net.set_row("↓ Приём",
                                          fmt_rate(dn) + self._arr(dn, prev and prev.get("net_dn")))
                if self.card_disks:
                    for d in self.info.get("disks", []):
                        try:
                            occ = (d[1] - d[2]) / d[1] * 100.0 if d[1] else 0.0
                            free_pct = d[2] / d[1] * 100.0 if d[1] else 0.0
                        except Exception:
                            occ, free_pct = 0.0, 0.0
                        bcol = th.TEMP_HOT if free_pct < 10 else None
                        self.card_disks.set_row(d[0], self._disk_val(d),
                                                sub=self._disk_sub(L, prev),
                                                bar_pct=occ, bar_color=bcol)
                if self.card_sys:
                    self.card_sys.set_row("Аптайм",
                                          fmt_uptime(time.time() - psutil.boot_time()),
                                          flash=False)
                # чипы шапки (GPU-температура придёт из nvidia-smi отдельно)
                if self.header is not None:
                    self.header.update_chips(cpu=L["cpu"], ram=L["ram_pct"])
                    # GPU — из кэша (nvidia-smi воркер кладёт его в _gpu_last)
                    if self._gpu_last is not None and self._gpu_last[0]:
                        self.header.update_chips(gpu=self._gpu_last[0])
            except Exception:
                pass
        # GPU: nvidia-smi в фоновом потоке, чтобы не блокировать интерфейс
        # (для не-NVIDIA — best-effort температура через WMI)
        if self.card_gpu and not self._gpu_busy:
            self._gpu_busy = True
            sel_at_start = self._gpu_sel
            def _work():
                st = None
                try:
                    st = gpu_status(idx=sel_at_start)
                    if st is None:
                        fb = gpu_temp_fallback(self._gpu_name, idx=sel_at_start)
                        if fb:
                            st = (fb, None, 0, 0, 0, 0)
                except Exception:
                    st = None
                def _apply(s):
                    self._gpu_busy = False
                    # выбор карты мог измениться во время запроса —
                    # результат от другой карты применять нельзя
                    if sel_at_start is not None and self._gpu_sel is not sel_at_start:
                        return
                    if s is not None:
                        self._gpu_last = s
                    if self.card_gpu is None or s is None:
                        return
                    try:
                        # gpu_status() — 8 значений (…, такт ядра, такт памяти),
                        # а fallback-кортеж — 6; жёсткий unpack в 6 падал на 8-м
                        # элементе, и ValueError гасил ВСЕ живые обновления GPU
                        # (карточка «застыла» на стартовом значении)
                        t, u, vu, vt, pw, fn = (
                            s[0], s[1], s[2], s[3], s[4], s[5])
                        if u is not None:
                            ar = self._arr(u, self._gpu_prev_load, 0.5)
                            self._gpu_prev_load = u
                            self.card_gpu.set_bar(u, ar)
                            self.hist_gpu.append(u)
                        self.card_gpu.set_row("Мощность", f"{pw:.0f} Вт" if pw else "—")
                        self.card_gpu.set_row("Вентилятор", f"{fn:.0f} %" if fn else "—")
                        self.card_gpu.set_row("Занято памяти",
                                              f"{gb(vu * 1024**2)} из {gb(vt * 1024**2)}" if vu else "—")
                        # температура из nvidia-smi точнее WMI — обновляем строку
                        if t:
                            self.card_gpu.set_row("Температура", fmt_temp(t),
                                                  th.temp_color(t), flash=False)
                        # пульсация границы, когда GPU горячий (>85 °C)
                        self.card_gpu.set_pulse(bool(t) and t > 85)
                        if self.hist_gpu:
                            self.card_gpu.set_spark(list(self.hist_gpu))
                        if self.header is not None and t:
                            self.header.update_chips(gpu=t)
                    except Exception:
                        pass
                # через очередь: root.after() из фонового потока —
                # не тред-безопасно и может бросить TclError, тогда
                # результат терялся и кэш GPU оставался пустым
                self._post(lambda: _apply(st))
            t = threading.Thread(target=_work, daemon=True)
            t.start()
            self._gpu_thread = t   # для join'а при закрытии
        # топ процессов: process_iter + memory_info — медленнее остальных
        # метрик; каждый 3-й тик, фоновый поток (дельта cpu_percent —
        # через кэш Process в sensors.top_processes)
        if self._tick_n % 3 == 1 and not self._top_busy:
            self._top_busy = True
            def _work():
                try:
                    rows = top_processes(5)
                except Exception:
                    rows = []
                self._post(lambda rows=rows: self._apply_top(rows))
            t = threading.Thread(target=_work, daemon=True, name="top-procs")
            t.start()
            self._top_thread = t
        # батарея: быстрый psutil-вызов, каждый 5-й тик
        if self._tick_n % 5 == 1:
            try:
                b = battery_info()
            except Exception:
                b = None
            if b != self._battery:
                self._battery = b
                self._post(lambda b=b: self._apply_battery(b))
        # плавающая сводка: данные из этого тика (если показана)
        self._refresh_overlay()
        self._tick_job = self.root.after(self.refresh_ms, self.tick)

    def reschedule_tick(self):
        """Пересчитать период тика (после смены интервала в настройках)."""
        if getattr(self, "_tick_job", None):
            try:
                self.root.after_cancel(self._tick_job)
            except Exception:
                pass
        self._tick_job = self.root.after(self.refresh_ms, self.tick)

    # ── настраиваемый отчёт ──
    def _report_text(self):
        live = dict(self._live) if self._live else {}
        # живая статистика GPU (воркер nvidia-smi) — раньше в отчёт
        # попадала только стартовая температура из get_info()
        if self._gpu_last is not None:
            live["gpu"] = self._gpu_last
        # новые данные: топ процессов, температуры по ядрам, батарея
        if self._top_procs:
            live["top_procs"] = self._top_procs
        if self._core_t:
            live["cpu_core_temps"] = self._core_t
        if self._battery:
            live["battery"] = self._battery
        return report_text(self.info, live)

    def _copy_report(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._report_text())
        except Exception:
            pass

    def _close_report(self):
        try:
            if self._report_win is not None:
                self._report_win.destroy()
        except tk.TclError:
            pass
        self._report_win = None

    def _open_report(self, e=None):
        """Окно «Сводка»: полный текстовый отчёт."""
        self._show_window()
        win = self._report_win
        if win is not None:
            try:
                win.lift()
                win.focus_force()
                return
            except tk.TclError:
                pass
        win = tk.Toplevel(self.root)
        self._report_win = win
        win.title("Сводка — SystemINFO")
        win.configure(bg=th.BG)
        win.geometry("640x560")
        win.protocol("WM_DELETE_WINDOW", self._close_report)
        txt = tk.Text(win, wrap="word", bg=th.CARD, fg=th.TEXT,
                      insertbackground=th.TEXT, relief="flat",
                      padx=px(10), pady=px(10),
                      font=("Consolas", -fnt(10)[1]), state="disabled")
        txt.pack(fill="both", expand=True, padx=px(12), pady=(px(12), 0))
        txt.configure(state="normal")
        txt.insert("1.0", self._report_text())
        txt.configure(state="disabled")
        btns = tk.Frame(win, bg=th.BG)
        btns.pack(fill="x", padx=px(12), pady=px(12))
        fg = th.ACCENT_TEXT
        tk.Button(btns, text="Копировать", command=self._copy_report,
                  bg=th.ACCENT, fg=fg, activebackground=th.ACCENT,
                  activeforeground=fg, font=fnt(10, True), relief="flat",
                  padx=px(14), pady=px(6)).pack(side="right")

    # ── настройки ──
    def _close_settings(self, e=None):
        try:
            if self._settings_win is not None:
                self._settings_win.destroy()
        except tk.TclError:
            pass
        self._settings_win = None

    def _open_settings(self, e=None):
        """Окно настроек: интервал обновления и тема."""
        self._show_window()
        win = self._settings_win
        if win is not None:
            try:
                win.lift()
                win.focus_force()
                return
            except tk.TclError:
                pass
        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title("Настройки — SystemINFO")
        win.configure(bg=th.BG)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self._close_settings)
        frm = tk.Frame(win, bg=th.BG)
        frm.pack(padx=px(20), pady=px(16), anchor="n")

        tk.Label(frm, text="Интервал обновления, с", bg=th.BG, fg=th.TEXT,
                 font=fnt(10)).pack(anchor="w")
        var = tk.StringVar(value=str(self.refresh_ms // 1000))
        tk.Spinbox(frm, from_=1, to=10, textvariable=var, width=6, font=fnt(10),
                   bg=th.CARD, fg=th.TEXT, buttonbackground=th.CARD,
                   insertbackground=th.TEXT).pack(anchor="w", pady=(2, 12))
        tk.Label(frm, text="Тема оформления", bg=th.BG, fg=th.TEXT,
                 font=fnt(10)).pack(anchor="w")
        tv = tk.StringVar(value=th.THEME)
        for name in th.THEMES:
            tk.Radiobutton(frm, text=th.THEME_LABELS[name], value=name, variable=tv,
                           bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                           activebackground=th.BG, activeforeground=th.TEXT,
                           font=fnt(10)).pack(anchor="w")
        tk.Label(frm, text="Акцентный цвет", bg=th.BG, fg=th.TEXT,
                 font=fnt(10)).pack(anchor="w", pady=(10, 0))
        av = tk.StringVar(value=self.accent)
        fam = "light" if th.THEME == "light" else "dark"
        for name in th.ACCENT_NAMES:
            row = tk.Frame(frm, bg=th.BG)
            row.pack(anchor="w", fill="x")
            sw = tk.Canvas(row, width=px(18), height=px(18), bg=th.BG,
                           highlightthickness=0)
            sw.pack(side="left")
            r = px(7)
            sw.create_oval(px(1), px(1), px(17), px(17),
                           fill=th.ACCENTS[name][fam], outline=th.BORDER)
            tk.Radiobutton(row, text={
                "blue": "Синий", "green": "Зелёный",
                "purple": "Фиолетовый", "orange": "Оранжевый"}[name],
                value=name, variable=av, bg=th.BG, fg=th.TEXT,
                selectcolor=th.CARD, activebackground=th.BG,
                activeforeground=th.TEXT, font=fnt(10)).pack(side="left", padx=(px(6), 0))
        cbv = tk.IntVar(value=1 if self.compact else 0)
        tk.Checkbutton(frm, text="Компактный режим (окно меньше, влезает выше таскбара)",
                       variable=cbv, bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                       activebackground=th.BG, activeforeground=th.TEXT,
                       font=fnt(10), anchor="w").pack(anchor="w", pady=(10, 0))
        dcv = tk.IntVar(value=1 if self.detailed_sensors else 0)
        tk.Checkbutton(frm, text="Подробные датчики (UAC): температуры CPU, DIMM, платы",
                       variable=dcv, bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                       activebackground=th.BG, activeforeground=th.TEXT,
                       font=fnt(10), anchor="w").pack(anchor="w", pady=(6, 0))
        tk.Label(frm, text="После включения подтвердите UAC-диалог: появится "
                           "реальный доступ к Ring0-датчикам",
                 bg=th.BG, fg=th.SUB, font=fnt(8), anchor="w"
                 ).pack(anchor="w", pady=(2, 0))
        ovv = tk.IntVar(value=1 if storage.load_overlay() else 0)
        tk.Checkbutton(frm, text="Краткая сводка: плавающая панель поверх всех окон",
                       variable=ovv, bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                       activebackground=th.BG, activeforeground=th.TEXT,
                       font=fnt(10), anchor="w").pack(anchor="w", pady=(6, 0))
        tk.Label(frm, text="Горячая клавиша Ctrl+Shift+L (пока открыто окно "
                           "SystemINFO), пункт «Плавающая сводка» в меню трея. "
                           "Панель можно таскать, × — скрыть",
                 bg=th.BG, fg=th.SUB, font=fnt(8), anchor="w"
                 ).pack(anchor="w", pady=(2, 0))

        # ── пороговые оповещения (трей) ──
        tk.Label(frm, text="Пороговые оповещения (иконка трея)",
                 bg=th.BG, fg=th.TEXT, font=fnt(10), anchor="w"
                 ).pack(anchor="w", pady=(10, 0))
        acv = tk.IntVar(value=1 if self.alerts else 0)
        tk.Checkbutton(frm, text="Включены",
                       variable=acv, bg=th.BG, fg=th.TEXT, selectcolor=th.CARD,
                       activebackground=th.BG, activeforeground=th.TEXT,
                       font=fnt(10), anchor="w").pack(anchor="w")
        def _spin(parent, text, var):
            """Строка «текст [spinbox] °C» (выравнивание по левому краю)."""
            row = tk.Frame(parent, bg=th.BG)
            row.pack(anchor="w")
            tk.Label(row, text=text, bg=th.BG, fg=th.TEXT,
                     font=fnt(9)).pack(side="left")
            tk.Spinbox(row, from_=40, to=110, increment=1, textvariable=var,
                       width=5, font=fnt(9), bg=th.CARD, fg=th.TEXT,
                       buttonbackground=th.CARD,
                       insertbackground=th.TEXT).pack(side="left", padx=(6, 0))
            tk.Label(row, text=" °C", bg=th.BG, fg=th.TEXT,
                     font=fnt(9)).pack(side="left")
        cpu_tv = tk.StringVar(value=f"{self.alert_cpu_temp:.0f}")
        _spin(frm, "Порог CPU", cpu_tv)
        gpu_tv = tk.StringVar(value=f"{self.alert_gpu_temp:.0f}")
        _spin(frm, "Порог GPU", gpu_tv)
        fan_tv = tk.StringVar(value=f"{self.alert_fan_stop:.0f}")
        frow = tk.Frame(frm, bg=th.BG)
        frow.pack(anchor="w")
        tk.Label(frow, text="Вентилятор ≤", bg=th.BG, fg=th.TEXT,
                 font=fnt(9)).pack(side="left")
        tk.Spinbox(frow, from_=0, to=1000, increment=10, textvariable=fan_tv,
                   width=5, font=fnt(9), bg=th.CARD, fg=th.TEXT,
                   buttonbackground=th.CARD,
                   insertbackground=th.TEXT).pack(side="left", padx=(6, 0))
        tk.Label(frow, text=" об/мин — «остановился»", bg=th.BG, fg=th.TEXT,
                 font=fnt(9)).pack(side="left")
        tk.Label(frm, text="При превышении иконка в трее становится красной "
                           "плашкой с «!»; при нормализации возвращается к "
                           "температуре",
                 bg=th.BG, fg=th.SUB, font=fnt(8), anchor="w"
                 ).pack(anchor="w", pady=(2, 0))
        btns = tk.Frame(frm, bg=th.BG)
        btns.pack(fill="x", pady=(12, 0))
        fg = th.ACCENT_TEXT

        def apply():
            try:
                s = int(var.get())
            except Exception:
                s = 2
            s = max(1, min(10, s))
            self.refresh_ms = s * 1000
            storage.save_refresh_ms(self.refresh_ms)
            newt, newa, newcom = tv.get(), av.get(), bool(cbv.get())
            newdet = bool(dcv.get())
            theme_changed = newt != th.THEME
            accent_changed = newa != self.accent
            compact_changed = newcom != self.compact
            detailed_changed = newdet != self.detailed_sensors
            # пороговые оповещения
            def _v(sv, lo, hi):
                try:
                    return max(lo, min(hi, float(sv.get())))
                except Exception:
                    return None
            new_cpu = _v(cpu_tv, 40.0, 110.0)
            new_gpu = _v(gpu_tv, 40.0, 110.0)
            new_fan = _v(fan_tv, 0.0, 1000.0)
            new_al = bool(acv.get())
            if new_cpu is not None and new_cpu != self.alert_cpu_temp:
                self.alert_cpu_temp = new_cpu
                storage.save_alert_cpu_temp(new_cpu)
            if new_gpu is not None and new_gpu != self.alert_gpu_temp:
                self.alert_gpu_temp = new_gpu
                storage.save_alert_gpu_temp(new_gpu)
            if new_fan is not None and new_fan != self.alert_fan_stop:
                self.alert_fan_stop = new_fan
                storage.save_alert_fan_stop(new_fan)
            if new_al != self.alerts:
                self.alerts = new_al
                storage.save_alerts(new_al)
            if theme_changed:
                th.apply_theme(newt, newa if accent_changed else self.accent)
                storage.save_theme(newt)
            if accent_changed:
                self.accent = newa
                th.set_accent(newa)
                storage.save_accent(newa)
            if compact_changed:
                self.compact = newcom
                storage.save_compact(newcom)
            if detailed_changed:
                self.detailed_sensors = newdet
                storage.save_detailed_sensors(newdet)
            new_ov = bool(ovv.get())
            if new_ov != storage.load_overlay():
                self._set_overlay(new_ov)
            self._close_settings()
            if theme_changed or accent_changed or compact_changed:
                # пересобрать всё (как при клике по кнопке темы);
                # компактность требует ещё и нового размера окна
                self._rebuild(resize=compact_changed)
            self.reschedule_tick()
            # Смена режима агента (вкл/выкл UAC) — в фоне: UAC-диалог не
            # блокирует GUI, а после старта/отката пересоберём температуры.
            if detailed_changed:
                self._ensure_agent()

        tk.Button(btns, text="Применить", command=apply,
                  bg=th.ACCENT, fg=fg, activebackground=th.ACCENT,
                  activeforeground=fg, font=fnt(10, True), relief="flat",
                  padx=px(14), pady=px(6)).pack(side="right")
        tk.Button(btns, text="Отмена", command=self._close_settings,
                  bg=th.BG, fg=th.TEXT, activebackground=th.BTN_HOVER,
                  activeforeground=th.TEXT, font=fnt(10), relief="flat",
                  padx=px(14), pady=px(6),
                  highlightbackground=th.BORDER).pack(side="right", padx=(0, px(8)))

    def on_close(self, e=None):
        if self._closing:
            return
        self._closing = True
        # принудительный стоп искусственной нагрузки: CPU-потоки (<1 с)
        # и GPUStress.exe (stop-файл + TerminateProcess) — не оставлять
        # стресс-процессы после закрытия приложения
        try:
            stress.stop_all()
        except Exception:
            pass
        self._stop_tray()
        self._destroy_overlay()
        try:
            self.root.destroy()
        except tk.TclError:
            # окно уже уничтожено (повторный WM_CLOSE) — молча игнорируем
            pass

    # ── краткая сводка (плавающий HUD поверх всех окон) ──
    def _toggle_overlay(self, e=None):
        """Ctrl+Shift+L: показать/скрыть плавающую сводку."""
        self._set_overlay(not self._overlay_visible())

    def _overlay_visible(self):
        return self._overlay is not None and self._overlay.visible

    def _set_overlay(self, on):
        """Включить/выключить плавающую сводку и сохранить выбор."""
        if on:
            if self._overlay is None:
                try:
                    self._overlay = OverlayHUD(
                        self.root,
                        on_close=lambda: self._set_overlay(False),
                        on_toggle=lambda: self._overlay.toggle()
                        if self._overlay else None)
                except tk.TclError:
                    self._overlay = None
            if self._overlay is not None:
                self._overlay.show()
                self._refresh_overlay()
        elif self._overlay is not None:
            self._overlay.hide()
        try:
            storage.save_overlay(on)
        except Exception:
            pass

    def _refresh_overlay(self):
        """Данные для сводки — из последнего тика (L и GPU-кэш)."""
        ov = self._overlay
        if ov is None or not ov.visible:
            return
        L = self._live or {}
        gpu_t, gpu_u = (None, None)
        if self._gpu_last is not None:
            try:
                gpu_t, gpu_u = self._gpu_last[0] or None, self._gpu_last[1]
            except Exception:
                pass
        ov.refresh({"cpu": L.get("cpu"), "ram": L.get("ram_pct"),
                    "gpu_t": gpu_t, "gpu_u": gpu_u,
                    "disk": L.get("disk_busy"),
                    "net_up": L.get("net_up"), "net_dn": L.get("net_dn")})

    def _destroy_overlay(self):
        if self._overlay is not None:
            self._overlay.destroy()
            self._overlay = None

    def _tray_overlay(self, icon, item):
        # колбэк из потока трея — в Tk через очередь
        self._post(lambda: self._set_overlay(not self._overlay_visible()))

    # ── Трей: сворачивание в системный трей ──────────────────────────
    def _on_unmap(self, e=None):
        """Окно свёрнуто в панель задач — скрываем его и ставим иконку в трей."""
        if self._closing:
            return
        try:
            if self.root.state() != "iconic":
                return
        except tk.TclError:
            return
        self.root.withdraw()
        self._ensure_tray()

    def _ensure_tray(self):
        """Создать иконку в трее (один раз); иконка работает в отдельном потоке."""
        if pystray is None or self._tray_icon is not None or self._tray_starting:
            return
        self._tray_starting = True
        try:
            menu = pystray.Menu(
                pystray.MenuItem("Показать окно", self._tray_show),
                pystray.MenuItem("Скрыть в трей", self._tray_hide),
                pystray.MenuItem("Плавающая сводка", self._tray_overlay),
                pystray.MenuItem("Сводка", self._tray_summary),
                pystray.MenuItem("Копировать отчёт", self._tray_copy),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Настройки", self._tray_settings),
                pystray.MenuItem("Выход", self._tray_quit),
            )
            # начальная картинка и тултип — из кэша (БЕЗ блокирующего
            # tray_temp() в главном потоке: WMI может занять до 8 с).
            # Фоновый цикл _tray_temp_loop обновит иконку в первые 8 с —
            # sentinel None гарантирует обновление при первом проходе.
            t = self.info.get("cpu_temp") or \
                (self._gpu_last[0] if self._gpu_last else 0) or 0
            src = "CPU" if self.info.get("cpu_temp") else ("GPU" if t else None)
            self._tray_temp_last = None
            icon = make_tray_icon(
                "SysINFO",
                tray_temp_image(t),
                tray_title(APP_TITLE, t, src), menu,
                double_click=self._tray_dbl_click,   # двойной клик — развернуть
            )
        except Exception:
            self._tray_starting = False
            self._tray_icon = None
            return
        # если сворачивания в трей было несколько подряд — иконка уже есть
        if self._tray_icon is not None:
            self._tray_starting = False
            return
        self._tray_icon = icon
        t = threading.Thread(target=self._tray_run, args=(icon,), name="tray", daemon=True)
        t.start()
        self._tray_thread = t
        # фоновое обновление иконки: температура CPU (WMI — только в фоне)
        self._tray_temp_stop.clear()
        tt = threading.Thread(target=self._tray_temp_loop, args=(icon,),
                              name="tray-temp", daemon=True)
        tt.start()
        self._tray_starting = False

    def _update_cpu_temp(self, t):
        """Обновить температуру (и цвет) на карточке «Процессор»."""
        if self.card_cpu is None:
            return
        try:
            self.card_cpu.set_row("Температура", fmt_temp(t), th.temp_color(t))
        except Exception:
            pass

    def _tray_temp_loop(self, icon):
        """Периодически обновляет картинку и тултип иконки температурой.

        Источники: CPU (WMI), иначе GPU (nvidia-smi) — см. tray_temp().
        Сеттеры icon.icon / icon.title в pystray (NIM_MODIFY) безопасны
        из фонового потока — Tk не трогаем, для карточки используем _post().
        """
        last = self._tray_temp_last
        while not self._tray_temp_stop.wait(8):
            if self._closing:
                break
            try:
                t, src = tray_temp()
            except Exception:
                continue
            # пороговые оповещения — каждый цикл (вентилятор может
            # остановиться при неизменной температуре)
            try:
                self._tray_alert_check(icon, t, src)
            except Exception:
                pass
            if (t, src) == last:
                continue
            last = (t, src)
            self._tray_temp_last = last
            try:
                icon.icon = tray_temp_image(t)
            except Exception:
                pass
            try:
                icon.title = tray_title(APP_TITLE, t, src)
            except Exception:
                pass
            # живая температура на карточке CPU (если это CPU-источник)
            if src == "CPU" and t:
                self._post(lambda t=t: self._update_cpu_temp(t))

    def _tray_alert_check(self, icon, t, src):
        """Пороговые оповещения в иконке трея (background-поток трея).

        Срабатывает при: CPU ≥ порога, GPU ≥ порога, вентилятор ≤ порога
        (остановился). Иконка становится красной плашкой «!» и возвращается
        к обычной при нормализации. Анти-spam — по смене состояния, а не
        по каждому циклу. Пороги настраиваются в окне настроек. Best-effort:
        оповещения не должны ронять обновление иконки.
        """
        text, at = "", 0
        if self.alerts:
            if src == "CPU" and t and t >= self.alert_cpu_temp:
                text = f"CPU {t:.0f}°C (порог {self.alert_cpu_temp:.0f}°C)"
                at = t
            elif src == "GPU" and t and t >= self.alert_gpu_temp:
                text = f"GPU {t:.0f}°C (порог {self.alert_gpu_temp:.0f}°C)"
                at = t
            if not text:
                for nm, rpm in (self._fan_data or []):
                    try:
                        if 0 <= float(rpm) <= max(0.0, self.alert_fan_stop):
                            text = f"Вентилятор остановился: {nm}"
                            break
                    except (TypeError, ValueError):
                        continue
        if (text, at) == self._alert_state:
            return
        self._alert_state = (text, at)
        if text:
            icon.icon = tray_alert_image(at)
            icon.title = tray_alert_title(text)
        else:
            icon.icon = tray_temp_image(t)
            icon.title = tray_title(APP_TITLE, t, src)

    def _tray_run(self, icon):
        try:
            icon.run()
        except Exception:
            pass

    def _tray_show(self, icon, item):
        # колбэк приходит из потока трея — в Tk через очередь (безопасно)
        self._post(self._show_window)

    def _tray_dbl_click(self):
        # двойной клик по иконке трея — развернуть окно (колбэк без аргументов)
        self._post(self._show_window)

    def _show_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def _tray_hide(self, icon, item):
        self._post(lambda: self.root.iconify())

    def _tray_summary(self, icon, item):
        self._post(self._open_report)

    def _tray_copy(self, icon, item):
        self._post(self._copy_report)

    def _tray_settings(self, icon, item):
        self._post(self._open_settings)

    def _tray_quit(self, icon, item):
        self._post(self._quit_from_tray)

    def _quit_from_tray(self):
        if self._closing:
            return
        self._closing = True
        try:
            stress.stop_all()
        except Exception:
            pass
        self._stop_tray()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _stop_tray(self):
        # остановить фоновое обновление иконки температурой
        self._tray_temp_stop.set()
        # остановить фоновый сенсорный цикл CPU/RAM
        ev = getattr(self, "_temp_stop", None)
        if ev is not None:
            ev.set()
        # остановить цикл вентиляторов (LHM/OWM)
        ev = getattr(self, "_fan_stop", None)
        if ev is not None:
            ev.set()
        # остановить сборку стартовой статики, если ещё идёт
        th = getattr(self, "_start_thread", None)
        if th is not None and th is not threading.current_thread():
            try:
                th.join(8)
            except Exception:
                pass
        self._start_thread = None
        try:
            if self._tray_icon is not None:
                self._tray_icon.stop()
        except Exception:
            pass
        # Дождаться GPU-воркера: его дочерний процесс (nvidia-smi) не должен
        # пережить основной — иначе финализация может зацепить живой child.
        th = getattr(self, "_gpu_thread", None)
        if th is not None and th is not threading.current_thread():
            try:
                th.join(6)
            except Exception:
                pass
        self._gpu_thread = None
        # встроенный сенсорный агент: закрыть (у него свой watchdog по PID,
        # но не оставляем сироту — закрываем явно)
        try:
            agent.stop_agent()
        except Exception:
            pass

    def on_resize(self, e=None):
        if self._closing:
            return
        w = self.root.winfo_width()
        if w < 2 or w == getattr(self, "_last_w", 0):
            return
        # Фаза 1 (сразу): дешёвое растяжение — канвы меняют размер,
        # контент остаётся. Drag не дёргается: destroy/recreate не идёт.
        try:
            self._last_w = w
            self.header.resize(w)
            self._quick_layout(w)
        except Exception:
            pass
        # Фаза 2 (после тишины): полная пересборка — одна, не на каждый
        # Configure. Держим один отложенный джоб.
        if getattr(self, "_resize_job", None):
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(300, self._do_resize)

    def _do_resize(self):
        self._resize_job = None
        if self._closing:
            return
        w = self.root.winfo_width()
        if w < 2 or w == getattr(self, "_last_w", 0):
            return
        self._last_w = w
        self.header.resize(w)
        self.layout_cards()

    def _quick_layout(self, w):
        """Растянуть/переместить существующие канвы под новую ширину
        (без пересоздания): ширина столбца меняется, а карточек в ряду
        5 — их число не меняется, значит и перенос строк здесь не нужен;
        если в строке не хватает места, просто сдвигаем без обрыва."""
        if not hasattr(self, "cards") or not self.cards:
            return
        m = px(24)
        cw = max(px(160), (w - 6 * m) // 5)
        gap = m
        top = self.header.h
        h = self._lay.get("h", px(46)) if getattr(self, "_lay", None) else px(46)
        for c in self.cards:
            pos = getattr(c, "_lay_pos", 0)
            row, col = divmod(pos, 5)
            x = m + col * (cw + gap)
            y = top + row * (h + gap)
            c.move(x, y, cw, h)
        self._lay = {"m": m, "cw": cw, "gap": gap, "top": top, "h": h}


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    # синглтон: второй запуск приводит существующее окно на передний план
    # и завершается (одна иконка в трее на сессию).
    with SingleInstance() as owns:
        if not owns:
            bring_existing_to_front()
            return
        _run()

def _run():
    root = tk.Tk()
    root.withdraw()          # не показывать пустое окно до готовности
    App(root)
    root.update_idletasks()
    root.deiconify()
    root.mainloop()
