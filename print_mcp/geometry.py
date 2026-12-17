"""Model checks, orientation for minimal support, and cutting.

Conventions: millimetres, Z up, the plate at z = 0. An orientation is given by the “down”
direction in model coordinates: the vector that ends up on -Z after the rotation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

DOWN = np.array([0.0, 0.0, -1.0])

DIRECTIONS = {
    "+X": (1, 0, 0), "-X": (-1, 0, 0),
    "+Y": (0, 1, 0), "-Y": (0, -1, 0),
    "+Z": (0, 0, 1), "-Z": (0, 0, -1),
}


# ---------------------------------------------------------------- loading

def load(path: str | Path, scale: float = 1.0) -> trimesh.Trimesh:
    m = trimesh.load(str(path), force="mesh", process=True)
    if isinstance(m, trimesh.Scene):
        m = m.to_mesh()
    if not isinstance(m, trimesh.Trimesh) or len(m.faces) == 0:
        raise ValueError(f"No triangles found in {path}")
    if scale != 1.0:
        m.apply_scale(scale)
    m.merge_vertices()
    m.update_faces(m.nondegenerate_faces())
    m.remove_unreferenced_vertices()
    return m


def direction(v) -> np.ndarray:
    """Accepts “+Y”, “-Z” or [x, y, z]."""
    if isinstance(v, str):
        k = v.strip().upper()
        if k in ("X", "Y", "Z"):
            k = "+" + k
        if k not in DIRECTIONS:
            raise ValueError(f"Unknown direction: {v} (use +X, -Y, ... or [x,y,z])")
        v = DIRECTIONS[k]
    a = np.asarray(v, dtype=float)
    n = np.linalg.norm(a)
    if n == 0:
        raise ValueError("Zero direction")
    return a / n


def rotation_down(d: np.ndarray) -> np.ndarray:
    """The 4x4 matrix that takes direction d (model) to -Z."""
    d = d / np.linalg.norm(d)
    if np.allclose(d, DOWN):
        return np.eye(4)
    if np.allclose(d, -DOWN):
        return trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0])
    return trimesh.geometry.align_vectors(d, DOWN)


def on_plate(m: trimesh.Trimesh, center=(0.0, 0.0)) -> trimesh.Trimesh:
    """A copy placed with z_min = 0 and centred in XY."""
    m = m.copy()
    b = m.bounds
    m.apply_translation([center[0] - (b[0, 0] + b[1, 0]) / 2,
                         center[1] - (b[0, 1] + b[1, 1]) / 2,
                         -b[0, 2]])
    return m


# ---------------------------------------------------------------- checks

def thicknesses(m: trimesh.Trimesh, n: int = 3000, seed: int = 1):
    """Local thickness: a ray cast inwards, along the face's -normal."""
    pts, fi = trimesh.sample.sample_surface(m, n, seed=seed)
    nor = m.face_normals[fi]
    orig = pts - nor * 1e-3
    loc, idx_ray, _ = m.ray.intersects_location(orig, -nor, multiple_hits=False)
    if len(idx_ray) == 0:
        return np.array([])
    return np.linalg.norm(loc - orig[idx_ray], axis=1)


def fits(extents, volume) -> bool:
    e = sorted(extents[:2])
    v = sorted(volume[:2])
    return e[0] <= v[0] and e[1] <= v[1] and extents[2] <= volume[2]


def check(m: trimesh.Trimesh, volume, line_width: float = 0.42) -> dict:
    ext = m.extents
    r: dict = {
        "triangles": int(len(m.faces)),
        "dimensions_mm": [round(float(x), 2) for x in ext],
        "volume_cm3": round(float(abs(m.volume)) / 1000, 2) if m.is_volume else None,
        "watertight": bool(m.is_watertight),
        "consistent_normals": bool(m.is_winding_consistent),
        "separate_bodies": int(len(m.split(only_watertight=False))),
        "problems": [],
        "warnings": [],
    }
    if max(ext) < 2:
        r["problems"].append("The model is under 2 mm: it is probably in metres. Load it with scale 1000.")
    elif max(ext) < 20:
        r["warnings"].append("The model is under 20 mm: check the units (cm? scale 10).")
    if not m.is_watertight:
        r["problems"].append("The model is not closed (it has holes or open edges): the slicer may get the walls wrong.")
    if not m.is_winding_consistent:
        r["problems"].append("The normals are not consistent: some faces are flipped.")
    if r["separate_bodies"] > 1:
        r["warnings"].append(f"{r['separate_bodies']} separate bodies: check that this is intended.")
    rot_ok = fits(ext, volume) or any(fits(np.roll(ext, k), volume) for k in (1, 2))
    r["fits_build_volume"] = bool(rot_ok)
    if not rot_ok:
        r["problems"].append(
            f"It does not fit the {volume} mm build volume even turned on its axes: cut or scale it.")
    if m.is_watertight:
        g = thicknesses(m)
        if len(g):
            t1, t2 = line_width, 2 * line_width
            r["wall_thickness_mm"] = {
                "min": round(float(g.min()), 2),
                "percentile_1": round(float(np.percentile(g, 1)), 2),
                "median": round(float(np.median(g)), 2),
                f"under_{t2:.2f}_mm_percent": round(float((g < t2).mean() * 100), 1),
                f"under_{t1:.2f}_mm_percent": round(float((g < t1).mean() * 100), 1),
            }
            if (g < t1).mean() > 0.005:
                r["problems"].append(
                    f"Areas thinner than one line ({t1} mm): they will not print at all.")
            elif (g < t2).mean() > 0.01:
                r["warnings"].append(
                    f"Areas under two lines ({t2:.2f} mm): they come out fragile; Arachne handles them better.")
    return r


