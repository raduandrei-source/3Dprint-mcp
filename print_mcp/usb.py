"""Copying print files to a USB stick (Windows), with verification.

H2D: one USB 2.0+ stick, FAT32 or exFAT, no hub; the .gcode.3mf file goes in the root
and is started from the printer's file menu.
Zortrax M300: SD card with the .zcode file exported from Z-SUITE.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import shutil
import string
import subprocess
import time
import zipfile
from pathlib import Path

DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
GOOD_FILESYSTEMS = {"FAT32", "EXFAT"}


def _info(letter: str) -> dict | None:
    root = f"{letter}:\\"
    k32 = ctypes.windll.kernel32
    kind = k32.GetDriveTypeW(root)
    if kind not in (DRIVE_REMOVABLE, DRIVE_FIXED):
        return None
    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ser = ctypes.c_ulong()
    maxlen = ctypes.c_ulong()
    flags = ctypes.c_ulong()
    if not k32.GetVolumeInformationW(root, label, 261, ctypes.byref(ser), ctypes.byref(maxlen),
                                     ctypes.byref(flags), fs, 261):
        return None
    try:
        u = shutil.disk_usage(root)
    except OSError:
        return None
    return {"drive": f"{letter}:", "label": label.value, "filesystem": fs.value,
            "removable": kind == DRIVE_REMOVABLE, "total_gb": round(u.total / 1e9, 1),
            "free_gb": round(u.free / 1e9, 2), "free_bytes": u.free}


def _usb_bus_letters() -> set[str]:
    """Drive letters on the USB bus (also catches sticks reported as fixed drives)."""
    cmd = ("Get-Disk | Where-Object BusType -eq 'USB' | Get-Partition | "
           "Where-Object DriveLetter | ForEach-Object { $_.DriveLetter }")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                           capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {x.strip().upper() for x in p.stdout.split() if len(x.strip()) == 1}
    except Exception:
        return set()


def drives() -> list[dict]:
    usb = _usb_bus_letters()
    out = []
    for letter in string.ascii_uppercase:
        if letter in "AB":
            continue
        i = _info(letter)
        if i is None:
            continue
        if i["removable"] or letter in usb:
            i["good_for_h2d"] = i["filesystem"].upper() in GOOD_FILESYSTEMS
            out.append(i)
    return out


def pick(drive: str | None) -> dict:
    found = drives()
    if drive:
        d = drive.strip().rstrip("\\/").upper()
        if len(d) == 1:
            d += ":"
        match = next((s for s in found if s["drive"] == d), None)
        if match is None:
            raise ValueError(f"{d} is not a connected USB stick. Found: {[s['drive'] for s in found] or 'none'}")
        return match
    if not found:
        raise ValueError("No USB stick is connected.")
    if len(found) > 1:
        raise ValueError("There are several sticks; say which one: "
                         + ", ".join(f"{s['drive']} ({s['label'] or 'no label'})" for s in found))
    return found[0]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path: Path) -> dict:
    """What kind of print file it is; refuses an unsliced 3MF."""
    n = path.name.lower()
    if n.endswith(".3mf"):
        with zipfile.ZipFile(path) as z:
            plates = sorted(x for x in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", x))
            if not plates:
                raise ValueError(f"{path.name} is not sliced (it has no Metadata/plate_N.gcode). "
                                 "Slice it first with slice.")
            bad = z.testzip()
            if bad:
                raise ValueError(f"The archive {path.name} is damaged at {bad}.")
        return {"type": "Bambu .gcode.3mf",
                "plates": [int(re.search(r"(\d+)", p.split('/')[-1]).group(1)) for p in plates]}
    if n.endswith(".zcode"):
        return {"type": "Zortrax .zcode"}
    if n.endswith(".gcode"):
        return {"type": "plain G-code"}
    raise ValueError("Only print files are copied: .gcode.3mf (Bambu), .zcode (Zortrax) or .gcode.")


def copy_to(path: Path, dest_folder: Path, *, overwrite: bool = False, free: int | None = None) -> dict:
    """Copies under a temporary name, flushes to disk, renames and compares SHA-256."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    info = check_file(path)
    size = path.stat().st_size
    if free is not None and size + 1_000_000 > free:
        raise ValueError(f"Not enough space on the stick: {size / 1e6:.1f} MB needed, {free / 1e6:.1f} MB free.")
    dest = dest_folder / path.name
    if dest.exists() and not overwrite:
        raise FileExistsError(f"The stick already has {dest.name} ({dest.stat().st_size / 1e6:.1f} MB, "
                              f"modified {time.strftime('%Y-%m-%d %H:%M', time.localtime(dest.stat().st_mtime))}). "
                              "Repeat with overwrite=True to replace it.")
    tmp = dest_folder / (path.name + ".partial")
    src_sha = _sha256(path)
    t0 = time.time()
    with path.open("rb") as fi, tmp.open("wb") as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
        fo.flush()
        os.fsync(fo.fileno())
    os.replace(tmp, dest)
    duration = time.time() - t0
    if _sha256(dest) != src_sha:
        raise IOError(f"The copy on the stick differs from the original (SHA-256). The stick may be faulty; "
                      f"do not use it for {path.name}.")
    if info["type"].startswith("Bambu"):
        check_file(dest)
    return {"copied": str(dest), "file": info, "mb": round(size / 1e6, 2),
            "seconds": round(duration, 1), "mb_per_second": round(size / 1e6 / max(duration, 1e-3), 1),
            "sha256_verified": True}


