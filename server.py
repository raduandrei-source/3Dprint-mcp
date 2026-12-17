"""MCP de imprimare 3D: verificare, orientare, feliere (OrcaSlicer) și imprimanta Bambu.

Pornire: .venv\\Scripts\\python.exe server.py   (stdio)
"""
from __future__ import annotations

import json
import shutil
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

VERSIUNE = "0.1.0"
AICI = Path(__file__).resolve().parent
sys.path.insert(0, str(AICI))

import functools  # noqa: E402

from mcp.server.mcpserver import Image, MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from print_mcp import bambu, geometrie as geo, orca, stick  # noqa: E402

INSTRUCTIUNI = """\
Unelte pentru imprimarea 3D: Bambu Lab H2D (felierea în OrcaSlicer, trimiterea \
prin rețeaua locală) și Zortrax M300 (felierea rămâne în Z-SUITE; aici doar pregătirea STL-ului).
Unități: milimetri, Z în sus. O orientare se descrie prin fața/direcția modelului care ajunge jos pe placă.
Ordinea obișnuită: verifica_model → orienteaza (opțional cu fete_protejate) → feliaza / compara_setari \
→ imprimanta_trimite_fisier → imprimanta_porneste. Fără rețea: feliaza → copiaza_pe_stick, iar utilizatorul \
pornește printarea de pe ecranul imprimantei.
imprimanta_porneste și imprimanta_comanda mișcă o mașină reală: apelează-le numai după ce utilizatorul a \
confirmat în chat fișierul, placa și filamentul (sau acțiunea). Răspunde în limba utilizatorului."""

_server = MCPServer("print", instructions=INSTRUCTIUNI, version=VERSIUNE)


class _Unelte:
    """Ca mcp.tool(), dar orice eroare ajunge la Claude cu mesajul ei (în română)."""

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


mcp = _Unelte(_server)


# ---------------------------------------------------------------- utilitare

def cfg() -> dict:
    """config.json, creat la prima rulare din config.exemplu.json (config.json nu intră în git:
    ține codul de acces al imprimantei)."""
    c = AICI / "config.json"
    if not c.exists():
        shutil.copyfile(AICI / "config.exemplu.json", c)
    return json.loads(c.read_text(encoding="utf-8"))


def imprimanta(cheie: str | None) -> tuple[str, dict]:
    c = cfg()
    k = (cheie or c.get("imprimanta_implicita", "h2d")).lower()
    if k not in c["imprimante"]:
        raise ValueError(f"Imprimantă necunoscută „{cheie}”. Am: {', '.join(c['imprimante'])}")
    return k, c["imprimante"][k]


def folder_iesire(model: Path, folder: str | None) -> Path:
    if folder:
        f = Path(folder)
    elif model.parent.name.lower() == "print":
        f = model.parent
    else:
        f = model.parent / "print"
    f.mkdir(parents=True, exist_ok=True)
    return f


def _felie(imp: dict, modele, *, folder: Path, nume: str, proces=None, filamente=None,
           setari_proces=None, setari_filament=None, orienteaza=False, aranjeaza=True, timeout=900):
    c = cfg()
    o = imp["orca"]
    return orca.feliaza([str(m) for m in modele], imprimanta=o["imprimanta"], proces=proces or o["proces"],
                        filamente=filamente or [o["filament"]], setari_proces=setari_proces,
                        setari_filament=setari_filament, orienteaza=orienteaza, aranjeaza=aranjeaza,
                        folder=folder, nume=nume, orca_cale=c.get("orca_cale"), placa=o.get("placa"),
                        profile_cale=c.get("profile_json"), timeout=timeout)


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


def _rezumat_feliere(r: dict) -> dict:
    o = {"fisier": r["fisier"], "durata_feliere_s": r.get("durata_feliere_s"),
         "in_afara_placii": r.get("in_afara_placii"), "suport_folosit": r.get("suport_folosit"),
         "profiluri": r.get("profiluri")}
    for p in r.get("placi", []):
        o.setdefault("placi", []).append({k: p.get(k) for k in (
            "placa", "timp_estimat", "straturi", "filament_grame", "filament_grame_total",
            "filament_mm", "setari")})
    return o


def _orca_orientare(model: Path, c: dict) -> np.ndarray | None:
    """Direcția „jos” aleasă de auto-orientarea OrcaSlicer, în coordonatele modelului."""
    imp = next((v for v in c["imprimante"].values() if v.get("tip") == "bambu" and "orca" in v), None)
    if imp is None:
        return None
    with tempfile.TemporaryDirectory(prefix="orca_or_") as t:
        try:
            r = _felie(imp, [model], folder=Path(t), nume="orient", orienteaza=True, aranjeaza=False,
                       timeout=600)
        except Exception:
            return None
        rot = r.get("rotatii") or []
    if not rot:
        return None
    R = np.array(rot[0])
    d = R.T @ np.array([0.0, 0.0, -1.0])
    return d / np.linalg.norm(d)


