"""Probă de capăt la capăt: construiește o arcadă de test și trece prin uneltele MCP.

Rulare: .venv\\Scripts\\python.exe teste\\proba.py
"""
import asyncio
import json
import sys
from pathlib import Path

import numpy as np
import trimesh

AICI = Path(__file__).resolve().parent
sys.path.insert(0, str(AICI.parent))
sys.stdout.reconfigure(encoding="utf-8")

import server  # noqa: E402


def arcada(cale: Path):
    """Doi stâlpi, arc semicircular, cornișă în consolă – lungimea pe X, fațada spre -Y."""
    baza = trimesh.creation.box((80, 20, 4)); baza.apply_translation((0, 0, 2))
    st1 = trimesh.creation.box((12, 16, 40)); st1.apply_translation((-30, 0, 24))
    st2 = st1.copy(); st2.apply_translation((60, 0, 0))
    bloc = trimesh.creation.box((72, 16, 26)); bloc.apply_translation((0, 0, 57))
    gol = trimesh.creation.cylinder(radius=24, height=30, sections=96)
    gol.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
    gol.apply_translation((0, 0, 44))
    cornisa = trimesh.creation.box((90, 28, 4)); cornisa.apply_translation((0, -2, 72))
    m = trimesh.boolean.union([baza, st1, st2, bloc, cornisa])
    m = trimesh.boolean.difference([m, gol])
    m.export(cale)
    return m


async def unealta(nume, **arg):
    r = await server.mcp.call_tool(nume, arg)
    print(f"\n=== {nume}")
    for x in getattr(r, "content", []) or []:
        print(getattr(x, "text", None) or f"[{type(x).__name__}]")
    if getattr(r, "is_error", False):
        print("EROARE")
    return r


async def main():
    d = AICI / "date"
    d.mkdir(exist_ok=True)
    m = arcada(d / "arcada.stl")
    print("arcada:", m.is_watertight, m.extents)
    await unealta("verifica_model", cale=str(d / "arcada.stl"))
    await unealta("orienteaza", cale=str(d / "arcada.stl"), fete_protejate=["-Y"], nr_variante=3,
                  feliaza_variantele=True)
    await unealta("orienteaza", cale=str(d / "arcada.stl"), imprimanta_cheie="m300", nr_variante=3,
                  cu_orca=False, folder=str(d / "print_m300"))
    await unealta("compara_setari", cale=str(d / "print" / "arcada_orientare_1.stl"), variante=[
        {"eticheta": "standard"},
        {"eticheta": "rapid", "proces": "0.24mm Standard @BBL H2D",
         "setari_proces": {"sparse_infill_pattern": "lightning", "sparse_infill_density": "8%"}},
        {"eticheta": "fin", "proces": "0.12mm Fine @BBL H2D",
         "setari_proces": {"ironing_type": "top", "seam_position": "back"}},
    ])
    await unealta("taie_model", cale=str(d / "arcada.stl"), punct=[0, 0, 44], normala="+Z")
    await unealta("profile_orca", cauta="H2D PLA", tip="filament")
    try:
        await unealta("imprimanta_stare")
    except Exception as e:
        print("imprimanta_stare (așteptat fără config):", e)


asyncio.run(main())
