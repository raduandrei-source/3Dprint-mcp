"""3D printing MCP: checks, orientation, slicing (OrcaSlicer) and the Bambu printer.

Start: .venv\\Scripts\\python.exe server.py   (stdio)
"""
from __future__ import annotations

import functools
import json
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

VERSION = "0.2.0"
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mcp.server.mcpserver import Image, MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from print_mcp import bambu, geometry as geo, orca, usb  # noqa: E402

INSTRUCTIONS = """\
Tools for 3D printing: Bambu Lab H2D (slicing in OrcaSlicer, sending over the local \
network) and Zortrax M300 (slicing stays in Z-SUITE; here only the STL is prepared).
Units: millimetres, Z up. An orientation is described by the face/direction of the model that ends up \
down on the plate.
The usual order: check_model → orient (optionally with protected_faces) → slice / compare_settings \
→ printer_upload → printer_start. Without a network: slice → copy_to_usb, and the user starts the print \
from the printer's screen. open_in_orca opens the same job in the OrcaSlicer window.
printer_start and printer_command move a real machine: call them only after the user has confirmed \
the file, plate and filament (or the action) in the chat. Answer in the user's language."""

_server = MCPServer("print", instructions=INSTRUCTIONS, version=VERSION)


class _Tools:
    """Like mcp.tool(), but any error reaches Claude with its message."""

    def __init__(self, s: MCPServer):
        self.s = s

    def tool(self, *a, **k):
        def dec(fn):
            @functools.wraps(fn)
            def inv(*args, **kwargs):
                try:
                    return fn(*args, **kwargs)
                except ToolError:
                    raise
                except Exception as e:  # noqa: BLE001
                    raise ToolError(f"{type(e).__name__}: {e}") from e
            self.s.tool(*a, **k)(inv)
            return fn
        return dec

    def __getattr__(self, n):
        return getattr(self.s, n)


mcp = _Tools(_server)


# ---------------------------------------------------------------- helpers

def cfg() -> dict:
    """config.json, created on the first run from config.example.json (config.json stays out of git:
    it holds the printer's access code)."""
    c = HERE / "config.json"
    if not c.exists():
        shutil.copyfile(HERE / "config.example.json", c)
    return json.loads(c.read_text(encoding="utf-8"))


def printer_cfg(key: str | None) -> tuple[str, dict]:
    c = cfg()
    k = (key or c.get("default_printer", "h2d")).lower()
    if k not in c["printers"]:
        raise ValueError(f"Unknown printer “{key}”. Configured: {', '.join(c['printers'])}")
    return k, c["printers"][k]


def output_folder(model: Path, folder: str | None) -> Path:
    if folder:
        f = Path(folder)
    elif model.parent.name.lower() == "print":
        f = model.parent
    else:
        f = model.parent / "print"
    f.mkdir(parents=True, exist_ok=True)
    return f


def _orca_args(pr: dict, process, filaments) -> dict:
    c = cfg()
    o = pr["orca"]
    return {"printer": o["printer"], "process": process or o["process"],
            "filaments": filaments or [o["filament"]], "orca_path": c.get("orca_path"),
            "plate": o.get("plate"), "profiles_path": c.get("profiles_path")}


def _slice(pr: dict, models, *, folder: Path, name: str, process=None, filaments=None,
           process_settings=None, filament_settings=None, orient=False, arrange=True, timeout=900):
    return orca.slice_models([str(m) for m in models], process_settings=process_settings,
                             filament_settings=filament_settings, orient=orient, arrange=arrange,
                             folder=folder, name=name, timeout=timeout, **_orca_args(pr, process, filaments))


def _json(d) -> str:
    def conv(o):
        if isinstance(o, (np.bool_,)):
            return bool(o)
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
        if isinstance(o, Path):
            return str(o)
        raise TypeError(type(o))
    return json.dumps(d, ensure_ascii=False, indent=1, default=conv)


