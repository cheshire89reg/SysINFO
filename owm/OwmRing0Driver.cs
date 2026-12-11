/*
  OwmRing0Driver — реализация IDriver (RAMSPDToolkit) поверх Ring0 из OWM.

  Зачем: библиотека RAMSPDToolkit 1.2.2 (lib/RAMSPDToolkit.dll, MPL 2.0)
  читает SPD5-хабы (температура DDR5, SPD-EEPROM) по SMBus. В качестве
  IDriver подключается этот адаптер: тот же самый драйвер (WinRing0),
  который уже использует остальной агент (OWM-Lib), — без второй чужой
  DLL и без установки чего-либо.

  Ограничения Ring0 из OWM, которые обходит адаптер:
   * IO-порты — только байтовые обращения; word/dword синтезируются из
     байтовых (SMBus и так ходит байтами, остальное — для полноты IDriver);
   * PCI-конфигурация — только dword-выровненные регистры; byte/word
     чтения синтезируются сдвигом из dword, запись — read-modify-write
     целого dword;
   * поиска устройства по ID/классу у драйвера нет — перебирается PCI-шина 0
     (устройства 0..31, функции 0..7; SMBus-контроллеры живут на шине 0).

  Все обращения «тихие»: исключений не бросают, без загруженного драйвера
  возвращают нули/false — библиотека сама это обрабатывает (модуль памяти
  в агенте при этом просто не включается, см. MemoryModule.cs).
*/

using System;
using OpenHardwareMonitor.Hardware;
using RAMSPDToolkit.Windows.Driver;

namespace OwmAgent {
  public sealed class OwmRing0Driver : IDriver {

    public bool IsOpen {
      get { return Ring0.IsOpen; }
    }

    public bool Load() {
      // Драйвер загружает сам агент (Computer.Open() -> Ring0.Open()).
      // «Load» лишь сообщает, доступен ли он уже.
      return Ring0.IsOpen;
    }

    public void Unload() {
      // Драйвер принадлежит агенту целиком (его же используют CPU/SuperIO
      // группы), SPD-модуль его не выгружает.
    }

    // ── IO-порты ────────────────────────────────────────────

    public byte ReadIoPortByte(ushort port) {
      return Ring0.ReadIoPort((uint)port);
    }

    public ushort ReadIoPortWord(ushort port) {
      ushort p1 = (ushort)(port + 1);
      return (ushort)(Ring0.ReadIoPort((uint)port) |
        ((ushort)Ring0.ReadIoPort((uint)p1) << 8));
    }

    public uint ReadIoPortDword(ushort port) {
      return (uint)Ring0.ReadIoPort((uint)port) |
        ((uint)Ring0.ReadIoPort((uint)(port + 1)) << 8) |
        ((uint)Ring0.ReadIoPort((uint)(port + 2)) << 16) |
        ((uint)Ring0.ReadIoPort((uint)(port + 3)) << 24);
    }

    public bool ReadIoPortByteEx(ushort port, ref byte value) {
      if (!Ring0.IsOpen)
        return false;
      value = Ring0.ReadIoPort((uint)port);
      return true;
    }

    public bool ReadIoPortWordEx(ushort port, ref ushort value) {
      if (!Ring0.IsOpen)
        return false;
      value = ReadIoPortWord(port);
      return true;
    }

    public bool ReadIoPortDwordEx(ushort port, ref uint value) {
      if (!Ring0.IsOpen)
        return false;
      value = ReadIoPortDword(port);
      return true;
    }

    public void WriteIoPortByte(ushort port, byte value) {
      if (Ring0.IsOpen)
        Ring0.WriteIoPort((uint)port, value);
    }

    public void WriteIoPortWord(ushort port, ushort value) {
      if (!Ring0.IsOpen)
        return;
      Ring0.WriteIoPort((uint)port, (byte)(value & 0xFF));
      Ring0.WriteIoPort((uint)(port + 1), (byte)((value >> 8) & 0xFF));
    }

    public void WriteIoPortDword(ushort port, uint value) {
      if (!Ring0.IsOpen)
        return;
      Ring0.WriteIoPort((uint)port, (byte)(value & 0xFF));
      Ring0.WriteIoPort((uint)(port + 1), (byte)((value >> 8) & 0xFF));
      Ring0.WriteIoPort((uint)(port + 2), (byte)((value >> 16) & 0xFF));
      Ring0.WriteIoPort((uint)(port + 3), (byte)((value >> 24) & 0xFF));
    }

    public bool WriteIoPortByteEx(ushort port, byte value) {
      if (!Ring0.IsOpen)
        return false;
      Ring0.WriteIoPort((uint)port, value);
      return true;
    }

    public bool WriteIoPortWordEx(ushort port, ushort value) {
      if (!Ring0.IsOpen)
        return false;
      WriteIoPortWord(port, value);
      return true;
    }

    public bool WriteIoPortDwordEx(ushort port, uint value) {
      if (!Ring0.IsOpen)
        return false;
      WriteIoPortDword(port, value);
      return true;
    }

    // ── PCI-конфигурация ────────────────────────────────────

    public uint FindPciDeviceById(ushort vendorId, ushort deviceId, byte index) {
      for (byte dev = 0; dev < 32; dev++) {
        byte func = 0;
        while (func < 8) {
          uint addr = Ring0.GetPciAddress(0, dev, func);
          uint id = 0;
          if (Ring0.ReadPciConfig(addr, 0, out id)) {
            ushort ven = (ushort)(id & 0xFFFF);
            ushort devId = (ushort)((id >> 16) & 0xFFFF);
            if (ven != 0xFFFF && ven != 0x0000 &&
                ven == vendorId &&
                (deviceId == 0xFFFF || devId == deviceId)) {
              if (index == 0)
                return addr;
              index--;
            }
          }
          func++;
          // Одномарочное устройство: функция 0 не сообщает о мульти-функции
          if (func == 1 && !(Ring0.ReadPciConfig(addr, 0x30, out id) &&
            ((id >> 16) & 0xFF) != 0x80))
            break;
        }
      }
      return InvalidPciAddress;
    }

