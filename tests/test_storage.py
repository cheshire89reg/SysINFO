# -*- coding: utf-8 -*-
"""Unit-тесты storage: настройки, пороги оповещений, миграция, клампинг."""
import json
import os

from sysinfo import storage


def test_defaults_when_no_file(appdata):
    s = storage.load_settings()
    assert s["theme"] == "dark"
    assert s["accent"] == "blue"
    assert s["refresh_ms"] == 2000
    assert s["alerts"] is True
    # пороги — стандартно безопасные дефолты
    assert s["alert_cpu_temp"] == 85.0
    assert s["alert_gpu_temp"] == 90.0
    assert s["alert_fan_stop"] == 0.0


def test_save_and_load_alert_thresholds(appdata):
    storage.save_alert_cpu_temp(88.0)
    storage.save_alert_gpu_temp(92.0)
    storage.save_alert_fan_stop(10.0)
    assert storage.load_alert_cpu_temp() == 88.0
    assert storage.load_alert_gpu_temp() == 92.0
    assert storage.load_alert_fan_stop() == 10.0
    # и в settings.json
    with open(storage.settings_path(), encoding="utf-8") as f:
        d = json.load(f)
    assert d["alert_cpu_temp"] == 88.0
    assert d["alert_gpu_temp"] == 92.0
    assert d["alert_fan_stop"] == 10.0


def test_thresholds_clamped_to_safe_range(appdata):
    # мусор/крайние значения в файле — клампятся, не роняют load_settings
    p = storage.settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"alert_cpu_temp": 10, "alert_gpu_temp": "x",
                   "alert_fan_stop": 99999}, f)
    s = storage.load_settings()
    assert s["alert_cpu_temp"] == 40.0      # ниже 40 → 40
    assert s["alert_gpu_temp"] == 90.0      # "x" → дефолт
    assert s["alert_fan_stop"] == 2000.0    # выше 2000 → 2000


def test_refresh_ms_clamped(appdata):
    storage.save_settings(refresh_ms=5)
    assert storage.load_refresh_ms() == 1000
    storage.save_settings(refresh_ms=999999)
    assert storage.load_refresh_ms() == 10000


def test_order_merge_with_default(appdata):
    default = ["Система", "Процессор", "Память"]
    # сохранённый порядок + новый карточки, которых в saved не было
    storage.save_order(["Память", "Система"])
    out = storage.load_order(default)
    assert out == ["Память", "Система", "Процессор"]
    # невалидный порядок — дефолтный
    storage.save_order([123, "Неизвестная", "Система"])
    assert storage.load_order(default) == ["Система", "Процессор", "Память"]


def test_invalid_theme_accent_fall_back(appdata):
    p = storage.settings_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"theme": "hologram", "accent": "pink"}, f)
    s = storage.load_settings()
    assert s["theme"] == "dark"
    assert s["accent"] == "blue"


def test_neon_theme_valid(appdata):
    storage.save_theme("neon")
    assert storage.load_theme() == "neon"
    assert storage.load_settings()["theme"] == "neon"


def test_tahoe_theme_valid(appdata):
    storage.save_theme("tahoe")
    assert storage.load_theme() == "tahoe"
    assert storage.load_settings()["theme"] == "tahoe"


def test_tahoe_dark_theme_valid(appdata):
    storage.save_theme("tahoe-dark")
    assert storage.load_theme() == "tahoe-dark"
    assert storage.load_settings()["theme"] == "tahoe-dark"


def test_tahoe_theme_logic():
    """Tahoe: крупные скругления, стеклянная кромка, «glass»-акценты."""
    from sysinfo import theme as th
    th.apply_theme("tahoe", "blue")
    assert th.THEME == "tahoe"
    assert th.THEME_LABELS["tahoe"] == "Tahoe (стекло)"
    # крупный радиус (больше, чем в прочих темах)
    th.apply_theme("dark", "blue")
    r_other = th.card_radius()
    th.apply_theme("tahoe", "blue")
    assert th.card_radius() > r_other
    # стеклянная кромка есть в Tahoe и нет в прочих
    assert th.card_toplight() is not None
    th.apply_theme("light", "blue")
    assert th.card_toplight() is None
    # «glass»-акценты — насыщеннее, текст на акценте белый
    th.apply_theme("tahoe", "green")
    assert th.ACCENT == "#16A34A"
    assert th.ACCENT_TEXT == "#FFFFFF"
    # тёмное стекло: те же формы, приглушённая кромка, «glass»-акценты
    th.apply_theme("tahoe-dark", "blue")
    assert th.is_glass()
    assert th.card_radius() == th.px(20)
    td_top = th.card_toplight()
    assert td_top is not None and td_top != "#FFFFFF"
    th.apply_theme("tahoe", "blue")
    assert th.card_toplight() != td_top      # светлое ярче тёмного
    th.apply_theme("tahoe-dark", "green")
    assert th.ACCENT == "#16A34A" and th.ACCENT_TEXT == "#FFFFFF"


def test_migrate_old_files(appdata, tmp_path):
    """Старые theme.json/layout.json сливаются в settings.json и удаляются."""
    base = os.path.dirname(storage.settings_path())
    os.makedirs(base, exist_ok=True)
    tf = os.path.join(base, "theme.json")
    lf = os.path.join(base, "layout.json")
    with open(tf, "w", encoding="utf-8") as f:
        json.dump({"theme": "oled"}, f)
    with open(lf, "w", encoding="utf-8") as f:
        json.dump({"order": ["Память"]}, f)
    s = storage.load_settings()
    assert s["theme"] == "oled"
    assert s["order"] == ["Память"]
    # settings.json создан, старые удалены
    assert os.path.exists(storage.settings_path())
    assert not os.path.exists(tf)
    assert not os.path.exists(lf)


def test_save_does_not_raise_on_readonly(appdata, monkeypatch):
    """save_settings — best-effort: сбой записи не бросает исключение."""
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(storage, "_write", boom)
    storage.save_settings(theme="light")   # не падает
