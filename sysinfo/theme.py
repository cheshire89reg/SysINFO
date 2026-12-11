# -*- coding: utf-8 -*-
"""Темы оформления (палитры Windows 11), акценты, DPI-масштаб, шрифты, ресурсы."""
import os
import sys
import ctypes

THEMES = ("dark", "light", "oled", "neon", "tahoe", "tahoe-dark")   # порядок цикла
THEME_LABELS = {"dark": "Тёмная", "light": "Светлая", "oled": "Чёрная (OLED)",
                "neon": "Неон (hi-tech)", "tahoe": "Tahoe (стекло)",
                "tahoe-dark": "Tahoe (тёмное стекло)"}
ACCENT_NAMES = ("blue", "green", "purple", "orange")

THEME = "dark"   # активная тема

# Акценты: «dark» — яркий для тёмных тем, «light» — глубокий для классической
# светлой, «glass» — для Tahoe (белое стекло): насыщеннее, но без «грязи».
_ACCENTS = {
    "blue":   {"dark": "#4CC2FF", "light": "#0067C0", "glass": "#2F6BFF"},
    "green":  {"dark": "#4ADE80", "light": "#0E7A3D", "glass": "#16A34A"},
    "purple": {"dark": "#B18CFF", "light": "#6B31B3", "glass": "#7C3AED"},
    "orange": {"dark": "#FFA65C", "light": "#C25A00", "glass": "#EA580C"},
}
ACCENTS = {k: dict(v) for k, v in _ACCENTS.items()}   # публичная копия (окно настроек)

_PALETTES = {
    "dark": {
        "BG":        "#1C1C1E",   # фон окна (Mica dark)
        "CARD":      "#2B2B2D",   # карточки
        "BORDER":    "#38383A",   # границы карточек
        "TEXT":      "#FFFFFF",   # основной текст
        "SUB":       "#A1A1A6",   # второстепенный текст
        "ACCENT":    "#4CC2FF",   # акцент Windows 11 (dark)
        "BAR_BG":    "#3A3A3D",   # фон полосы прогресса
        "BTN_HOVER": "#3A3A3D",
        "CLOSE_BG":  "#C42B1C",   # красная кнопка закрытия
        "DIVIDER":   "#323235",
        "TEMP_OK":   "#46D06B",   # температура <75 °C / нагрузка <60 %
        "TEMP_WARN": "#E5B93C",   # 75–85 °C / 60–85 %
        "TEMP_HOT":  "#FF6B61",   # >85 °C / >85 %
    },
    "light": {
        "BG":        "#F3F3F3",   # фон окна (Mica light)
        "CARD":      "#FFFFFF",   # карточки
        "BORDER":    "#D9D9DC",   # границы карточек
        "TEXT":      "#1A1A1A",   # основной текст
        "SUB":       "#6B6B6F",   # второстепенный текст
        "ACCENT":    "#0067C0",   # акцент Windows 11 (light)
        "BAR_BG":    "#E3E3E6",   # фон полосы прогресса
        "BTN_HOVER": "#E8E8EA",
        "CLOSE_BG":  "#C42B1C",   # красная кнопка закрытия
        "DIVIDER":   "#E0E0E3",
        "TEMP_OK":   "#1E8E3E",
        "TEMP_WARN": "#B07D0A",
        "TEMP_HOT":  "#C42B1C",
    },
    "oled": {
        "BG":        "#0A0A0B",   # чистый чёрный (OLED)
        "CARD":      "#141416",
        "BORDER":    "#2A2A2E",
        "TEXT":      "#FFFFFF",
        "SUB":       "#9A9AA0",
        "ACCENT":    "#4CC2FF",   # заменяется set_accent()
        "BAR_BG":    "#232326",
        "BTN_HOVER": "#2A2A2E",
        "CLOSE_BG":  "#C42B1C",
        "DIVIDER":   "#202024",
        "TEMP_OK":   "#46D06B",
        "TEMP_WARN": "#E5B93C",
        "TEMP_HOT":  "#FF6B61",
    },
    # hi-tech: почти чёрный фон с холодным подтоном, неоновый акцент,
    # слабые акцентные границы — «сканер/рублинг»-стиль
    "neon": {
        "BG":        "#050810",   # глубокий «космический» тёмно-синий
        "CARD":      "#0B111E",
        "BORDER":    "#1B2942",
        "TEXT":      "#EAF2FF",
        "SUB":       "#7E93B5",
        "ACCENT":    "#22D3EE",   # неоновый циан (заменяется set_accent)
        "BAR_BG":    "#101A2C",
        "BTN_HOVER": "#152238",
        "CLOSE_BG":  "#C42B1C",
        "DIVIDER":   "#131E31",
        "TEMP_OK":   "#34E8A0",   # неоново-зелёный
        "TEMP_WARN": "#FFC53D",
        "TEMP_HOT":  "#FF4D5E",
    },
    # macOS 26 «Tahoe» light: светлое «жидкое стекло» — бледный холодный
    # фон, белые полупрозрачные карточки (blend-подложка — альфы нет),
    # тонкая светлая кромка, мягкие тени, крупные скругления
    "tahoe": {
        "BG":        "#E8EBF1",   # холодный серебристо-синий фон (Mica-like)
        "CARD":      "#FDFDFF",   # почти белая «стеклянная» карточка
        "BORDER":    "#D5DBE6",   # светлая кромка
        "TEXT":      "#1B1F2A",   # тёмный текст
        "SUB":       "#6B7280",   # серый вторичный
        "ACCENT":    "#3B82F6",   # синий (заменяется set_accent)
        "BAR_BG":    "#E5E9F0",   # фон полосы прогресса
        "BTN_HOVER": "#EDF0F6",
        "CLOSE_BG":  "#FF5F57",   # macOS красный (светофор)
        "DIVIDER":   "#DDE2EB",
        "TEMP_OK":   "#30A46C",
        "TEMP_WARN": "#D97706",
        "TEMP_HOT":  "#DC2626",
    },
    # macOS 26 «Tahoe» dark: тёмное «жидкое стекло» — холодный тёмный фон,
    # приглушённо-серые стеклянные карточки, светлая кромка сверху, крупные
    # скругления (как у светлого Tahoe, но для тёмного оформления)
    "tahoe-dark": {
        "BG":        "#171A21",   # холодный тёмно-синий фон (Mica dark-like)
        "CARD":      "#232733",   # тёмно-серая «стеклянная» карточка
        "BORDER":    "#343A49",   # приглушённая светлая кромка
        "TEXT":      "#F2F5FA",   # светлый текст
        "SUB":       "#9AA3B5",   # серый вторичный
        "ACCENT":    "#3B82F6",   # синий (заменяется set_accent)
        "BAR_BG":    "#2C3140",   # фон полосы прогресса
        "BTN_HOVER": "#2B3040",
        "CLOSE_BG":  "#FF5F57",   # macOS красный (светофор)
        "DIVIDER":   "#2E3442",
        "TEMP_OK":   "#46D06B",
        "TEMP_WARN": "#E5B93C",
        "TEMP_HOT":  "#FF6B61",
    },
}

