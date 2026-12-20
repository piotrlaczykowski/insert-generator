import re
import shutil
from itertools import combinations
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from insertgen import render, slicer
from insertgen.cli import PRINTER, app
from insertgen.model import Game, effective_rules, load_game, load_printer
from insertgen.sizing import usable_height
from insertgen.solver import solve

REPO = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "testgame"


@pytest.fixture
def raw() -> dict:
    return yaml.safe_load((FIXTURE / "game.yaml").read_text())


def _solve(raw: dict):
    game = Game.model_validate(raw)
    printer = load_printer(PRINTER)
    rules = effective_rules(printer, game)
    return game, rules, solve(game, rules, printer)


@pytest.mark.parametrize("stretch", [True, False])
def test_layout_fits_box_without_overlap(raw, stretch):
    raw["rules"] = {"stretch": stretch}
    game, rules, layout = _solve(raw)
    W, D = layout.area
    assert W == game.box.inner_xyz[0] - rules.box_margin
    for p in layout.placements:
        assert p.x >= 0 and p.y >= 0 and p.x + p.w <= W + 1e-6 and p.y + p.d <= D + 1e-6
        assert p.h == pytest.approx(usable_height(game, rules))
        X, Y, _ = p.size
        row = sum(w.x for w in p.tray.wells) + rules.divider * (len(p.tray.wells) - 1)
        assert (X - row) / 2 >= rules.wall - 1e-6
        assert all((Y - w.y) / 2 >= rules.wall - 1e-6 for w in p.tray.wells)
    for a, b in combinations(layout.placements, 2):
        assert a.x + a.w <= b.x + 1e-6 or b.x + b.w <= a.x + 1e-6 or a.y + a.d <= b.y + 1e-6 or b.y + b.d <= a.y + 1e-6
    assert len(next(p for p in layout.placements if p.tray.id == "die").tray.wells) == 2   # one well per object
    if stretch:
        assert sum(p.w * p.d for p in layout.placements) == pytest.approx(W * D)


def test_reference_dimensions_never_change_geometry(raw):
    *_, base = _solve(raw)
    raw["box"]["reference"] = {"outer_xyz": [999, 999, 999]}
    *_, other = _solve(raw)
    assert [(p.x, p.y, p.size) for p in base.placements] == [(p.x, p.y, p.size) for p in other.placements]


@pytest.mark.parametrize("orientation", ["auto", "flat", "upright"])
def test_tall_card_stack_fits_usable_depth(raw, orientation):
    if orientation == "upright":
        raw["box"]["inner_xyz"][2] = 70                         # 63 mm cards can stand

    deck = raw["components"][0]
    deck["count"], deck["orientation"] = 200, orientation      # 64 mm stack, 42.8 mm usable depth
    game, rules, layout = _solve(raw)
    depth = usable_height(game, rules) - rules.floor
    wells = next(p for p in layout.placements if p.tray.id == "big").tray.wells
    assert all(w.content_z <= depth + 1e-6 for w in wells)
    if orientation == "flat":
        assert len(wells) == 2
    if orientation == "upright":
        assert wells[0].upright and wells[0].x == pytest.approx(64 + 2 * rules.clearance)


def test_loose_object_reserves_box_space_without_a_tray(raw):
    # 44 mm: fits under the on-top items (usable height) but not inside a tray, which has a floor.
    raw["components"].append({"id": "tower", "name": "Tower", "kind": "object", "loose": True, "xyz": [140, 60, 44]})
    game, rules, layout = _solve(raw)
    assert usable_height(game, rules) - rules.floor < 44 <= usable_height(game, rules)
    assert all("tower" not in [w.label for w in p.tray.wells] for p in layout.placements)
    (r,) = layout.reserved
    assert r.id == "tower" and r.w >= 140 + 2 * rules.clearance and r.d >= 60 + 2 * rules.clearance
    W, D = game.box.inner_xyz[0] - rules.box_margin, game.box.inner_xyz[1] - rules.box_margin
    assert r.x >= 0 and r.y >= 0 and r.x + r.w <= W + 1e-6 and r.y + r.d <= D + 1e-6
    for p in layout.placements:
        assert p.x + p.w <= r.x + 1e-6 or r.x + r.w <= p.x + 1e-6 or p.y + p.d <= r.y + 1e-6 or r.y + r.d <= p.y + 1e-6
    assert "tower" in (r.id for r in layout.reserved)

    raw["components"][-1]["xyz"][2] = 45
    with pytest.raises(ValueError, match="tower"):
        _solve(raw)