def _slice_summary(r: dict) -> dict:
    o = {"file": r["file"], "slicing_duration_s": r.get("slicing_duration_s"),
         "outside_plate": r.get("outside_plate"), "support_used": r.get("support_used"),
         "profiles": r.get("profiles")}
    for p in r.get("plates", []):
        o.setdefault("plates", []).append({k: p.get(k) for k in (
            "plate", "estimated_time", "layers", "filament_grams", "filament_grams_total",
            "filament_mm", "settings")})
    return o


def _bambu_printer(key: str | None) -> dict:
    _, pr = printer_cfg(key)
    if pr.get("type") != "bambu":
        raise ValueError(f"{pr['name']} is not sliced in OrcaSlicer. Use orient and Z-SUITE.")
    return pr


def _orca_orientation(model: Path, c: dict) -> np.ndarray | None:
    """The “down” direction chosen by OrcaSlicer's auto-orient, in model coordinates."""
    pr = next((v for v in c["printers"].values() if v.get("type") == "bambu" and "orca" in v), None)
    if pr is None:
        return None
    with tempfile.TemporaryDirectory(prefix="orca_or_") as t:
        try:
            r = _slice(pr, [model], folder=Path(t), name="orient", orient=True, arrange=False, timeout=600)
        except Exception:
            return None
        rot = r.get("rotations") or []
    if not rot:
        return None
    R = np.array(rot[0])
    d = R.T @ np.array([0.0, 0.0, -1.0])
    return d / np.linalg.norm(d)


# ---------------------------------------------------------------- tools: model

@mcp.tool()
def check_model(path: str, printer: str | None = None, scale: float = 1.0) -> str:
    """Checks an STL/OBJ/3MF/PLY before printing: units, whether it is closed, normals,
    separate bodies, whether it fits the printer's build volume, wall thickness against the line width.

    printer: “h2d” or “m300” (from config.json). scale: 1000 if the model is in metres, 10 if in cm.
    """
    _, pr = printer_cfg(printer)
    m = geo.load(path, scale)
    r = geo.check(m, pr["build_volume_mm"], pr.get("line_width", 0.42))
    r["printer"] = pr["name"]
    return _json(r)


@mcp.tool()
def orient(path: str, printer: str | None = None, protected_faces: list | None = None,
           load_direction: str | list | None = None, priority: str = "balanced",
           overhang_angle: float | None = None, max_options: int = 4, with_orca: bool = True,
           slice_options: bool = False, scale: float = 1.0, folder: str | None = None):
    """Looks for the orientation with the least support and writes a rotated STL for each good
    option, plus a picture (red = needs support, green = on the plate, blue = protected faces).

    protected_faces: the faces that must come out clean, as normal directions in model coordinates:
      ["+Y", "-X"] or [[0, 0.7, 0.7]]. They get no support and do not go on the plate.
    load_direction: the direction the part is loaded from (“+Z”...); keeps it in the layer plane.
    priority: balanced | support | quality | speed | strength.
    overhang_angle: the angle from horizontal below which a surface needs support (default from config, 30°).
    with_orca: also adds OrcaSlicer's auto-orient as an option.
    slice_options: slices each option in OrcaSlicer (with tree support) and gives the real time and
      grams. Bambu printers only.
    For the Zortrax M300, the rotated STLs open straight in Z-SUITE (it keeps the orientation).
    """
    _, pr = printer_cfg(printer)
    c = cfg()
    model = Path(path)
    m = geo.load(model, scale)
    angle = float(overhang_angle if overhang_angle is not None else pr.get("overhang_angle", 30))
    extra = []
    if with_orca and scale == 1.0:
        d = _orca_orientation(model, c)
        if d is not None:
            extra.append((d, "OrcaSlicer auto-orient"))
    ev = geo.orient(m, overhang_angle=angle, protected_faces=protected_faces,
                    load_direction=load_direction, priority=priority,
                    volume=pr["build_volume_mm"], extra=extra)
    chosen = ev[:max(1, max_options)]
    orca_ev = next((e for e in ev if e.source.startswith("OrcaSlicer")), None)
    if orca_ev is not None and orca_ev not in chosen:
        chosen.append(orca_ev)
    out = output_folder(model, folder)
    options = []
    for i, e in enumerate(chosen, 1):
        r = geo.summary(e, m)
        r["option"] = i
        stl = out / f"{model.stem}_orientation_{i}.stl"
        geo.apply_orientation(m, e.down).export(stl)
        r["stl"] = str(stl)
        options.append(r)
    png = geo.options_image(m, chosen, angle, protected_faces, 25.0, out / f"{model.stem}_orientations.png")
    if slice_options:
        if pr.get("type") != "bambu":
            for o in options:
                o["slicing"] = "Bambu only; for the Zortrax, slice in Z-SUITE."
        else:
            for o in options:
                try:
                    r = _slice(pr, [o["stl"]], folder=out, name=f"{model.stem}_orientation_{o['option']}",
                               process_settings={"enable_support": "1", "support_type": "tree(auto)",
                                                 "support_threshold_angle": str(int(angle))})
                    p = r["plates"][0]
                    o["slicing"] = {"time": p.get("estimated_time"), "grams": p.get("filament_grams_total"),
                                    "layers": p.get("layers"), "file": r["file"]}
                except Exception as ex:
                    o["slicing"] = f"error: {ex}"
    res = {"printer": pr["name"], "overhang_angle": angle, "priority": priority,
           "protected_faces": protected_faces, "options": options, "image": str(png),
           "note": "The support volume is a geometric estimate (vertical columns under the overhang); "
                   "slicing gives the real figure."}
    return [_json(res), Image(path=png)]


