/*

  OwmAgent — безголовый сборщик сенсоров OpenHardwareMonitor (долгоживущий).

  Запускается SysINFO скрытым (без окна, без прав администратора) и живёт,
  пока жив родительский процесс. Каждые 2 с снимает значения сенсоров и
  атомарно пишет JSON-файл (по умолчанию %TEMP%\SysINFO_owm_sensors.json).
  SysINFO читает этот файл — это и есть «встроенный» источник данных.

  Почему именно так:
   * Обороты вентилятора NVIDIA OWM берёт из NVAPI (nvapi64.dll). Прямой вызов
     NVAPI из Python невозможен (модуль мапится так, что вызовы функций из
     nvapi_QueryInterface падают access violation), поэтому маленький
     .NET-хелпер снимает значения через OWM-Lib — ровно так, как это делает
     сам OpenHardwareMonitor.
   * WMI-транспорт (Instrumentation.Publish) не используется: он требует
     регистрации схемы конкретного билда сборки в WMI и прав администратора
     («Данная схема для этой сборки не зарегистрирована в WMI»). Файл — без
     регистраций, без портов, без админа, без конфликтов с внешним OWM/LHM.

  Включаются все группы, как в GUI OWM (материнка, CPU, RAM, GPU, HDD).
  Те, что требуют Ring0/ядрового драйвера (CPU/DIMM-температуры, SuperIO),
  без драйвера просто не дают значений — на GPU (NVAPI) это не влияет.
  Если драйвер WinRing0 установлен (пользователь запускал SysINFO от админа
  или держит OWM) — появятся и они.

  Строка запуска (ставит SysINFO):
    OwmAgent.exe [--parent PID] [--json PATH] [--stop-file PATH]
  Переменные окружения (опционально; для elevated-запуска SysINFO передаёт
  те же параметры аргументами, т.к. ShellExecuteExW не наследует окружение):
    --parent PID       — PID родителя (SysINFO); если родитель умер — агент
                         завершается сам (не висит после краша).
    --json PATH        — путь к файлу снимка (по умолчанию %TEMP%
                         \SysINFO_owm_sensors.json).
    --stop-file PATH   — файл-флаг остановки (для elevated-агента: Medium-IL
                         SysINFO не может завершить high-IL-процесс).
    SYSINFO_PARENT_PID — PID родителя (альтернатива --parent, legacy).
    SYSINFO_OWM_JSON   — путь к файлу снимка (по умолчанию в %TEMP%).

  Лицензия исходной библиотеки: MPL 2.0 (OpenHardwareMonitor,
  github.com/open-hardware-monitor/OpenHardwareMonitor, ветка 0.9.x).
  Файлы Collections/ и Hardware/ — из того же репозитория (MPL 2.0).
*/

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using OpenHardwareMonitor.Hardware;

namespace OwmAgent {
  public static class Program {

    private const int PeriodMs = 2000;   // ритм GUI OWM (таймер 2000 мс)

