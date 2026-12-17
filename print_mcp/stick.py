"""Copierea fișierelor de imprimare pe un stick USB (Windows), cu verificare.

H2D: stick USB 2.0+, FAT32 sau exFAT, unul singur, fără hub; fișierul .gcode.3mf
se pune în rădăcină și se pornește din meniul de fișiere al imprimantei.
Zortrax M300: card SD cu fișierul .zcode exportat din Z-SUITE.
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
SISTEME_BUNE = {"FAT32", "EXFAT"}


def _info(litera: str) -> dict | None:
    rad = f"{litera}:\\"
    k32 = ctypes.windll.kernel32
    tip = k32.GetDriveTypeW(rad)
    if tip not in (DRIVE_REMOVABLE, DRIVE_FIXED):
        return None
    eticheta = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ser = ctypes.c_ulong()
    maxlen = ctypes.c_ulong()
    flags = ctypes.c_ulong()
    if not k32.GetVolumeInformationW(rad, eticheta, 261, ctypes.byref(ser), ctypes.byref(maxlen),
                                     ctypes.byref(flags), fs, 261):
        return None
    try:
        u = shutil.disk_usage(rad)
    except OSError:
        return None
    return {"unitate": f"{litera}:", "eticheta": eticheta.value, "sistem_fisiere": fs.value,
            "detasabil": tip == DRIVE_REMOVABLE, "total_gb": round(u.total / 1e9, 1),
            "liber_gb": round(u.free / 1e9, 2), "liber_octeti": u.free}


def _magistrala_usb() -> set[str]:
    """Literele unităților aflate pe magistrala USB (prinde și stickurile raportate ca fixe)."""
    cmd = ("Get-Disk | Where-Object BusType -eq 'USB' | Get-Partition | "
           "Where-Object DriveLetter | ForEach-Object { $_.DriveLetter }")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                           capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {x.strip().upper() for x in p.stdout.split() if len(x.strip()) == 1}
    except Exception:
        return set()


def stickuri() -> list[dict]:
    usb = _magistrala_usb()
    out = []
    for lit in string.ascii_uppercase:
        if lit in "AB":
            continue
        i = _info(lit)
        if i is None:
            continue
        if i["detasabil"] or lit in usb:
            i["bun_pentru_h2d"] = i["sistem_fisiere"].upper() in SISTEME_BUNE
            out.append(i)
    return out


def alege(unitate: str | None) -> dict:
    lista = stickuri()
    if unitate:
        u = unitate.strip().rstrip("\\/").upper()
        if len(u) == 1:
            u += ":"
        gasit = next((s for s in lista if s["unitate"] == u), None)
        if gasit is None:
            raise ValueError(f"{u} nu e un stick USB conectat. Găsite: {[s['unitate'] for s in lista] or 'niciunul'}")
        return gasit
    if not lista:
        raise ValueError("Nu găsesc niciun stick USB conectat.")
    if len(lista) > 1:
        raise ValueError("Sunt mai multe stickuri; spune pe care: "
                         + ", ".join(f"{s['unitate']} ({s['eticheta'] or 'fără nume'})" for s in lista))
    return lista[0]


def _sha256(cale: Path) -> str:
    h = hashlib.sha256()
    with cale.open("rb") as f:
        for bucata in iter(lambda: f.read(1 << 20), b""):
            h.update(bucata)
    return h.hexdigest()


def verifica_fisier(cale: Path) -> dict:
    """Ce fel de fișier de imprimare e; refuză un 3MF nefeliat."""
    n = cale.name.lower()
    if n.endswith(".3mf"):
        with zipfile.ZipFile(cale) as z:
            placi = sorted(x for x in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", x))
            if not placi:
                raise ValueError(f"{cale.name} nu e feliat (nu conține Metadata/plate_N.gcode). "
                                 "Feliază-l întâi cu feliaza.")
            bad = z.testzip()
            if bad:
                raise ValueError(f"Arhiva {cale.name} e deteriorată la {bad}.")
        return {"tip": "Bambu .gcode.3mf", "placi": [int(re.search(r"(\d+)", p.split('/')[-1]).group(1)) for p in placi]}
    if n.endswith(".zcode"):
        return {"tip": "Zortrax .zcode"}
    if n.endswith(".gcode"):
        return {"tip": "G-code simplu"}
    raise ValueError("Copiez doar fișiere de imprimare: .gcode.3mf (Bambu), .zcode (Zortrax) sau .gcode.")


def copiaza_in(cale: Path, folder_dest: Path, *, suprascrie: bool = False, liber: int | None = None) -> dict:
    """Copiază cu nume temporar, golește pe disc, redenumește și compară SHA-256."""
    cale = Path(cale)
    if not cale.is_file():
        raise FileNotFoundError(cale)
    info = verifica_fisier(cale)
    marime = cale.stat().st_size
    if liber is not None and marime + 1_000_000 > liber:
        raise ValueError(f"Nu e loc pe stick: trebuie {marime / 1e6:.1f} MB, sunt liberi {liber / 1e6:.1f} MB.")
    dest = folder_dest / cale.name
    if dest.exists() and not suprascrie:
        raise FileExistsError(f"Pe stick există deja {dest.name} ({dest.stat().st_size / 1e6:.1f} MB, "
                              f"modificat {time.strftime('%Y-%m-%d %H:%M', time.localtime(dest.stat().st_mtime))}). "
                              "Repetă cu suprascrie=True dacă vrei să-l înlocuiești.")
    tmp = folder_dest / (cale.name + ".partial")
    sursa_sha = _sha256(cale)
    t0 = time.time()
    with cale.open("rb") as fi, tmp.open("wb") as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
        fo.flush()
        os.fsync(fo.fileno())
    os.replace(tmp, dest)
    durata = time.time() - t0
    dest_sha = _sha256(dest)
    if dest_sha != sursa_sha:
        raise IOError(f"Copia de pe stick diferă de original (SHA-256). Stickul poate fi defect; nu-l folosi pentru {cale.name}.")
    if info["tip"].startswith("Bambu"):
        verifica_fisier(dest)
    return {"copiat": str(dest), "fisier": info, "mb": round(marime / 1e6, 2),
            "secunde": round(durata, 1), "mb_pe_secunda": round(marime / 1e6 / max(durata, 1e-3), 1),
            "verificat_sha256": True}


def scoate(unitate: str) -> bool:
    """Scoatere în siguranță prin Explorer („Eject”); True dacă unitatea a dispărut."""
    u = unitate.rstrip("\\/").upper()
    cmd = f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{u}').InvokeVerb('Eject')"
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                   capture_output=True, text=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(10):
        time.sleep(0.5)
        if not os.path.exists(u + "\\"):
            return True
    return False
