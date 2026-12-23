# -*- coding: utf-8 -*-
"""Linux-бэкенд сенсоров SysINFO (hwmon / thermal / DMI / RAPL / psutil).

Все функции — best-effort: недоступный источник → None / 0 / "—" (не падает).
Контракт идентичен Windows-бэкенду (_sensors_win.py): те же 30 публичных
функций, те же return-формы, те же ключи dict в get_info/fast_info.
"""
import os
import re
import subprocess
import time
import socket
import getpass
import platform
import shutil

import psutil

from sysinfo import APP_TITLE

# ---------------------------------------------------------------------------
# Утилиты (общие с оригиналом, дублируются чтобы модуль самодостаточен)
# ---------------------------------------------------------------------------

def gb(n):
    """Байты → человекочитаемая строка (ГБ/ТБ)."""
    if n is None or n <= 0:
        return "—"
    g = n / 1024 ** 3
    if g >= 1024:
        return f"{g / 1024:.1f} ТБ"
    return f"{g:.0f} ГБ"

def fmt_temp(t):
    """Температура: число → 'NN °C'; None/0 → '—'."""
    if t is None or t <= 0:
        return "—"
    return f"{t:.0f} °C"

def fmt_freq(mhz):
    """Частота (МГц) → 'N.N ГГц' или 'NNN МГц'; 0 → '—'."""
    if not mhz or mhz <= 0:
        return "—"
    if mhz >= 1000:
        return f"{mhz / 1000:.1f} ГГц"
    return f"{int(mhz)} МГц"

def fmt_pct(p):
    """Процент → 'NN %'; None → '—'."""
    if p is None:
        return "—"
    return f"{p:.0f} %"

def fmt_rate(bps):
    """Скорость (байт/с) → 'NN МБ/с'; None → '—'."""
    if bps is None:
        return "—"
    mb = bps / 1024 ** 2
    if mb >= 1024:
        return f"{mb / 1024:.1f} ГБ/с"
    if mb >= 1:
        return f"{mb:.0f} МБ/с"
    return f"{bps / 1024:.0f} КБ/с"

def fmt_uptime(sec):
    """Секунды аптайма → 'Nд Чч Мм' или '—'."""
    if sec is None or sec < 0:
        return "—"
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d > 0:
        return f"{d}д {h}ч {m}м"
    if h > 0:
        return f"{h}ч {m}м"
    return f"{m}м"

def batt_time_str(secsleft):
    """Секунды до разряда → 'Чч Мм' или '—'."""
    if not secsleft or secsleft <= 0:
        return "—"
    secsleft = int(secsleft)
    h, rem = divmod(secsleft, 3600)
    m = rem // 60
    if h > 0:
        return f"{h}ч {m}м"
    return f"{m}м"

# ---------------------------------------------------------------------------
# Кэширование subprocess (lscpu, lspci, dmidecode, smartctl, nvidia-smi)
# ---------------------------------------------------------------------------

_proc_cache = {}
_PROC_TTL = 30.0

def _run_cmd(cmd, timeout=8):
    """Запустить команду, вернуть stdout (str) или "" при ошибке. Кэш 30 с."""
    key = tuple(cmd)
    now = time.time()
    cached = _proc_cache.get(key)
    if cached and now - cached[0] < _PROC_TTL:
        return cached[1]
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"})
        out = r.stdout or ""
    except Exception:
        out = ""
    _proc_cache[key] = (now, out)
    return out

# ---------------------------------------------------------------------------
# Кэширование /sys/class/hwmon и /sys/class/thermal
# ---------------------------------------------------------------------------

_hwm_cache = None
_hwm_mtime = 0.0
_HWM_TTL = 5.0

def _scan_hwmon():
    """Сканировать /sys/class/hwmon: {hwmonN: {name, label_N, tempN, fanN, pwmN, inN}}."""
    global _hwm_cache, _hwm_mtime
    now = time.time()
    if _hwm_cache is not None and now - _hwm_mtime < _HWM_TTL:
        return _hwm_cache
    base = "/sys/class/hwmon"
    result = []
    try:
        for dev in sorted(os.listdir(base)):
            dp = os.path.join(base, dev)
            info = {"path": dp, "name": "", "sensors": []}
            try:
                with open(os.path.join(dp, "name")) as f:
                    info["name"] = f.read().strip()
            except Exception:
                pass
            # Читаем все tempN_input, fanN_input, pwmN, inN_input
            for fn in sorted(os.listdir(dp)):
                m_temp = re.match(r"temp(\d+)_input$", fn)
                m_fan = re.match(r"fan(\d+)_input$", fn)
                m_pwm = re.match(r"pwm(\d+)$", fn)
                m_in = re.match(r"in(\d+)_input$", fn)
                m_label = re.match(r"(temp|fan|pwm|in)(\d+)_label$", fn)
                m_crit = re.match(r"temp(\d+)_crit$", fn)
                if m_temp:
                    val = _read_int(os.path.join(dp, fn))
                    if val is not None:
                        label = _read_label(dp, f"temp{m_temp.group(1)}_label")
                        info["sensors"].append(("temp", int(m_temp.group(1)), label, val))
                elif m_fan:
                    val = _read_int(os.path.join(dp, fn))
                    if val is not None:
                        label = _read_label(dp, f"fan{m_fan.group(1)}_label")
                        info["sensors"].append(("fan", int(m_fan.group(1)), label, val))
                elif m_pwm:
                    val = _read_int(os.path.join(dp, fn))
                    if val is not None:
                        label = _read_label(dp, f"pwm{m_pwm.group(1)}_label")
                        info["sensors"].append(("pwm", int(m_pwm.group(1)), label, val))
                elif m_in:
                    val = _read_int(os.path.join(dp, fn))
                    if val is not None:
                        label = _read_label(dp, f"in{m_in.group(1)}_label")
                        info["sensors"].append(("in", int(m_in.group(1)), label, val))
            result.append(info)
    except Exception:
        pass
    _hwm_cache = result
    _hwm_mtime = now
    return result

def _read_int(path):
    """Прочитать целое из файла, None при ошибке."""
    try:
        with open(path) as f:
            return int(f.read().strip())
    except Exception:
        return None