@mcp.tool()
def cut_model(path: str, point: list[float], normal: str | list[float], scale: float = 1.0,
              folder: str | None = None) -> str:
    """Cuts the model with a plane (point and normal, in mm, model coordinates) and closes the
    cuts. Writes two STLs: _part_A (towards the normal) and _part_B. Use it when no orientation
    avoids supports or when the part does not fit."""
    model = Path(path)
    m = geo.load(model, scale)
    a, b = geo.cut(m, point, normal)
    out = output_folder(model, folder)
    fa, fb = out / f"{model.stem}_part_A.stl", out / f"{model.stem}_part_B.stl"
    a.export(fa)
    b.export(fb)
    return _json({"part_A": {"stl": str(fa), "dimensions_mm": a.extents.round(1).tolist(), "watertight": a.is_watertight},
                  "part_B": {"stl": str(fb), "dimensions_mm": b.extents.round(1).tolist(), "watertight": b.is_watertight}})


# ---------------------------------------------------------------- tools: OrcaSlicer

@mcp.tool()
def orca_profiles(search: str = "H2D", kind: str | None = None) -> str:
    """Lists the Bambu system profiles in OrcaSlicer whose name contains every word of “search”.
    kind: machine | process | filament (default all). Give the names exactly to slice."""
    P = orca.profiles(cfg().get("profiles_path"))
    words = [w.lower() for w in search.split()]
    out = {}
    for k in ("machine", "process", "filament"):
        if kind and k != kind:
            continue
        out[k] = [x for x in P.names(k) if all(w in x.lower() for w in words)]
    return _json(out)


@mcp.tool()
def slice(models: list[str], printer: str | None = None, process: str | None = None,
          filaments: list[str] | None = None, process_settings: dict | None = None,
          filament_settings: dict | None = None, auto_orient: bool = False,
          name: str | None = None, folder: str | None = None) -> str:
    """Slices one or more models in OrcaSlicer for the Bambu printer and writes a .gcode.3mf
    ready to send. Gives the time, layers, filament (mm and grams) and the key settings.

    process / filaments: exact profile names (see orca_profiles); default from config.json.
      Several filaments = AMS slots 1, 2, ...
    process_settings: OrcaSlicer keys to override, e.g. {"layer_height": "0.16",
      "sparse_infill_density": "10%", "sparse_infill_pattern": "lightning", "enable_support": "1",
      "support_type": "tree(auto)", "support_style": "organic" | "tree_slim" | "tree_strong" |
      "tree_hybrid" (for trees, “default” = organic), "wall_loops": "3", "ironing_type": "top",
      "seam_position": "back", "adaptive_layer_height": "1", "wall_generator": "arachne",
      "outer_wall_speed": "120", "brim_type": "outer_only" | "brim_ears" | "no_brim", "brim_width": "5"}.
    auto_orient: lets OrcaSlicer rotate the models (otherwise the file's orientation is kept).
    """
    pr = _bambu_printer(printer)
    m0 = Path(models[0])
    out = output_folder(m0, folder)
    r = _slice(pr, models, folder=out, name=name or m0.stem, process=process, filaments=filaments,
               process_settings=process_settings, filament_settings=filament_settings, orient=auto_orient)
    return _json(_slice_summary(r))


