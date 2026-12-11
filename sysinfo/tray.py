# -*- coding: utf-8 -*-
"""Иконка трея (Pillow-изображения: логотип или плашка с температурой)."""
import os

from sysinfo.theme import base_dir

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None

def tray_image():
    """Картинка иконки: icon.ico приложения либо резервный круг."""
    try:
        if Image is not None:
            img = Image.open(os.path.join(base_dir(), "icon.ico")).convert("RGBA")
            img.thumbnail((64, 64), Image.Resampling.LANCZOS)
            return img
    except Exception:
        pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    if ImageDraw is not None:
        ImageDraw.Draw(img).ellipse((4, 4, 60, 60), fill=(76, 194, 255, 255))
    return img

def tray_temp_image(temp):
    """Иконка трея: тёмная плашка с текущей температурой (CPU или GPU).

    Цвет — по шкале: зелёный <50, жёлтый ≤75, красный >75.
    temp = 0 (нет источников) → рисуем «—». Шрифт — системный по умолчанию
    из Pillow (без внешних .ttf), чтобы не тащить ресурсы в EXE.
    """
    if Image is None or ImageDraw is None:
        return tray_image()
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=12,
                        fill=(26, 30, 36, 255), outline=(96, 106, 120, 255), width=2)
    if temp:
        text = f"{temp:.0f}°"
        if temp < 50:
            col = (96, 220, 112, 255)   # зелёный — холодно
        elif temp <= 75:
            col = (250, 205, 70, 255)   # жёлтый — тепло
        else:
            col = (255, 95, 85, 255)    # красный — горячо
        try:
            font = ImageFont.load_default(size=30)
        except Exception:
            font = ImageFont.load_default() if ImageFont else None
        d.text((32, 31), text, font=font, fill=col, anchor="mm")
    else:
        # Дефис рисуем фигурой: по умолчанию em-dash (U+2014) в глифах
        # нет, шрифт нарисовал бы «tofu»-коробку.
        d.rounded_rectangle((20, 28, 44, 36), radius=4,
                            fill=(150, 160, 175, 255))
    return img

def tray_alert_image(t):
    """Иконка трея при пороговом оповещении: тёмная плашка с «!» и
    текущей температурой. Красный контур — внимание (перегрев/остановка).
    Шрифт — системный по умолчанию из Pillow (без внешних .ttf).
    """
    if Image is None or ImageDraw is None or ImageFont is None:
        return tray_temp_image(t)
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=12,
                        fill=(64, 22, 18, 255), outline=(255, 95, 85, 255),
                        width=3)
    try:
        font = ImageFont.load_default(size=22)
    except Exception:
        font = ImageFont.load_default()
    d.text((15, 31), "!", font=font, fill=(255, 220, 80, 255), anchor="mm")
    if t:
        d.text((40, 31), f"{t:.0f}", font=font, fill=(255, 240, 240, 255),
               anchor="mm")
    return img

def tray_title(app_name, t, src):
    """Тултип трея: название + текущая температура с меткой источника."""
    if t:
        return f"{app_name} — {t:.0f}°C ({src})"
    return f"{app_name} — датчики температуры недоступны"

def tray_alert_title(text):
    """Тултип трея в режиме оповещения (перегрев/остановка вентилятора)."""
    return f"SystemINFO — Оповещение: {text}"
