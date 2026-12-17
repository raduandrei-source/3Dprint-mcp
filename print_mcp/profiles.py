"""Bambu profiles from the OrcaSlicer source (JSON), flattened into complete profiles.

OrcaSlicer 2.5 on the command line does not apply the values of a system profile named
through "from": "system" (it keeps only the name). So we resolve the "inherits" chain here
and hand the slicer complete profiles, with no inheritance left.
Source: profiles/_source/resources/profiles/BBL (the OrcaSlicer repository, same version).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

KINDS = ("machine", "process", "filament")


class Profiles:
    def __init__(self, root: Path):
        self.root = Path(root)
        if not (self.root / "machine").is_dir():
            raise FileNotFoundError(
                f"No JSON profiles found in {self.root}. "
                "Run install.ps1 (it downloads the OrcaSlicer profiles).")
        self.by_name: dict[str, dict[str, dict]] = {k: {} for k in KINDS}
        for k in KINDS:
            for f in (self.root / k).rglob("*.json"):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (ValueError, UnicodeDecodeError):
                    continue
                n = d.get("name")
                if n:
                    self.by_name[k][n] = d

    def names(self, kind: str) -> list[str]:
        return sorted(n for n, d in self.by_name[kind].items()
                      if str(d.get("instantiation", "true")).lower() == "true")

    def complete(self, kind: str, name: str) -> dict:
        if name not in self.by_name[kind]:
            close = [n for n in self.names(kind) if all(w.lower() in n.lower() for w in name.split()[:2])][:8]
            raise KeyError(f"No {kind} profile named “{name}”. Close matches: {close}")
        chain = []
        n = name
        seen = set()
        while n:
            if n in seen:
                raise ValueError(f"Circular inheritance at {n}")
            seen.add(n)
            d = self.by_name[kind].get(n)
            if d is None:
                raise KeyError(f"Profile “{chain[-1].get('name') if chain else name}” inherits “{n}”, which is missing.")
            chain.append(d)
            n = d.get("inherits")
        out: dict = {}
        for d in reversed(chain):
            # OrcaSlicer 2.5 keeps the G-code of some printers (H2D, A1...) in separate "template"
            # profiles listed under "include"; without them the generic G-code of fdm_*_common is used.
            for inc in d.get("include") or []:
                t = self.by_name[kind].get(inc)
                if t is None:
                    raise KeyError(f"Profile “{d.get('name')}” includes “{inc}”, which is missing.")
                out.update({k: v for k, v in t.items() if k not in ("name", "type", "instantiation", "from", "inherits")})
            out.update(d)
        out.pop("inherits", None)
        out.pop("include", None)
        out["name"] = name
        out["from"] = "User"
        out["type"] = kind
        out["instantiation"] = "true"
        return out

    def compatible(self, printer: str, kind: str) -> list[str]:
        """The process/filament profiles declared compatible with the printer."""
        out = []
        for n in self.names(kind):
            try:
                d = self.complete(kind, n)
            except (KeyError, ValueError):
                continue
            if printer in (d.get("compatible_printers") or []):
                out.append(n)
        return out


@lru_cache(maxsize=2)
def load(root: str) -> Profiles:
    return Profiles(Path(root))
