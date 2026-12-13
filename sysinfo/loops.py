# -*- coding: utf-8 -*-
"""Фоновые сенсорные циклы (mixin): агент, температуры, вентиляторы, плата.

Вынесено из app.py, чтобы файл окна не раздувался: старт/управление
встроенным агентом, три background-цикла (WMI/агент-JSON медленнее тика)
и их apply/_paint-обработчики. Методы работают только через self
(атрибуты App: _post, _closing, info, card_*, _fan_*, _board_*,
_dram_*, _core_t) и не импортируют app — циклического импорта нет.
"""
import re
import threading

from sysinfo import agent
from sysinfo import theme as th
from sysinfo.sensors import (fmt_temp, cpu_temp_c, ram_temp_c,
                             cpu_core_temps, cpu_power_w, fan_list,
                             board_voltages, board_temps, dram_speed_mts,
                             dram_details_by_slot, fan_pwm)


class BackgroundLoops:
    """Фоновые циклы App (см. docstring модуля)."""

    # ── Встроенный агент: запуск/перезапуск по настройке ────────────
    def _ensure_agent(self):
        """Старт агента в нужном режиме. Non-elevated — синхронно (быстро).
        Elevated (UAC) — в фоновом потоке: ShellExecuteExW блокирует до
        ответа пользователя на диалог UAC, GUI ждать нельзя. Если UAC
        отклонён — агент откатится на обычный режим (fan'ы не пропадут).
        """
        try:
            if not self.detailed_sensors:
                agent.ensure_agent(elevated=False)
                return
            if self._agent_elev_starting:
                return
            if agent.agent_elevated():
                return
            self._agent_elev_starting = True
            t = threading.Thread(target=self._start_agent_elev, daemon=True,
                                 name="agent-elev")
            t.start()
        except Exception:
            pass

    def _start_agent_elev(self):
        try:
            agent.ensure_agent(elevated=True)
        except Exception:
            pass
        finally:
            self._agent_elev_starting = False
            # после elevated-старта (или отката на non-elevated) пересобрать
            # температуры: источник мог появиться/смениться
            self._post(lambda: self._refresh_temps_once())

    def _refresh_temps_once(self):
        """Одиночный опрос температур CPU/RAM (после смены режима агента)."""
        if self._closing:
            return
        try:
            t = cpu_temp_c() or 0
            r = ram_temp_c() or 0
        except Exception:
            return
        self._post(lambda t=t, r=r: self._apply_temps(t, r))

    # ── Фон: температуры CPU/RAM/ядра (WMI/сторонние агенты — только в фоне) ──
    def _temp_loop(self):
        """Каждые 8 с обновляет температуры CPU/RAM и по ядрам на карточках.

        До этого они пересчитывались только на старте (get_info) и в цикле
        трея; WMI медленный, поэтому опрос — в отдельном потоке.
        """
        last = (None, None)
        while not self._temp_stop.wait(8):
            if self._closing:
                break
            try:
                t = cpu_temp_c() or 0
                r = ram_temp_c() or 0
                ct = cpu_core_temps()
                pw = cpu_power_w() or 0
            except Exception:
                continue
            # pw в dedup: мощность живая (агент пишет каждые 2 с) и должна
            # обновляться, даже если температуры стоят
            if (t, r, pw) == last:
                continue
            last = (t, r, pw)
            self._post(lambda t=t, r=r, ct=ct, pw=pw:
                       self._apply_temps(t, r, ct, pw))

    def _apply_temps(self, t, r, ct=None, pw=None):
        """Наложить свежие температуры и мощность CPU (главный поток)."""
        if self._closing:
            return
        if t:
            self.info["cpu_temp"] = t
            self._update_cpu_temp(t)
        if r:
            self.info["ram_temp"] = r
            if self.card_ram:
                try:
                    self.card_ram.set_row("Температура", fmt_temp(r),
                                          th.temp_color(r))
                except Exception:
                    pass
        if pw is not None:
            self.info["cpu_power"] = pw
            self._update_cpu_power(pw)
        if ct is not None:
            self._apply_core_temps(ct)

    def _update_cpu_power(self, pw):
        """Мощность CPU (пакет), Вт — строка «Мощность» карточки «Процессор».

        Источник — снимок встроенного агента OwmAgent (AMD SMU / Intel
        RAPL). 0 — данных нет (агент не запущен или датчик недоступен):
        строка остаётся «—». Полоса: 100 Вт = 100 % (как у GPU — «Мощность»).
        """
        if self.card_cpu is None:
            return
        try:
            val = f"{pw:.0f} Вт" if pw else "—"
            self.card_cpu.set_row(
                "Мощность", val,
                bar_pct=(min(100.0, pw / 100.0) if pw else None),
                bar_color=th.load_color(min(100.0, pw / 100.0)) if pw else None)
        except Exception:
            pass

    def _apply_core_temps(self, ct):
        """Температуры по ядрам: мини-строка карточки «Процессор».

        Полоса мини-строки — hottest core (в °C, цвет по temperature-порогам);
        подписи под строкой нет (строки ядра — там столбики загрузки).
        """
        self._core_t = list(ct or [])
        if not self._core_t:
            return
        try:
            if self.card_cpu:
                hottest = max(v for _, v in self._core_t)
                self.card_cpu.set_row("Ядра (температура)", fmt_temp(hottest),
                                      th.temp_color(hottest),
                                      bar_pct=hottest,
                                      bar_color=th.temp_color(hottest))
        except Exception:
            pass

    # ── Фон: вентиляторы (встроенный агент OwmAgent / WMI LHM) ──
    def _fan_loop(self):
        """Цикл обновления вентиляторов (background, best-effort).

        Со встроенным агентом OwmAgent (OwmAgent.exe, локальный JSON-файл,
        без WMI/админа) — быстрый опрос раз в 5 с: значения живые (агент
        пишет каждые 2 с), поэтому обновляем постоянно, не останавливаясь.
        Без агента — медленный цикл раз в 60 с (WMI внешних агентов
        LHM/OWM): не дублируем, если полная сборка уже дала данные, иначе
        пробуем до первого непустого ответа.
        """
        while True:
            live = agent.available()
            if not self._fan_stop.wait(5 if live else 60):
                break
            if self._closing:
                break
            if self._fan_busy:
                continue
            if not live:
                # медленный WMI-путь: пропуск, если уже найдены/уже есть данные
                if self._fan_seen or self.info.get("fans"):
                    continue
            self._fan_busy = True
            t = threading.Thread(target=self._fan_worker, daemon=True,
                                 name="fans")
            t.start()
            self._fan_thread = t

    def _fan_worker(self):
        """Собрать вентиляторы (WMI — медленный, только в фоне)."""
        try:
            fl = fan_list()
        except Exception:
            fl = []
        self._post(lambda fl=fl: self._apply_fans(fl))

    def _apply_fans(self, fl):
        """Данные вентиляторов из воркера (выполняется в главном потоке).

        Заглушка карточки — 1 мини-строка; если данных больше/меньше,
        пересобираем раскладку (карточка подстраивается), строки — ниже.
        """
        if self._closing:
            return
        self._fan_busy = False
        fl = list(fl or [])
        if fl and len(fl) != 1:
            self._fan_seen = True
            self._fan_data = fl
            self.info["fans"] = fl
            try:
                self.layout_cards()
            except Exception:
                pass
        self._paint_fans(fl)

    def _paint_fans(self, fl):
        """Нарисовать вентиляторы в строках карточки (без смены флагов).

        Значение — обороты (правое выравнивание); имя устройства — в
        sub-строку (как в «Дисках»): длинные имена не режутся.
        Полоска: 2000 об/мин = 100 % (0–1200 — зелёная, выше — жёлтая/красная).
        """
        fl = list(fl or [])
        if self.card_fans is None:
            return
        try:
            for k in range(5):
                key = f"Вентилятор {k + 1}"
                if k < len(fl):
                    nm, rpm = fl[k]
                    pct = min(100.0, rpm / 20.0)
                    self.card_fans.set_row(key, f"{rpm:.0f} об/мин",
                                           sub=nm,
                                           bar_pct=pct,
                                           bar_color=th.load_color(pct))
                else:
                    self.card_fans.set_row(key, "—", sub="", flash=False)
        except Exception:
            pass

    # ── Фон: датчики платы (SuperIO) + DRAM-детали (SPD) + шим GPU ──────
    def _board_loop(self):
        """Цикл (background): напряжения/температуры платы, DRAM-детали и
        шим из снимка встроенного агента. Быстро (локальный JSON), поэтому
        опрос раз в 4 с, без остановки — значения живут.
        """
        while True:
            if self._board_stop.wait(4):
                break
            if self._closing:
                break
            try:
                self._board_worker()
            except Exception:
                pass

    def _board_worker(self):
        """Собрать данные платы/DRAM/PWM (фоновый поток, best-effort)."""
        try:
            volt = board_voltages()
        except Exception:
            volt = []
        try:
            temps = board_temps()
        except Exception:
            temps = []
        try:
            freq = dram_speed_mts()
        except Exception:
            freq = 0
        try:
            dets = dram_details_by_slot()
        except Exception:
            dets = []
        try:
            pwm = fan_pwm()
        except Exception:
            pwm = []
        dtemps = self._dram_temps_now()
        self._post(lambda v=volt, tp=temps, f=freq, dd=dets, pw=pwm, dt=dtemps:
                   self._apply_board(v, tp, f, dd, pw, dt))

    def _dram_temps_now(self):
        """{слот N: °C} — температуры датчиков DIMM из снимка агента."""
        out = {}
        try:
            for hw, hwtype, nm, stype, v in agent.read_sensors():
                if hwtype != "RAM" or stype != "Temperature":
                    continue
                m = re.match(r"Memory Temperature #(\d+)$", nm)
                if m and 0 < v < 150:
                    out[int(m.group(1))] = v
        except Exception:
            pass
        return out

    def _paint_board(self):
        """Наложить данные платы/DRAM/PWM на карточки (главный поток).

        Пересборка раскладки (layout_cards) — только когда данные
        появились/пропали впервые (_seen-флаги): размер окна меняется на
        новые строки. Повторные обновления — по кэшированным значениям.
        """
        if self._closing:
            return
        try:
            # ── Материнская плата: напряжения + температуры ──
            if self.card_board is not None:
                volt = (self._board_data or ([], []))[0]
                temps = (self._board_data or ([], []))[1]
                for k, (nm, base, unit) in enumerate((
                        ("+3.3V", 3.3, " В"), ("+12V", 12.0, " В"),
                        ("+5V", 5.0, " В"), ("Standby +3.3V", 3.3, " В"),
                        ("VBat", 3.2, " В"))):
                    val = self._board_val(volt, nm)
                    self.card_board.set_row(nm,
                                            f"{val:.2f}{unit}" if val else "—",
                                            bar_pct=(min(100.0, val / base * 100)
                                                     if val else None))
                for k, (nm, t) in enumerate(temps[:4]):
                    self.card_board.set_row(f"Темп. {nm}", fmt_temp(t),
                                            th.temp_color(t))
            # ── Память: частота (SPD) + планки (PartNumber) ──
            if self.card_ram is not None:
                freq = self._dram_data[0] if self._dram_data else 0
                dets = self._dram_data[1] if self._dram_data else []
                if freq:
                    self.card_ram.set_row("Частота", f"{freq} МТ/с")
                for k in range(4):
                    key = f"Планка {k + 1}"
                    if k < len(dets):
                        slot, part = dets[k]
                        t = (getattr(self, "_dram_temp", None) or {}).get(slot)
                        sub = (f"Датчик: {t:.0f} °C" if t else "Датчик: нет")
                        self.card_ram.set_row(key, part or f"Слот {slot}",
                                              sub=sub)
                    else:
                        self.card_ram.set_row(key, "—", sub="", flash=False)
            # Примечание: шим (PWM, %) вентилятора GPU уже показывается в
            # карточке «Видеокарта» (строка «Вентилятор», nvidia-smi fan.speed
            # = NVAPI Control). SuperIO-PWM в снимке отсутствует (auto-режим).
        except Exception:
            pass

    def _apply_board(self, volt, temps, freq, dets, pwm, dtemps):
        """Данные платы/DRAM/PWM из воркера (главный поток).

        Пересобираем раскладку только при появлении/исчезновении данных
        (размер окна меняется под новые строки); дальше — по кэшу.
        """
        if self._closing:
            return
        had = self._board_seen or self._dram_seen
        have = bool(volt or temps) or bool(freq or dets)
        self._board_data = (list(volt or []), list(temps or []))
        self._dram_data = (freq or 0, list(dets or []))
        self._dram_temp = dict(dtemps or [])
        self._pwm_data = list(pwm or [])
        if had != have:
            try:
                self.layout_cards()
            except Exception:
                pass
        self._board_seen = self._board_seen or bool(volt or temps)
        self._dram_seen = self._dram_seen or bool(freq or dets)
        self._paint_board()

    def _board_val(self, volt, nm):
        """Значение напряжения по имени (0, если нет строки)."""
        for name, v in volt or []:
            if name == nm and v > 0:
                return v
        return 0
