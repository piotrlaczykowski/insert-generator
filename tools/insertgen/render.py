"""Headless OpenSCAD: per-tray STL/3MF/PNG and an assembled view."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

VIEWS = {"iso": "55,0,25", "top": "0,0,0", "front": "90,0,0", "right": "90,0,90"}


def openscad() -> list[str]:
    exe = os.environ.get("OPENSCAD") or shutil.which("openscad")
    if not exe:
        raise RuntimeError("OpenSCAD not found: install a nightly (brew install --cask openscad@snapshot) or set OPENSCAD")
    # Linux CI has no display; PNG export needs one.
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        return ["xvfb-run", "-a", exe]
    return [exe]


def _run(args: list[str]) -> str:
    r = subprocess.run(openscad() + ["--backend", "Manifold", *args], capture_output=True, text=True)
    if r.returncode != 0 or "ERROR:" in r.stderr:
        raise RuntimeError(f"openscad {' '.join(args)} failed:\n{r.stderr}")
    return r.stderr


def bit_warnings(stderr: str) -> list[str]:
    return [line.split("BGSD_WARNING:", 1)[1].strip().rstrip('"') for line in stderr.splitlines() if "BGSD_WARNING:" in line]


def png(scad: Path, out: Path, view: str, *defines: str, full_render: bool = True) -> None:
    _run([*defines, *(["--render"] if full_render else []), "-o", str(out), "--imgsize=1200,900",
          "--projection=ortho", "--viewall", "--autocenter", f"--camera=0,0,0,{VIEWS[view]},0", str(scad)])


def tray(scad: Path, tray_id: str, out_dir: Path, views: bool = True, lid: bool = False) -> list[str]:
    """Export one tray (and its lid as <tray>_lid.*, if it has one). Returns BIT validation warnings."""
    which = ["-D", f'which="{tray_id}"']
    parts = [(tray_id, ["-D", 'part="BOX"']), (f"{tray_id}_lid", ["-D", 'part="LID"'])] if lid else [(tray_id, [])]
    warnings: list[str] = []
    for name, part in parts:
        warnings += bit_warnings(_run([*which, *part, "-o", str(out_dir / f"{name}.stl"), str(scad)]))
        _run([*which, *part, "-o", str(out_dir / f"{name}.3mf"), str(scad)])
    if views:
        for v in VIEWS:
            png(scad, out_dir / f"{tray_id}_{v}.png", v, *which, *parts[0][1])
    return list(dict.fromkeys(warnings))


def assembly(scad: Path, out_dir: Path) -> None:
    # Preview mode keeps colors and the transparent box ghost.
    for v in ("iso", "top"):
        png(scad, out_dir / f"assembly_{v}.png", v, full_render=False)
