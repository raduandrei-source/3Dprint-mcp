"""Verificarea modelului, orientarea pentru suporturi minime și tăierea.

Convenții: milimetri, Z în sus, placa la z = 0. O orientare e dată de direcția
„jos” din coordonatele modelului: vectorul care, după rotire, ajunge pe -Z.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import trimesh

JOS = np.array([0.0, 0.0, -1.0])

DIRECTII = {
    "+X": (1, 0, 0), "-X": (-1, 0, 0),
    "+Y": (0, 1, 0), "-Y": (0, -1, 0),
    "+Z": (0, 0, 1), "-Z": (0, 0, -1),
}


# ---------------------------------------------------------------- încărcare

def incarca(cale: str | Path, scara: float = 1.0) -> trimesh.Trimesh:
    m = trimesh.load(str(cale), force="mesh", process=True)
    if isinstance(m, trimesh.Scene):
        m = m.to_mesh()
    if not isinstance(m, trimesh.Trimesh) or len(m.faces) == 0:
        raise ValueError(f"Nu am găsit triunghiuri în {cale}")
    if scara != 1.0:
        m.apply_scale(scara)
    m.merge_vertices()
    m.update_faces(m.nondegenerate_faces())
    m.remove_unreferenced_vertices()
    return m


def directie(v) -> np.ndarray:
    """Acceptă „+Y”, „-Z” sau [x, y, z]."""
    if isinstance(v, str):
        k = v.strip().upper()
        if k in ("X", "Y", "Z"):
            k = "+" + k
        if k not in DIRECTII:
            raise ValueError(f"Direcție necunoscută: {v} (folosește +X, -Y, ... sau [x,y,z])")
        v = DIRECTII[k]
    a = np.asarray(v, dtype=float)
    n = np.linalg.norm(a)
    if n == 0:
        raise ValueError("Direcție nulă")
    return a / n


def rotatie_jos(d: np.ndarray) -> np.ndarray:
    """Matricea 4x4 care duce direcția d (model) pe -Z."""
    d = d / np.linalg.norm(d)
    if np.allclose(d, JOS):
        return np.eye(4)
    if np.allclose(d, -JOS):
        return trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0])
    return trimesh.geometry.align_vectors(d, JOS)


def pe_placa(m: trimesh.Trimesh, centru=(0.0, 0.0)) -> trimesh.Trimesh:
    """Copie așezată cu z_min = 0 și centrată în XY."""
    m = m.copy()
    b = m.bounds
    m.apply_translation([centru[0] - (b[0, 0] + b[1, 0]) / 2,
                         centru[1] - (b[0, 1] + b[1, 1]) / 2,
                         -b[0, 2]])
    return m


# ---------------------------------------------------------------- verificare

def grosimi(m: trimesh.Trimesh, n: int = 3000, seed: int = 1):
    """Grosimea locală: rază trasă spre interior, pe -normala feței."""
    pts, fi = trimesh.sample.sample_surface(m, n, seed=seed)
    nor = m.face_normals[fi]
    orig = pts - nor * 1e-3
    loc, idx_ray, _ = m.ray.intersects_location(orig, -nor, multiple_hits=False)
    if len(idx_ray) == 0:
        return np.array([])
    return np.linalg.norm(loc - orig[idx_ray], axis=1)


def incape(extinderi, volum) -> bool:
    e = sorted(extinderi[:2])
    v = sorted(volum[:2])
    return e[0] <= v[0] and e[1] <= v[1] and extinderi[2] <= volum[2]


def verifica(m: trimesh.Trimesh, volum, latime_linie: float = 0.42) -> dict:
    ext = m.extents
    r: dict = {
        "triunghiuri": int(len(m.faces)),
        "dimensiuni_mm": [round(float(x), 2) for x in ext],
        "volum_cm3": round(float(abs(m.volume)) / 1000, 2) if m.is_volume else None,
        "inchis_etans": bool(m.is_watertight),
        "normale_consecvente": bool(m.is_winding_consistent),
        "corpuri_separate": int(len(m.split(only_watertight=False))),
        "probleme": [],
        "atentionari": [],
    }
    if max(ext) < 2:
        r["probleme"].append("Modelul are sub 2 mm: probabil e în metri. Încarcă-l cu scara 1000.")
    elif max(ext) < 20:
        r["atentionari"].append("Modelul are sub 20 mm: verifică unitățile (cm? scara 10).")
    if not m.is_watertight:
        r["probleme"].append("Modelul nu e închis (are găuri sau muchii libere): slicerul poate greși pereții.")
    if not m.is_winding_consistent:
        r["probleme"].append("Normalele nu sunt consecvente: unele fețe sunt întoarse.")
    if r["corpuri_separate"] > 1:
        r["atentionari"].append(f"{r['corpuri_separate']} corpuri separate: verifică dacă e voit.")
    rot_ok = incape(ext, volum) or any(incape(np.roll(ext, k), volum) for k in (1, 2))
    r["incape_in_volum"] = bool(rot_ok)
    if not rot_ok:
        r["probleme"].append(
            f"Nu încape în volumul {volum} mm nici rotit pe axe: trebuie tăiat sau scalat.")
    if m.is_watertight:
        g = grosimi(m)
        if len(g):
            prag1, prag2 = latime_linie, 2 * latime_linie
            r["grosime_perete_mm"] = {
                "minima": round(float(g.min()), 2),
                "percentila_1": round(float(np.percentile(g, 1)), 2),
                "mediana": round(float(np.median(g)), 2),
                f"sub_{prag2:.2f}_mm_procent": round(float((g < prag2).mean() * 100), 1),
                f"sub_{prag1:.2f}_mm_procent": round(float((g < prag1).mean() * 100), 1),
            }
            if (g < prag1).mean() > 0.005:
                r["probleme"].append(
                    f"Zone mai subțiri de o linie ({prag1} mm): nu se vor tipări deloc.")
            elif (g < prag2).mean() > 0.01:
                r["atentionari"].append(
                    f"Zone sub două linii ({prag2:.2f} mm): ies fragile; Arachne le tratează mai bine.")
    return r


# ---------------------------------------------------------------- orientare

def sfera_fibonacci(n: int) -> np.ndarray:
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = math.pi * (1 + 5 ** 0.5) * i
    return np.c_[np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)]


def candidati(m: trimesh.Trimesh, n_sfera: int = 240, n_fete: int = 40) -> list[tuple[np.ndarray, str]]:
    out: list[tuple[np.ndarray, str]] = []
    hull = m.convex_hull
    if len(hull.facets):
        ordine = np.argsort(-hull.facets_area)[:n_fete]
        for k in ordine:
            out.append((hull.facets_normal[k], "fata pe placa"))
    for d in sfera_fibonacci(n_sfera):
        out.append((d, "sfera"))
    for k, v in DIRECTII.items():
        out.append((np.asarray(v, float), f"axa {k} jos"))
    # elimină duplicatele (sub 3°)
    pastrate: list[tuple[np.ndarray, str]] = []
    for d, s in out:
        d = d / np.linalg.norm(d)
        if all(np.dot(d, p) < math.cos(math.radians(3)) for p, _ in pastrate):
            pastrate.append((d, s))
    return pastrate


@dataclass(eq=False)
class Evaluare:
    jos: np.ndarray
    sursa: str
    arie_consola: float = 0.0          # mm² proiectată
    volum_suport: float = 0.0          # mm³ estimat
    arie_contact: float = 0.0          # mm² pe placă
    inaltime: float = 0.0
    arie_suport_pe_protejate: float = 0.0
    anizotropie: float = 0.0           # 0 = încărcare în planul straturilor, 1 = le desface
    incape: bool = True
    scor: float = 0.0
    detalii: dict = field(default_factory=dict)


def _evalueaza(m, nor, centre, arii, d, sursa, prag_cos, protejate, incarcare, volum, raze: bool):
    R = rotatie_jos(d)[:3, :3]
    nz = nor @ R.T
    cz = centre @ R.T
    vr = m.vertices @ R.T
    zmin = vr[:, 2].min()
    zc = cz[:, 2] - zmin
    pe_pat = (zc < 0.15) & (nz[:, 2] < -0.985)
    consola = (nz[:, 2] < -prag_cos) & ~pe_pat & (zc > 0.15)
    ev = Evaluare(jos=d, sursa=sursa)
    proj = arii * np.clip(-nz[:, 2], 0, 1)
    ev.arie_contact = float(arii[pe_pat].sum())
    ev.arie_consola = float(proj[consola].sum())
    ev.inaltime = float(np.ptp(vr[:, 2]))
    inalt = zc[consola]
    if raze and consola.any():
        idx = np.nonzero(consola)[0]
        mr = m.copy()
        mr.apply_transform(np.vstack([np.c_[R, np.zeros(3)], [0, 0, 0, 1]]))
        orig = cz[idx] - np.array([0, 0, 1e-3])
        loc, ir, it = mr.ray.intersects_location(orig, np.tile([0, 0, -1.0], (len(idx), 1)),
                                                 multiple_hits=False)
        h = zc[idx].copy()
        if len(ir):
            h[ir] = orig[ir, 2] - loc[:, 2]
            if protejate is not None:
                cade = protejate[it]
                ev.arie_suport_pe_protejate += float(proj[idx[ir[cade]]].sum())
        inalt = h
    ev.volum_suport = float((proj[consola] * inalt).sum())
    if protejate is not None:
        ev.arie_suport_pe_protejate += float(proj[consola & protejate].sum())
        ev.detalii["protejate_pe_placa"] = float(arii[pe_pat & protejate].sum())
    if incarcare is not None:
        ev.anizotropie = float(abs((R @ incarcare)[2]))
    if volum is not None:
        ex = np.ptp(vr, axis=0)
        ev.incape = incape(ex, volum)
    return ev


PONDERI = {
    #             suport  protejate  inaltime  contact  rezistenta
    "echilibrat": (1.0,   2.0,       0.3,      0.3,     1.0),
    "suport":     (1.5,   1.5,       0.1,      0.2,     0.5),
    "calitate":   (0.8,   4.0,       0.1,      0.2,     0.5),
    "viteza":     (1.0,   1.0,       1.0,      0.2,     0.5),
    "rezistenta": (0.6,   1.5,       0.2,      0.3,     3.0),
}


def orienteaza(m: trimesh.Trimesh, *, unghi_prag: float = 30.0, fete_protejate=None,
               toleranta_protejate: float = 25.0, directie_incarcare=None,
               prioritate: str = "echilibrat", volum=None, extra: list | None = None,
               nr_rafinate: int = 14) -> list[Evaluare]:
    """Evaluează orientările și le întoarce ordonate (cea mai bună prima).

    unghi_prag: suprafețele care coboară sub acest unghi față de orizontală cer suport
    (ca „threshold angle” din OrcaSlicer).
    """
    nor = m.face_normals
    centre = m.triangles_center
    arii = m.area_faces
    prag_cos = math.cos(math.radians(unghi_prag))
    prot = None
    if fete_protejate:
        prot = np.zeros(len(nor), bool)
        c = math.cos(math.radians(toleranta_protejate))
        for v in fete_protejate:
            prot |= nor @ directie(v) > c
    inc = directie(directie_incarcare) if directie_incarcare is not None else None
    cand = candidati(m)
    for d, s in (extra or []):
        cand.insert(0, (np.asarray(d, float) / np.linalg.norm(d), s))
    rapide = [_evalueaza(m, nor, centre, arii, d, s, prag_cos, prot, inc, volum, False) for d, s in cand]
    w = PONDERI.get(prioritate, PONDERI["echilibrat"])

    def scor(e: Evaluare) -> float:
        s = (w[0] * e.volum_suport / max(abs(m.volume), 1e-9) if m.is_volume else w[0] * e.arie_consola / m.area)
        s += w[1] * e.arie_suport_pe_protejate / m.area * 4
        # o față protejată pe placă ia textura plăcii și „piciorul de elefant”: penalizare mică
        s += w[1] * e.detalii.get("protejate_pe_placa", 0.0) / m.area * 1.5
        s += w[2] * e.inaltime / max(m.extents.max(), 1e-9)
        s += w[3] * (1 - min(e.arie_contact / max(m.area * 0.05, 1e-9), 1))
        s += w[4] * e.anizotropie
        # sprijin pe o muchie sau un vârf: primul strat nu se prinde de placă
        prag_contact = max(40.0, 0.01 * m.area)
        e.detalii["stabil"] = e.arie_contact >= prag_contact
        if not e.detalii["stabil"]:
            s += 1.5
        if not e.incape:
            s += 100
        return s

    for e in rapide:
        e.scor = scor(e)
    rapide.sort(key=lambda e: e.scor)
    # rafinare cu raze (suportul se oprește pe piesă, nu doar pe placă)
    alese = rapide[:nr_rafinate] + [e for e in rapide if e.sursa.startswith("OrcaSlicer")]
    fine = []
    vazute = set()
    for e in alese:
        k = tuple(np.round(e.jos, 4))
        if k in vazute:
            continue
        vazute.add(k)
        f = _evalueaza(m, nor, centre, arii, e.jos, e.sursa, prag_cos, prot, inc, volum, True)
        f.scor = scor(f)
        fine.append(f)
    fine.sort(key=lambda e: e.scor)
    return fine


def aplica_orientare(m: trimesh.Trimesh, jos: np.ndarray, centru=(0.0, 0.0)) -> trimesh.Trimesh:
    r = m.copy()
    r.apply_transform(rotatie_jos(jos))
    return pe_placa(r, centru)


def rezumat(e: Evaluare, m: trimesh.Trimesh) -> dict:
    jos = e.jos
    eticheta = next((k for k, v in DIRECTII.items() if np.dot(jos, v) > 0.999), None)
    return {
        "sursa": e.sursa,
        "directia_jos_in_model": eticheta or [round(float(x), 3) for x in jos],
        "volum_suport_estimat_cm3": round(e.volum_suport / 1000, 2),
        "arie_in_consola_cm2": round(e.arie_consola / 100, 1),
        "arie_contact_placa_cm2": round(e.arie_contact / 100, 1),
        "inaltime_mm": round(e.inaltime, 1),
        "suport_pe_fete_protejate_cm2": round(e.arie_suport_pe_protejate / 100, 2),
        "fete_protejate_pe_placa_cm2": round(e.detalii.get("protejate_pe_placa", 0.0) / 100, 2),
        "anizotropie_incarcare": round(float(e.anizotropie), 2),
        "incape": bool(e.incape),
        "sta_stabil_pe_placa": bool(e.detalii.get("stabil", True)),
        "scor": round(float(e.scor), 3),
    }


# ---------------------------------------------------------------- imagini

_ETICHETE = {
    "ro": {"varianta": "Varianta", "suport": "suport", "sus": "de sus", "jos": "de dedesubt", "surse": {},
           "legenda": "roșu = cere suport · verde = pe placă · albastru = fețe protejate · "
                      "rândul de jos: privit de dedesubt"},
    "en": {"varianta": "Option", "suport": "support", "sus": "from above", "jos": "from below",
           "surse": {"fata pe placa": "face on bed", "sfera": "sphere"},
           "legenda": "red = needs support · green = on the bed · blue = protected faces · "
                      "bottom row: seen from below"},
}

def imagine_variante(m: trimesh.Trimesh, evaluari: list[Evaluare], unghi_prag: float,
                     fete_protejate, toleranta_protejate: float, cale_png: Path,
                     max_fete: int = 30000, limba: str = "ro") -> Path:
    """Imaginea variantelor; limba "ro" sau "en" pentru etichete."""
    T = _ETICHETE.get(limba, _ETICHETE["ro"])
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    baza = m
    if len(m.faces) > max_fete:
        try:
            baza = m.simplify_quadric_decimation(face_count=max_fete)
        except Exception:
            baza = m
    # triunghiurile mari strică ordinea de desenare din matplotlib: le subdivizăm
    try:
        v, f = trimesh.remesh.subdivide_to_size(baza.vertices, baza.faces,
                                                max_edge=float(baza.extents.max()) / 28, max_iter=8)
        if len(f) <= 3 * max_fete:
            baza = trimesh.Trimesh(v, f, process=False)
    except Exception:
        pass
    prot_dir = [directie(v) for v in (fete_protejate or [])]
    n = len(evaluari)
    fig = plt.figure(figsize=(3.6 * n, 7.4), dpi=110)
    prag_cos = math.cos(math.radians(unghi_prag))
    orig_n = baza.face_normals
    for i, e in enumerate(evaluari):
        r = aplica_orientare(baza, e.jos)
        nz = r.face_normals[:, 2]
        zc = r.triangles_center[:, 2]
        cul = np.tile([0.80, 0.79, 0.76, 1.0], (len(r.faces), 1))
        if prot_dir:
            c = math.cos(math.radians(toleranta_protejate))
            p = np.zeros(len(r.faces), bool)
            for v in prot_dir:
                p |= orig_n @ v > c
            cul[p] = [0.30, 0.50, 0.88, 1.0]
        cons = (nz < -prag_cos) & (zc > 0.15)
        cul[cons] = [0.88, 0.25, 0.2, 1.0]
        pat = (zc < 0.15) & (nz < -0.985)
        cul[pat] = [0.28, 0.68, 0.32, 1.0]
        b = r.bounds
        c = b.mean(axis=0)
        h = (b[1] - b[0]).max() / 2
        for rand, (elev, eticheta) in enumerate(((24, T["sus"]), (-28, T["jos"]))):
            ax = fig.add_subplot(2, n, rand * n + i + 1, projection="3d")
            lumina = np.array([0.3, -0.5, 0.8]) if elev > 0 else np.array([0.3, -0.5, -0.8])
            lum = 0.5 + 0.5 * np.clip(r.face_normals @ (lumina / np.linalg.norm(lumina)), 0, 1)
            cc = cul.copy()
            cc[:, :3] *= lum[:, None]
            ax.add_collection3d(Poly3DCollection(r.triangles, facecolors=cc, edgecolors="none",
                                                 linewidths=0))
            # placa
            ax.plot([c[0] - h, c[0] + h, c[0] + h, c[0] - h, c[0] - h],
                    [c[1] - h, c[1] - h, c[1] + h, c[1] + h, c[1] - h], [0] * 5, color="#999", lw=0.6)
            ax.set_xlim(c[0] - h, c[0] + h)
            ax.set_ylim(c[1] - h, c[1] + h)
            ax.set_zlim(0, 2 * h)
            ax.set_box_aspect((1, 1, 1))
            ax.view_init(elev=elev, azim=-60)
            ax.set_axis_off()
            if rand == 0:
                sursa = T["surse"].get(e.sursa, e.sursa)
                if limba == "en" and sursa.startswith("axa "):
                    sursa = f"axis {sursa[4:].replace(' jos', '')} down"
                ax.set_title(f"{T['varianta']} {i + 1} · {sursa}\n{T['suport']} ≈ {e.volum_suport / 1000:.1f} cm³ · "
                             f"h {e.inaltime:.0f} mm", fontsize=8.5)
            else:
                ax.set_title(eticheta, fontsize=7.5, color="#666")
    fig.text(0.5, 0.012, T["legenda"], ha="center", fontsize=8, color="#444")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    cale_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(cale_png, transparent=False, facecolor="white")
    plt.close(fig)
    return cale_png


# ---------------------------------------------------------------- tăiere

def taie(m: trimesh.Trimesh, punct, normala) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    n = directie(normala)
    p = np.asarray(punct, float)
    a = trimesh.intersections.slice_mesh_plane(m, n, p, cap=True)
    b = trimesh.intersections.slice_mesh_plane(m, -n, p, cap=True)
    if a is None or b is None or len(a.faces) == 0 or len(b.faces) == 0:
        raise ValueError("Planul nu taie modelul.")
    return a, b