def _rects(layout):
    return [(p.tray.id, p.x, p.y, p.w, p.d) for p in layout.placements] + \
           [(r.id, r.x, r.y, r.w, r.d) for r in layout.reserved]


@pytest.mark.parametrize("snug_max", [0, 5, 1000])
def test_trays_grow_into_gaps_up_to_snug_max(raw, snug_max):
    raw["rules"] = {"snug_max": snug_max}
    game, rules, layout = _solve(raw)
    W, D = game.box.inner_xyz[0] - rules.box_margin, game.box.inner_xyz[1] - rules.box_margin
    rects = _rects(layout)
    for a, b in combinations(rects, 2):
        _, ax, ay, aw, ad = a
        _, bx, by, bw, bd = b
        assert ax + aw <= bx + 1e-6 or bx + bw <= ax + 1e-6 or ay + ad <= by + 1e-6 or by + bd <= ay + 1e-6
    for p in layout.placements:
        # gap to the nearest neighbour (or box wall) right and up: either closed or bigger than snug_max
        right = min([W] + [x for _, x, y, w, d in rects if y < p.y + p.d - 1e-6 and p.y < y + d - 1e-6 and x >= p.x + p.w - 1e-6]) - (p.x + p.w)
        up = min([D] + [y for _, x, y, w, d in rects if x < p.x + p.w - 1e-6 and p.x < x + w - 1e-6 and y >= p.y + p.d - 1e-6]) - (p.y + p.d)
        for g in (right, up):
            assert g < 1e-6 or g > snug_max
        X, Y, _ = p.size
        row = sum(w.x for w in p.tray.wells) + rules.divider * (len(p.tray.wells) - 1)
        assert (X - row) / 2 >= p.tray.wall - 1e-6 and all((Y - w.y) / 2 >= p.tray.wall - 1e-6 for w in p.tray.wells)


def test_loose_object_gets_a_floorless_frame_filling_its_strip(raw):
    raw["components"].append({"id": "tower", "name": "Tower", "kind": "object", "loose": True, "xyz": [140, 60, 44]})
    game, rules, layout = _solve(raw)
    (r,) = layout.reserved
    W = game.box.inner_xyz[0] - rules.box_margin
    assert r.w == pytest.approx(W)                                    # wall to wall: the object can't slide
    assert r.d == pytest.approx(60 + 2 * rules.clearance + 2 * rules.wall)
    assert (r.ix, r.iy) == pytest.approx((140 + 2 * rules.clearance, 60 + 2 * rules.clearance))
    assert r.frame_h == pytest.approx(rules.frame_height)


def _with_fill_tray(raw: dict) -> dict:
    raw["trays"] = [t for t in raw["trays"] if t["id"] != "die"]
    raw["trays"].append({"id": "bag", "fill": True, "lid": "sliding", "compartments": ["die"]})
    return raw


def test_fill_tray_takes_the_largest_free_area_with_one_open_well(raw):
    *_, without = _solve({**raw, "trays": [t for t in raw["trays"] if t["id"] != "die"],
                          "components": [c for c in raw["components"] if c["id"] != "die"]})
    game, rules, layout = _solve(_with_fill_tray(raw))
    W, D = layout.area
    bag = next(p for p in layout.placements if p.tray.id == "bag")
    assert bag.w * bag.d == pytest.approx(max(w * d for _, _, w, d, _ in without.free))
    assert bag.x >= 0 and bag.y >= 0 and bag.x + bag.w <= W + 1e-6 and bag.y + bag.d <= D + 1e-6
    for a, b in combinations(layout.placements, 2):
        assert a.x + a.w <= b.x + 1e-6 or b.x + b.w <= a.x + 1e-6 or a.y + a.d <= b.y + 1e-6 or b.y + b.d <= a.y + 1e-6
    (well,) = bag.tray.wells
    assert (well.x, well.y) == pytest.approx((bag.w - 2 * rules.lid_wall, bag.d - 2 * rules.lid_wall))
    assert bag.h == pytest.approx(usable_height(game, rules))