# Активные палитровые значения (глобальные — переписывает apply_theme)
BG        = "#1C1C1E"
CARD      = "#2B2B2D"
BORDER    = "#38383A"
TEXT      = "#FFFFFF"
SUB       = "#A1A1A6"
ACCENT    = "#4CC2FF"
BAR_BG    = "#3A3A3D"
BTN_HOVER = "#3A3A3D"
CLOSE_BG  = "#C42B1C"
DIVIDER   = "#323235"
TEMP_OK   = "#46D06B"
TEMP_WARN = "#E5B93C"
TEMP_HOT  = "#FF6B61"
ACCENT_BG   = "#314653"   # «чип» под иконкой: акцент, втёртый в карточку
ACCENT_TEXT = "#0B0B0C"   # текст на акцентной кнопке

def _rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

def blend(h1, h2, ratio):
    """Смешать два hex-цвета: h1 — база, h2 — добавка, ratio 0..1."""
    a, b = _rgb(h1), _rgb(h2)
    return "#%02X%02X%02X" % tuple(
        int(round(a[i] + (b[i] - a[i]) * ratio)) for i in range(3))

def apply_theme(name, accent="blue"):
    """Переключить активную тему (переписывает палитровые глобальные)."""
    global BG, CARD, BORDER, TEXT, SUB, ACCENT, BAR_BG, BTN_HOVER, CLOSE_BG, DIVIDER
    global TEMP_OK, TEMP_WARN, TEMP_HOT, THEME
    p = _PALETTES.get(name, _PALETTES["dark"])
    BG = p["BG"]; CARD = p["CARD"]; BORDER = p["BORDER"]; TEXT = p["TEXT"]
    SUB = p["SUB"]; ACCENT = p["ACCENT"]; BAR_BG = p["BAR_BG"]
    BTN_HOVER = p["BTN_HOVER"]; CLOSE_BG = p["CLOSE_BG"]; DIVIDER = p["DIVIDER"]
    TEMP_OK = p["TEMP_OK"]; TEMP_WARN = p["TEMP_WARN"]; TEMP_HOT = p["TEMP_HOT"]
    THEME = name
    set_accent(accent)