# ---------------------------------------------------------------- unelte: model

@mcp.tool()
def verifica_model(cale: str, imprimanta_cheie: str | None = None, scara: float = 1.0) -> str:
    """Verifică un STL/OBJ/3MF/PLY înainte de imprimare: unități, dacă e închis, normale,
    corpuri separate, dacă încape în volumul imprimantei, grosimea pereților față de lățimea liniei.

    imprimanta_cheie: „h2d” sau „m300” (din config.json). scara: 1000 dacă modelul e în metri.
    """
    k, imp = imprimanta(imprimanta_cheie)
    m = geo.incarca(cale, scara)
    r = geo.verifica(m, imp["volum_mm"], imp.get("latime_linie", 0.42))
    r["imprimanta"] = imp["nume"]
    return _json(r)


@mcp.tool()
def orienteaza(cale: str, imprimanta_cheie: str | None = None, fete_protejate: list | None = None,
               directie_incarcare: str | list | None = None, prioritate: str = "echilibrat",
               unghi_prag: float | None = None, nr_variante: int = 4, cu_orca: bool = True,
               feliaza_variantele: bool = False, scara: float = 1.0, folder: str | None = None):
    """Caută orientarea cu cele mai puține suporturi și scrie câte un STL rotit pentru fiecare variantă
    bună, plus o imagine (roșu = cere suport, verde = pe placă, albastru = fețe protejate).

    fete_protejate: fețele care trebuie să iasă curate, ca direcții ale normalei în coordonatele
      modelului: ["+Y", "-X"] sau [[0, 0.7, 0.7]]. Nu primesc suport și nu stau pe placă.
    directie_incarcare: direcția din care e solicitată piesa („+Z”...); o ține în planul straturilor.
    prioritate: echilibrat | suport | calitate | viteza | rezistenta.
    unghi_prag: unghiul față de orizontală sub care o suprafață cere suport (implicit din config, 30°).
    cu_orca: adaugă ca variantă și auto-orientarea din OrcaSlicer.
    feliaza_variantele: feliază fiecare variantă în OrcaSlicer (cu suport tree) și dă timpul și
      gramele reale. Merge doar pentru imprimantele Bambu.
    Pentru Zortrax M300, STL-urile rotite se deschid direct în Z-SUITE (păstrează orientarea).
    """
    k, imp = imprimanta(imprimanta_cheie)
    c = cfg()
    model = Path(cale)
    m = geo.incarca(model, scara)
    prag = float(unghi_prag if unghi_prag is not None else imp.get("unghi_prag", 30))
    extra = []
    if cu_orca and scara == 1.0:
        d = _orca_orientare(model, c)
        if d is not None:
            extra.append((d, "OrcaSlicer auto-orient"))
    ev = geo.orienteaza(m, unghi_prag=prag, fete_protejate=fete_protejate,
                        directie_incarcare=directie_incarcare, prioritate=prioritate,
                        volum=imp["volum_mm"], extra=extra)
    alese = ev[:max(1, nr_variante)]
    orca_ev = next((e for e in ev if e.sursa.startswith("OrcaSlicer")), None)
    if orca_ev is not None and orca_ev not in alese:
        alese.append(orca_ev)
    out = folder_iesire(model, folder)
    variante = []
    for i, e in enumerate(alese, 1):
        r = geo.rezumat(e, m)
        r["varianta"] = i
        stl = out / f"{model.stem}_orientare_{i}.stl"
        geo.aplica_orientare(m, e.jos).export(stl)
        r["stl"] = str(stl)
        variante.append(r)
    png = geo.imagine_variante(m, alese, prag, fete_protejate, 25.0, out / f"{model.stem}_orientari.png")
    if feliaza_variantele:
        if imp.get("tip") != "bambu":
            for v in variante:
                v["feliere"] = "Doar pentru Bambu; pentru Zortrax feliază în Z-SUITE."
        else:
            for v in variante:
                try:
                    r = _felie(imp, [v["stl"]], folder=out, nume=f"{model.stem}_orientare_{v['varianta']}",
                               setari_proces={"enable_support": "1", "support_type": "tree(auto)",
                                              "support_threshold_angle": str(int(prag))})
                    p = r["placi"][0]
                    v["feliere"] = {"timp": p.get("timp_estimat"), "grame": p.get("filament_grame_total"),
                                    "straturi": p.get("straturi"), "fisier": r["fisier"]}
                except Exception as ex:
                    v["feliere"] = f"eroare: {ex}"
    rez = {"imprimanta": imp["nume"], "unghi_prag": prag, "prioritate": prioritate,
           "fete_protejate": fete_protejate, "variante": variante, "imagine": str(png),
           "nota": "Volumul de suport e o estimare geometrică (coloane verticale sub consolă); "
                   "felierea dă cifra reală."}
    return [_json(rez), Image(path=png)]


