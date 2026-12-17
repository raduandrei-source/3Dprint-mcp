"""Slicing with the OrcaSlicer command line, reading the results, and OrcaSlicer projects.

OrcaSlicer 2.5 keeps its system profiles in .opc bundles (its own binary format).
The command line takes a JSON file that names a system profile ("from": "system")
and applies the keys we add on top of it.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

from .profiles import Profiles, load as load_profiles

DEFAULT_ORCA = Path(r"C:\Program Files\OrcaSlicer\orca-slicer.exe")

# g/cm³ – OrcaSlicer on the command line leaves the density at 0, so we work out the grams ourselves
DENSITIES = {
    "PLA": 1.24, "PLA-CF": 1.22, "PETG": 1.27, "PETG-CF": 1.25, "PET-CF": 1.29,
    "ABS": 1.04, "ABS-GF": 1.08, "ASA": 1.07, "ASA-CF": 1.10, "TPU": 1.21,
    "PC": 1.20, "PA": 1.14, "PA-CF": 1.16, "PAHT-CF": 1.16, "PVA": 1.23,
    "BVOH": 1.14, "HIPS": 1.04, "PPS-CF": 1.30, "SUPPORT": 1.24,
}


def exe(path: str | None = None) -> Path:
    p = Path(path) if path else DEFAULT_ORCA
    if not p.exists():
        raise FileNotFoundError(f"OrcaSlicer not found at {p}")
    return p


DEFAULT_PROFILES = Path(__file__).resolve().parent.parent / "profiles" / "_source" / "resources" / "profiles" / "BBL"


def profiles(root: str | Path | None = None) -> Profiles:
    return load_profiles(str(root or DEFAULT_PROFILES))


def _value(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return str(v)
    return v


def _json_preset(P: Profiles, kind: str, name: str, settings: dict | None) -> dict:
    d = P.complete(kind, name)
    for k, v in (settings or {}).items():
        old = d.get(k)
        v = _value(v)
        # per-extruder keys are lists: a single value goes on every position
        if isinstance(old, list) and not isinstance(v, list):
            v = [v] * len(old)
        d[k] = v
    return d


def read_gcode(text: str) -> dict:
    """Reads the header and the configuration block at the end of a Bambu/Orca G-code."""
    r: dict = {}
    m = re.search(r"total estimated time: ([^\n;]+)", text)
    if m:
        r["estimated_time"] = m.group(1).strip()
        r["time_seconds"] = _seconds(r["estimated_time"])
    m = re.search(r"; total layer number: (\d+)", text)
    if m:
        r["layers"] = int(m.group(1))
    m = re.search(r"; filament used \[mm\] = ([\d., ]+)", text)
    if m:
        r["filament_mm"] = [float(x) for x in m.group(1).replace(" ", "").split(",") if x]
    m = re.search(r"; filament used \[cm3\] = ([\d., ]+)", text)
    if m:
        r["filament_cm3"] = [float(x) for x in m.group(1).replace(" ", "").split(",") if x]
    cfg = {}
    for k in ("printer_settings_id", "print_settings_id", "filament_settings_id", "layer_height", "wall_loops",
              "sparse_infill_density", "sparse_infill_pattern",
              "enable_support", "support_type", "support_threshold_angle", "outer_wall_speed",
              "inner_wall_speed", "sparse_infill_speed", "filament_type", "nozzle_diameter",
              "ironing_type", "seam_position", "wall_generator", "top_shell_layers",
              "bottom_shell_layers", "adaptive_layer_height", "curr_bed_type",
              "prime_tower_enable", "enable_prime_tower", "nozzle_temperature", "hot_plate_temp",
              "textured_plate_temp", "filament_density"):
        m = re.search(rf"^; {k} = (.*)$", text, re.M)
        if m:
            cfg[k] = m.group(1).strip()
    r["settings"] = cfg
    types = [t.strip() for t in re.split(r"[;,]", cfg.get("filament_type", "")) if t.strip()]
    dens = []
    for x in re.split(r"[;,]", cfg.get("filament_density", "")):
        try:
            dens.append(float(x))
        except ValueError:
            pass
    if "filament_cm3" in r:
        grams = []
        for i, v in enumerate(r["filament_cm3"]):
            t = types[i] if i < len(types) else (types[0] if types else "PLA")
            rho = dens[i] if i < len(dens) and dens[i] > 0 else DENSITIES.get(t.upper(), 1.24)
            grams.append(round(v * rho, 1))
        r["filament_grams"] = grams
        r["filament_grams_total"] = round(sum(grams), 1)
    return r


def _seconds(s: str) -> int:
    total = 0
    for n, u in re.findall(r"(\d+)\s*([dhms])", s):
        total += int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u]
    return total


def read_3mf(path: Path) -> dict:
    r: dict = {"file": str(path)}
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        plates = sorted(n for n in names if re.fullmatch(r"Metadata/plate_\d+\.gcode", n))
        r["plates"] = []
        for p in plates:
            info = read_gcode(z.read(p).decode("utf-8", "replace"))
            info["plate"] = int(re.search(r"(\d+)", p.split("/")[-1]).group(1))
            r["plates"].append(info)
        if "Metadata/slice_info.config" in names:
            si = z.read("Metadata/slice_info.config").decode("utf-8", "replace")
            r["outside_plate"] = 'key="outside" value="true"' in si
            r["support_used"] = 'key="support_used" value="true"' in si
        r["rotations"] = _rotations(z)
    return r


def _rotations(z: zipfile.ZipFile) -> list[list[list[float]]]:
    """The rotations (3x3, column vectors) OrcaSlicer applied to the objects."""
    try:
        t = z.read("3D/3dmodel.model").decode("utf-8", "replace")
    except KeyError:
        return []
    out = []
    for m in re.finditer(r'<component [^>]*transform="([^"]+)"', t):
        v = [float(x) for x in m.group(1).split()]
        if len(v) == 12:
            M = np.array(v[:9]).reshape(3, 3).T   # 3MF: row vector multiplied on the right
            out.append(M.tolist())
    return out


def _run(models, *, printer: str, process: str, filaments: list[str], process_settings, printer_settings,
         filament_settings, orient: bool, arrange: bool, slice_: bool, folder: Path, out3mf: str,
         orca_path, plate, profiles_path, timeout: int) -> tuple[Path, float, float, dict]:
    """Runs the OrcaSlicer command line and writes folder/out3mf. Also returns the keys changed
    from the system profiles, by profile kind."""
    orca = exe(orca_path)
    P = profiles(profiles_path)
    folder.mkdir(parents=True, exist_ok=True)
    sp = dict(process_settings or {})
    if plate and "curr_bed_type" not in sp:
        sp["curr_bed_type"] = plate
    changed = {"process": _changed_keys(P, "process", process, sp),
               "machine": _changed_keys(P, "machine", printer, printer_settings),
               "filament": [_changed_keys(P, "filament", f, filament_settings) for f in filaments]}
    with tempfile.TemporaryDirectory(prefix="orca_mcp_") as tmp:
        tmp = Path(tmp)
        fm = tmp / "printer.json"
        fp = tmp / "process.json"
        fm.write_text(json.dumps(_json_preset(P, "machine", printer, printer_settings)), encoding="utf-8")
        fp.write_text(json.dumps(_json_preset(P, "process", process, sp)), encoding="utf-8")
        ff = []
        for i, f in enumerate(filaments):
            c = tmp / f"filament_{i + 1}.json"
            c.write_text(json.dumps(_json_preset(P, "filament", f, filament_settings)), encoding="utf-8")
            ff.append(str(c))
        args = [str(orca), "--load-settings", f"{fm};{fp}", "--load-filaments", ";".join(ff)]
        if orient:
            args += ["--orient", "1"]
        if arrange:
            args += ["--arrange", "1"]
        if slice_:
            args += ["--slice", "0"]
        args += ["--outputdir", str(folder), "--export-3mf", out3mf]
        args += [str(Path(m)) for m in models]
        t0 = time.time()
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        duration = round(time.time() - t0, 1)
    out = folder / out3mf
    if p.returncode != 0 or not out.exists() or out.stat().st_mtime < t0 - 1:
        msg = (p.stderr or p.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError(f"OrcaSlicer exited with code {p.returncode}: " + " | ".join(msg))
    return out, t0, duration, changed


def _changed_keys(P: Profiles, kind: str, name: str, settings: dict | None) -> list[str]:
    """The keys in “settings” that change the system profile's value."""
    base = P.complete(kind, name)
    new = _json_preset(P, kind, name, settings)
    return sorted(k for k in (settings or {}) if base.get(k) != new.get(k))


