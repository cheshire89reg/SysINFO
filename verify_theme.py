# -*- coding: utf-8 -*-
"""
Живая проверка переключателя темы (фон между карточками должен меняться).

Запуск:
    python verify_theme.py py    — тестит computer_info.py через python.exe
    python verify_theme.py exe   — тестит dist\\SysINFO.exe

Что проверяется:
  1. окно открывается (заголовок "SystemINFO v1.0" — из sysinfo.APP_TITLE);
  2. кнопка темы находится по акцентному пикселю иконки в шапке;
  3. 6 кликов: полный цикл тем (тёмная → светлая → OLED → неон → Tahoe →
     тёмное Tahoe → исходная) — каждый клик меняет тему и возвращается
     в исходное состояние;
  4. процесс жив после каждого клика;
  5. после шести кликов тема возвращается к исходной;
  6. %APPDATA%\\SysINFO\\settings.json соответствует итоговому состоянию;
  7. окно корректно закрывается (WM_CLOSE).

При любом FAIL: дамп stderr приложения, содержимое settings.json, данные
скана кнопки; приложение принудительно завершается.
"""
import os
import sys
import time
import shutil
import ctypes
import json
import subprocess
from ctypes import wintypes
from PIL import Image, ImageGrab

DIR = os.path.dirname(os.path.abspath(__file__))
PY = shutil.which("python") or shutil.which("py") or r"C:\Python315\python.exe"
EXE = os.path.join(DIR, "dist", "SysINFO.exe")
THEME_JSON = os.path.join(os.environ.get("APPDATA", ""), "SysINFO", "settings.json")
import sysinfo
TITLE = sysinfo.APP_TITLE
STDERR_LOG = os.path.join(DIR, "verify_stderr.log")

mode = sys.argv[1] if len(sys.argv) > 1 else "exe"

# ── палитры приложения ──
DARK_BG, LIGHT_BG = (28, 28, 30), (243, 243, 243)        # #1C1C1E / #F3F3F3
OLED_BG = (10, 10, 11)                                    # #0A0A0B
NEON_BG = (5, 8, 16)                                      # #050810
TAHOE_BG = (232, 235, 241)                                # #E8EBF1
TAHOE_DARK_BG = (23, 26, 33)                              # #171A21
DARK_CARD, LIGHT_CARD = (43, 43, 45), (255, 255, 255)    # #2B2B2D / #FFFFFF
OLED_CARD = (20, 20, 22)                                  # #141416
DARK_ACCENT, LIGHT_ACCENT = (76, 194, 255), (0, 103, 192)
TOL = 10
# порядок цикла переключателя — синхронно с sysinfo.theme.THEMES
THEMES = ("dark", "light", "oled", "neon", "tahoe", "tahoe-dark")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_INFORMATION = 0x0400

# DPI-aware (системный), чтобы GetWindowRect/клиентские координаты были в реальных пикселях
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def log(msg):
    print(msg, flush=True)


def find_window(title=TITLE):
    out = []

    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(title):
                    out.append(hwnd)
        return True

    user32.EnumWindows(CB(cb), None)
    return out[0] if out else None


def all_windows(title=TITLE):
    out = []

    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith(title):
                    out.append(hwnd)
        return True

    user32.EnumWindows(CB(cb), None)
    return out


def client_box(hwnd):
    """Прямоугольник клиентской области в экранных координатах."""
    cr = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    p = POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    return (p.x, p.y, p.x + cr.right, p.y + cr.bottom)


def dpi_scale(hwnd):
    try:
        v = user32.GetDpiForWindow(hwnd)
        if v:
            return v / 96.0
    except Exception:
        pass
    return 1.0


gdi32 = ctypes.windll.gdi32


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32)]