@mcp.tool()
def taie_model(cale: str, punct: list[float], normala: str | list[float], scara: float = 1.0,
               folder: str | None = None) -> str:
    """Taie modelul cu un plan (punct și normală, în mm, coordonatele modelului) și închide
    tăieturile. Scrie două STL-uri: _parte_A (spre normală) și _parte_B. Folosește-l când nicio
    orientare nu scapă de suporturi sau când piesa nu încape."""
    model = Path(cale)
    m = geo.incarca(model, scara)
    a, b = geo.taie(m, punct, normala)
    out = folder_iesire(model, folder)
    fa, fb = out / f"{model.stem}_parte_A.stl", out / f"{model.stem}_parte_B.stl"
    a.export(fa)
    b.export(fb)
    return _json({"parte_A": {"stl": str(fa), "dimensiuni_mm": a.extents.round(1).tolist(), "inchis": a.is_watertight},
                  "parte_B": {"stl": str(fb), "dimensiuni_mm": b.extents.round(1).tolist(), "inchis": b.is_watertight}})


# ---------------------------------------------------------------- unelte: OrcaSlicer

@mcp.tool()
def profile_orca(cauta: str = "H2D", tip: str | None = None) -> str:
    """Listează profilurile de sistem Bambu din OrcaSlicer care conțin textul „cauta”.
    tip: machine | process | filament (implicit toate). Numele se dau exact la feliaza."""
    P = orca.profile(cfg().get("profile_json"))
    cuv = [w.lower() for w in cauta.split()]
    out = {}
    for t in ("machine", "process", "filament"):
        if tip and t != tip:
            continue
        out[t] = [x for x in P.lista(t) if all(w in x.lower() for w in cuv)]
    return _json(out)


@mcp.tool()
def feliaza(modele: list[str], imprimanta_cheie: str | None = None, proces: str | None = None,
            filamente: list[str] | None = None, setari_proces: dict | None = None,
            setari_filament: dict | None = None, orienteaza_auto: bool = False,
            nume: str | None = None, folder: str | None = None) -> str:
    """Feliază unul sau mai multe modele în OrcaSlicer pentru imprimanta Bambu și scrie un
    .gcode.3mf gata de trimis. Dă timpul, straturile, filamentul (mm și grame) și setările-cheie.

    proces / filamente: nume exacte de profil (vezi profile_orca); implicit cele din config.json.
      Mai multe filamente = sloturi AMS 1, 2, ...
    setari_proces: chei OrcaSlicer suprascrise, de ex. {"layer_height": "0.16",
      "sparse_infill_density": "10%", "sparse_infill_pattern": "lightning", "enable_support": "1",
      "support_type": "tree(auto)", "support_style": "organic" | "tree_slim" | "tree_strong" |
      "tree_hybrid" (la copac, „default” = organic), "wall_loops": "3", "ironing_type": "top", "seam_position": "back",
      "adaptive_layer_height": "1", "wall_generator": "arachne", "outer_wall_speed": "120"}.
    orienteaza_auto: lasă OrcaSlicer să rotească modelele (altfel păstrează orientarea din fișier).
    """
    k, imp = imprimanta(imprimanta_cheie)
    if imp.get("tip") != "bambu":
        raise ValueError(f"{imp['nume']} nu se feliază în OrcaSlicer. Folosește orienteaza și Z-SUITE.")
    m0 = Path(modele[0])
    out = folder_iesire(m0, folder)
    r = _felie(imp, modele, folder=out, nume=nume or m0.stem, proces=proces, filamente=filamente,
               setari_proces=setari_proces, setari_filament=setari_filament, orienteaza=orienteaza_auto)
    return _json(_rezumat_feliere(r))