# ---------------------------------------------------------------- orientation

def fibonacci_sphere(n: int) -> np.ndarray:
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = math.pi * (1 + 5 ** 0.5) * i
    return np.c_[np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)]


def candidates(m: trimesh.Trimesh, n_sphere: int = 240, n_faces: int = 40) -> list[tuple[np.ndarray, str]]:
    out: list[tuple[np.ndarray, str]] = []
    hull = m.convex_hull
    if len(hull.facets):
        order = np.argsort(-hull.facets_area)[:n_faces]
        for k in order:
            out.append((hull.facets_normal[k], "face on plate"))
    for d in fibonacci_sphere(n_sphere):
        out.append((d, "sphere"))
    for k, v in DIRECTIONS.items():
        out.append((np.asarray(v, float), f"axis {k} down"))
    # drop duplicates (under 3°)
    kept: list[tuple[np.ndarray, str]] = []
    for d, s in out:
        d = d / np.linalg.norm(d)
        if all(np.dot(d, p) < math.cos(math.radians(3)) for p, _ in kept):
            kept.append((d, s))
    return kept


@dataclass(eq=False)
class Evaluation:
    down: np.ndarray
    source: str
    overhang_area: float = 0.0         # projected mm²
    support_volume: float = 0.0        # estimated mm³
    contact_area: float = 0.0          # mm² on the plate
    height: float = 0.0
    support_on_protected: float = 0.0
    anisotropy: float = 0.0            # 0 = load in the layer plane, 1 = it pulls the layers apart
    fits: bool = True
    score: float = 0.0
    details: dict = field(default_factory=dict)


def _evaluate(m, nor, centers, areas, d, source, thr_cos, protected, load_dir, volume, rays: bool):
    R = rotation_down(d)[:3, :3]
    nz = nor @ R.T
    cz = centers @ R.T
    vr = m.vertices @ R.T
    zmin = vr[:, 2].min()
    zc = cz[:, 2] - zmin
    on_bed = (zc < 0.15) & (nz[:, 2] < -0.985)
    overhang = (nz[:, 2] < -thr_cos) & ~on_bed & (zc > 0.15)
    ev = Evaluation(down=d, source=source)
    proj = areas * np.clip(-nz[:, 2], 0, 1)
    ev.contact_area = float(areas[on_bed].sum())
    ev.overhang_area = float(proj[overhang].sum())
    ev.height = float(np.ptp(vr[:, 2]))
    heights = zc[overhang]
    if rays and overhang.any():
        idx = np.nonzero(overhang)[0]
        mr = m.copy()
        mr.apply_transform(np.vstack([np.c_[R, np.zeros(3)], [0, 0, 0, 1]]))
        orig = cz[idx] - np.array([0, 0, 1e-3])
        loc, ir, it = mr.ray.intersects_location(orig, np.tile([0, 0, -1.0], (len(idx), 1)),
                                                 multiple_hits=False)
        h = zc[idx].copy()
        if len(ir):
            h[ir] = orig[ir, 2] - loc[:, 2]
            if protected is not None:
                lands = protected[it]
                ev.support_on_protected += float(proj[idx[ir[lands]]].sum())
        heights = h
    ev.support_volume = float((proj[overhang] * heights).sum())
    if protected is not None:
        ev.support_on_protected += float(proj[overhang & protected].sum())
        ev.details["protected_on_plate"] = float(areas[on_bed & protected].sum())
    if load_dir is not None:
        ev.anisotropy = float(abs((R @ load_dir)[2]))
    if volume is not None:
        ex = np.ptp(vr, axis=0)
        ev.fits = fits(ex, volume)
    return ev