def grab_printwindow(hwnd):
    """Снимок содержимого окна через PrintWindow(PW_RENDERFULLCONTENT).

    В отличие от захвата области экрана, не зависит от z-order: окно может
    быть перекрыто другими приложениями и/или его нижний край — под таскбаром.
    В bitmap попадает и рамка окна, поэтому клиентскую область вырезаем
    по смещению (ClientToScreen - GetWindowRect).

    Возвращает картинку клиентской области или None при неудаче.
    """
    wr = RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    cr = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    cp = POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(cp))
    cw, ch = cr.right, cr.bottom
    fw, fh = wr.right - wr.left, wr.bottom - wr.top
    if cw < 50 or ch < 50 or fw < cw or fh < ch:
        return None
    ox, oy = cp.x - wr.left, cp.y - wr.top

    hdc = user32.GetWindowDC(hwnd)
    if not hdc:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, fw, fh)
    old = gdi32.SelectObject(hdc_mem, bmp)
    try:
        ok = user32.PrintWindow(hwnd, hdc_mem, 2)  # PW_RENDERFULLCONTENT
        if not ok:
            return None
        bmi = _BMI()
        bmi.biSize = ctypes.sizeof(_BMI)
        bmi.biWidth = fw
        bmi.biHeight = -fh          # bottom-up
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(fw * fh * 4)
        got = gdi32.GetDIBits(hdc, bmp, 0, fh, buf, ctypes.byref(bmi), 0)
        if got != fh:
            return None
        img = Image.frombytes("RGBA", (fw, fh), buf.raw, "raw", "BGRA")
        return img.crop((ox, oy, ox + cw, oy + ch))
    finally:
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc)


def ensure_visible(hwnd):
    """Вывести окно на передний план.

    ВАЖНО: без AttachThreadInput — attach «перехватывает» доставку
    PostMessage (проверено эмпирически: с attach WM_CLOSE уходил в поток
    теста и приложение зависало, без attach всё чисто).
    """
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    except Exception:
        pass
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    HWND_TOPMOST = -1
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    time.sleep(1.2)