def _link_to_system(path: Path, process: str, filaments: list[str], printer: str, changed: dict) -> None:
    """Writes into the project the system profiles its settings come from and the changed keys, so
    OrcaSlicer opens the project on the Bambu profiles with the changes marked (not as new presets)."""
    with zipfile.ZipFile(path) as z:
        entries = [(i, z.read(i.filename)) for i in z.infolist()]
    new = []
    for info, data in entries:
        if info.filename == "Metadata/project_settings.config":
            d = json.loads(data.decode("utf-8"))
            d["inherits_group"] = [process, *filaments, printer]
            d["different_settings_to_system"] = [";".join(changed["process"]),
                                                 *[";".join(x) for x in changed["filament"]],
                                                 ";".join(changed["machine"])]
            data = json.dumps(d, ensure_ascii=False, indent=4).encode("utf-8")
        new.append((info, data))
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in new:
            z.writestr(info, data)
    tmp.replace(path)


def project(models: list[str | Path], *, printer: str, process: str, filaments: list[str],
            process_settings: dict | None = None, printer_settings: dict | None = None,
            filament_settings: dict | None = None, orient: bool = False, arrange: bool = True,
            folder: Path, name: str = "project", orca_path: str | None = None,
            plate: str | None = None, profiles_path: str | None = None, timeout: int = 300) -> dict:
    """An unsliced OrcaSlicer project (.3mf): the models placed on the plate and all the settings,
    to open in the OrcaSlicer window."""
    out, _, duration, changed = _run(
        models, printer=printer, process=process, filaments=filaments, process_settings=process_settings,
        printer_settings=printer_settings, filament_settings=filament_settings, orient=orient,
        arrange=arrange, slice_=False, folder=folder, out3mf=f"{name}.3mf", orca_path=orca_path,
        plate=plate, profiles_path=profiles_path, timeout=timeout)
    _link_to_system(out, process, filaments, printer, changed)
    return {"file": str(out), "duration_s": duration,
            "profiles": {"printer": printer, "process": process, "filaments": filaments},
            "changed_settings": changed}