@mcp.tool()
def compare_settings(path: str, options: list[dict], printer: str | None = None,
                     folder: str | None = None) -> str:
    """Slices the same model with several sets of settings and puts the time, grams and layers side by side.

    options: [{"label": "fast", "process": "0.24mm Standard @BBL H2D",
               "process_settings": {"sparse_infill_pattern": "lightning"}}, {"label": "fine", ...}]
      Every field except label is optional (missing = the default profile from config).
    """
    pr = _bambu_printer(printer)
    model = Path(path)
    out = output_folder(model, folder)
    table = []
    for i, o in enumerate(options, 1):
        label = o.get("label") or f"v{i}"
        safe = re.sub(r"[^\w\-]+", "_", label)
        try:
            r = _slice(pr, [model], folder=out, name=f"{model.stem}_{safe}", process=o.get("process"),
                       filaments=o.get("filaments"), process_settings=o.get("process_settings"),
                       filament_settings=o.get("filament_settings"))
            p = r["plates"][0]
            table.append({"label": label, "time": p.get("estimated_time"), "time_seconds": p.get("time_seconds"),
                          "grams": p.get("filament_grams_total"), "layers": p.get("layers"),
                          "support_used": r.get("support_used"), "file": r["file"],
                          "settings": p.get("settings")})
        except Exception as ex:
            table.append({"label": label, "error": str(ex)})
    ok = [t for t in table if t.get("time_seconds")]
    if ok:
        ref = ok[0]["time_seconds"]
        for t in ok:
            t["time_vs_first_percent"] = round(100 * t["time_seconds"] / ref)
    return _json(table)


@mcp.tool()
def open_in_orca(models: list[str], printer: str | None = None, process: str | None = None,
                 filaments: list[str] | None = None, process_settings: dict | None = None,
                 filament_settings: dict | None = None, auto_orient: bool = False,
                 name: str | None = None, folder: str | None = None, launch: bool = True) -> str:
    """Writes an unsliced OrcaSlicer project (.3mf) with the models placed on the plate and exactly
    these settings, then opens it in the OrcaSlicer window. There the user sees the part on the
    Bambu profiles, with the changed settings marked, can change them and slices it there.

    Takes the same parameters as slice: to open what you sliced, pass the same models, process,
    filaments and settings. launch=False only writes the project.
    """
    pr = _bambu_printer(printer)
    m0 = Path(models[0])
    out = output_folder(m0, folder)
    a = _orca_args(pr, process, filaments)
    r = orca.project([str(m) for m in models], process_settings=process_settings,
                     filament_settings=filament_settings, orient=auto_orient, folder=out,
                     name=f"{name or m0.stem}_project", **a)
    if launch:
        orca.launch(r["file"], a["orca_path"])
    r["opened_in_orca"] = launch
    r["note"] = ("In OrcaSlicer the changed settings are marked against the Bambu profile. If Orca asks "
                 "what to do with the project's presets, keep them (Keep / Use project presets).")
    return _json(r)


# ---------------------------------------------------------------- tools: USB stick

_EJECT_NOTE = ("Close the windows and files open from the stick and try again. The copy made by "
               "copy_to_usb is already written to the stick (fsync) and verified; with the Windows default "
               "policy for sticks (“Quick removal”) it is safe to pull it out anyway.")


@mcp.tool()
def usb_drives() -> str:
    """Lists the USB sticks connected to the computer: letter, label, file system, free space
    and whether they work in the H2D (FAT32 or exFAT)."""
    return _json([{k: v for k, v in s.items() if k != "free_bytes"} for s in usb.drives()])