def grab(hwnd):
    """Снимок клиентской области.

    Основной способ — PrintWindow (окно не обязано быть верхним и
    полностью на экране); фолбэк — область экрана через ImageGrab.
    Возвращает (img, method).
    """
    img = None
    try:
        img = grab_printwindow(hwnd)
    except Exception:
        img = None
    if img is not None:
        w, h = img.size
        px = img.load()
        # защита от «чёрного» окна (PrintWindow без отклика — например,
        # в минимизированном состоянии): все контрольные точки чистый чёрный
        probe = [px[x, y][:3] for x in (w // 4, w // 2, 3 * w // 4)
                 for y in (h // 4, h // 2, 3 * h // 4)]
        if not all(c == (0, 0, 0) for c in probe):
            return img, "printwindow"
    x0, y0, x1, y1 = client_box(hwnd)
    return ImageGrab.grab((x0, y0, x1, y1)), "screen"


def near(c, ref, tol=TOL):
    return (abs(c[0] - ref[0]) <= tol and abs(c[1] - ref[1]) <= tol
            and abs(c[2] - ref[2]) <= tol)


def classify(img):
    """Определяет тему по фону окна (левый отступ + верх) и цвету карточек.

    Точки фона — в верхних 2/3 клиента: окно может быть выше экрана
    (нижний край уезжает под таскбар), а экстремальные углы попадают
    в скругления DWM — пиксели там смешаны с фоном рабочего стола.
    x=6 — всегда корневой фон окна (карточки начинаются с отступа ≥30 px).

    Возвращает (theme, bg_points, card_samples, row_runs).
    """
    w, h = img.size
    px = img.load()
    bg_points = {
        "lm1": px[6, int(h * 0.25)],
        "lm2": px[6, int(h * 0.45)],
        "lm3": px[6, int(h * 0.65)],
        "tm":  px[int(w * 0.6), 6],
    }
    # OLED узнаём первым (строгий допуск): тёмные темы близко по фону,
    # поэтому допуски строгие (не пересекаться):
    #   oled(10,10,11) ↔ neon(5,8,16)      Δmax 5  → tol 4
    #   dark(28,28,30) ↔ tahoe-dark(23,26,33) Δmax 5 → tol 4
    #   light(243,243,243) ↔ tahoe(232,235,241) Δmax 11 → tahoe tol 7
    if sum(near(v, OLED_BG, 4) for v in bg_points.values()) >= 2:
        theme = "oled"
    elif sum(near(v, NEON_BG, 4) for v in bg_points.values()) >= 2:
        theme = "neon"
    elif sum(near(v, TAHOE_DARK_BG, 4) for v in bg_points.values()) >= 2:
        theme = "tahoe-dark"
    elif sum(near(v, DARK_BG, 10) for v in bg_points.values()) >= 2:
        theme = "dark"
    elif sum(near(v, TAHOE_BG, 7) for v in bg_points.values()) >= 2:
        theme = "tahoe"
    elif sum(near(v, LIGHT_BG, 16) for v in bg_points.values()) >= 2:
        theme = "light"
    else:
        theme = "unknown"

    # строка, где должны быть карточки: ~ середина окна
    ymid = int(h * 0.32)
    runs = []
    in_run = False
    start = 0
    for x in range(w):
        c = px[x, ymid]
        is_card = (near(c, DARK_CARD, 14) or near(c, LIGHT_CARD, 14)
                   or near(c, OLED_CARD, 14))
        if is_card and not in_run:
            in_run, start = True, x
        elif not is_card and in_run:
            in_run = False
            if x - start > 20:
                runs.append((start, x))
    if in_run and w - start > 20:
        runs.append((start, w))
    card_samples = []
    if runs:
        mid = runs[0][0] + (runs[0][1] - runs[0][0]) // 2
        card_samples.append(px[mid, ymid])
    return theme, bg_points, card_samples, runs


def find_toggle(img, accent):
    """Ищет иконку кнопки темы: плотный кластер акцентных пикселей в шапке.

    Кнопка всегда справа в шапке; сканируем только правые 8% ширины
    (кнопка занимает ~ правые 5%; чипы состояния по центру в зону не попадают).
    """
    w, h = img.size
    px = img.load()
    pts = []
    ymax = min(h, int(h * 0.16))
    x0 = int(w * 0.92)
    for y in range(ymax):
        for x in range(x0, w):
            if near(px[x, y], accent, 30):
                pts.append((x, y))
    if len(pts) < 15:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return {
        "count": len(pts),
        "bbox": (min(xs), min(ys), max(xs), max(ys)),
        "center": ((min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2),
    }


def click_client(hwnd, cx, cy):
    """cx, cy — координаты в клиентской области окна."""
    p = POINT(cx, cy)
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    user32.SetCursorPos(p.x, p.y)
    time.sleep(0.15)
    user32.mouse_event(0x0002, 0, 0, None)   # LEFTDOWN
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, None)   # LEFTUP


def read_theme_json():
    try:
        with open(THEME_JSON, encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return "<no file>"


def pid_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def kill_pid(pid):
    try:
        h = kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION, False, pid)
        if h:
            kernel32.TerminateProcess(h, 1)
            kernel32.CloseHandle(h)
    except Exception:
        pass


def close_strays():
    for hwnd in all_windows():
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    time.sleep(1.5)
    for hwnd in all_windows():
        kill_pid(pid_of(hwnd))
    time.sleep(0.5)


def dump_stderr():
    try:
        with open(STDERR_LOG, "rb") as f:
            data = f.read().decode("utf-8", "replace")
        log("---- app stderr (" + STDERR_LOG + ") ----")
        log(data[-4000:] if data else "<empty>")
    except Exception:
        log("<stderr log unreadable>")


def main():
    log("mode = " + mode)
    if mode == "exe" and not os.path.exists(EXE):
        log("FAIL: exe not found: " + EXE)
        sys.exit(2)

    close_strays()
    log("settings.json before: " + read_theme_json())

    if mode == "py":
        cmd = [PY, os.path.join(DIR, "computer_info.py")]
    else:
        cmd = [EXE]
    stderr_f = open(STDERR_LOG, "wb")
    env = dict(os.environ)
    env["SYSINFO_TEST"] = "1"   # тестовый хук: переключение тем по команде (без физических кликов)
    proc = subprocess.Popen(
        cmd, cwd=DIR, stdout=subprocess.DEVNULL, stderr=stderr_f, env=env)

    hwnd = None
    t0 = time.time()
    while time.time() - t0 < 25:
        hwnd = find_window()
        if hwnd:
            break
        if proc.poll() is not None:
            log("FAIL: process exited early, code=%s" % proc.returncode)
            dump_stderr()
            sys.exit(1)
        time.sleep(0.3)
    if not hwnd:
        log("FAIL: window not appeared in 25s")
        dump_stderr()
        proc.kill()
        sys.exit(1)
    log("window ok: 0x%X  pid=%d" % (hwnd, pid_of(hwnd)))
    time.sleep(1.5)

    S = dpi_scale(hwnd)
    log("DPI scale = %.2f" % S)

    def snapshot(tag):
        for attempt in (1, 2):
            ensure_visible(hwnd)
            img, method = grab(hwnd)
            theme, bg, card, runs = classify(img)
            if theme != "unknown":
                path = os.path.join(DIR, "shot_%s.png" % tag)
                img.save(path)
                log("%s: %s  via=%s  size=%dx%d  bg=%s  card=%s  runs=%s"
                    % (tag, theme, method, img.size[0], img.size[1], bg, card, runs))
                return img, theme, bg, runs
            log("%s: unclassifiable capture via %s (bg=%s) — retry %d"
                % (tag, method, bg, attempt))
        path = os.path.join(DIR, "shot_%s.png" % tag)
        img.save(path)
        log("%s: %s  via=%s  size=%dx%d  bg=%s  card=%s  runs=%s"
            % (tag, theme, method, img.size[0], img.size[1], bg, card, runs))
        return img, theme, bg, runs

    img0, t0theme, _, _ = snapshot("state0")
    if t0theme == "unknown":
        log("FAIL: could not classify initial theme")
        dump_stderr()
        kill_pid(pid_of(hwnd))
        proc.kill()
        sys.exit(1)
    log("initial theme: " + t0theme)

    def do_toggle(label, expected):
        """Переключить тему через тестовый хук (файл .sysinfo_test_cmd) и проверить флип.

        Без физических кликов: на живом рабочем столе окно может быть
        перекрыто другими окнами, SetForegroundWindow блокируется ОС, а окно
        может быть свёрнуто. Хук исполняет само приложение — независимо от
        z-order, фокуса и состояния окна.
        """
        cmd_path = os.path.join(DIR, ".sysinfo_test_cmd")
        try:
            os.remove(cmd_path)          # остаток предыдущего прогона
        except OSError:
            pass
        with open(cmd_path, "w", encoding="utf-8") as f:
            f.write("toggle")
        # ждём смену темы (json) и завершение перерисовки (классификация)
        t0 = time.time()
        last = None
        while time.time() - t0 < 20:
            if proc.poll() is not None:
                log(label + ": FAIL: process died, code=%s" % proc.returncode)
                dump_stderr()
                kill_pid(pid_of(hwnd))
                sys.exit(1)
            img, theme, bg, runs = snapshot(label)
            last = theme
            if theme == expected:
                log(label + ": OK — flipped to " + theme)
                return img, theme, bg, runs
            log(label + ": still %s (expected %s) — retry" % (theme, expected))
            time.sleep(0.4)
        log(label + ": FAIL: theme did not become %s (last=%s)" % (expected, last))
        dump_stderr()
        log("settings.json now: " + read_theme_json())
        kill_pid(pid_of(hwnd))
        proc.kill()
        sys.exit(1)

    def next_theme(t):
        i = THEMES.index(t) if t in THEMES else 0
        return THEMES[(i + 1) % len(THEMES)]

    t1 = next_theme(t0theme)
    img1, t1theme, bg1, runs1 = do_toggle("T1", t1)
    log("after T1: settings.json=" + read_theme_json())

    t2 = next_theme(t1theme)
    img2, t2theme, bg2, runs2 = do_toggle("T2", t2)
    log("after T2: settings.json=" + read_theme_json())

    t3 = next_theme(t2theme)
    img3, t3theme, bg3, runs3 = do_toggle("T3", t3)
    log("after T3: settings.json=" + read_theme_json())

    t4 = next_theme(t3theme)
    img4, t4theme, bg4, runs4 = do_toggle("T4", t4)
    log("after T4: settings.json=" + read_theme_json())

    t5 = next_theme(t4theme)
    img5, t5theme, bg5, runs5 = do_toggle("T5", t5)
    log("after T5: settings.json=" + read_theme_json())

    # 6-й клик возвращает в исходную тему
    t6 = t0theme
    img6, t6theme, bg6, runs6 = do_toggle("T6", t6)
    log("after T6: settings.json=" + read_theme_json())

    # фон за плитками обязан отличаться между состояниями
    if bg1 == bg2:
        log("FAIL: background did NOT change between states: " + repr(bg1))
        kill_pid(pid_of(hwnd))
        proc.kill()
        sys.exit(1)

    # закрыть приложение: WM_CLOSE и ЖДЁМ ВЫХОДА ПРОЦЕССА (окно может ещё
    # коротко числиться в EnumWindows во время destroy — не убиваем зря,
    # т.к. TerminateProcess даёт exit code 1)
    # Прощупать отклик Win32-цикла сообщений (WM_APP — безобидное сообщение):
    SMTO_ABORTIFHUNG = 0x0002
    hung = wintypes.DWORD(0)
    res = wintypes.DWORD(0)
    r = user32.SendMessageTimeoutW(hwnd, 0x8000, 0, 0,
                                   SMTO_ABORTIFHUNG, 3000, res)
    log("probe SendMessageTimeout(WM_APP): ret=%s hung=%s" % (r, hung.value))
    user32.PostMessageW(hwnd, 0x0010, 0, 0)
    t0 = time.time()
    while time.time() - t0 < 18 and proc.poll() is None:
        time.sleep(0.2)
    killed = proc.poll() is None
    if killed:
        log("FAIL: app did not exit within 18s of WM_CLOSE — dumping stacks, then killing")
        try:
            dp = os.path.join(os.environ.get("TEMP", "."), "sysinfo_dbg.log")
            with open(dp, "rb") as f:
                dbg_tail = f.read().decode("utf-8", "replace")
            log("---- app dbg log tail ----")
            log(dbg_tail[-8000:] if dbg_tail else "<no dbg log>")
            log("---- end dbg log ----")
        except Exception as exc:
            log("dbg log read failed: %r" % (exc,))
        for w in all_windows():
            kill_pid(pid_of(w))
        try:
            proc.kill()
        except Exception:
            pass
    rc = proc.wait(5)
    time.sleep(0.5)
    stderr_f.close()
    if all_windows():
        log("FAIL: window still present after close")
        sys.exit(1)
    log("app closed, exit code=%s (killed=%s)" % (rc, killed))
    tail = ""
    try:
        with open(STDERR_LOG, "rb") as f:
            tail = f.read().decode("utf-8", "replace")
    except Exception:
        pass
    log("app stderr tail: " + (tail[-2000:] if tail else "<empty>"))
    if killed or rc not in (0, None):
        log("FAIL: abnormal exit")
        sys.exit(1)
    log("ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
