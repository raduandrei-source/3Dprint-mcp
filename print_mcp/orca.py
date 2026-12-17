"""Felierea cu OrcaSlicer din linia de comandă și citirea rezultatelor.

OrcaSlicer 2.5 ține profilurile de sistem în pachete .opc (format binar propriu).
Linia de comandă primește un fișier JSON care numește profilul de sistem
("from": "system") și aplică peste el cheile pe care le adăugăm noi.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from .profile import Profile, incarca as incarca_profile

ORCA_IMPLICIT = Path(r"C:\Program Files\OrcaSlicer\orca-slicer.exe")

# g/cm³ – OrcaSlicer din linia de comandă lasă densitatea 0, deci gramele le calculăm noi
DENSITATI = {
    "PLA": 1.24, "PLA-CF": 1.22, "PETG": 1.27, "PETG-CF": 1.25, "PET-CF": 1.29,
    "ABS": 1.04, "ABS-GF": 1.08, "ASA": 1.07, "ASA-CF": 1.10, "TPU": 1.21,
    "PC": 1.20, "PA": 1.14, "PA-CF": 1.16, "PAHT-CF": 1.16, "PVA": 1.23,
    "BVOH": 1.14, "HIPS": 1.04, "PPS-CF": 1.30, "SUPPORT": 1.24,
}


def exe(cale: str | None = None) -> Path:
    p = Path(cale) if cale else ORCA_IMPLICIT
    if not p.exists():
        raise FileNotFoundError(f"Nu găsesc OrcaSlicer la {p}")
    return p


PROFILE_IMPLICIT = Path(__file__).resolve().parent.parent / "profile" / "_sursa" / "resources" / "profiles" / "BBL"


def profile(radacina: str | Path | None = None) -> Profile:
    return incarca_profile(str(radacina or PROFILE_IMPLICIT))


def _valoare(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return str(v)
    return v


def _json_preset(P: Profile, tip: str, nume: str, setari: dict | None) -> dict:
    d = P.complet(tip, nume)
    for k, v in (setari or {}).items():
        vechi = d.get(k)
        v = _valoare(v)
        # cheile pe extruder sunt liste: o valoare simplă se pune pe toate pozițiile
        if isinstance(vechi, list) and not isinstance(v, list):
            v = [v] * len(vechi)
        d[k] = v
    return d


def citeste_gcode(text: str) -> dict:
    """Citește antetul și configurația de la finalul G-code-ului Bambu/Orca."""
    r: dict = {}
    m = re.search(r"total estimated time: ([^\n;]+)", text)
    if m:
        r["timp_estimat"] = m.group(1).strip()
        r["timp_secunde"] = _secunde(r["timp_estimat"])
    m = re.search(r"; total layer number: (\d+)", text)
    if m:
        r["straturi"] = int(m.group(1))
    m = re.search(r"; filament used \[mm\] = ([\d., ]+)", text)
    if m:
        r["filament_mm"] = [float(x) for x in m.group(1).replace(" ", "").split(",") if x]
    m = re.search(r"; filament used \[cm3\] = ([\d., ]+)", text)
    if m:
        r["filament_cm3"] = [float(x) for x in m.group(1).replace(" ", "").split(",") if x]
    cfg = {}
    for k in ("printer_settings_id", "print_settings_id", "filament_settings_id", "layer_height", "wall_loops", "sparse_infill_density", "sparse_infill_pattern",
              "enable_support", "support_type", "support_threshold_angle", "outer_wall_speed",
              "inner_wall_speed", "sparse_infill_speed", "filament_type", "nozzle_diameter",
              "ironing_type", "seam_position", "wall_generator", "top_shell_layers",
              "bottom_shell_layers", "adaptive_layer_height", "curr_bed_type",
              "prime_tower_enable", "enable_prime_tower", "nozzle_temperature", "hot_plate_temp",
              "textured_plate_temp", "filament_density"):
        m = re.search(rf"^; {k} = (.*)$", text, re.M)
        if m:
            cfg[k] = m.group(1).strip()
    r["setari"] = cfg
    tipuri = [t.strip() for t in re.split(r"[;,]", cfg.get("filament_type", "")) if t.strip()]
    dens = []
    for x in re.split(r"[;,]", cfg.get("filament_density", "")):
        try:
            dens.append(float(x))
        except ValueError:
            pass
    if "filament_cm3" in r:
        grame = []
        for i, v in enumerate(r["filament_cm3"]):
            t = tipuri[i] if i < len(tipuri) else (tipuri[0] if tipuri else "PLA")
            ro = dens[i] if i < len(dens) and dens[i] > 0 else DENSITATI.get(t.upper(), 1.24)
            grame.append(round(v * ro, 1))
        r["filament_grame"] = grame
        r["filament_grame_total"] = round(sum(grame), 1)
    return r


def _secunde(s: str) -> int:
    tot = 0
    for n, u in re.findall(r"(\d+)\s*([dhms])", s):
        tot += int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
    return tot


def citeste_3mf(cale: Path) -> dict:
    r: dict = {"fisier": str(cale)}
    with zipfile.ZipFile(cale) as z:
        nume = z.namelist()
        placi = sorted(n for n in nume if re.fullmatch(r"Metadata/plate_\d+\.gcode", n))
        r["placi"] = []
        for p in placi:
            info = citeste_gcode(z.read(p).decode("utf-8", "replace"))
            info["placa"] = int(re.search(r"(\d+)", p.split("/")[-1]).group(1))
            r["placi"].append(info)
        if "Metadata/slice_info.config" in nume:
            si = z.read("Metadata/slice_info.config").decode("utf-8", "replace")
            r["in_afara_placii"] = 'key="outside" value="true"' in si
            r["suport_folosit"] = 'key="support_used" value="true"' in si
        r["rotatii"] = _rotatii(z)
    return r


def _rotatii(z: zipfile.ZipFile) -> list[list[list[float]]]:
    """Rotațiile (3x3, vectori coloană) aplicate de OrcaSlicer obiectelor."""
    try:
        t = z.read("3D/3dmodel.model").decode("utf-8", "replace")
    except KeyError:
        return []
    out = []
    for m in re.finditer(r'<component [^>]*transform="([^"]+)"', t):
        v = [float(x) for x in m.group(1).split()]
        if len(v) == 12:
            M = np.array(v[:9]).reshape(3, 3).T   # 3MF: vector-linie înmulțit la dreapta
            out.append(M.tolist())
    return out


def _ruleaza(modele, *, imprimanta: str, proces: str, filamente: list[str], setari_proces, setari_imprimanta,
             setari_filament, orienteaza: bool, aranjeaza: bool, feliaza: bool, folder: Path, out3mf: str,
             orca_cale, placa, profile_cale, timeout: int) -> tuple[Path, float, float, dict]:
    """Rulează linia de comandă OrcaSlicer și scrie folder/out3mf. Întoarce și cheile schimbate
    față de profilurile de sistem, pe tip de profil."""
    orca = exe(orca_cale)
    P = profile(profile_cale)
    folder.mkdir(parents=True, exist_ok=True)
    sp = dict(setari_proces or {})
    if placa and "curr_bed_type" not in sp:
        sp["curr_bed_type"] = placa
    schimbate = {"process": _diferite(P, "process", proces, sp),
                 "machine": _diferite(P, "machine", imprimanta, setari_imprimanta),
                 "filament": [_diferite(P, "filament", f, setari_filament) for f in filamente]}
    with tempfile.TemporaryDirectory(prefix="orca_mcp_") as tmp:
        tmp = Path(tmp)
        fm = tmp / "imprimanta.json"
        fp = tmp / "proces.json"
        fm.write_text(json.dumps(_json_preset(P, "machine", imprimanta, setari_imprimanta)), encoding="utf-8")
        fp.write_text(json.dumps(_json_preset(P, "process", proces, sp)), encoding="utf-8")
        ff = []
        for i, f in enumerate(filamente):
            c = tmp / f"filament_{i + 1}.json"
            c.write_text(json.dumps(_json_preset(P, "filament", f, setari_filament)), encoding="utf-8")
            ff.append(str(c))
        args = [str(orca), "--load-settings", f"{fm};{fp}", "--load-filaments", ";".join(ff)]
        if orienteaza:
            args += ["--orient", "1"]
        if aranjeaza:
            args += ["--arrange", "1"]
        if feliaza:
            args += ["--slice", "0"]
        args += ["--outputdir", str(folder), "--export-3mf", out3mf]
        args += [str(Path(m)) for m in modele]
        t0 = time.time()
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        durata = round(time.time() - t0, 1)
    rez = folder / out3mf
    if p.returncode != 0 or not rez.exists() or rez.stat().st_mtime < t0 - 1:
        mesaj = (p.stderr or p.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError(f"OrcaSlicer a ieșit cu codul {p.returncode}: " + " | ".join(mesaj))
    return rez, t0, durata, schimbate


def _diferite(P: Profile, tip: str, nume: str, setari: dict | None) -> list[str]:
    """Cheile din „setari” care schimbă valoarea profilului de sistem."""
    baza = P.complet(tip, nume)
    noua = _json_preset(P, tip, nume, setari)
    return sorted(k for k in (setari or {}) if baza.get(k) != noua.get(k))


def _leaga_de_sistem(cale: Path, proces: str, filamente: list[str], imprimanta: str, schimbate: dict) -> None:
    """Scrie în proiect profilurile de sistem din care vin setările și cheile schimbate, ca
    OrcaSlicer să deschidă proiectul pe profilurile Bambu, cu modificările marcate (nu ca profile noi)."""
    with zipfile.ZipFile(cale) as z:
        intrari = [(i, z.read(i.filename)) for i in z.infolist()]
    nou = []
    for info, date in intrari:
        if info.filename == "Metadata/project_settings.config":
            d = json.loads(date.decode("utf-8"))
            d["inherits_group"] = [proces, *filamente, imprimanta]
            d["different_settings_to_system"] = [";".join(schimbate["process"]),
                                                 *[";".join(x) for x in schimbate["filament"]],
                                                 ";".join(schimbate["machine"])]
            date = json.dumps(d, ensure_ascii=False, indent=4).encode("utf-8")
        nou.append((info, date))
    tmp = cale.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for info, date in nou:
            z.writestr(info, date)
    tmp.replace(cale)


def proiect(modele: list[str | Path], *, imprimanta: str, proces: str, filamente: list[str],
            setari_proces: dict | None = None, setari_imprimanta: dict | None = None,
            setari_filament: dict | None = None, orienteaza: bool = False, aranjeaza: bool = True,
            folder: Path, nume: str = "proiect", orca_cale: str | None = None,
            placa: str | None = None, profile_cale: str | None = None, timeout: int = 300) -> dict:
    """Proiect OrcaSlicer nefeliat (.3mf): modelele așezate pe placă și toate setările, de deschis în
    fereastra OrcaSlicer."""
    rez, _, durata, schimbate = _ruleaza(
        modele, imprimanta=imprimanta, proces=proces, filamente=filamente, setari_proces=setari_proces,
        setari_imprimanta=setari_imprimanta, setari_filament=setari_filament, orienteaza=orienteaza,
        aranjeaza=aranjeaza, feliaza=False, folder=folder, out3mf=f"{nume}.3mf", orca_cale=orca_cale,
        placa=placa, profile_cale=profile_cale, timeout=timeout)
    _leaga_de_sistem(rez, proces, filamente, imprimanta, schimbate)
    return {"fisier": str(rez), "durata_s": durata,
            "profiluri": {"imprimanta": imprimanta, "proces": proces, "filamente": filamente},
            "setari_schimbate": schimbate}


def deschide(cale: str | Path, orca_cale: str | None = None) -> None:
    """Deschide un fișier în fereastra OrcaSlicer, fără să aștepte închiderea ei."""
    fl = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(exe(orca_cale)), str(cale)], creationflags=fl, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def feliaza(modele: list[str | Path], *, imprimanta: str, proces: str, filamente: list[str],
            setari_proces: dict | None = None, setari_imprimanta: dict | None = None,
            setari_filament: dict | None = None, orienteaza: bool = False, aranjeaza: bool = True,
            folder: Path, nume: str = "rezultat", orca_cale: str | None = None,
            placa: str | None = None, profile_cale: str | None = None,
            timeout: int = 900) -> dict:
    rez, t0, durata, _ = _ruleaza(
        modele, imprimanta=imprimanta, proces=proces, filamente=filamente, setari_proces=setari_proces,
        setari_imprimanta=setari_imprimanta, setari_filament=setari_filament, orienteaza=orienteaza,
        aranjeaza=aranjeaza, feliaza=True, folder=folder, out3mf=f"{nume}.gcode.3mf", orca_cale=orca_cale,
        placa=placa, profile_cale=profile_cale, timeout=timeout)
    # OrcaSlicer scrie și plate_N.gcode separat în folder: nu ne trebuie, e în 3mf
    for g in folder.glob("plate_*.gcode"):
        try:
            if g.stat().st_mtime >= t0 - 1:
                g.unlink()
        except OSError:
            pass
    r = citeste_3mf(rez)
    r["durata_feliere_s"] = durata
    r["profiluri"] = {"imprimanta": imprimanta, "proces": proces, "filamente": filamente}
    return r