WEIGHTS = {
    #             support  protected  height  contact  strength
    "balanced":  (1.0,     2.0,       0.3,    0.3,     1.0),
    "support":   (1.5,     1.5,       0.1,    0.2,     0.5),
    "quality":   (0.8,     4.0,       0.1,    0.2,     0.5),
    "speed":     (1.0,     1.0,       1.0,    0.2,     0.5),
    "strength":  (0.6,     1.5,       0.2,    0.3,     3.0),
}


def orient(m: trimesh.Trimesh, *, overhang_angle: float = 30.0, protected_faces=None,
           protected_tolerance: float = 25.0, load_direction=None,
           priority: str = "balanced", volume=None, extra: list | None = None,
           n_refined: int = 14) -> list[Evaluation]:
    """Evaluates the orientations and returns them sorted (best first).

    overhang_angle: surfaces that fall below this angle from horizontal need support
    (like OrcaSlicer's “threshold angle”).
    """
    nor = m.face_normals
    centers = m.triangles_center
    areas = m.area_faces
    thr_cos = math.cos(math.radians(overhang_angle))
    prot = None
    if protected_faces:
        prot = np.zeros(len(nor), bool)
        c = math.cos(math.radians(protected_tolerance))
        for v in protected_faces:
            prot |= nor @ direction(v) > c
    ld = direction(load_direction) if load_direction is not None else None
    cand = candidates(m)
    for d, s in (extra or []):
        cand.insert(0, (np.asarray(d, float) / np.linalg.norm(d), s))
    quick = [_evaluate(m, nor, centers, areas, d, s, thr_cos, prot, ld, volume, False) for d, s in cand]
    w = WEIGHTS.get(priority, WEIGHTS["balanced"])

    def score(e: Evaluation) -> float:
        s = (w[0] * e.support_volume / max(abs(m.volume), 1e-9) if m.is_volume else w[0] * e.overhang_area / m.area)
        s += w[1] * e.support_on_protected / m.area * 4
        # a protected face on the plate takes the plate texture and the "elephant foot": small penalty
        s += w[1] * e.details.get("protected_on_plate", 0.0) / m.area * 1.5
        s += w[2] * e.height / max(m.extents.max(), 1e-9)
        s += w[3] * (1 - min(e.contact_area / max(m.area * 0.05, 1e-9), 1))
        s += w[4] * e.anisotropy
        # resting on an edge or a vertex: the first layer does not hold on the plate
        min_contact = max(40.0, 0.01 * m.area)
        e.details["stable"] = e.contact_area >= min_contact
        if not e.details["stable"]:
            s += 1.5
        if not e.fits:
            s += 100
        return s

    for e in quick:
        e.score = score(e)
    quick.sort(key=lambda e: e.score)
    # refine with rays (support stops on the part, not only on the plate)
    chosen = quick[:n_refined] + [e for e in quick if e.source.startswith("OrcaSlicer")]
    fine = []
    seen = set()
    for e in chosen:
        k = tuple(np.round(e.down, 4))
        if k in seen:
            continue
        seen.add(k)
        f = _evaluate(m, nor, centers, areas, e.down, e.source, thr_cos, prot, ld, volume, True)
        f.score = score(f)
        fine.append(f)
    fine.sort(key=lambda e: e.score)
    return fine


def apply_orientation(m: trimesh.Trimesh, down: np.ndarray, center=(0.0, 0.0)) -> trimesh.Trimesh:
    r = m.copy()
    r.apply_transform(rotation_down(down))
    return on_plate(r, center)


def summary(e: Evaluation, m: trimesh.Trimesh) -> dict:
    label = next((k for k, v in DIRECTIONS.items() if np.dot(e.down, v) > 0.999), None)
    return {
        "source": e.source,
        "down_direction_in_model": label or [round(float(x), 3) for x in e.down],
        "estimated_support_cm3": round(e.support_volume / 1000, 2),
        "overhang_area_cm2": round(e.overhang_area / 100, 1),
        "plate_contact_cm2": round(e.contact_area / 100, 1),
        "height_mm": round(e.height, 1),
        "support_on_protected_faces_cm2": round(e.support_on_protected / 100, 2),
        "protected_faces_on_plate_cm2": round(e.details.get("protected_on_plate", 0.0) / 100, 2),
        "load_anisotropy": round(float(e.anisotropy), 2),
        "fits": bool(e.fits),
        "stable_on_plate": bool(e.details.get("stable", True)),
        "score": round(float(e.score), 3),
    }


# ---------------------------------------------------------------- pictures

_LABELS = {
    "en": {"option": "Option", "support": "support", "above": "from above", "below": "from below", "sources": {},
           "legend": "red = needs support · green = on the plate · blue = protected faces · "
                     "bottom row: seen from below"},
    "ro": {"option": "Varianta", "support": "suport", "above": "de sus", "below": "de dedesubt",
           "sources": {"face on plate": "fata pe placa", "sphere": "sfera"},
           "legend": "roșu = cere suport · verde = pe placă · albastru = fețe protejate · "
                     "rândul de jos: privit de dedesubt"},
}


