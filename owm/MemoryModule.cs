/*
  MemoryModule — температура памяти (DDR4/DDR5) из SPD-хабов планок.

  У AMD температура DIMM не живёт в SMU/SMN (в PM-таблице «Memory» только
  Clock) — датчик встроен в SPD5-хаб на самой планке и читается по SMBus.
  Именно так делает LibreHardwareMonitor (MemoryGroup -> SPDDetector).

  Здесь используется RAMSPDToolkit 1.2.2 (lib/RAMSPDToolkit.dll, MPL 2.0):
    SMBusManager.UseWMI = false  -> детект SMBus через SetupAPI (HWID CC_0C05)
    + IDriver = OwmRing0Driver (тот же Ring0/WinRing0, что у остального
    агента; для доступа к SMBus нужен elevated-режим — иначе Ring0 не
    поднимется и модуль просто выключен).

  Алгоритм (по образцу LHM MemoryGroup.DetectThermalSensors):
    DetectSMBuses() -> для каждой шины адреса 0x50..0x57 -> SPDDetector
    -> Accessor != null -> IThermalSensor (HasThermalSensor,
    UpdateTemperature, Temperature).

  Критично: на конкретном железе SMBus-чтение может ЗАВИСНУТЬ (не бросить
  исключение, а блокироваться). Поэтому:
    * в Init() (путь старта агента) читаются ТОЛЬКО температуры — это
      быстрый проверенный путь, как в прежних версиях;
    * статичные детали (PartNumber/Speed/Vendor) читает фоновый поток,
      каждое поле — отдельным под-потоком с тайм-аутом (DetailTimeoutMs).
      Зависшее поле отбрасывается (daemon-поток), деталь остаётся пустой —
      Python покажет «—». Агент (снимки, GPU, CPU, вентиляторы) при этом
      продолжает работать.

  Всё best-effort: любая ошибка — модуль молча выключен, остальной агент
  (GPU/CPU/вентиляторы) не затрагивается.
*/

using System;
using System.Collections.Generic;
using System.Threading;
using OpenHardwareMonitor.Hardware;
using RAMSPDToolkit.I2CSMBus;
using RAMSPDToolkit.SPD;
using RAMSPDToolkit.SPD.Interfaces;
using RAMSPDToolkit.SPD.Interop.Shared;
using RAMSPDToolkit.Windows.Driver;

namespace OwmAgent {
  /// <summary>
  /// Снимок одного DIMM: имя + актуальная температура (NaN, если нет датчика
  /// или чтение не удалось) + статичные детали из SPD (номер, скорость МТ/с,
  /// вендор). Детали заполняет фоновый поток (может остаться пустыми, если
  /// SMBus-чтение зависло или не удалось).
  /// </summary>
  public sealed class DimmTemp {
    public string Name = "";
    public float Temperature = float.NaN;
    public string PartNumber = "";      // ModulePartNumber (из SPD)
    public int Speed = 0;               // МТ/с (DDR5: 2000/tCK); 0 = нет
    public string DramVendor = "";      // DRAM-вендор (строка из toolkit)
    public int Index = 0;               // 1-based слот
  }

  public static class MemoryModule {

    // Слотов в адресном диапазоне SPD5 (0x50..0x57).
    const int SlotCount = 8;

    // Тайм-аут ОДНОГО SPD-чтения в фоновом потоке (мс).
    const int DetailTimeoutMs = 4000;

    // Если какое-то SPD-чтение зависло (timeout) — дальше SMBus НЕ
    // трогаем: зависший драйверный I/O держит шину, и следующие чтения
    // (Update() на главном потоке) тоже бы заблокировались. Температуры
    // остаются на последнем значении; агент и снимки работают.
    static volatile bool _smbusDead = false;

    // Диагностика: пишем стадии в %TEMP%\owm_memlog.txt, если включено
    // env OWM_MEMLOG=1 ИЛИ маркер-файл %TEMP%\owm_memlog.enable
    // (elevated-агент не наследует env SysINFO — только args, поэтому
    // для elevated-теста используется маркер).
    static void MLog(string msg) {
      try {
        bool on = System.Environment.GetEnvironmentVariable("OWM_MEMLOG") == "1";
        if (!on)
          on = System.IO.File.Exists(System.IO.Path.Combine(
            System.IO.Path.GetTempPath(), "owm_memlog.enable"));
        if (!on)
          return;
        string p = System.IO.Path.Combine(System.IO.Path.GetTempPath(),
          "owm_memlog.txt");
        System.IO.File.AppendAllText(p,
          System.DateTime.Now.ToString("HH:mm:ss.fff") + " " + msg + "\n");
      } catch { }
    }

