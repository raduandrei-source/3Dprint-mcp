"""Profilurile Bambu din sursa OrcaSlicer (JSON), aduse la forma completă.

OrcaSlicer 2.5 din linia de comandă nu aplică valorile unui profil de sistem numit
prin "from": "system" (pune doar numele). De aceea rezolvăm aici lanțul „inherits”
și îi dăm slicerului profiluri complete, fără moștenire.
Sursa: profile/_sursa/resources/profiles/BBL (depozitul OrcaSlicer, aceeași versiune).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

TIPURI = ("machine", "process", "filament")


class Profile:
    def __init__(self, radacina: Path):
        self.radacina = Path(radacina)
        if not (self.radacina / "machine").is_dir():
            raise FileNotFoundError(
                f"Nu găsesc profilurile JSON în {self.radacina}. "
                "Rulează instalare.ps1 (descarcă profilurile OrcaSlicer).")
        self.dupa_nume: dict[str, dict[str, dict]] = {t: {} for t in TIPURI}
        for t in TIPURI:
            for f in (self.radacina / t).rglob("*.json"):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                n = d.get("name")
                if n:
                    self.dupa_nume[t][n] = d

    def lista(self, tip: str) -> list[str]:
        return sorted(n for n, d in self.dupa_nume[tip].items()
                      if str(d.get("instantiation", "true")).lower() == "true")

    def complet(self, tip: str, nume: str) -> dict:
        if nume not in self.dupa_nume[tip]:
            apropiate = [n for n in self.lista(tip) if all(w.lower() in n.lower() for w in nume.split()[:2])][:8]
            raise KeyError(f"Profil {tip} inexistent: „{nume}”. Apropiate: {apropiate}")
        lant = []
        n = nume
        vazute = set()
        while n:
            if n in vazute:
                raise ValueError(f"Moștenire circulară la {n}")
            vazute.add(n)
            d = self.dupa_nume[tip].get(n)
            if d is None:
                raise KeyError(f"Profilul „{lant[-1].get('name') if lant else nume}” moștenește „{n}”, care lipsește.")
            lant.append(d)
            n = d.get("inherits")
        rez: dict = {}
        for d in reversed(lant):
            rez.update(d)
        rez.pop("inherits", None)
        rez["name"] = nume
        rez["from"] = "User"
        rez["type"] = tip
        rez["instantiation"] = "true"
        return rez

    def compatibile(self, imprimanta: str, tip: str) -> list[str]:
        """Profilurile de proces/filament declarate compatibile cu imprimanta."""
        out = []
        for n in self.lista(tip):
            try:
                d = self.complet(tip, n)
            except (KeyError, ValueError):
                continue
            cp = d.get("compatible_printers") or []
            if imprimanta in cp:
                out.append(n)
        return out


@lru_cache(maxsize=2)
def incarca(radacina: str) -> Profile:
    return Profile(Path(radacina))
