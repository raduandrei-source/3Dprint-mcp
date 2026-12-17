"""End-to-end smoke test: builds a test arch and runs it through the MCP tools.

Run: .venv\\Scripts\\python.exe tests\\smoke_test.py
Exits with code 1 if any tool returns an error (printer_status is expected to fail without
the printer's details in config.json).
"""
import asyncio
import sys
from pathlib import Path

import numpy as np
import trimesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.stdout.reconfigure(encoding="utf-8")

import server  # noqa: E402

FAILED = []


def arch(path: Path):
    """Two piers, a semicircular arch, a cantilevered cornice – length along X, the facade towards -Y."""
    base = trimesh.creation.box((80, 20, 4)); base.apply_translation((0, 0, 2))
    p1 = trimesh.creation.box((12, 16, 40)); p1.apply_translation((-30, 0, 24))
    p2 = p1.copy(); p2.apply_translation((60, 0, 0))
    block = trimesh.creation.box((72, 16, 26)); block.apply_translation((0, 0, 57))
    void = trimesh.creation.cylinder(radius=24, height=30, sections=96)
    void.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2, (1, 0, 0)))
    void.apply_translation((0, 0, 44))
    cornice = trimesh.creation.box((90, 28, 4)); cornice.apply_translation((0, -2, 72))
    m = trimesh.boolean.union([base, p1, p2, block, cornice])
    m = trimesh.boolean.difference([m, void])
    m.export(path)
    return m


async def tool(name, expect_error=False, **args):
    print(f"\n=== {name}")
    try:
        r = await server.mcp.call_tool(name, args)
    except Exception as e:  # the MCP server raises ToolError for a failed tool
        print(f"ERROR{' (expected)' if expect_error else ''}: {e}")
        if not expect_error:
            FAILED.append(name)
        return None
    for x in getattr(r, "content", []) or []:
        print(getattr(x, "text", None) or f"[{type(x).__name__}]")
    if getattr(r, "is_error", False):
        print("ERROR" + (" (expected)" if expect_error else ""))
        if not expect_error:
            FAILED.append(name)
    return r


async def main():
    d = HERE / "data"
    d.mkdir(exist_ok=True)
    m = arch(d / "arch.stl")
    print("arch:", m.is_watertight, m.extents)
    await tool("check_model", path=str(d / "arch.stl"))
    await tool("orient", path=str(d / "arch.stl"), protected_faces=["-Y"], max_options=3,
               slice_options=True)
    await tool("orient", path=str(d / "arch.stl"), printer="m300", max_options=3,
               with_orca=False, folder=str(d / "print_m300"))
    await tool("compare_settings", path=str(d / "print" / "arch_orientation_1.stl"), options=[
        {"label": "standard"},
        {"label": "fast", "process": "0.24mm Standard @BBL H2D",
         "process_settings": {"sparse_infill_pattern": "lightning", "sparse_infill_density": "8%"}},
        {"label": "fine", "process": "0.12mm Fine @BBL H2D",
         "process_settings": {"ironing_type": "top", "seam_position": "back"}},
    ])
    await tool("open_in_orca", models=[str(d / "print" / "arch_orientation_1.stl")],
               process_settings={"wall_loops": "4"}, launch=False)
    await tool("cut_model", path=str(d / "arch.stl"), point=[0, 0, 44], normal="+Z")
    await tool("orca_profiles", search="H2D PLA", kind="filament")
    await tool("usb_drives")
    await tool("printer_status", expect_error=True)
    print("\nFAILED:", FAILED or "none")
    return 1 if FAILED else 0


sys.exit(asyncio.run(main()))