    public uint FindPciDeviceByClass(byte baseClass, byte subClass,
        byte programIf, byte index) {
      for (byte dev = 0; dev < 32; dev++) {
        byte func = 0;
        while (func < 8) {
          uint addr = Ring0.GetPciAddress(0, dev, func);
          uint id = 0;
          uint cls = 0;
          if (Ring0.ReadPciConfig(addr, 0, out id) &&
              Ring0.ReadPciConfig(addr, 0x08, out cls)) {
            ushort ven = (ushort)(id & 0xFFFF);
            if (ven != 0xFFFF && ven != 0x0000 &&
                (baseClass == 0xFF || (cls >> 8) == baseClass) &&
                (subClass == 0xFF || ((cls >> 4) & 0x0F) == subClass) &&
                (programIf == 0xFF || (cls & 0x0F) == programIf)) {
              if (index == 0)
                return addr;
              index--;
            }
          }
          func++;
          if (func == 1 && !(Ring0.ReadPciConfig(addr, 0x30, out id) &&
            ((id >> 16) & 0xFF) != 0x80))
            break;
        }
      }
      return InvalidPciAddress;
    }

    public byte ReadPciConfigByte(uint pciAddress, byte regAddress) {
      uint value = 0;
      if (!ReadDword(pciAddress, regAddress, out value))
        return 0;
      int shift = (regAddress & 3) << 3;
      return (byte)((value >> shift) & 0xFF);
    }

    public ushort ReadPciConfigWord(uint pciAddress, byte regAddress) {
      uint value = 0;
      if (!ReadDword(pciAddress, regAddress, out value))
        return 0;
      int shift = (regAddress & 3) << 3;
      return (ushort)((value >> shift) & 0xFFFF);
    }

    public uint ReadPciConfigDword(uint pciAddress, byte regAddress) {
      uint value = 0;
      ReadDword(pciAddress, regAddress, out value);
      return value;
    }

    public bool ReadPciConfigByteEx(uint pciAddress, uint regAddress,
        ref byte value) {
      uint dword = 0;
      if (!ReadDword(pciAddress, (byte)regAddress, out dword))
        return false;
      int shift = ((int)(regAddress & 3)) << 3;
      value = (byte)((dword >> shift) & 0xFF);
      return true;
    }

    public bool ReadPciConfigWordEx(uint pciAddress, uint regAddress,
        ref ushort value) {
      uint dword = 0;
      if (!ReadDword(pciAddress, (byte)regAddress, out dword))
        return false;
      int shift = ((int)(regAddress & 3)) << 3;
      value = (ushort)((dword >> shift) & 0xFFFF);
      return true;
    }

    public bool ReadPciConfigDwordEx(uint pciAddress, uint regAddress,
        ref uint value) {
      return ReadDword(pciAddress, (byte)regAddress, out value);
    }

    public void WritePciConfigByte(uint pciAddress, byte regAddress,
        byte value) {
      RmwByte(pciAddress, regAddress, value);
    }

    public void WritePciConfigWord(uint pciAddress, byte regAddress,
        ushort value) {
      RmwWord(pciAddress, regAddress, value);
    }

    public void WritePciConfigDword(uint pciAddress, byte regAddress,
        uint value) {
      if (Ring0.IsOpen)
        Ring0.WritePciConfig(pciAddress, (uint)regAddress & ~3u, value);
    }

    public bool WritePciConfigByteEx(uint pciAddress, uint regAddress,
        byte value) {
      return RmwByte(pciAddress, (byte)regAddress, value);
    }

    public bool WritePciConfigWordEx(uint pciAddress, uint regAddress,
        ushort value) {
      return RmwWord(pciAddress, (byte)regAddress, value);
    }

    public bool WritePciConfigDwordEx(uint pciAddress, uint regAddress,
        uint value) {
      if (!Ring0.IsOpen)
        return false;
      return Ring0.WritePciConfig(pciAddress, regAddress & ~3u, value);
    }

    // ── служебное ───────────────────────────────────────────

    // Чтение dword из dword-выровненного регистра, содержащего regAddress.
    private static bool ReadDword(uint pciAddress, byte regAddress,
        out uint value) {
      uint aligned = (uint)regAddress & ~3u;
      value = 0;
      return Ring0.ReadPciConfig(pciAddress, aligned, out value);
    }

    private static bool RmwByte(uint pciAddress, byte regAddress, byte value) {
      uint dword = 0;
      uint aligned = (uint)regAddress & ~3u;
      if (!Ring0.ReadPciConfig(pciAddress, aligned, out dword))
        return false;
      int shift = ((int)(regAddress & 3)) << 3;
      dword &= ~(0xFFu << shift);
      dword |= (uint)(value & 0xFF) << shift;
      return Ring0.WritePciConfig(pciAddress, aligned, dword);
    }

    private static bool RmwWord(uint pciAddress, byte regAddress,
        ushort value) {
      uint dword = 0;
      uint aligned = (uint)regAddress & ~3u;
      if (!Ring0.ReadPciConfig(pciAddress, aligned, out dword))
        return false;
      int shift = ((int)(regAddress & 3)) << 3;
      dword &= ~(0xFFFFu << shift);
      dword |= (uint)(value & 0xFFFF) << shift;
      return Ring0.WritePciConfig(pciAddress, aligned, dword);
    }

    private const uint InvalidPciAddress = 0xFFFFFFFF;
  }
}