@mcp.tool()
def compara_setari(cale: str, variante: list[dict], imprimanta_cheie: str | None = None,
                   folder: str | None = None) -> str:
    """Feliază același model cu mai multe seturi de setări și pune alături timpul, gramele și straturile.

    variante: [{"eticheta": "rapid", "proces": "0.24mm Standard @BBL H2D",
                "setari_proces": {"sparse_infill_pattern": "lightning"}}, {"eticheta": "fin", ...}]
      Fiecare câmp în afară de eticheta e opțional (lipsă = profilul implicit din config).
    """
    k, imp = imprimanta(imprimanta_cheie)
    if imp.get("tip") != "bambu":
        raise ValueError("Compararea prin feliere merge doar pentru imprimantele Bambu.")
    c = cfg()
    model = Path(cale)
    out = folder_iesire(model, folder)
    tabel = []
    for i, v in enumerate(variante, 1):
        et = v.get("eticheta") or f"v{i}"
        sigur = re.sub(r"[^\w\-]+", "_", et)
        try:
            r = _felie(imp, [model], folder=out, nume=f"{model.stem}_{sigur}", proces=v.get("proces"),
                       filamente=v.get("filamente"), setari_proces=v.get("setari_proces"),
                       setari_filament=v.get("setari_filament"))
            p = r["placi"][0]
            tabel.append({"eticheta": et, "timp": p.get("timp_estimat"), "timp_secunde": p.get("timp_secunde"),
                          "grame": p.get("filament_grame_total"), "straturi": p.get("straturi"),
                          "suport_folosit": r.get("suport_folosit"), "fisier": r["fisier"],
                          "setari": p.get("setari")})
        except Exception as ex:
            tabel.append({"eticheta": et, "eroare": str(ex)})
    ok = [t for t in tabel if t.get("timp_secunde")]
    if ok:
        ref = ok[0]["timp_secunde"]
        for t in ok:
            t["timp_fata_de_prima_procent"] = round(100 * t["timp_secunde"] / ref)
    return _json(tabel)


@mcp.tool()
def deschide_in_orca(modele: list[str], imprimanta_cheie: str | None = None, proces: str | None = None,
                     filamente: list[str] | None = None, setari_proces: dict | None = None,
                     setari_filament: dict | None = None, orienteaza_auto: bool = False,
                     nume: str | None = None, folder: str | None = None, deschide: bool = True) -> str:
    """Scrie un proiect OrcaSlicer nefeliat (.3mf) cu modelele așezate pe placă și cu exact aceste
    setări, apoi îl deschide în fereastra OrcaSlicer. Acolo utilizatorul vede piesa pe profilurile
    Bambu, cu setările schimbate marcate, le poate modifica și feliază singur.

    Primește aceiași parametri ca feliaza: pentru a deschide ce ai feliat, dă aceleași modele,
    proces, filamente și setări. deschide=False doar scrie proiectul.
    """
    k, imp = imprimanta(imprimanta_cheie)
    if imp.get("tip") != "bambu":
        raise ValueError(f"{imp['nume']} nu se feliază în OrcaSlicer. Folosește orienteaza și Z-SUITE.")
    c = cfg()
    o = imp["orca"]
    m0 = Path(modele[0])
    out = folder_iesire(m0, folder)
    r = orca.proiect([str(m) for m in modele], imprimanta=o["imprimanta"], proces=proces or o["proces"],
                     filamente=filamente or [o["filament"]], setari_proces=setari_proces,
                     setari_filament=setari_filament, orienteaza=orienteaza_auto, folder=out,
                     nume=f"{nume or m0.stem}_proiect", orca_cale=c.get("orca_cale"), placa=o.get("placa"),
                     profile_cale=c.get("profile_json"))
    if deschide:
        orca.deschide(r["fisier"], c.get("orca_cale"))
    r["deschis_in_orca"] = deschide
    r["nota"] = ("În OrcaSlicer setările schimbate apar marcate față de profilul Bambu. Dacă Orca întreabă "
                 "ce face cu presetările din proiect, alege să le păstreze (Keep / Use project presets).")
    return _json(r)


# ---------------------------------------------------------------- unelte: stick USB

@mcp.tool()
def stickuri_usb() -> str:
    """Listează stickurile USB conectate la calculator: literă, nume, sistem de fișiere, spațiu liber
    și dacă merg în H2D (FAT32 sau exFAT)."""
    return _json([{k: v for k, v in s.items() if k != "liber_octeti"} for s in stick.stickuri()])