def test_fill_tray_refuses_contents_that_do_not_fit(raw):
    raw = _with_fill_tray(raw)
    next(c for c in raw["components"] if c["id"] == "die")["xyz"] = [16, 16, 47]
    with pytest.raises(ValueError, match="die"):
        _solve(raw)


@pytest.mark.parametrize("rotate", [True, False])
def test_tray_rotate_locks_its_orientation(raw, rotate):
    raw["trays"][0]["rotate"] = rotate
    _, _, layout = _solve(raw)
    assert next(p for p in layout.placements if p.tray.id == "big").rotated is rotate


def test_rows_stack_front_to_back_and_turned_wells_lie_along_x(raw):
    raw["trays"][1] = {"id": "small", "rows": [["coins"], [["deck_b", "deck_c"]]], "turn": ["deck_b"]}
    game, rules, layout = _solve(raw)
    t = next(p.tray for p in layout.placements if p.tray.id == "small")
    coins, cards = t.wells
    assert cards.turned and cards.x > cards.y                     # slot: long side along X
    assert cards.py >= coins.py + coins.y + rules.divider - 1e-6  # behind the first row, divider between
    assert t.d == pytest.approx(2 * t.wall + coins.y + rules.divider + cards.y)
    assert t.w == pytest.approx(2 * t.wall + max(coins.x, cards.x))
    for w in t.wells:
        assert 0 <= w.px and w.px + w.x <= t.w - 2 * t.wall + 1e-6


@pytest.mark.parametrize("mutate, error", [
    (lambda r: r["trays"][0].__setitem__("compartments", []), "compartments"),
    (lambda r: r["trays"][0].__setitem__("lid", "magnetic"), "lid"),
    (lambda r: r["components"].append({"id": "t", "name": "T", "kind": "object", "loose": True, "xyz": [1, 1, 1]})
     or r["trays"][2]["compartments"].append("t"), "loose"),
    (lambda r: r["components"][0].__setitem__("loose", True), "loose"),
    (lambda r: r["trays"][0]["compartments"].append("ghost"), "unknown components"),
    (lambda r: r["trays"].pop(), "not in any tray"),
    (lambda r: r["trays"][2]["compartments"].append("deck_a"), "more than one compartment"),
    (lambda r: r["trays"][1].__setitem__("compartments", [["deck_b", "coins"], "deck_c"]), "one kind"),
    (lambda r: r["trays"][1].__setitem__("rows", [["coins"]]), "not both"),
    (lambda r: r["trays"][1].__setitem__("turn", ["deck_a"]), "turn"),
    (lambda r: r["components"][4].__setitem__("orientation", "upright"), "objects can't be upright"),
])
def test_schema_rejects_inconsistent_trays(raw, mutate, error):
    mutate(raw)
    with pytest.raises(ValueError, match=error):
        Game.model_validate(raw)


def test_build_refuses_null_dimensions_and_lists_them(raw, tmp_path):
    raw["box"]["inner_xyz"][2] = None
    raw["components"][0]["stack"]["height"] = None
    (tmp_path / "game.yaml").write_text(yaml.safe_dump(raw))
    runner = CliRunner()

    result = runner.invoke(app, ["build", str(tmp_path), "--no-render"])
    assert result.exit_code == 2
    assert "box.inner_xyz" in result.output and "components.deck_a.stack.height" in result.output
    assert not (tmp_path / "insert.scad").exists()

    assert runner.invoke(app, ["build", str(tmp_path), "--skip-incomplete"]).exit_code == 0


@pytest.mark.parametrize("path", sorted(REPO.glob("games/*/game.yaml")) + [FIXTURE / "game.yaml"], ids=str)
def test_game_files_are_valid(path):
    load_game(path)


