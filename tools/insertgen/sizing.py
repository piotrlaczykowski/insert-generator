"""Measured components -> compartments -> tray footprints. Expects a game with no nulls."""
import math
from dataclasses import dataclass

from .model import Game, Rules


@dataclass
class Well:
    label: str
    kind: str                      # cards | tokens | object
    x: float                       # interior, clearance included
    y: float
    content_z: float               # height the pieces occupy
    upright: bool = False


@dataclass
class TrayPlan:
    id: str
    name: str
    wells: list[Well]              # laid out in a row along X
    w: float                       # exterior footprint
    d: float
    wall: float = 0.0              # outer wall (and, for lidded trays, floor) thickness
    lid: str | None = None
    fill: bool = False
    items: tuple = ()              # fill tray contents: (id, short, long, z), clearance included

    @property
    def content_z(self) -> float:
        return max(w.content_z for w in self.wells)


def usable_height(game: Game, rules: Rules) -> float:
    """Top of the insert: box rim minus whatever lies on top, minus lid clearance."""
    return game.box.inner_xyz[2] - sum(t.xyz[2] for t in game.on_top) - rules.top_clearance


def _row_area(wells: list[Well], rules: Rules) -> float:
    return (sum(w.x for w in wells) + rules.divider * (len(wells) - 1)) * max(w.y for w in wells)


def _stack_wells(game: Game, ids: list[str], rules: Rules, depth: float) -> list[Well]:
    parts = [game.component(i) for i in ids]
    label = "+".join(ids)
    kind = parts[0].kind
    short = max(min(p.size_xy) for p in parts)
    long_ = max(max(p.size_xy) for p in parts)
    height = sum(p.count * p.stack.height / p.stack.count for p in parts)
    orientation = next((p.orientation for p in parts if p.orientation != "auto"), "auto")
    c2 = 2 * rules.clearance

    options: dict[str, list[Well]] = {}
    if orientation in ("auto", "flat"):
        n = math.ceil(height / depth)
        options["flat"] = [Well(label if n == 1 else f"{label}#{i + 1}", kind, short + c2, long_ + c2, height / n)
                           for i in range(n)]
    if orientation in ("auto", "upright") and kind == "cards" and short <= depth:
        options["upright"] = [Well(label, kind, height + c2, long_ + c2, short, upright=True)]
    if not options:
        raise ValueError(f"{label}: cards {short} mm tall don't fit upright in {depth:.1f} mm of usable depth")
    return min(options.values(), key=lambda ws: _row_area(ws, rules))


def tray_wall(lid: str | None, rules: Rules) -> float:
    return rules.lid_wall if lid else rules.wall


def tray_depth(lid: str | None, game: Game, rules: Rules) -> float:
    """Interior depth: a lidded tray loses its lid and has a lid_wall-thick floor."""
    return usable_height(game, rules) - (rules.lid_thickness + rules.lid_wall if lid else rules.floor)


def _fill_items(game: Game, ids: list[str], rules: Rules) -> list[tuple[str, float, float, float]]:
    c2 = 2 * rules.clearance
    items = []
    for i in ids:
        c = game.component(i)
        if c.kind == "object":
            x, y, z = c.xyz
        else:
            (x, y), z = c.size_xy, c.count * c.stack.height / c.stack.count
        items.append((i, min(x, y) + c2, max(x, y) + c2, z))
    return items


def plan_trays(game: Game, rules: Rules) -> list[TrayPlan]:
    if usable_height(game, rules) - rules.floor <= 0:
        raise ValueError(f"no usable height left: {usable_height(game, rules) - rules.floor:.1f} mm")
    trays = []
    for t in game.trays:
        depth, wall = tray_depth(t.lid, game, rules), tray_wall(t.lid, rules)
        if t.fill:
            items = _fill_items(game, [i for g in t.groups() for i in g], rules)
            for i, _, _, z in items:
                if z > depth + 1e-9:
                    raise ValueError(f"{i}: {z:.1f} mm tall, only {depth:.1f} mm inside fill tray {t.id}")
            sx = max((s for _, s, _, _ in items), default=0.0)
            sy = max((l for _, _, l, _ in items), default=0.0)
            wells = [Well("contents", "object", sx, sy, max((z for *_, z in items), default=0.0))]
            trays.append(TrayPlan(t.id, t.name or t.id, wells, sx + 2 * wall, sy + 2 * wall,
                                  wall, t.lid, True, items))
            continue
        wells: list[Well] = []
        for ids in t.groups():
            c = game.component(ids[0])
            if c.kind == "object":
                x, y, z = c.xyz
                if z > depth:
                    raise ValueError(f"{c.id}: {z} mm tall, only {depth:.1f} mm usable")
                wells += [Well(c.id if c.count == 1 else f"{c.id}#{i + 1}", "object",
                               x + 2 * rules.clearance, y + 2 * rules.clearance, z) for i in range(c.count)]
            else:
                wells += _stack_wells(game, ids, rules, depth)
        w = 2 * wall + sum(x.x for x in wells) + rules.divider * (len(wells) - 1)
        d = 2 * wall + max(x.y for x in wells)
        trays.append(TrayPlan(t.id, t.name or t.id, wells, w, d, wall, t.lid))
    return trays