    static List<DimmTemp> _dims = new List<DimmTemp>();
    static bool _initialized = false;

    sealed class Pair {
      public SPDAccessor Accessor;
      public IThermalSensor Thermal;
      public DimmTemp Dimm;
      public Pair(SPDAccessor a, IThermalSensor t, DimmTemp d) {
        Accessor = a; Thermal = t; Dimm = d;
      }
    }

    // Пары (accessor, thermal, dimm) для обновления температуры.
    static List<Pair> _accessors = new List<Pair>();

    // Фоновый поток деталей активен: Update() не трогает SMBus, чтобы не
    // конфликтовать с переключением страниц SPD на том же хабе.
    static volatile bool _detailsBusy = false;

    /// <summary>
    /// Инициализация: подключает IDriver поверх Ring0, детектит SMBus и
    /// SPD-хабы (только температуры). Вызывается один раз после
    /// Computer.Open(). Если Ring0 недоступен (нет прав/драйвера) — модуль
    /// остаётся выключенным. Детали SPD — отдельным фоновым потоком.
    /// </summary>
    public static void Init() {
      try {
        if (!Ring0.IsOpen)
          return;

        if (DriverManager.Driver == null)
          DriverManager.Driver = new OwmRing0Driver();
        SMBusManager.UseWMI = false;

        DetectDims();
        _initialized = true;

        // Детали SPD (номер/частота/вендор) — в фоне: медленное или
        // зависшее SMBus-чтение не должно блокировать первый снимок.
        if (_accessors.Count > 0) {
          Thread t = new Thread(ReadDetailsWorker);
          t.IsBackground = true;
          t.Name = "OwmAgent-dimm-details";
          t.Start();
        }
      } catch {
        // best-effort: модуль выключен, агент продолжает работу
        _dims.Clear();
        _accessors.Clear();
        _initialized = false;
      }
    }

    /// <summary>
    /// Детект DIMM: ЧИТАЕТ ТОЛЬКО ТЕМПЕРАТУРЫ (быстрый проверенный путь).
    /// Пересобирает _dims/_accessors. Вызывается один раз, до цикла агента.
    /// </summary>
    static void DetectDims() {
      _dims.Clear();
      _accessors.Clear();
      MLog("DetectDims: start");

      try {
        SMBusManager.DetectSMBuses();
      } catch {
        MLog("DetectDims: DetectSMBuses threw");
        return;
      }
      MLog("DetectDims: SMBuses detected");

      List<SMBusInterface> buses;
      try {
        buses = new List<SMBusInterface>(SMBusManager.RegisteredSMBuses);
      } catch {
        MLog("DetectDims: RegisteredSMBuses threw");
        return;
      }
      MLog("DetectDims: buses=" + buses.Count);

      foreach (SMBusInterface bus in buses) {
        for (byte addr = SPDConstants.SPD_BEGIN; addr <= SPDConstants.SPD_END; addr++) {
          try {
            SPDDetector detector = new SPDDetector(bus, addr);
            if (detector.Accessor == null)
              continue;
            MLog("DetectDims: accessor OK idx=" + detector.Accessor.Index);

            SPDAccessor accessor = detector.Accessor;
            IThermalSensor ts = accessor as IThermalSensor;
            if (ts == null)
              continue;

            DimmTemp d = new DimmTemp();
            d.Name = "Memory Temperature #" + (accessor.Index + 1);
            d.Index = accessor.Index + 1;
            MLog("DetectDims: reading thermal idx=" + d.Index);
            if (ts.HasThermalSensor)
              d.Temperature = ts.Temperature;
            else
              d.Temperature = float.NaN;
            MLog("DetectDims: thermal idx=" + d.Index + " done=" +
                 d.Temperature);

            _dims.Add(d);
            _accessors.Add(new Pair(accessor, ts, d));
          } catch {
            // один слот/шина сбойнил — пропускаем
          }
        }
      }
      MLog("DetectDims: done, dims=" + _dims.Count);
    }

