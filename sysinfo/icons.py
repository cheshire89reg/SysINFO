# -*- coding: utf-8 -*-
"""Иконки карточек (рисуются линиями, стиль Fluent, масштабируются)."""
import math

from sysinfo.theme import px

def icon_cpu(cv, x, y, c):
    w = px(2)
    cv.create_rectangle(x + px(8), y + px(8), x + px(20), y + px(20), outline=c, width=w)
    cv.create_rectangle(x + px(12), y + px(12), x + px(16), y + px(16), outline=c, width=w)
    for i in range(3):
        o = x + px(10) + i * px(4)
        cv.create_line(o, y + px(4), o, y + px(8))
        cv.create_line(o, y + px(20), o, y + px(24))
        cv.create_line(x + px(4), y + px(10 + i * 4), x + px(8), y + px(10 + i * 4))
        cv.create_line(x + px(20), y + px(10 + i * 4), x + px(24), y + px(10 + i * 4))

def icon_ram(cv, x, y, c):
    w = px(2)
    for i in range(3):
        cv.create_rectangle(x + px(6 + i * 6), y + px(7), x + px(9 + i * 6), y + px(21), outline=c, width=w)
    cv.create_line(x + px(5), y + px(19), x + px(23), y + px(19))

def icon_gpu(cv, x, y, c):
    w = px(2)
    cv.create_rectangle(x + px(4), y + px(8), x + px(24), y + px(20), outline=c, width=w)
    cv.create_oval(x + px(7), y + px(11), x + px(15), y + px(17), outline=c, width=w)

def icon_disk(cv, x, y, c):
    w = px(2)
    cv.create_oval(x + px(5), y + px(5), x + px(23), y + px(23), outline=c, width=w)
    cv.create_oval(x + px(12), y + px(12), x + px(16), y + px(16), outline=c, width=w)

def icon_screen(cv, x, y, c):
    w = px(2)
    cv.create_rectangle(x + px(4), y + px(5), x + px(24), y + px(19), outline=c, width=w)
    cv.create_line(x + px(14), y + px(19), x + px(14), y + px(23))
    cv.create_line(x + px(9), y + px(24), x + px(19), y + px(24))

def icon_net(cv, x, y, c):
    w = px(2)
    cv.create_oval(x + px(6), y + px(6), x + px(22), y + px(22), outline=c, width=w)
    cv.create_line(x + px(6), y + px(14), x + px(22), y + px(14))
    cv.create_line(x + px(14), y + px(6), x + px(14), y + px(22))
    cv.create_oval(x + px(10), y + px(9), x + px(18), y + px(19), outline=c, width=w)

def icon_sys(cv, x, y, c):
    w = px(2)
    cv.create_oval(x + px(6), y + px(6), x + px(22), y + px(22), outline=c, width=w)
    cv.create_line(x + px(14), y + px(14), x + px(14), y + px(8))
    cv.create_line(x + px(14), y + px(14), x + px(19), y + px(16))

def icon_fan(cv, x, y, c):
    """Вентилятор: ступица + три лопастя (дуги по окружности)."""
    w = px(2)
    cv.create_oval(x + px(11), y + px(11), x + px(17), y + px(17), outline=c, width=w)
    for k in range(3):
        cv.create_arc(x + px(7), y + px(7), x + px(21), y + px(21),
                      start=120 * k, extent=70, style="arc", outline=c, width=w)

def icon_proc(cv, x, y, c):
    """Процессы: окно со списком задач (строки)."""
    w = px(2)
    cv.create_rectangle(x + px(5), y + px(5), x + px(23), y + px(23), outline=c, width=w)
    cv.create_line(x + px(9), y + px(10), x + px(19), y + px(10))
    cv.create_line(x + px(9), y + px(14), x + px(19), y + px(14))
    cv.create_line(x + px(9), y + px(18), x + px(15), y + px(18))

def icon_board(cv, x, y, c):
    w = px(2)
    cv.create_rectangle(x + px(4), y + px(4), x + px(24), y + px(24), outline=c, width=w)
    cv.create_rectangle(x + px(8), y + px(8), x + px(15), y + px(15), outline=c, width=w)
    cv.create_line(x + px(18), y + px(7), x + px(18), y + px(14))
    cv.create_line(x + px(21), y + px(7), x + px(21), y + px(14))
    cv.create_line(x + px(8), y + px(19), x + px(20), y + px(19))
    cv.create_line(x + px(8), y + px(22), x + px(17), y + px(22))

def icon_sun(cv, x, y, c, tags=None):
    w = px(2)
    cx, cy, r = 14, 14, 5
    cv.create_oval(x + px(cx - r), y + px(cy - r),
                   x + px(cx + r), y + px(cy + r), outline=c, width=w, tags=tags)
    for k in range(8):
        a = math.radians(45 * k)
        dx, dy = math.cos(a), math.sin(a)
        cv.create_line(x + px(cx + 8 * dx), y + px(cy + 8 * dy),
                       x + px(cx + 11 * dx), y + px(cy + 11 * dy), fill=c, width=w, tags=tags)

def icon_moon(cv, x, y, c, tags=None):
    w = px(2)
    def arc(cx, cy, r, a0, a1, step):
        pts = []
        a = a0
        while (step > 0 and a <= a1) or (step < 0 and a >= a1):
            pts.append((x + px(cx + r * math.cos(math.radians(a))),
                        y + px(cy + r * math.sin(math.radians(a)))))
            a += step
        return pts
    outer = arc(14, 14, 9, 135, 315, 10)
    inner = arc(19, 9, 9, -45, -225, -10)
    cv.create_polygon(outer + inner, fill="", outline=c, width=w, tags=tags)