def _read_label(dp, fn):
    """Прочитать label-файл, "" если нет."""
    try:
        with open(os.path.join(dp, fn)) as f:
            return f.read().strip()
    except Exception:
        return ""

_thm_cache = None
_thm_mtime = 0.0

def _scan_thermal():
    """Сканировать /sys/class/thermal: [(type, temp_c)]."""
    global _thm_cache, _thm_mtime
    now = time.time()
    if _thm_cache is not None and now - _thm_mtime < _HWM_TTL:
        return _thm_cache
    result = []
    try:
        for zone in sorted(os.listdir("/sys/class/thermal")):
            if not zone.startswith("thermal_zone"):
                continue
            dp = os.path.join("/sys/class/thermal", zone)
            ztype = _read_str(os.path.join(dp, "type"))
            val = _read_int(os.path.join(dp, "temp"))
            if ztype and val is not None:
                result.append((ztype, val / 1000.0))
    except Exception:
        pass
    _thm_cache = result
    _thm_mtime = now
    return result

def _read_str(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return ""

# ---------------------------------------------------------------------------
# DMI
# ---------------------------------------------------------------------------

def _dmi(filename):
    """Прочитать /sys/class/dmi/id/<filename>, "" если нет."""
    return _read_str(f"/sys/class/dmi/id/{filename}")

# ---------------------------------------------------------------------------
# CPU
# ---------------------------------------------------------------------------

def _cpu_model_name():
    """Модель CPU из /proc/cpuinfo или lscpu."""
    # /proc/cpuinfo
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    # lscpu
    out = _run_cmd(["lscpu"])
    m = re.search(r"^Model name:\s*(.+)$", out, re.M)
    if m:
        return m.group(1).strip()
    return "—"

def cpu_temp_c():
    """Температура CPU (°C): x86_pkg_temp / k10temp / coretemp. None если нет."""
    # 1) thermal_zone x86_pkg_temp
    for ztype, temp in _scan_thermal():
        if "x86_pkg_temp" in ztype or "cpu_thermal" in ztype:
            return temp
    # 2) hwmon k10temp / coretemp (AMD / Intel)
    for hw in _scan_hwmon():
        if hw["name"] in ("k10temp", "coretemp", "zenpower", "cpu_thermal"):
            temps = [v for (t, i, l, v) in hw["sensors"] if t == "temp"]
            if temps:
                return max(temps) / 1000.0
    return None

def cpu_power_w():
    """Мощность CPU (Вт) через RAPL (Intel) или zenpower (AMD). 0 если нет."""
    # Intel RAPL: /sys/class/powercap/intel-rapl*/energy_uj
    try:
        for pc in sorted(os.listdir("/sys/class/powercap")):
            if "intel-rapl" in pc:
                dp = os.path.join("/sys/class/powercap", pc)
                name = _read_str(os.path.join(dp, "name"))
                if name == "package":
                    e1 = _read_int(os.path.join(dp, "energy_uj"))
                    time.sleep(0.15)
                    e2 = _read_int(os.path.join(dp, "energy_uj"))
                    if e1 is not None and e2 is not None and e2 > e1:
                        return (e2 - e1) / 1e9  # Дж → Вт (приблизительно за 0.15с)
    except Exception:
        pass
    # AMD: hwmon zenpower (powerN_input, мкВт)
    for hw in _scan_hwmon():
        if hw["name"] == "zenpower":
            pw = [v for (t, i, l, v) in hw["sensors"] if t == "in"]
            if pw:
                return max(pw) / 1000000.0  # мкВт → Вт
    return 0

def cpu_core_temps():
    """Температуры по ядрам [(idx, °C)]. На Linux обычно только пакетная."""
    t = cpu_temp_c()
    if t is None:
        return []
    return [(0, t)]

# ---------------------------------------------------------------------------
# GPU
# ---------------------------------------------------------------------------

def gpu_list():
    """[(idx, name), ...] по /sys/class/drm/card0..7 — для выбора GPU.

    idx — индекс drm-карты (0..7). name — lspci (с BDF) или вендор.
    Только реальные GPU (есть device/hwmon или VRAM-файлы).
    """
    # lspci: имя по BDF (bus:dev.fn), чтобы карты различались как в _gpu_name_linux
    pci_names = {}
    for line in _run_cmd(["lspci"]).splitlines():
        ll = line.lower()
        if not (("vga" in ll) or ("3d" in ll) or ("display" in ll)):
            continue
        parts = line.split(":", 2)
        if len(parts) == 3:
            nm = parts[2].strip()
            if nm:
                fn = parts[1].strip().split()[0] if parts[1].strip() else "00.0"
                bdf = f"{parts[0].strip()}:{fn}".lower()
                pci_names[bdf] = nm
    res = []
    for c in range(8):
        base = f"/sys/class/drm/card{c}/device"
        if not os.path.isdir(base):
            continue
        hw = os.path.isdir(os.path.join(base, "hwmon"))
        vram = _read_int(os.path.join(base, "mem_info_vram_total")) is not None
        if not (hw or vram):
            continue
        # BDF из ссылки на PCI-устройство: lspci выводит «bus:dev.fn»,
        # а readlink — «domain:bus:dev.fn» (домен обычно 0000) — сводим к одному виду
        name = None
        bdf = None
        try:
            real = os.readlink(base)
            m = re.search(r"((?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f])", real)
            if m:
                bdf = m.group(1).lower()
                # sysfs «0000:04:00.0» -> lspci «04:00.0»
                short = bdf.split(":")[-2] + ":" + bdf.split(":")[-1]
                name = pci_names.get(bdf) or pci_names.get(short)
        except Exception:
            pass
        if not name:
            v = _read_str(os.path.join(base, "vendor"))
            vendors = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
            name = vendors.get(v, "GPU")
        name = f" ".join(str(name).split())
        # BDF-префикс: две одинаковые карты (Vega 10, Vega 10) различимы,
        # как в _gpu_name_linux
        if bdf:
            short = bdf.split(":")[-2] + ":" + bdf.split(":")[-1]
            name = f"{short} {name}"
        res.append((c, name[:40]))
    # «главная» (подключена/с датчиками) — первой: она и так показывалась
    # до выбора, чтобы по умолчанию карта не «перескочила»
    prim = _gpu_primary_idx()
    if len(res) > 1 and any(ix == prim for ix, _ in res):
        res.sort(key=lambda t: (t[0] != prim, t[0]))
    return res

def _nvidia_smi(*args):
    """nvidia-smi -q + args, вернуть dict {field: value} или {}."""
    out = _run_cmd(["nvidia-smi", "-q"] + list(args))
    if not out:
        return {}
    d = {}
    for line in out.splitlines():
        m = re.match(r"^\s+([\w \-/]+):\s+(.+?)\s*$", line)
        if m:
            d[m.group(1).strip()] = m.group(2).strip()
    return d

def _gpu_is_nvidia():
    return bool(_run_cmd(["nvidia-smi", "-L"]))

def _gpu_is_amd():
    # /sys/class/drm/card0/device/ — если есть mem_info_vram_total → AMD
    for c in range(8):
        if os.path.exists(f"/sys/class/drm/card{c}/device/mem_info_vram_total"):
            return True
    out = _run_cmd(["lspci"])
    return "vga" in out.lower() or "display" in out.lower()

def _gpu_name_linux():
    """Название GPU(ов): все видеокарты, разделённые ' / ' (не только первую)."""
    # NVIDIA: nvidia-smi даёт сразу все GPU по строкам
    if _gpu_is_nvidia():
        out = _run_cmd(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
        names = [l.strip() for l in out.splitlines() if l.strip()]
        if names:
            return " / ".join(names)
    # AMD / Intel: все строки VGA/3D/display из lspci.
    # Две одинаковые карты дают одинаковую строку → не дедуплицируем,
    # добавляем BDF (bus:dev.fn), чтобы карточки различались.
    out = _run_cmd(["lspci"])
    names = []
    for line in out.splitlines():
        ll = line.lower()
        if "vga" in ll or "3d" in ll or "display" in ll:
            parts = line.split(":", 2)
            if len(parts) == 3:
                nm = parts[2].strip()
                if nm:
                    fn = parts[1].strip().split()[0] if parts[1].strip() else "00.0"
                    bdf = f"{parts[0].strip()}:{fn}"
                    names.append(f"{bdf} {nm}")
    if names:
        return " / ".join(names)
    # /sys/class/drm: все GPU-устройства
    names = []
    for c in range(8):
        v = _read_str(f"/sys/class/drm/card{c}/device/vendor")
        d = _read_str(f"/sys/class/drm/card{c}/device/device")
        if v and d:
            vendors = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}
            nm = f"{vendors.get(v, v)} GPU"
            if nm not in names:
                names.append(nm)
    return " / ".join(names) if names else "—"


def _gpu_primary_idx():
    """Индекс «основного» GPU (подключён вывод / есть датчики). 0 если неопределено."""
    best, best_score = 0, -1
    for c in range(8):
        base = f"/sys/class/drm/card{c}/device"
        if not os.path.isdir(base):
            continue
        score = 0
        # hwmon с температурой — признак работающего GPU
        hw = os.path.join(base, "hwmon")
        if os.path.isdir(hw):
            try:
                if any(os.path.isdir(os.path.join(hw, e)) for e in os.listdir(hw)):
                    score += 2
            except Exception:
                pass
        # есть VRAM (у AMD)
        if _read_int(os.path.join(base, "mem_info_vram_total")) is not None:
            score += 1
        # подключён хотя бы один коннектор
        try:
            for e in os.listdir(f"/sys/class/drm/card{c}"):
                if e.startswith(f"card{c}-") and os.path.isdir(os.path.join(f"/sys/class/drm/card{c}", e)):
                    if _read_str(os.path.join(f"/sys/class/drm/card{c}", e, "status")) == "connected":
                        score += 3
                        break
        except Exception:
            pass
        if score > best_score:
            best, best_score = c, score
    return best


def _gpu_hwmon_base(idx=None):
    """hwmon-каталог главного GPU: temp1_input / power1_average / fan1_input."""
    cands = []
    if idx is None:
        idx = _gpu_primary_idx()
    cands.append(idx)
    for c in range(8):
        if c != idx:
            cands.append(c)
    for c in cands:
        hw = f"/sys/class/drm/card{c}/device/hwmon"
        if not os.path.isdir(hw):
            continue
        try:
            for e in sorted(os.listdir(hw)):
                p = os.path.join(hw, e)
                if os.path.isdir(p) and os.path.exists(os.path.join(p, "temp1_input")):
                    return p
        except Exception:
            continue
    return None

def _gpu_vram_linux(idx=None):
    """(used, total) в байтах. (0, 0) если нет. idx — конкретная карта."""
    if _gpu_is_nvidia():
        args = ["--id", str(idx)] if idx is not None else []
        d = _nvidia_smi(*args)
        u = d.get("FB Memory Usage", d.get("FB Used", "0 [MiB]"))
        t = d.get("FB Memory Usage", "0 [MiB]")
        mu = re.search(r"(\d+)\s*\[MiB\]", u)
        mt = re.search(r"(\d+)\s*\[MiB\]", t)
        if mu and mt:
            return int(mu.group(1)) * 1024 ** 2, int(mt.group(1)) * 1024 ** 2
        # nvidia-smi -q может иметь отдельные поля
        cmd = ["nvidia-smi", "--query-gpu=memory.used,memory.total",
               "--format=csv,noheader,nounits"]
        out = _run_cmd(cmd + (["--id", str(idx)] if idx is not None else []))
        if out.strip():
            parts = out.strip().split(",")
            if len(parts) == 2:
                try:
                    return (int(parts[0].strip()) * 1024 ** 2,
                            int(parts[1].strip()) * 1024 ** 2)
                except Exception:
                    pass
    # AMD / sysfs: конкретная или главная карта
    if idx is not None:
        order = [idx]
    else:
        order = [_gpu_primary_idx()] + [c for c in range(8) if c != _gpu_primary_idx()]
    for c in order:
        base = f"/sys/class/drm/card{c}/device"
        u = _read_int(f"{base}/mem_info_vram_used")
        t = _read_int(f"{base}/mem_info_vram_total")
        if u is not None and t is not None:
            return u, t
    return 0, 0

def gpu_temp_fallback(gpu_name=None, idx=None):
    """Температура GPU (°C): nvidia-smi или /sys/class/drm. None если нет.

    idx — конкретная drm-карта (для выбора GPU).
    """
    if _gpu_is_nvidia():
        if idx is not None:
            out = _run_cmd(["nvidia-smi", "--id", str(idx),
                            "--query-gpu=temperature.gpu",
                            "--format=csv,noheader,nounits"])
            if out.strip():
                try:
                    return float(out.strip().splitlines()[0])
                except Exception:
                    pass
            d = _nvidia_smi("--id", str(idx))
            t = d.get("GPU Current Temp", d.get("Temperature", ""))
            mt = re.search(r"(\d+)", t)
            if mt:
                return float(mt.group(1))
            return None
        out = _run_cmd(["nvidia-smi", "--query-gpu=temperature.gpu",
                        "--format=csv,noheader,nounits"])
        if out.strip():
            try:
                return float(out.strip().splitlines()[0])
            except Exception:
                pass
        d = _nvidia_smi()
        t = d.get("GPU Current Temp", d.get("Temperature", ""))
        mt = re.search(r"(\d+)", t)
        if mt:
            return float(mt.group(1))
    # AMD / generic: hwmon конкретной карты, иначе по порядку
    order = ([idx] if idx is not None
             else [_gpu_primary_idx()] + [c for c in range(8) if c != _gpu_primary_idx()])
    for c in order:
        hwbase = f"/sys/class/drm/card{c}/device/hwmon"
        if not os.path.isdir(hwbase):
            continue
        for entry in os.listdir(hwbase):
            tpath = os.path.join(hwbase, entry, "temp1_input")
            v = _read_int(tpath)
            if v is not None:
                return v / 1000.0
    return None

def gpu_vram(wmi_bytes, name):
    """VRAM (байты): nvidia-smi / /sys. 0 если нет."""
    used, total = _gpu_vram_linux()
    return total or wmi_bytes or 0

def gpu_status(idx=None):
    """(temp_c, load_pct, vram_used, vram_total, power_w, fan_pct, cclk_mhz, mclk_mhz).

    idx — конкретная drm-карта (0..7) или None (авто: primary).
    """
    temp = gpu_temp_fallback(idx=idx)
    load = None
    power = 0.0
    fan = 0.0
    cclk = 0
    mclk = 0
    vu, vt = _gpu_vram_linux(idx)

    if _gpu_is_nvidia():
        # nvidia-smi query (кэш 2с); --id — конкретная карта (порядок = nvidia-smi)
        smi_pre = ["nvidia-smi"] + (["--id", str(idx)] if idx is not None else [])
        out = _run_cmd(smi_pre + ["--query-gpu=utilization.gpu,temperature.gpu,"
                                  "power.draw,fan.speed,clocks.current.graphics,clocks.current.memory,"
                                  "memory.used,memory.total",
                                  "--format=csv,noheader,nounits"])
        if out.strip():
            parts = [p.strip() for p in out.splitlines()[0].split(",")]
            def _f(i, d=0.0):
                try:
                    v = parts[i].strip()
                    return float(v) if v not in ("", "[N/A]", "[Not Supported]") else d
                except Exception:
                    return d
            load = _f(0)
            if temp is None:
                temp = _f(1)
            power = _f(2)
            fan = _f(3)
            cclk = _f(4)
            mclk = _f(5)
            vu = int(_f(6)) * 1024 ** 2
            vt = int(_f(7)) * 1024 ** 2
        # fan из nvidia-smi может быть [N/A]
        if fan <= 0:
            # пробуем из hwmon
            for hw in _scan_hwmon():
                if "nvidia" in hw["name"].lower() or hw["name"] == "nvme":
                    fans = [(l, v) for (t, i, l, v) in hw["sensors"] if t == "fan"]
                    if fans:
                        fan = fans[0][1] / 1000.0 if fans[0][1] > 255 else fans[0][1]
                        break

    elif _gpu_is_amd():
        # AMD: конкретная карта (idx) или primary→остальные
        _cand = ([idx] if idx is not None
                 else [_gpu_primary_idx()] + [c for c in range(8) if c != _gpu_primary_idx()])
        for c in _cand:
            base = f"/sys/class/drm/card{c}/device"
            if not os.path.isdir(base):
                continue
            # GPU load (not always available)
            load_val = _read_int(f"{base}/gpu_busy_percent")
            if load_val is not None:
                load = float(load_val)
            # Power
            p = _read_int(f"{base}/power")  # мВт
            if p is not None:
                power = p / 1000.0
            # Clock
            cc = _read_int(f"{base}/gpu_clock")  # kHz
            if cc is not None:
                cclk = cc / 1000.0
            # Fan
            hwdir = os.path.join(base, "hwmon")
            if os.path.isdir(hwdir):
                for entry in os.listdir(hwdir):
                    fpath = os.path.join(hwdir, entry, "fan1_input")
                    fv = _read_int(fpath)
                    if fv is not None:
                        fan = fv
                        break
            break

    # Контракт кортежа (как Windows): vu/vt в МЕГАбайтах, а не в байтах
    return (temp, load, int(vu) // 1024 ** 2, int(vt) // 1024 ** 2,
            power, fan, cclk, mclk)

# ---------------------------------------------------------------------------
# Батарея
# ---------------------------------------------------------------------------

def battery_info():
    """Батарея: dict или None. Из /sys/class/power_supply/BAT*."""
    base = "/sys/class/power_supply"
    try:
        entries = sorted(os.listdir(base))
    except Exception:
        return None
    for e in entries:
        if not e.startswith("BAT"):
            continue
        dp = os.path.join(base, e)
        if not os.path.isdir(dp):
            continue
        cap = _read_int(os.path.join(dp, "capacity"))
        if cap is None:
            continue
        status = _read_str(os.path.join(dp, "status"))
        energy_full = _read_int(os.path.join(dp, "energy_full"))
        energy_now = _read_int(os.path.join(dp, "energy_now"))
        # energy_* в мкВтч, charge_* в мкАч. power_avg — средний ток
        # (меньше «шума», чем power_now); current_avg аналогично.
        secs = None
        discharging = status.lower() == "discharging"
        if energy_now:
            pw = _read_int(os.path.join(dp, "power_avg")) or _read_int(os.path.join(dp, "power_now"))
            if pw and pw > 0 and discharging:
                hours = (energy_now / 1e6) / (pw / 1e6)
                secs = max(0, int(hours * 3600))
        if secs is None:
            charge_now = _read_int(os.path.join(dp, "charge_now"))
            cur = _read_int(os.path.join(dp, "current_avg")) or _read_int(os.path.join(dp, "current_now"))
            if charge_now and cur and abs(cur) > 0 and discharging:
                hours = (charge_now / 1e6) / (abs(cur) / 1e6)
                secs = max(0, int(hours * 3600))
        return {
            "percent": float(cap),
            "power_plugged": status.lower() in ("charging", "full"),
            "secsleft": secs,
        }
    return None

# ---------------------------------------------------------------------------
# Вентиляторы / напряжения / температуры (hwmon)
# ---------------------------------------------------------------------------

def fan_list():
    """Вентиляторы: [(label, rpm)] из hwmon fanN_input."""
    result = []
    for hw in _scan_hwmon():
        for (t, idx, label, val) in hw["sensors"]:
            if t == "fan" and val > 0:
                nm = label or f"{hw['name']} fan{idx}"
                result.append((nm, float(val)))
    return result

def fan_pwm():
    """PWM-заполнение: [(label, 0-100)] из hwmon pwmN."""
    result = []
    for hw in _scan_hwmon():
        for (t, idx, label, val) in hw["sensors"]:
            if t == "pwm" and val > 0:
                nm = label or f"{hw['name']} pwm{idx}"
                # pwm: 0-255 или 0-1023
                pct = min(val / 255.0 * 100.0, 100.0) if val <= 255 else min(val / 1023.0 * 100.0, 100.0)
                result.append((nm, pct))
    return result

def board_voltages():
    """Напряжения: [(label, volts)] из hwmon inN_input (мВ)."""
    result = []
    for hw in _scan_hwmon():
        for (t, idx, label, val) in hw["sensors"]:
            if t == "in" and val > 0:
                nm = label or f"{hw['name']} in{idx}"
                result.append((nm, val / 1000.0))
    return result

def board_temps():
    """Температуры (не CPU/GPU/RAM): [(label, °C)]."""
    result = []
    skip_names = {"k10temp", "coretemp", "zenpower", "cpu_thermal",
                  "soc_thermal", "cpu_thermal", "nvme"}
    for hw in _scan_hwmon():
        if hw["name"] in skip_names:
            continue
        for (t, idx, label, val) in hw["sensors"]:
            if t == "temp" and val > 0:
                nm = label or f"{hw['name']} temp{idx}"
                result.append((nm, val / 1000.0))
    # thermal zones (не cpu)
    for ztype, temp in _scan_thermal():
        if "x86_pkg_temp" not in ztype and "cpu_thermal" not in ztype:
            result.append((ztype, temp))
    return result

def ram_temp_c():
    """Температура RAM (°C): hwmon. 0 если нет."""
    for hw in _scan_hwmon():
        if hw["name"] in ("soc_thermal", "cpu_thermal"):
            temps = [v for (t, i, l, v) in hw["sensors"] if t == "temp"]
            if temps:
                return max(temps) / 1000.0
    # thermal_zone
    for ztype, temp in _scan_thermal():
        if "soc" in ztype.lower() or "memory" in ztype.lower():
            return temp
    return 0

# ---------------------------------------------------------------------------
# RAM SPD (dmidecode — нужны root)
# ---------------------------------------------------------------------------

def _dmidecode_memory():
    """Вывод 'dmidecode -t memory' (root/дmi-группа) или '' если DMI недоступен."""
    out = _run_cmd(["dmidecode", "-t", "memory"])
    if not out:
        return ""
    if "Permission denied" in out:
        return ""
    # нет ни одного блока памяти → DMI не прочиталось, только служебные строки
    if "Memory Device" not in out:
        return ""
    return out

def _dram_edac_fallback():
    """Fallback без DMI (non-root): EDAC /sys/devices/system/edac/mc/mc*/dimm*.

    Даёт слот/тип/ёмкость; скорость DMI-недоступна — '—'.
    """
    result = []
    base = "/sys/devices/system/edac/mc"
    try:
        mcs = sorted(
            m for m in os.listdir(base)
            if m.startswith("mc") and os.path.isdir(os.path.join(base, m)))
    except Exception:
        return []
    n = 0
    for mc in mcs:
        mdir = os.path.join(base, mc)
        try:
            dims = sorted(
                d for d in os.listdir(mdir)
                if d.startswith("dimm") and os.path.isdir(os.path.join(mdir, d)))
        except Exception:
            continue
        for d in dims:
            dimm = os.path.join(mdir, d)
            size_mb = _read_int(os.path.join(dimm, "size"))
            if size_mb is None or size_mb <= 0:
                continue
            n += 1
            raw_type = _read_str(os.path.join(dimm, "dimm_mem_type")) or "—"
            # "Unbuffered-DDR4" → "DDR4"
            t = raw_type.split("-", 1)[1] if "-" in raw_type else raw_type
            result.append((
                f"DIMM {n}", t, "—", f"{size_mb // 1024} GB", "—",
            ))
    return result

def dram_speed_mts():
    """Скорость RAM (МТ/с): dmidecode. None если нет доступа."""
    out = _dmidecode_memory()
    if not out:
        return None
    speeds = re.findall(r"Speed:\s+(\d+)\s+MT/s", out)
    if speeds:
        try:
            return int(speeds[0])
        except Exception:
            pass
    return None

def dram_details_by_slot():
    """Детали DIMM-слотов: [(slot, type, speed, capacity, vendor)].

    Источник: dmidecode (полные данные); при недоступности DMI (non-root) —
    EDAC: слот/тип/ёмкость, скорость '—'.
    """
    out = _dmidecode_memory()
    if not out:
        return _dram_edac_fallback()
    result = []
    # dmidecode output: "Memory Device" blocks
    for block in re.split(r"^\s*\*", out, flags=re.M):
        if "Memory Device" not in block and "Size" not in block:
            continue
        slot_m = re.search(r"Locator:\s*(.+)", block)
        size_m = re.search(r"Size:\s*(.+)", block)
        type_m = re.search(r"Type:\s*(.+)", block)
        speed_m = re.search(r"Speed:\s*(.+)", block)
        vendor_m = re.search(r"Manufacturer:\s*(.+)", block)
        if not size_m or size_m.group(1).strip().lower() in ("not installed", "no module installed", "unknown"):
            continue
        result.append((
            slot_m.group(1).strip() if slot_m else "—",
            type_m.group(1).strip() if type_m else "—",
            speed_m.group(1).strip() if speed_m else "—",
            size_m.group(1).strip() if size_m else "—",
            vendor_m.group(1).strip() if vendor_m else "—",
        ))
    return result

# ---------------------------------------------------------------------------
# Диски
# ---------------------------------------------------------------------------

def _disk_partitions_linux():
    """[(device, size, free, fstype, temp_c)] из psutil + hwmon."""
    result = []
    seen = set()
    try:
        for p in psutil.disk_partitions(all=False):
            if p.mountpoint.startswith(("/snap", "/boot/efi", "/media", "/run", "/dev", "/proc")):
                continue
            if p.mountpoint in seen:
                continue
            seen.add(p.mountpoint)
            try:
                u = psutil.disk_usage(p.mountpoint)
            except Exception:
                continue
            dev_name = os.path.basename(p.device) if p.device else p.mountpoint
            # Disk temp from hwmon (nvme/sata)
            dt = 0
            for hw in _scan_hwmon():
                if p.device and p.device in hw["path"]:
                    temps = [v for (t, i, l, v) in hw["sensors"] if t == "temp"]
                    if temps:
                        dt = max(temps) / 1000.0
                        break
            result.append((dev_name, u.total, u.free, p.fstype or "—", dt))
    except Exception:
        pass
    return result

def _disk_health_linux():
    """Здоровье дисков: [(name, health, fail_pct)] из smartctl. [] если нет."""
    result = []
    # Найти физические диски
    out = _run_cmd(["lsblk", "-dno", "NAME,TYPE,SIZE,MODEL"])
    if not out:
        return []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        dev = parts[0]
        if not dev.startswith(("sda", "sdb", "sdc", "nvme", "mmcblk", "vd")):
            continue
        # smartctl
        so = _run_cmd(["smartctl", "-a", f"/dev/{dev}"], timeout=10)
        if not so:
            continue
        health = "—"
        hm = re.search(r"SMART overall-health.*?[:\-]?\s*(.+?)\s*$", so, re.M | re.I)
        if hm:
            health = hm.group(1).strip()
        fail = None
        fm = re.search(r"(?:Reallocated_Sector_Ct|Current_Pending_Sector|Offline_Uncorrectable)\s+.*?(\d+)\s+[\d.]+\s+\d+\s+\d+\s+0+\s+\d+", so)
        if fm:
            try:
                fail = float(fm.group(1))
            except Exception:
                pass
        result.append((dev, health, fail))
    return result

# ---------------------------------------------------------------------------
# Сеть / диск (кроссплатформенно через psutil, дельта как в Windows-бэкенде)
# ---------------------------------------------------------------------------

_last = {}  # {"net": (sent, recv), "net_t": t, "disk": (read, write), "disk_t": t}


def net_speed():
    """(up, dn) — байт/с за интервал с прошлого вызова (0,0 — первый)."""
    try:
        n = psutil.net_io_counters()
    except Exception:
        return (0, 0)
    t = time.time()
    up = dn = 0.0
    p = _last.get("net")
    if p and t > _last.get("net_t", 0):
        dt = t - _last["net_t"]
        up = max(0.0, (n.bytes_sent - p[0]) / dt)
        dn = max(0.0, (n.bytes_recv - p[1]) / dt)
    _last["net"] = (n.bytes_sent, n.bytes_recv)
    _last["net_t"] = t
    return (up, dn)


def disk_speed():
    """(read, write) — байт/с за интервал с прошлого вызова (0,0 — первый)."""
    try:
        n = psutil.disk_io_counters()
    except Exception:
        return (0, 0)
    if n is None:
        return (0, 0)
    t = time.time()
    r = w = 0.0
    p = _last.get("disk")
    if p and t > _last.get("disk_t", 0):
        dt = t - _last["disk_t"]
        r = max(0.0, (n.read_bytes - p[0]) / dt)
        w = max(0.0, (n.write_bytes - p[1]) / dt)
    _last["disk"] = (n.read_bytes, n.write_bytes)
    _last["disk_t"] = t
    return (r, w)


def disk_busy():
    """Занятость диска % (0-100). psutil.disk_util(interval=0.15)."""
    try:
        return psutil.disk_util(interval=0.15)
    except Exception:
        return 0

# ---------------------------------------------------------------------------
# Топ процессов (кроссплатформенно)
# ---------------------------------------------------------------------------

_top_cache = {}  # pid → Process (для дельты cpu_percent)

def top_processes(n=5):
    """Топ-N процессов по CPU (вторично — RAM): [(имя, cpu %, RSS байт)].

    Первый вызов «прогревает» (cpu_percent(None) = 0), следующие — дельта.
    Контракт идентичен Windows-бэкенду (см. _sensors_win.top_processes).
    """
    global _top_cache
    rows, new_cache = [], {}
    try:
        for p in psutil.process_iter():
            pid = p.pid
            try:
                name = p.name() or "—"
                rss = p.memory_info().rss
            except Exception:
                continue
            obj = _top_cache.get(pid)
            if obj is None:
                obj = p
                try:
                    obj.cpu_percent(None)
                except Exception:
                    pass
                new_cache[pid] = obj
                continue
            try:
                cpu = obj.cpu_percent(None)
            except Exception:
                continue
            new_cache[pid] = obj
            if cpu > 0 or rss > 0:
                rows.append((name, cpu, rss))
    except Exception:
        pass
    _top_cache = new_cache
    rows.sort(key=lambda r: (r[1], r[2]), reverse=True)
    return rows[:n]

# ---------------------------------------------------------------------------
# Сводная температура для трея
# ---------------------------------------------------------------------------

def tray_temp():
    """Макс(CPU, GPU) для иконки трея. None если нет ни одного."""
    temps = []
    ct = cpu_temp_c()
    if ct:
        temps.append(ct)
    gt = gpu_temp_fallback()
    if gt:
        temps.append(gt)
    return max(temps) if temps else None

# ---------------------------------------------------------------------------
# Экран (best-effort через xrandr)
# ---------------------------------------------------------------------------

def _screen_info_linux():
    """(resolution_str, refresh_str) из xrandr. ("—", "—") если нет."""
    out = _run_cmd(["xrandr", "--query"])
    if not out:
        return "—", "—"
    # Ищем "connected" с "*" (активный)
    for line in out.splitlines():
        if " connected" in line and "*" in line:
            m = re.search(r"(\d+)x(\d+)\s+\*?\d+", line)
            if m:
                w, h = int(m.group(1)), int(m.group(2))
                # refresh: ищем "Hz"
                rf = re.search(r"([\d.]+)\s*Hz", line)
                res = f"{w} × {h}"
                ref = f"{int(float(rf.group(1)))} Гц" if rf else "—"
                return res, ref
    # fallback: первый connected
    for line in out.splitlines():
        if " connected" in line:
            m = re.search(r"(\d+)x(\d+)", line)
            if m:
                return f"{m.group(1)} × {m.group(2)}", "—"
    return "—", "—"

# ---------------------------------------------------------------------------
# get_info() — полный сбор (медленно)
# ---------------------------------------------------------------------------

def get_info():
    """Полный статический сбор информации. Долгое (1-3 с)."""
    info = {
        "host": socket.gethostname(),
        "user": getpass.getuser(),
        "ram_total": 0,
        "ram_used": 0,
        "uptime": 0,
        "cpu_freq": 0,
        # Заполняется ниже
        "os_name": "—", "os_ver": "—", "arch": platform.machine(),
        "cpu_name": "—", "cpu_cores": "—", "cpu_freq": 0,
        "gpu_name": "—", "gpu_ram": "—",
        "screen": "—", "refresh": "—",
        "ram_sticks": "—", "ram_freq": "—", "ram_type": "—",
        "disks": [], "disk_health": None,
        "board_manuf": "—", "board_product": "—", "board_bios": "—",
        "ip": "—",
        "cpu_temp": 0, "fans": None, "ram_temp": 0,
        "gpu_temp": 0, "gpu_load": None,
        "gpu_vram_used": 0, "gpu_vram_total": 0,
    }

    # RAM
    try:
        vm = psutil.virtual_memory()
        info["ram_total"] = vm.total
        info["ram_used"] = vm.used
    except Exception:
        pass

    # Uptime
    try:
        info["uptime"] = time.time() - psutil.boot_time()
    except Exception:
        pass

    # OS
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    info["os_name"] = line.split("=", 1)[1].strip().strip('"')
                elif line.startswith("VERSION_ID="):
                    info["os_ver"] = line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    if info["os_ver"] == "—":
        info["os_ver"] = f"Linux {platform.release()}"

    # CPU
    info["cpu_name"] = _cpu_model_name()
    try:
        phys = psutil.cpu_count(logical=False)
        logi = psutil.cpu_count(logical=True)
        if phys and logi:
            info["cpu_cores"] = f"{phys} ядер / {logi} потоков"
    except Exception:
        pass
    try:
        cf = psutil.cpu_freq()
        if cf and cf.current:
            info["cpu_freq"] = int(cf.current)
    except Exception:
        pass

    # GPU
    try:
        info["gpu_name"] = _gpu_name_linux()
        vu, vt = _gpu_vram_linux()
        info["gpu_ram"] = gb(vt) if vt else "—"
    except Exception:
        pass

    # Screen
    try:
        info["screen"], info["refresh"] = _screen_info_linux()
    except Exception:
        pass

    # RAM details (dmidecode)
    try:
        dram = dram_details_by_slot()
        if dram:
            info["ram_sticks"] = f"{len(dram)} шт."
            spd = dram_speed_mts()
            info["ram_freq"] = f"{spd} МТ/с" if spd else "—"
            types = set(d[1] for d in dram if d[1] != "—")
            info["ram_type"] = ", ".join(sorted(types)) if types else "—"
        else:
            info["ram_sticks"] = info["ram_freq"] = info["ram_type"] = "—"
    except Exception:
        pass

    # Disks
    try:
        info["disks"] = _disk_partitions_linux()
    except Exception:
        pass
    try:
        dh = _disk_health_linux()
        info["disk_health"] = dh or None
    except Exception:
        pass

    # Board (DMI)
    manuf = _dmi("sys_vendor")
    prod = _dmi("product_name")
    bv = _dmi("bios_vendor")
    bd = _dmi("bios_version")
    info["board_manuf"] = manuf or "—"
    info["board_product"] = prod or "—"
    info["board_bios"] = (bv + (f"  ({bd})" if bd else "")).strip() or "—"

    # IP
    try:
        import socket as _sk
        AF_INET = _sk.AF_INET
        for ifname, addrs in psutil.net_if_addrs().items():
            if ifname == "lo":
                continue
            for a in addrs:
                if a.family == AF_INET and a.address:
                    info["ip"] = a.address
                    break
            if info["ip"] != "—":
                break
    except Exception:
        pass

    # Temps & fans
    try:
        info["cpu_temp"] = cpu_temp_c() or 0
    except Exception:
        pass
    try:
        fl = fan_list()
        info["fans"] = fl or None
    except Exception:
        pass
    try:
        info["ram_temp"] = ram_temp_c() or 0
    except Exception:
        pass

    # GPU live
    try:
        st = gpu_status()
        info["gpu_temp"] = st[0] or 0
        info["gpu_load"] = st[1]
        # st[2]/st[3] — МБ (контракт кортежа); в info — байты (как Windows)
        info["gpu_vram_used"] = int(st[2]) * 1024 ** 2
        info["gpu_vram_total"] = int(st[3]) * 1024 ** 2
    except Exception:
        pass

    return info

# ---------------------------------------------------------------------------
# fast_info() — быстрый поднабор (для HUD / live-обновлений)
# ---------------------------------------------------------------------------

def fast_info():
    """Быстрый сбор для live-обновлений (без dmidecode/smartctl)."""
    info = {
        "cpu_freq": 0,
        "cpu_temp": 0,
        "ram_temp": 0,
    }
    try:
        cf = psutil.cpu_freq()
        if cf and cf.current:
            info["cpu_freq"] = int(cf.current)
    except Exception:
        pass
    info["cpu_temp"] = cpu_temp_c() or 0
    info["ram_temp"] = ram_temp_c() or 0
    return info

# ---------------------------------------------------------------------------
# report_text() — полный текстовый отчёт (общий с Windows)
# ---------------------------------------------------------------------------

def report_text(info, live=None):
    """Полный текстовый отчёт (буфер обмена / окно «Сводка»)."""
    L = live or {}
    i = info
    lines = []
    lines.append(APP_TITLE + " — отчёт")
    lines.append("Дата и время: " + time.strftime("%d.%m.%Y %H:%M:%S"))
    lines.append("Компьютер: " + str(i.get("host", "—"))
                 + "    Пользователь: " + str(i.get("user", "—")))
    lines.append("")
    lines.append("Система")
    lines.append("  ОС: " + str(i.get("os_name", "—")))
    lines.append("  Версия: " + str(i.get("os_ver", "—")))
    lines.append("  Аптайм: " + fmt_uptime(time.time() - psutil.boot_time()))
    lines.append("  Python: " + platform.python_version())
    bt = L.get("battery") or i.get("battery")
    if bt:
        src = "сеть" if bt.get("power_plugged") else "батарея"
        s = f"  Батарея: {bt['percent']:.0f} % (питание: {src})"
        tt = batt_time_str(bt.get("secsleft"))
        if tt != "—":
            s += f", до разряда {tt}"
        lines.append(s)
    lines.append("")
    lines.append("Материнская плата")
    lines.append("  " + str(i.get("board_manuf", "—")) + "   " + str(i.get("board_product", "—")))
    lines.append("  BIOS: " + str(i.get("board_bios", "—")))
    lines.append("")
    lines.append("Процессор")
    lines.append("  " + str(i.get("cpu_name", "—")))
    lines.append("  " + str(i.get("cpu_cores", "—")))
    if L.get("cpu") is not None:
        lines.append("  Нагрузка: " + f"{L['cpu']:.0f} %")
    lines.append("  Частота: " + fmt_freq(i.get("cpu_freq", 0)))
    lines.append("  Температура: " + fmt_temp(i.get("cpu_temp", 0)))
    cp = i.get("cpu_power") or L.get("cpu_power")
    if cp:
        lines.append("  Мощность: " + f"{cp:.0f} Вт")
    ct = L.get("cpu_core_temps") or i.get("cpu_core_temps")
    if ct:
        lines.append("  Ядра: " + ", ".join(f"J{n}: {t:.0f} °C" for n, t in ct))
        lines.append("  Макс. по ядрам: " + fmt_temp(max(t for _, t in ct)))
    lines.append("")
    lines.append("Видеокарта")
    lines.append("  " + str(i.get("gpu_name", "—")))
    lines.append("  Видеопамять: " + str(i.get("gpu_ram", "—")))
    if L.get("gpu") is not None:
        g = L["gpu"]
        t, u, vu, vt, pw, fn = g[0], g[1], g[2], g[3], g[4], g[5]
        cclk = g[6] if len(g) > 6 else 0
        mclk = g[7] if len(g) > 7 else 0
        lines.append("  Нагрузка: " + (f"{u:.0f} %" if u is not None else "—"))
        lines.append("  Температура: " + fmt_temp(t))
        if cclk:
            lines.append("  Частота ядра: " + f"{cclk:.0f} МГц")
        if mclk:
            lines.append("  Частота памяти: " + f"{mclk:.0f} МГц")
        if pw:
            lines.append("  Мощность: " + f"{pw:.0f} Вт")
        if fn:
            lines.append("  Вентилятор: " + f"{fn:.0f} %")
        if vu:
            lines.append("  VRAM: " + f"{gb(vu)} из {gb(vt)}")
    else:
        lines.append("  Температура: " + fmt_temp(i.get("gpu_temp", 0)))
    lines.append("")
    lines.append("Память")
    rt = i.get("ram_total", 0); ru = i.get("ram_used", 0)
    s = "  " + gb(ru) + " из " + gb(rt)
    if L.get("ram_pct") is not None:
        s += f"  ({L['ram_pct']:.0f} %)"
    lines.append(s)
    extra = " · ".join(x for x in (i.get("ram_type"), i.get("ram_freq"),
                                   i.get("ram_sticks")) if x and x != "—")
    if extra:
        lines.append("  " + extra)
    lines.append("  Температура: " + fmt_temp(i.get("ram_temp", 0)))
    lines.append("")
    lines.append("Диски")
    for d in i.get("disks", []):
        line = f"  {d[0]}: {gb(d[2])} свободно из {gb(d[1])} · {d[3]}"
        if len(d) > 4 and d[4] and d[4] > 0:
            line += f" · {d[4]:.0f} °C"
        if L.get("disk_in") is not None:
            line += " · " + fmt_rate(L.get("disk_in", 0)) + " / " + fmt_rate(L.get("disk_out", 0))
        lines.append(line)
    dh = i.get("disk_health")
    if dh:
        lines.append("  Здоровье (физические диски):")
        for nm, h, f in dh:
            line = f"    {nm}: {h or '—'}"
            if f and f != "—":
                line += f" · риск отказа: {f}"
            lines.append(line)
    lines.append("")
    lines.append("Топ процессов (по CPU)")
    tp = L.get("top_procs")
    if tp:
        for name, cpu, rss in tp:
            lines.append(f"  {name}: CPU {cpu:.0f} % · RAM {gb(rss)}")
    else:
        lines.append("  —")
    lines.append("")
    lines.append("Вентиляторы")
    fl = i.get("fans")
    if fl:
        for name, rpm in fl:
            lines.append(f"  {name}: {rpm:.0f} об/мин")
    else:
        lines.append("  —")
    lines.append("")
    lines.append("Экран")
    lines.append("  " + str(i.get("screen", "—")) + " @ " + str(i.get("refresh", "—")))
    lines.append("")
    lines.append("Сеть")
    lines.append("  IP: " + str(i.get("ip", "—")))
    if L.get("net_up") is not None:
        lines.append("  ↑ " + fmt_rate(L.get("net_up", 0)) + "    ↓ " + fmt_rate(L.get("net_dn", 0)))
    return "\n".join(lines)
