# SystemINFO

Мониторинг системы Windows: CPU, GPU, RAM, диски, сеть, температуры — Tkinter-приложение
без зависимостей от внешних UI-фреймворков (Windows 11, Python 3.12+).

## Возможности

- **CPU**: загрузка по ядрам, частота, температура (SMN, через elevated-агента)
- **GPU (NVIDIA)**: температура, нагрузка, мощность, вентилятор, занято памяти (nvml)
- **RAM**: объём, загрузка, SPD-детали (тип, частота, планки, температуры DIMM)
- **Диски**: ёмкость, скорость чтения/записи, здоровье S.M.A.R.T.
- **Сеть**: IP, отдача/приём в реальном времени
- **Вентиляторы**: живые обороты (Ring0-агент OwmAgent + WMI-фолбэк)
- **Топ процессов**, экран, аптайм, питание

### Темы оформления (6)

| Тема | Стил |
|---|---|
| Тёмная | классика Windows 11 dark |
| Светлая | классика Windows 11 light |
| Чёрная (OLED) | чистый чёрный |
| Неон (hi-tech) | неоновый акцент на тёмном |
| Tahoe (стекло) | macOS 26 light «жидкое стекло» |
| Tahoe (тёмное стекло) | macOS 26 dark «жидкое стекло» |

К каждой теме — 4 акцента: синий, зелёный, фиолетовый, оранжевый.
Светофор (красный/жёлтый/зелёный) в шапке — рабочие кнопки: закрыть /
свернуть в трей / сменить тему. Настройки: `%APPDATA%\SysINFO\settings.json`.

## Структура

```
sysinfo/           Python-пакет (Tkinter UI, фоновые циклы, сенсоры)
computer_info.py   точка входа
owm/               OwmAgent — Ring0-агент (C#), вендор OSHW Monitor, MPL 2.0
tests/             pytest-тесты
verify_*.py        живые GUI-верификации (снимки окна, цикл тем)
tools/             вспомогательные скрипты
```

## Запуск (разработка)

```bat
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python computer_info.py
```

## Сборка (один EXE, PyInstaller)

```bat
.venv\Scripts\pip install pyinstaller
.venv\Scripts\pyinstaller SysINFO.spec
REM → dist\SysINFO.exe
```

OwmAgent.exe собирается отдельно из `owm\OwmAgent.csproj`
(`OwmAgent.BAT` / Visual Studio) и прикладывается в `owm\Bin\Release`.

## Тесты

```bat
.venv\Scripts\python -m pytest tests -q        # unit
.venv\Scripts\python verify_theme.py py        # цикл тем (живой GUI)
.venv\Scripts\python verify_tahoe.py           # темы Tahoe + снимки
.venv\Scripts\python test_settings.py          # окно настроек (живой GUI)
```

## Лицензия

Код проекта — закрытый (private). Каталог `owm/` содержит вендored-исходники
[OpenHardwareMonitor](https://github.com/open-hardware-monitor/OpenHardwareMonitor)
— **MPL 2.0** (см. `owm/LICENSE`).