    /// <summary>
    /// Фоновый поток: статичные детали из SPD (один раз). Каждое поле —
    /// отдельным под-потоком с тайм-аутом (ReadField): зависшее SMBus-чтение
    /// блокирует только этот под-поток, который отбрасывается (daemon);
    /// поле остаётся пустым → Python покажет «—». Агент и температуры не
    /// страдают.
    /// </summary>
    static void ReadDetailsWorker() {
      _detailsBusy = true;
      MLog("DetailsWorker: start, dims=" + _accessors.Count);
      try {
        List<Pair> snap;
        lock (_accessors)
          snap = new List<Pair>(_accessors);
        foreach (Pair p in snap) {
          if (_smbusDead) {
            MLog("DetailsWorker: smbus dead, aborting");
            break;
          }
          int idx = p.Dimm.Index;

          ReadField("part#" + idx, delegate {
            p.Dimm.PartNumber = (p.Accessor.ModulePartNumber() ?? "").Trim();
            MLog("DetailsWorker: part#" + idx + "=" + p.Dimm.PartNumber);
          });

          ReadField("speed#" + idx, delegate {
            DDR5Accessor a5 = p.Accessor as DDR5Accessor;
            if (a5 == null) {
              MLog("DetailsWorker: idx=" + idx + " not DDR5");
              return;
            }
            try {
              MLog("DetailsWorker: SDRAMTimings idx=" + idx);
              if (a5.SDRAMTimings != null) {
                double ns = (double)a5.SDRAMTimings.MinimumCycleTime;
                MLog("DetailsWorker: tCK#" + idx + "=" + ns + "ns");
                if (ns > 0 && ns < 100.0)
                  p.Dimm.Speed = (int)Math.Round(2000.0 / ns);
              } else {
                MLog("DetailsWorker: SDRAMTimings null idx=" + idx);
              }
            } catch {
              // best-effort
            }
          });

          ReadField("vendor#" + idx, delegate {
            p.Dimm.DramVendor =
              (p.Accessor.GetDRAMManufacturerString() ?? "").Trim();
            MLog("DetailsWorker: vendor#" + idx + "=" + p.Dimm.DramVendor);
          });
        }
      } finally {
        MLog("DetailsWorker: done");
        _detailsBusy = false;
      }
    }

    /// <summary>
    /// Вызвать action в под-потоке и ждать не более DetailTimeoutMs.
    /// Исключения глушатся; зависший под-поток отбрасывается (daemon).
    /// </summary>
    static bool ReadField(string what, Action action) {
      ManualResetEvent done = new ManualResetEvent(false);
      Thread t = new Thread(delegate() {
        try {
          action();
        } catch {
          // best-effort
        } finally {
          done.Set();
        }
      });
      t.IsBackground = true;
      t.Start();
      bool ok = done.WaitOne(DetailTimeoutMs);
      if (!ok)
        _smbusDead = true;   // зависший I/O держит шину — SMBus больше не трогаем
      MLog("DetailsWorker: " + what + " " + (ok ? "ok" : "TIMEOUT (abandoned)"));
      return ok;
    }

    /// <summary>
    /// Обновление температур (вызывается каждый цикл агента). Всё в
    /// try/catch. Пока фоновый поток читает детали — SMBus не трогаем
    /// (конфликт переключения страниц на том же SPD5-хабе). Если какое-то
    /// чтение зависло (_smbusDead) — обновления останавливаем, температуры
    /// остаются последними, агент продолжает работать.
    /// </summary>
    public static void Update() {
      if (!_initialized || _detailsBusy || _smbusDead)
        return;
      for (int i = 0; i < _accessors.Count && i < _dims.Count; i++) {
        try {
          IThermalSensor ts = _accessors[i].Thermal;
          if (ts != null && ts.HasThermalSensor) {
            ts.UpdateTemperature();
            float t = ts.Temperature;
            if (!float.IsNaN(t))
              _dims[i].Temperature = t;
          }
        } catch {
          // best-effort
        }
      }
    }

    /// <summary>Список DIMM с текущими температурами (пусто, если нет).</summary>
    public static IReadOnlyList<DimmTemp> Dims {
      get { return _dims; }
    }

    /// <summary>Есть хотя бы один DIMM с живым датчиком?</summary>
    public static bool Active {
      get { return _dims.Count > 0; }
    }
  }
}
