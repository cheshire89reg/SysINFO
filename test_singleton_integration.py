# -*- coding: utf-8 -*-
"""Интеграционный тест синглтона: второй запуск показывает окно первого и выходит."""
import os, sys, time, ctypes, subprocess, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DIR = os.path.dirname(os.path.abspath(__file__))
TITLE = "SystemINFO v1.0"
u = ctypes.windll.user32

def find_main(pid):
    out = []
    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)
    def cb(h, _):
        p = ctypes.c_ulong()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            n = u.GetWindowTextLengthW(h)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, buf, n + 1)
                if buf.value.startswith(TITLE):
                    out.append(h)
        return True
    u.EnumWindows(CB(cb), None)
    return out[0] if out else None

def main():
    log1 = open(os.path.join(DIR, "singleton_test_1.log"), "wb")
    env = dict(os.environ); env["SYSINFO_TEST"] = "1"
    p1 = subprocess.Popen([sys.executable, "computer_info.py"], cwd=DIR,
                          stdout=subprocess.DEVNULL, stderr=log1, env=env)
    hwnd = None
    t0 = time.time()
    while time.time() - t0 < 30:
        if p1.poll() is not None:
            print("FAIL: first instance died early, rc=%s" % p1.returncode)
            log1.read(); sys.exit(1)
        hwnd = find_main(p1.pid)
        if hwnd: break
        time.sleep(0.4)
    assert hwnd, "FAIL: first window not found"
    print("first instance: pid=%d hwnd=0x%X" % (p1.pid, hwnd))
    time.sleep(2.0)

    # свёрнуто в таскбар (в SYSINFO_TEST=1 переход в трей отключён,
    # окно просто iconic) — второй запуск должен развернуть его
    u.ShowWindow(hwnd, 7)   # SW_MINIMIZE
    time.sleep(1.5)
    print("first window iconic:", bool(u.IsIconic(hwnd)))

    # второй запуск: должен завершиться сам и показать окно
    p2 = subprocess.Popen([sys.executable, "computer_info.py"], cwd=DIR,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          env=env)
    t0 = time.time()
    while time.time() - t0 < 20:
        if p2.poll() is not None:
            break
        time.sleep(0.2)
    if p2.poll() is None:
        print("FAIL: second instance still running after 20s")
        p2.kill()
        p1.kill()
        sys.exit(1)
    print("second instance exited, rc=%s (ok: сам завершился)" % p2.returncode)

    # окно первого: показано (не withdrawn) и поднято
    time.sleep(1.5)
    visible = bool(u.IsWindowVisible(hwnd))
    print("first window visible again:", visible)

    ok = visible and p2.returncode == 0
    # закрыть первый экземпляр
    u.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    t0 = time.time()
    while time.time() - t0 < 15 and p1.poll() is None:
        time.sleep(0.3)
    if p1.poll() is None:
        p1.kill()
        print("WARN: first instance needed kill")
    log1.close()
    print("ALL DOUBLE-LAUNCH CHECKS PASSED" if ok else "CHECKS FAILED (visible=%s)" % visible)
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
