"""Headless OpenSCAD: per-tray STL/3MF/PNG and an assembled view."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VIEWS = {"iso": "55,0,25", "top": "0,0,0", "front": "90,0,0", "right": "90,0,90"}
# Fingernail groove across the top of a sliding lid, near each end (the lid fits either way round).
NAIL_GROOVE = {"length": 30.0, "width": 2.0, "depth": 0.6, "inset": 4.0}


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
        if name.endswith("_lid"):
            warnings += _lid_with_grooves([*which, *part, str(scad)], out_dir / name)
            continue
        warnings += bit_warnings(_run([*which, *part, "-o", str(out_dir / f"{name}.stl"), str(scad)]))
        _run([*which, *part, "-o", str(out_dir / f"{name}.3mf"), str(scad)])
    if views:
        for v in VIEWS:
            png(scad, out_dir / f"{tray_id}_{v}.png", v, *which, *parts[0][1])
    return list(dict.fromkeys(warnings))


def _stl_bounds(stl: Path) -> tuple[list[float], list[float]]:
    pts = [list(map(float, line.split()[1:4])) for line in stl.read_text().splitlines() if line.strip().startswith("vertex")]
    return [min(c) for c in zip(*pts)], [max(c) for c in zip(*pts)]


def _lid_with_grooves(args: list[str], out: Path) -> list[str]:
    """BIT's sliding lid has nothing to pull it by: cut a fingernail groove into its top face near both ends."""
    g = NAIL_GROOVE
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "lid.stl"
        warnings = bit_warnings(_run([*args[:-1], "-o", str(raw), args[-1]]))
        lo, hi = _stl_bounds(raw)
        x = (lo[0] + hi[0] - g["length"]) / 2
        z = hi[2] - g["depth"]
        cuts = "".join(f"    translate([{x}, {y}, {z}]) cube([{g['length']}, {g['width']}, {g['depth'] + 1}]);\n"
                       for y in (lo[1] + g["inset"], hi[1] - g["inset"] - g["width"]))
        wrap = Path(tmp) / "lid.scad"
        wrap.write_text(f"difference() {{\n    import(\"{raw}\");\n{cuts}}}\n")
        for ext in ("stl", "3mf"):
            _run(["-o", str(out.with_suffix(f".{ext}")), str(wrap)])
    return warnings


def assembly(scad: Path, out_dir: Path) -> None:
    # Preview mode keeps colors and the transparent box ghost.
    for v in ("iso", "top"):
        png(scad, out_dir / f"assembly_{v}.png", v, full_render=False)