    [STAThread]
    public static void Main(string[] args) {
      AppDomain.CurrentDomain.UnhandledException += delegate {
        // Агент безотказный: любой непредвиденный сбой — тихий выход.
        // SysINFO это не сломает: файл просто перестанет обновляться.
        Environment.Exit(1);
      };

      try {
        int parentPid = 0;
        string pp = Environment.GetEnvironmentVariable("SYSINFO_PARENT_PID");
        if (!string.IsNullOrEmpty(pp))
          int.TryParse(pp, out parentPid);

        // Stop-файл (для elevated-агента: Medium-IL SysINFO не может
        // taskkill high-IL-процесс, поэтому остановка — через файл;
        // агент проверяет его каждый цикл и сам завершается).
        string stopFile = null;
        string jsonPathOverride = null;
        try {
          for (int ai = 0; ai < args.Length - 1; ai++) {
            if (args[ai] == "--stop-file") {
              stopFile = args[ai + 1];
              ai++;
            } else if (args[ai] == "--parent") {
              int v;
              if (int.TryParse(args[ai + 1], out v))
                parentPid = v;
              ai++;
            } else if (args[ai] == "--json") {
              jsonPathOverride = args[ai + 1];
              ai++;
            }
          }
        } catch { }
        if (!string.IsNullOrEmpty(jsonPathOverride))
          outFileOverride = jsonPathOverride;

        Computer computer = new Computer();

        // Все группы, как по умолчанию в GUI OWM (FanController — только
        // для TBalancer/Heatmaster, его нет у пользователей).
        computer.MainboardEnabled = true;
        computer.CPUEnabled = true;
        computer.RAMEnabled = true;
        computer.GPUEnabled = true;
        computer.HDDEnabled = true;

        computer.Open();

        // Температура памяти (SPD5/SMBus): подключается, только если Ring0
        // поднят (elevated). Без прав — тихо выключен, остальное не мешает.
        MemoryModule.Init();

        computer.Accept(new Updater());

        while (true) {
          Thread.Sleep(PeriodMs);

          // Stop-файл: SysINFO (medium-IL) не может завершить elevated-агента
          // (high-IL) напрямую, поэтому при остановке elevated-режима
          // дописывает этот файл; агент видит его и сам завершается.
          if (stopFile != null) {
            try {
              if (File.Exists(stopFile)) {
                try { File.Delete(stopFile); } catch { }
                Environment.Exit(0);
              }
            } catch { }
          }

          // Родитель (SysINFO) умер (краш, kill) — завершаемся сами,
          // чтобы не висеть фоном без заказчика.
          if (parentPid != 0 && !ParentAlive(parentPid))
            Environment.Exit(0);

          try {
            computer.Accept(new Updater());
            MemoryModule.Update();
            WriteSnapshot(Collect(computer));
          } catch {
            // Сбой одного цикла (например, GPU ушёл в сон) — не падаем.
          }
        }
      } catch {
        Environment.Exit(1);
      }
    }

    // ── родитель жив? ──────────────────────────────────────

    private const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    private const uint STILL_ACTIVE = 259;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint processAccess,
        bool inheritHandle, int processId);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(IntPtr handle,
        out uint exitCode);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    private static bool ParentAlive(int pid) {
      try {
        IntPtr h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (h == IntPtr.Zero) {
          int err = Marshal.GetLastWin32Error();
          // 2 = ERROR_FILE_NOT_FOUND, 3 = ERROR_PATH_NOT_FOUND — родителя нет.
          // Остальное (например, 5 — отказ в доступе) — осторожнее: жив.
          return err != 2 && err != 3;
        }
        try {
          uint code = 0;
          // GetExitCodeProcess корректен и для зомби-процесса (завершён, но
          // кто-то держит на него хэндлы): код выхода уже стоит — родитель
          // мёртв, даже если OpenProcess ещё succeeds.
          if (GetExitCodeProcess(h, out code))
            return code == STILL_ACTIVE;
          return true;
        } finally {
          CloseHandle(h);
        }
      } catch {
        return true;
      }
    }

    // ── сбор значений ──────────────────────────────────────

    private sealed class SensorRow {
      public string hw = "";
      public string hwtype = "";
      public string name = "";
      public string type = "";
      public float value;
      public string strval = "";   // строковое значение (DIMM-детали из SPD)
    }

    private static List<SensorRow> Collect(Computer computer) {
      List<SensorRow> rows = new List<SensorRow>();
      CollectHardware(computer.Hardware, rows);

      // Температура памяти из SPD-хабов (только если модуль активен —
      // Ring0 поднят; значения NaN = датчика нет → не пишем, Python
      // покажет «—»). hwtype RAM: у OWM «RAM» — системная память.
      try {
        if (MemoryModule.Active) {
          foreach (DimmTemp d in MemoryModule.Dims) {
            if (!float.IsNaN(d.Temperature))
              rows.Add(new SensorRow {
                hw = "Memory",
                hwtype = "RAM",
                name = d.Name,
                type = "Temperature",
                value = d.Temperature
              });
            // Детали из SPD (строковые, best-effort): номер, скорость, вендор.
            // hwtype "DRAM" — отдельный тип, Python читает по имени.
            if (!string.IsNullOrEmpty(d.PartNumber))
              rows.Add(new SensorRow {
                hw = "Memory", hwtype = "DRAM",
                name = "DIMM #" + d.Index + " PartNumber",
                type = "String", value = 0, strval = d.PartNumber
              });
            if (d.Speed > 0)
              rows.Add(new SensorRow {
                hw = "Memory", hwtype = "DRAM",
                name = "DIMM #" + d.Index + " Speed",
                type = "Clock", value = d.Speed
              });
            if (!string.IsNullOrEmpty(d.DramVendor))
              rows.Add(new SensorRow {
                hw = "Memory", hwtype = "DRAM",
                name = "DIMM #" + d.Index + " Vendor",
                type = "String", value = 0, strval = d.DramVendor
              });
          }
        }
      } catch {
        // best-effort
      }
      return rows;
    }