def _stl_bbox(path: Path):
    v = [tuple(map(float, m)) for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", path.read_text())]
    return [(min(c[i] for c in v), max(c[i] for c in v)) for i in range(3)]


@pytest.mark.skipif(not (shutil.which("openscad") or __import__("os").environ.get("OPENSCAD")),
                    reason="OpenSCAD not installed")
def test_rendered_trays_match_layout_exterior(tmp_path):
    game_dir = tmp_path / "testgame"
    shutil.copytree(FIXTURE, game_dir)
    result = CliRunner().invoke(app, ["build", str(game_dir), "--fit-test", "5"])
    assert result.exit_code == 0, result.output
    assert "BIT" not in result.output                       # BIT physical validation stayed quiet

    game, rules, layout = _solve(yaml.safe_load((FIXTURE / "game.yaml").read_text()))
    out = game_dir / "out"
    for p in layout.placements:
        bbox = _stl_bbox(out / f"{p.tray.id}.stl")
        assert [hi - lo for lo, hi in bbox] == pytest.approx(list(p.size), abs=0.01)
        assert (out / f"{p.tray.id}.3mf").stat().st_size > 0
        assert all((out / f"{p.tray.id}_{v}.png").exists() for v in render.VIEWS)
        X, Y, _ = p.size
        ring = _stl_bbox(out / "fit" / f"{p.tray.id}.stl")
        assert [hi - lo for lo, hi in ring] == pytest.approx([X, Y, rules.floor + 5], abs=0.01)
    assert (out / "assembly_iso.png").exists()


@pytest.mark.skipif(not (shutil.which("openscad") or __import__("os").environ.get("OPENSCAD")),
                    reason="OpenSCAD not installed")
def test_lidded_fill_tray_renders_box_and_separate_lid(raw, tmp_path):
    (tmp_path / "game.yaml").write_text(yaml.safe_dump(_with_fill_tray(raw)))
    result = CliRunner().invoke(app, ["build", str(tmp_path), "--fit-test", "5"])
    assert result.exit_code == 0, result.output
    assert "BIT" not in result.output

    *_, layout = _solve(_with_fill_tray(yaml.safe_load((FIXTURE / "game.yaml").read_text())))
    bag = next(p for p in layout.placements if p.tray.id == "bag")
    out = tmp_path / "out"
    assert [hi - lo for lo, hi in _stl_bbox(out / "bag.stl")] == pytest.approx(list(bag.size), abs=0.01)
    lid = [hi - lo for lo, hi in _stl_bbox(out / "bag_lid.stl")]
    assert lid[0] < bag.size[0] and lid[1] < bag.size[1] and lid[2] < 3
    assert (out / "bag_lid.3mf").stat().st_size > 0
    assert not (out / "fit" / "bag_lid.stl").exists()                 # fit rings have no lid


@pytest.mark.skipif(not (shutil.which("openscad") or __import__("os").environ.get("OPENSCAD")),
                    reason="OpenSCAD not installed")
def test_loose_frame_renders_at_its_strip_size(raw, tmp_path):
    raw["components"].append({"id": "tower", "name": "Tower", "kind": "object", "loose": True, "xyz": [140, 60, 44]})
    (tmp_path / "game.yaml").write_text(yaml.safe_dump(raw))
    result = CliRunner().invoke(app, ["build", str(tmp_path), "--no-render"])
    assert result.exit_code == 0, result.output
    *_, layout = _solve(raw)
    (r,) = layout.reserved
    render.tray(tmp_path / "insert.scad", "tower_frame", tmp_path, views=False)
    assert [hi - lo for lo, hi in _stl_bbox(tmp_path / "tower_frame.stl")] == pytest.approx([r.w, r.d, r.frame_h], abs=0.01)


@pytest.mark.skipif(slicer.bambu() is None or not shutil.which("openscad"), reason="needs Bambu Studio and OpenSCAD")
def test_slice_adds_print_estimates(tmp_path):
    game_dir = tmp_path / "testgame"
    shutil.copytree(FIXTURE, game_dir)
    result = CliRunner().invoke(app, ["build", str(game_dir), "--slice"])
    assert result.exit_code == 0, result.output
    rows = re.findall(r"^\| (\w+) \| (\d+)h (\d+)m \| (\d+) g \|$", (game_dir / "out" / "report.md").read_text(), re.M)
    assert {r[0] for r in rows} == {"big", "small", "die"}
    assert all(int(g) > 0 and int(h) * 60 + int(m) > 0 for _, h, m, g in rows)