@mcp.tool()
def copiaza_pe_stick(cale: str, unitate: str | None = None, suprascrie: bool = False,
                     scoate_dupa: bool = False) -> str:
    """Copiază un fișier de imprimare în rădăcina stickului USB și verifică copia (SHA-256 și,
    la 3MF, că arhiva e întreagă și feliată). Pentru H2D: .gcode.3mf de la feliaza, pornit apoi din
    meniul de fișiere al imprimantei. Pentru Zortrax: .zcode exportat din Z-SUITE.

    unitate: „E:”; dacă lipsește și e un singur stick, îl folosește pe acela.
    suprascrie: înlocuiește un fișier cu același nume (altfel refuză și spune ce e acolo).
    scoate_dupa: scoatere în siguranță din Windows după copiere.
    """
    s = stick.alege(unitate)
    r = stick.copiaza_in(Path(cale), Path(s["unitate"] + "\\"), suprascrie=suprascrie, liber=s["liber_octeti"])
    r["stick"] = {k: v for k, v in s.items() if k != "liber_octeti"}
    if not s["bun_pentru_h2d"] and r["fisier"]["tip"].startswith("Bambu"):
        r["atentie"] = (f"Stickul e {s['sistem_fisiere']}: H2D citește doar FAT32 sau exFAT. "
                        "Formatează-l exFAT înainte.")
    if r["mb_pe_secunda"] < 10 and r["mb"] > 20:
        r["atentie_viteza"] = "Stickul scrie sub 10 MB/s; Bambu cere peste 10 MB/s pentru H2D."
    if scoate_dupa:
        ok, motiv = stick.scoate(s["unitate"])
        r["scos_in_siguranta"] = ok
        if not ok:
            r["nota_scoatere"] = motiv + ". " + _NOTA_SCOATERE
    return _json(r)


@mcp.tool()
def scoate_stick(unitate: str) -> str:
    """Scoaterea în siguranță a stickului (ca „Eject” din Explorer)."""
    s = stick.alege(unitate)
    ok, motiv = stick.scoate(s["unitate"])
    return _json({"unitate": s["unitate"], "scos": ok,
                  "nota": None if ok else motiv + ". " + _NOTA_SCOATERE})


_NOTA_SCOATERE = ("Închide ferestrele și fișierele deschise de pe stick și reîncearcă. Copia făcută de "
                  "copiaza_pe_stick e deja scrisă pe stick (fsync) și verificată; cu politica implicită a "
                  "Windows pentru stickuri („Quick removal”) se poate scoate și așa.")


# ---------------------------------------------------------------- unelte: imprimanta Bambu

@mcp.tool()
def imprimanta_stare(brut: bool = False) -> str:
    """Starea imprimantei Bambu din rețeaua locală: ce printează, procent, timp rămas, straturi,
    temperaturi, erori HMS, filamentele din AMS. brut=True dă tot raportul MQTT."""
    return _json(bambu.stare(cfg(), brut))


@mcp.tool()
def imprimanta_fisiere() -> str:
    """Listează fișierele de pe stocarea imprimantei Bambu (prin FTPS)."""
    return _json(bambu.listeaza_fisiere(cfg()))


@mcp.tool()
def imprimanta_trimite_fisier(cale: str) -> str:
    """Urcă un .gcode.3mf pe imprimanta Bambu (FTPS). Nu pornește printarea."""
    p = Path(cale)
    if not p.name.endswith(".3mf"):
        raise ValueError("Trimite fișierul .gcode.3mf scris de feliaza.")
    with zipfile.ZipFile(p) as z:
        if not any(re.fullmatch(r"Metadata/plate_\d+\.gcode", n) for n in z.namelist()):
            raise ValueError("Fișierul 3MF nu e feliat (nu conține Metadata/plate_N.gcode).")
    return _json(bambu.trimite_fisier(cfg(), p))


@mcp.tool()
def imprimanta_porneste(fisier: str, placa: int = 1, foloseste_ams: bool = True,
                        mapare_ams: list[int] | None = None, nivelare: bool = True,
                        timelapse: bool = False) -> str:
    """PORNEȘTE O PRINTARE REALĂ pe imprimanta Bambu, din fișierul urcat deja cu
    imprimanta_trimite_fisier. Apelează numai după ce utilizatorul a confirmat în chat fișierul, placa
    și filamentul. mapare_ams: pentru fiecare filament din fișier, tava AMS (0–3 = AMS 1,
    4–7 = AMS 2...; 254 = bobina externă). Cere Developer Mode activat pe imprimantă."""
    return _json(bambu.porneste(cfg(), fisier, placa=placa, foloseste_ams=foloseste_ams,
                                mapare_ams=mapare_ams, nivelare=nivelare, timelapse=timelapse))


@mcp.tool()
def imprimanta_comanda(actiune: str) -> str:
    """Pauză, reluare sau oprire a printării curente: actiune = pauza | reia | stop.
    „stop” anulează printarea definitiv. Numai după confirmarea utilizatorului în chat."""
    return _json(bambu.comanda(cfg(), actiune))


if __name__ == "__main__":
    _server.run("stdio")