    private static void CollectHardware(IHardware[] hardware, List<SensorRow> outList) {
      if (hardware == null)
        return;
      foreach (IHardware h in hardware) {
        foreach (ISensor s in h.Sensors) {
          if (s.Value == null)
            continue;
          outList.Add(new SensorRow {
            hw = h.Name,
            hwtype = h.HardwareType.ToString(),
            name = s.Name,
            type = s.SensorType.ToString(),
            value = s.Value.Value
          });
        }
        CollectHardware(h.SubHardware, outList);
      }
    }

    // ── запись JSON (атомарно: temp-файл + переименование) ──

    // Путь к JSON-файлу снимка: аргумент --json (priorитет, elevated-запуск)
    // → env SYSINFO_OWM_JSON → %TEMP%\SysINFO_owm_sensors.json.
    private static string outFileOverride = null;

    private static string OutFile {
      get {
        if (!string.IsNullOrEmpty(outFileOverride))
          return outFileOverride;
        string p = Environment.GetEnvironmentVariable("SYSINFO_OWM_JSON");
        if (string.IsNullOrEmpty(p))
          p = Path.Combine(Path.GetTempPath(), "SysINFO_owm_sensors.json");
        return p;
      }
    }

    private static void WriteSnapshot(List<SensorRow> rows) {
      int pid = 0;
      try { pid = System.Diagnostics.Process.GetCurrentProcess().Id; } catch { }

      long epoch = (long)((DateTime.UtcNow
        - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds);

      StringBuilder sb = new StringBuilder();
      sb.Append("{\"pid\":").Append(pid.ToString(CultureInfo.InvariantCulture));
      sb.Append(",\"ts\":").Append(epoch.ToString(CultureInfo.InvariantCulture));
      sb.Append(",\"sensors\":[");
      for (int i = 0; i < rows.Count; i++) {
        SensorRow r = rows[i];
        if (i > 0)
          sb.Append(",");
        sb.Append("{\"hw\":\"").Append(Esc(r.hw))
          .Append("\",\"hwtype\":\"").Append(Esc(r.hwtype))
          .Append("\",\"name\":\"").Append(Esc(r.name))
          .Append("\",\"type\":\"").Append(Esc(r.type))
          .Append("\",\"value\":").Append(r.value.ToString("0.###",
            CultureInfo.InvariantCulture));
        if (!string.IsNullOrEmpty(r.strval))
          sb.Append(",\"strval\":\"").Append(Esc(r.strval)).Append("\"");
        sb.Append("}");
      }
      sb.Append("]}");

      string tmp = OutFile + ".tmp";
      File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
      try {
        // .NET Framework 4.5: File.Move без overwrite — старый файл снимаем сам.
        if (File.Exists(OutFile))
          File.Delete(OutFile);
        File.Move(tmp, OutFile);
      } catch {
        try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
      }
    }

    private static string Esc(string s) {
      if (string.IsNullOrEmpty(s))
        return "";
      StringBuilder sb = new StringBuilder(s.Length);
      foreach (char c in s) {
        switch (c) {
          case '"': sb.Append("\\\""); break;
          case '\\': sb.Append("\\\\"); break;
          case '\n': sb.Append("\\n"); break;
          case '\r': sb.Append("\\r"); break;
          case '\t': sb.Append("\\t"); break;
          default:
            if (c < 0x20)
              sb.Append("\\u").Append(((int)c).ToString("x4"));
            else
              sb.Append(c);
            break;
        }
      }
      return sb.ToString();
    }

    /// <summary>Обновляет все сенсоры (аналог UpdateVisitor из GUI OWM).</summary>
    private sealed class Updater : IVisitor {
      public void VisitComputer(IComputer computer) {
        computer.Traverse(this);
      }

      public void VisitHardware(IHardware hardware) {
        hardware.Update();
        foreach (IHardware sub in hardware.SubHardware)
          sub.Accept(this);
      }

      public void VisitSensor(ISensor sensor) { }
      public void VisitParameter(IParameter parameter) { }
    }
  }
}