@mcp.tool()
def copy_to_usb(path: str, drive: str | None = None, overwrite: bool = False,
                eject_after: bool = False) -> str:
    """Copies a print file to the root of the USB stick and verifies the copy (SHA-256 and,
    for a 3MF, that the archive is whole and sliced). For the H2D: the .gcode.3mf from slice, then
    started from the printer's file menu. For the Zortrax: the .zcode exported from Z-SUITE.

    drive: “E:”; if missing and there is only one stick, that one is used.
    overwrite: replaces a file with the same name (otherwise refuses and says what is there).
    eject_after: safe removal in Windows after copying.
    """
    s = usb.pick(drive)
    r = usb.copy_to(Path(path), Path(s["drive"] + "\\"), overwrite=overwrite, free=s["free_bytes"])
    r["stick"] = {k: v for k, v in s.items() if k != "free_bytes"}
    if not s["good_for_h2d"] and r["file"]["type"].startswith("Bambu"):
        r["warning"] = (f"The stick is {s['filesystem']}: the H2D reads only FAT32 or exFAT. "
                        "Format it as exFAT first.")
    if r["mb_per_second"] < 10 and r["mb"] > 20:
        r["speed_warning"] = "The stick writes under 10 MB/s; Bambu asks for over 10 MB/s for the H2D."
    if eject_after:
        ok, reason = usb.eject(s["drive"])
        r["ejected"] = ok
        if not ok:
            r["eject_note"] = reason + ". " + _EJECT_NOTE
    return _json(r)


@mcp.tool()
def eject_usb(drive: str) -> str:
    """Safe removal of the stick (like “Eject” in Explorer)."""
    s = usb.pick(drive)
    ok, reason = usb.eject(s["drive"])
    return _json({"drive": s["drive"], "ejected": ok,
                  "note": None if ok else reason + ". " + _EJECT_NOTE})


# ---------------------------------------------------------------- tools: Bambu printer

@mcp.tool()
def printer_status(raw: bool = False) -> str:
    """The status of the Bambu printer on the local network: what it prints, percent, time left, layers,
    temperatures, HMS errors, the filaments in the AMS. raw=True gives the whole MQTT report."""
    return _json(bambu.status(cfg(), raw))


@mcp.tool()
def printer_files() -> str:
    """Lists the files on the Bambu printer's storage (over FTPS)."""
    return _json(bambu.list_files(cfg()))


@mcp.tool()
def printer_upload(path: str) -> str:
    """Uploads a .gcode.3mf to the Bambu printer (FTPS). Does not start the print."""
    p = Path(path)
    if not p.name.endswith(".3mf"):
        raise ValueError("Send the .gcode.3mf file written by slice.")
    with zipfile.ZipFile(p) as z:
        if not any(re.fullmatch(r"Metadata/plate_\d+\.gcode", n) for n in z.namelist()):
            raise ValueError("The 3MF file is not sliced (it has no Metadata/plate_N.gcode).")
    return _json(bambu.upload(cfg(), p))


@mcp.tool()
def printer_start(file: str, plate: int = 1, use_ams: bool = True,
                  ams_mapping: list[int] | None = None, bed_leveling: bool = True,
                  timelapse: bool = False) -> str:
    """STARTS A REAL PRINT on the Bambu printer, from the file already uploaded with
    printer_upload. Call it only after the user has confirmed the file, plate and filament
    in the chat. ams_mapping: for each filament in the file, the AMS tray (0–3 = AMS 1,
    4–7 = AMS 2...; 254 = the external spool). Needs Developer Mode turned on in the printer."""
    return _json(bambu.start(cfg(), file, plate=plate, use_ams=use_ams, ams_mapping=ams_mapping,
                             bed_leveling=bed_leveling, timelapse=timelapse))


@mcp.tool()
def printer_command(action: str) -> str:
    """Pauses, resumes or stops the current print: action = pause | resume | stop.
    “stop” cancels the print for good. Only after the user has confirmed in the chat."""
    return _json(bambu.command(cfg(), action))


if __name__ == "__main__":
    _server.run("stdio")