def set_accent(name):
    """Акцент (синий/зелёный/фиолетовый/оранжевый) для текущей темы."""
    global ACCENT, ACCENT_BG, ACCENT_TEXT
    if name not in _ACCENTS:
        name = "blue"
    if is_glass():
        fam = "glass"
    elif THEME == "light":
        fam = "light"
    else:
        fam = "dark"
    ACCENT = _ACCENTS[name][fam]
    ACCENT_BG = blend(CARD, ACCENT, 0.16 if fam == "dark" else 0.12)
    ACCENT_TEXT = "#FFFFFF" if fam in ("light", "glass") else "#0B0B0C"

# ── «стекло» (Tahoe): радиус скругления и мягкая кромка ───────────────────
# Крупные скругления — фирменный признак macOS Tahoe; прочие темы — как были.
def is_glass():
    """Стеклянные темы macOS Tahoe (светлое и тёмное) — крупные скругления,
    светлая кромка сверху карточки, шиммер-луч, pill-элементы в шапке."""
    return THEME in ("tahoe", "tahoe-dark")

def card_radius():
    """Радиус скругления карточек (px): в стеклянных темах заметно крупнее."""
    return px(20) if is_glass() else px(8)

def card_toplight():
    """Светлая «стеклянная» кромка сверху карточки (свет ловит верхний край).

    Светлое Tahoe — заметная белая кромка; тёмное Tahoe — приглушённая
    (на тёмной карточке яркая белая выглядела бы пятном). Прочие темы —
    None (у них своя hi-tech световая линия сверху).
    """
    if not is_glass():
        return None
    if THEME == "tahoe-dark":
        return blend(CARD, "#FFFFFF", 0.16)
    return blend(CARD, "#FFFFFF", 0.85)

def load_color(pct):
    """Цвет по загрузке: <60 % — зелёный, 60–85 % — жёлтый, >85 % — красный."""
    if pct is None:
        return None
    try:
        pct = float(pct)
    except Exception:
        return None
    if pct < 60:
        return TEMP_OK
    if pct <= 85:
        return TEMP_WARN
    return TEMP_HOT

def temp_color(t):
    """Цвет значения температуры: <75 — ок, 75–85 — жёлтый, >85 — красный.

    0/None (нет данных) → None (обычный цвет текста).
    """
    if not t:
        return None
    if t < 75:
        return TEMP_OK
    if t <= 85:
        return TEMP_WARN
    return TEMP_HOT

W0 = 1284        # базовая ширина окна (масштабируется под DPI; 5 карточек в ряд:
                 # 5*(228+24)=1284 — карточки той же ширины, что и при 4 в ряд на 1032)

# ── Масштабирование под DPI ───────────────────────────────
SCALE = 1.0

def px(v):
    """Базовые пиксели → пиксели с учётом масштаба."""
    return max(1, int(round(v * SCALE)))

def fnt(size, bold=False):
    """Шрифт в пикселях — масштабируется вместе с разметкой."""
    return ("Segoe UI", -max(1, int(round(size * 96 * SCALE / 72))),
            "bold" if bold else "")

def get_scale(root):
    """Масштаб системы: dpi/96 (1.0, 1.25, 1.5, ...)."""
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(root.winfo_id())
        if dpi and dpi > 0:
            return max(1.0, min(3.0, dpi / 96.0))
    except Exception:
        pass
    try:
        return max(1.0, min(3.0, float(root.winfo_fpixels("1i")) / 96.0))
    except Exception:
        return 1.0

def base_dir():
    """Каталог с ресурсами (evglab.png, icon.ico).

    В exe — _MEIPASS (данные лежат в корне); в разработке — корень проекта
    (на уровень выше пакета sysinfo/).
    """
    b = getattr(sys, "_MEIPASS", None)
    if b:
        return b
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