_VETO = {
    1: "a legacy device", 2: "a pending close", 3: "a Windows application",
    4: "a Windows service", 5: "an open file", 6: "the stick's volume (a file or folder on it is open)",
    7: "the driver", 8: "an illegal request", 9: "power management", 10: "a device that cannot be disabled",
    11: "a legacy driver", 12: "insufficient rights",
}


def _cm_eject(drive: str) -> tuple[bool, str]:
    """CM_Request_Device_EjectW on the stick's disk and then on its parent (like “Safely Remove
    Hardware”). Returns (succeeded, reason for refusal)."""
    from ctypes import wintypes as W

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    sa = ctypes.WinDLL("setupapi", use_last_error=True)
    cm = ctypes.WinDLL("cfgmgr32")

    class GUID(ctypes.Structure):
        _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", ctypes.c_ubyte * 8)]

    class SDN(ctypes.Structure):
        _fields_ = [("type", W.DWORD), ("nr", W.DWORD), ("part", W.DWORD)]

    class IFD(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("g", GUID), ("flags", W.DWORD), ("r", ctypes.c_void_p)]

    class DID(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("g", GUID), ("inst", W.DWORD), ("r", ctypes.c_void_p)]

    k32.CreateFileW.restype = W.HANDLE
    k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k32.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, W.DWORD,
                                    ctypes.POINTER(W.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [W.HANDLE]
    sa.SetupDiGetClassDevsW.restype = W.HANDLE
    sa.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, W.LPCWSTR, W.HWND, W.DWORD]
    sa.SetupDiEnumDeviceInterfaces.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
    sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, W.DWORD,
                                                    ctypes.POINTER(W.DWORD), ctypes.c_void_p]
    sa.SetupDiDestroyDeviceInfoList.argtypes = [W.HANDLE]
    cm.CM_Get_Parent.argtypes = [ctypes.POINTER(W.DWORD), W.DWORD, W.ULONG]
    cm.CM_Request_Device_EjectW.argtypes = [W.DWORD, ctypes.POINTER(ctypes.c_int), W.LPWSTR, W.ULONG, W.ULONG]
    disk_guid = GUID(0x53F56307, 0xB6BF, 0x11D0, (ctypes.c_ubyte * 8)(0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E, 0xFB, 0x8B))

    def disk_number(path: str) -> int:
        h = k32.CreateFileW(path, 0, 3, None, 3, 0, None)
        if h in (None, W.HANDLE(-1).value):
            raise OSError(ctypes.get_last_error(), path)
        try:
            d, n = SDN(), W.DWORD()
            if not k32.DeviceIoControl(h, 0x2D1080, None, 0, ctypes.byref(d), ctypes.sizeof(d), ctypes.byref(n), None):
                raise OSError(ctypes.get_last_error(), path)
            return d.nr
        finally:
            k32.CloseHandle(h)

    nr = disk_number("\\\\.\\" + drive)
    hs = sa.SetupDiGetClassDevsW(ctypes.byref(disk_guid), None, None, 0x12)
    inst = None
    try:
        i = 0
        while inst is None:
            ifd = IFD()
            ifd.cb = ctypes.sizeof(IFD)
            if not sa.SetupDiEnumDeviceInterfaces(hs, None, ctypes.byref(disk_guid), i, ctypes.byref(ifd)):
                break
            i += 1
            need = W.DWORD()
            sa.SetupDiGetDeviceInterfaceDetailW(hs, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            ctypes.cast(buf, ctypes.POINTER(W.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            did = DID()
            did.cb = ctypes.sizeof(DID)
            if not sa.SetupDiGetDeviceInterfaceDetailW(hs, ctypes.byref(ifd), buf, need, None, ctypes.byref(did)):
                continue
            try:
                if disk_number(ctypes.wstring_at(ctypes.addressof(buf) + 4)) == nr:
                    inst = did.inst
            except OSError:
                pass
    finally:
        sa.SetupDiDestroyDeviceInfoList(hs)
    if inst is None:
        return False, "the stick's disk is not among the devices"
    reason = ""
    parent = W.DWORD()
    targets = [inst]
    if cm.CM_Get_Parent(ctypes.byref(parent), inst, 0) == 0:
        targets.append(parent.value)
    for t in targets:
        vt, name = ctypes.c_int(), ctypes.create_unicode_buffer(260)
        r = cm.CM_Request_Device_EjectW(t, ctypes.byref(vt), name, 260, 0)
        if r == 0 and vt.value == 0:
            return True, ""
        reason = f"Windows refuses: the stick is held by {_VETO.get(vt.value, f'code {vt.value}')}"
    return False, reason


def eject(drive: str) -> tuple[bool, str]:
    """Safe removal; (True, "") if the drive is gone, otherwise (False, the reason)."""
    d = drive.rstrip("\\/").upper()
    try:
        ok, reason = _cm_eject(d)
    except OSError as e:
        ok, reason = False, f"Windows error: {e}"
    for _ in range(10):
        if not os.path.exists(d + "\\"):
            return True, ""
        time.sleep(0.5)
    return False, reason or "the drive is still visible"
