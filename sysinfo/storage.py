# -*- coding: utf-8 -*-
"""Единый файл настроек: %APPDATA%\\SysINFO\\settings.json.

Хранит всё в одном месте: тему (тёмная/светлая/OLED), акцент, компактный
режим, порядок карточек, интервал обновления. Старые отдельные файлы
(theme.json, layout.json) мигрируются автоматически.
"""
import json
import os
try:
    import winreg
except ImportError:
    winreg = None

DEFAULTS = {"theme": "dark", "accent": "blue", "compact": False,
            "order": None, "refresh_ms": 2000, "detailed_sensors": True,
            "alerts": True,
            # Пороги пороговых оповещений (настраиваются в окне настроек):
            # CPU/GPU — °C, вентилятор — об/мин (ниже этого считается
            # «остановился»). Дефолты — «стандартно безопасные» для
            # типичного игрового железа.
            "alert_cpu_temp": 85.0, "alert_gpu_temp": 90.0,
            "alert_fan_stop": 0.0,
            # Краткая сводка (плавающий HUD поверх всех окон) включена
            "overlay": False}

VALID_THEMES = ("dark", "light", "oled", "neon", "tahoe", "tahoe-dark")
VALID_ACCENTS = ("blue", "green", "purple", "orange")

def settings_path():
    """%APPDATA%/SysINFO (Windows) или ~/.config/SysINFO (Linux/XDG)."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "SysINFO", "settings.json")

def _read():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}

def _write(d):
    p = settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)

def windows_theme_light():
    """Системная тема Windows: True — светлая (AppsUseLightTheme=1).
    На Linux: всегда False (тёмная)."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as k:
            v, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return int(v) == 1
    except Exception:
        return False

def _migrate():
    """Один раз: слить старые theme.json/layout.json в settings.json
    и убрать старые файлы (источник истины теперь один).

    Если сохранённой темы нет — берём системную тему Windows
    (ручная смена темы в приложении перекрывает это с первого раза).
    """
    base = os.path.dirname(settings_path())
    data = dict(DEFAULTS)
    data["theme"] = "light" if windows_theme_light() else "dark"
    tf = os.path.join(base, "theme.json")
    lf = os.path.join(base, "layout.json")
    if os.path.exists(tf):
        try:
            with open(tf, encoding="utf-8") as f:
                t = json.load(f).get("theme", "dark")
            if t in VALID_THEMES:
                data["theme"] = t
        except Exception:
            pass
    if os.path.exists(lf):
        try:
            with open(lf, encoding="utf-8") as f:
                o = json.load(f).get("order")
            if isinstance(o, list):
                data["order"] = [x for x in o if isinstance(x, str)]
        except Exception:
            pass
    try:
        _write(data)
    except Exception:
        return
    for old in (tf, lf):
        try:
            os.remove(old)
        except Exception:
            pass

def load_settings():
    if not os.path.exists(settings_path()):
        _migrate()
    d = _read()
    theme = d.get("theme", "dark")
    if theme not in VALID_THEMES:
        theme = "dark"
    accent = d.get("accent", "blue")
    if accent not in VALID_ACCENTS:
        accent = "blue"
    compact = bool(d.get("compact", False))
    order = d.get("order")
    if not isinstance(order, list):
        order = None
    try:
        refresh_ms = int(d.get("refresh_ms", 2000))
    except Exception:
        refresh_ms = 2000
    refresh_ms = max(1000, min(10000, refresh_ms))
    detailed_sensors = bool(d.get("detailed_sensors", True))
    alerts = bool(d.get("alerts", True))
    def _num(key, lo, hi):
        try:
            v = float(d.get(key, DEFAULTS[key]))
        except (TypeError, ValueError):
            v = DEFAULTS[key]
        return max(lo, min(hi, v))
    alert_cpu_temp = _num("alert_cpu_temp", 40.0, 120.0)
    alert_gpu_temp = _num("alert_gpu_temp", 40.0, 120.0)
    alert_fan_stop = _num("alert_fan_stop", 0.0, 2000.0)
    overlay = bool(d.get("overlay", False))
    return {"theme": theme, "accent": accent, "compact": compact,
            "order": order, "refresh_ms": refresh_ms,
            "detailed_sensors": detailed_sensors, "alerts": alerts,
            "alert_cpu_temp": alert_cpu_temp, "alert_gpu_temp": alert_gpu_temp,
            "alert_fan_stop": alert_fan_stop, "overlay": overlay}

def save_settings(**updates):
    d = _read()
    d.update(updates)
    try:
        _write(d)
    except Exception:
        pass

# ── удобные обёртки ───────────────────────────────────────
def load_theme():
    return load_settings()["theme"]

def save_theme(name):
    if name in VALID_THEMES:
        save_settings(theme=name)

def load_accent():
    return load_settings()["accent"]

def save_accent(name):
    if name in VALID_ACCENTS:
        save_settings(accent=name)

def load_compact():
    return load_settings()["compact"]

def save_compact(flag):
    save_settings(compact=bool(flag))

def load_detailed_sensors():
    """Включён ли «Подробные датчики (UAC)» — elevated-агент с Ring0."""
    return load_settings()["detailed_sensors"]

def load_overlay():
    """Включена ли краткая сводка (плавающий HUD поверх всех окон)."""
    return load_settings()["overlay"]

def save_overlay(flag):
    save_settings(overlay=bool(flag))

def save_detailed_sensors(flag):
    save_settings(detailed_sensors=bool(flag))

def load_alerts():
    """Включены ли пороговые оповещения (CPU/GPU температура, fan=0)."""
    return bool(load_settings().get("alerts", True))

def save_alerts(flag):
    save_settings(alerts=bool(flag))

def load_alert_cpu_temp():
    """Порог оповещения по температуре CPU, °C."""
    return float(load_settings()["alert_cpu_temp"])

def save_alert_cpu_temp(v):
    save_settings(alert_cpu_temp=float(v))

def load_alert_gpu_temp():
    """Порог оповещения по температуре GPU, °C."""
    return float(load_settings()["alert_gpu_temp"])

def save_alert_gpu_temp(v):
    save_settings(alert_gpu_temp=float(v))

def load_alert_fan_stop():
    """Порог «вентилятор остановился», об/мин (0 — строго ноль)."""
    return float(load_settings()["alert_fan_stop"])

def save_alert_fan_stop(v):
    save_settings(alert_fan_stop=float(v))

def load_order(default_order):
    """Порядок карточек (слитый с дефолтным)."""
    order = list(default_order)
    saved = load_settings().get("order")
    if isinstance(saved, list):
        kept = [t for t in saved if t in order]
        order = kept + [t for t in order if t not in kept]
    return order

def save_order(order):
    save_settings(order=list(order))

def load_refresh_ms():
    return load_settings()["refresh_ms"]

def save_refresh_ms(ms):
    try:
        save_settings(refresh_ms=int(ms))
    except Exception:
        pass

def load_gpu_sel():
    """Индекс выбранной видеокарты (int из sensors.gpu_list()) или None (главная)."""
    v = _read().get("gpu_sel")
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None

def save_gpu_sel(v):
    save_settings(gpu_sel=None if v is None else int(v))