def launch(path: str | Path, orca_path: str | None = None) -> None:
    """Opens a file in the OrcaSlicer window without waiting for it to close."""
    fl = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(exe(orca_path)), str(path)], creationflags=fl, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def slice_models(models: list[str | Path], *, printer: str, process: str, filaments: list[str],
                 process_settings: dict | None = None, printer_settings: dict | None = None,
                 filament_settings: dict | None = None, orient: bool = False, arrange: bool = True,
                 folder: Path, name: str = "result", orca_path: str | None = None,
                 plate: str | None = None, profiles_path: str | None = None,
                 timeout: int = 900) -> dict:
    out, t0, duration, _ = _run(
        models, printer=printer, process=process, filaments=filaments, process_settings=process_settings,
        printer_settings=printer_settings, filament_settings=filament_settings, orient=orient,
        arrange=arrange, slice_=True, folder=folder, out3mf=f"{name}.gcode.3mf", orca_path=orca_path,
        plate=plate, profiles_path=profiles_path, timeout=timeout)
    # OrcaSlicer also writes plate_N.gcode on its own in the folder: not needed, it is in the 3mf
    for g in folder.glob("plate_*.gcode"):
        try:
            if g.stat().st_mtime >= t0 - 1:
                g.unlink()
        except OSError:
            pass
    r = read_3mf(out)
    r["slicing_duration_s"] = duration
    r["profiles"] = {"printer": printer, "process": process, "filaments": filaments}
    return r