def options_image(m: trimesh.Trimesh, evaluations: list[Evaluation], overhang_angle: float,
                  protected_faces, protected_tolerance: float, png_path: Path,
                  max_faces: int = 30000, lang: str = "en") -> Path:
    """The picture of the orientation options; lang "en" or "ro" for the labels."""
    T = _LABELS.get(lang, _LABELS["en"])
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    base = m
    if len(m.faces) > max_faces:
        try:
            base = m.simplify_quadric_decimation(face_count=max_faces)
        except Exception:
            base = m
    # large triangles break matplotlib's drawing order: subdivide them
    try:
        v, f = trimesh.remesh.subdivide_to_size(base.vertices, base.faces,
                                                max_edge=float(base.extents.max()) / 28, max_iter=8)
        if len(f) <= 3 * max_faces:
            base = trimesh.Trimesh(v, f, process=False)
    except Exception:
        pass
    prot_dir = [direction(v) for v in (protected_faces or [])]
    n = len(evaluations)
    fig = plt.figure(figsize=(3.6 * n, 7.4), dpi=110)
    thr_cos = math.cos(math.radians(overhang_angle))
    orig_n = base.face_normals
    for i, e in enumerate(evaluations):
        r = apply_orientation(base, e.down)
        nz = r.face_normals[:, 2]
        zc = r.triangles_center[:, 2]
        col = np.tile([0.80, 0.79, 0.76, 1.0], (len(r.faces), 1))
        if prot_dir:
            c = math.cos(math.radians(protected_tolerance))
            p = np.zeros(len(r.faces), bool)
            for v in prot_dir:
                p |= orig_n @ v > c
            col[p] = [0.30, 0.50, 0.88, 1.0]
        over = (nz < -thr_cos) & (zc > 0.15)
        col[over] = [0.88, 0.25, 0.2, 1.0]
        bed = (zc < 0.15) & (nz < -0.985)
        col[bed] = [0.28, 0.68, 0.32, 1.0]
        b = r.bounds
        c = b.mean(axis=0)
        h = (b[1] - b[0]).max() / 2
        for row, (elev, label) in enumerate(((24, T["above"]), (-28, T["below"]))):
            ax = fig.add_subplot(2, n, row * n + i + 1, projection="3d")
            light = np.array([0.3, -0.5, 0.8]) if elev > 0 else np.array([0.3, -0.5, -0.8])
            lum = 0.5 + 0.5 * np.clip(r.face_normals @ (light / np.linalg.norm(light)), 0, 1)
            cc = col.copy()
            cc[:, :3] *= lum[:, None]
            ax.add_collection3d(Poly3DCollection(r.triangles, facecolors=cc, edgecolors="none",
                                                 linewidths=0))
            # the plate
            ax.plot([c[0] - h, c[0] + h, c[0] + h, c[0] - h, c[0] - h],
                    [c[1] - h, c[1] - h, c[1] + h, c[1] + h, c[1] - h], [0] * 5, color="#999", lw=0.6)
            ax.set_xlim(c[0] - h, c[0] + h)
            ax.set_ylim(c[1] - h, c[1] + h)
            ax.set_zlim(0, 2 * h)
            ax.set_box_aspect((1, 1, 1))
            ax.view_init(elev=elev, azim=-60)
            ax.set_axis_off()
            if row == 0:
                source = T["sources"].get(e.source, e.source)
                if lang == "ro" and source.startswith("axis "):
                    source = f"axa {source[5:].replace(' down', '')} jos"
                ax.set_title(f"{T['option']} {i + 1} · {source}\n{T['support']} ≈ {e.support_volume / 1000:.1f} cm³ · "
                             f"h {e.height:.0f} mm", fontsize=8.5)
            else:
                ax.set_title(label, fontsize=7.5, color="#666")
    fig.text(0.5, 0.012, T["legend"], ha="center", fontsize=8, color="#444")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    png_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, transparent=False, facecolor="white")
    plt.close(fig)
    return png_path


# ---------------------------------------------------------------- cutting

def cut(m: trimesh.Trimesh, point, normal) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    n = direction(normal)
    p = np.asarray(point, float)
    a = trimesh.intersections.slice_mesh_plane(m, n, p, cap=True)
    b = trimesh.intersections.slice_mesh_plane(m, -n, p, cap=True)
    if a is None or b is None or len(a.faces) == 0 or len(b.faces) == 0:
        raise ValueError("The plane does not cut the model.")
    return a, b
