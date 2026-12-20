"""2D shelf packing of trays into the box, with height layers when one layer is not enough."""
from dataclasses import dataclass, field

from .model import Game, Printer, Rules
from .sizing import TrayPlan, Well, plan_trays, usable_height


@dataclass
class Placement:
    tray: TrayPlan
    x: float                       # box frame, from the inner wall corner
    y: float
    w: float                       # footprint in the box frame (after rotation and stretch)
    d: float
    rotated: bool
    layer: int
    shelf: int
    z: float = 0.0
    h: float = 0.0

    @property
    def size(self) -> tuple[float, float, float]:
        """Exterior size in the tray's own frame, i.e. BOX_SIZE_XYZ."""
        return (self.d, self.w, self.h) if self.rotated else (self.w, self.d, self.h)


@dataclass
class Reserved:
    """A loose object's strip (box frame, packable-area origin), held by a floorless frame that fills it."""
    id: str
    x: float
    y: float
    w: float                       # strip = frame exterior
    d: float
    h: float                       # object height
    ix: float = 0.0                # frame opening: object + clearance
    iy: float = 0.0
    frame_h: float = 0.0


@dataclass
class Layout:
    area: tuple[float, float]      # packable X/Y (box interior minus margin)
    offset: float                  # margin per side
    usable_h: float
    placements: list[Placement]
    fill: float                    # tray footprints before stretching / packable area, per layer avg
    free: list[tuple[float, float, float, float, int]] = field(default_factory=list)   # x, y, w, d, layer
    warnings: list[str] = field(default_factory=list)
    reserved: list[Reserved] = field(default_factory=list)


def _shelf_pack(trays: list[TrayPlan], W: float, D: float, tall_shelves: bool):
    """Next-fit-ish shelf packing. Returns placements, leftovers, shelves [(y, h)]."""
    shelves: list[list[float]] = []            # [y, h, used_x]
    placed: list[Placement] = []
    left: list[TrayPlan] = []
    for t in trays:
        orients = [o for o in [(t.w, t.d, False), (t.d, t.w, True)] if t.rotate is None or o[2] == t.rotate]
        for si, s in enumerate(shelves):
            fits = [o for o in orients if o[1] <= s[1] + 1e-9 and s[2] + o[0] <= W + 1e-9]
            if fits:
                w, d, r = max(fits, key=lambda o: o[1])     # fill the shelf height
                placed.append(Placement(t, s[2], s[0], w, d, r, 0, si))
                s[2] += w
                break
        else:
            y = sum(s[1] for s in shelves)
            fits = [o for o in orients if o[0] <= W + 1e-9 and y + o[1] <= D + 1e-9]
            if not fits:
                left.append(t)
                continue
            w, d, r = (max if tall_shelves else min)(fits, key=lambda o: o[1])
            shelves.append([y, d, w])
            placed.append(Placement(t, 0, y, w, d, r, 0, len(shelves) - 1))
    return placed, left, [(s[0], s[1]) for s in shelves]


def _best_pack(trays: list[TrayPlan], W: float, D: float):
    tries = []
    for key in (lambda t: -max(t.w, t.d), lambda t: -t.w * t.d):
        for tall in (False, True):
            placed, left, shelves = _shelf_pack(sorted(trays, key=key), W, D, tall)
            tries.append((len(left), sum(h for _, h in shelves), placed, left, shelves))
    return min(tries, key=lambda r: r[:2])[2:]


def _free_space(placed: list[Placement], shelves, W: float, D: float, layer: int):
    free = []
    for si, (y, h) in enumerate(shelves):
        row = [p for p in placed if p.shelf == si]
        used = sum(p.w for p in row)
        if W - used > 0.05:
            free.append((used, y, W - used, h, layer))
        free += [(p.x, p.y + p.d, p.w, h - p.d, layer) for p in row if h - p.d > 0.05]
    top = sum(h for _, h in shelves)
    if D - top > 0.05:
        free.append((0, top, W, D - top, layer))
    return free


def _stretch(placed: list[Placement], shelves, W: float, D: float):
    """Grow trays so each layer tiles the whole packable area."""
    extra_y = (D - sum(h for _, h in shelves)) / len(shelves)
    y = 0.0
    for si, (_, h) in enumerate(shelves):
        row = sorted((p for p in placed if p.shelf == si), key=lambda p: p.x)
        extra_x = (W - sum(p.w for p in row)) / len(row)
        x = 0.0
        for p in row:
            p.x, p.y, p.w, p.d = x, y, p.w + extra_x, h + extra_y
            x += p.w
        y += h + extra_y


MIN_FRAME_WALL = 0.8               # two perimeters at 0.4


def _reserve(game: Game, rules: Rules, W: float, D: float, U: float) -> list[Reserved]:
    """Loose objects get full-width strips at the far Y end, one per piece, longest side along X if it fits.
    Each strip is filled by a floorless frame: wall to wall in X, rules.wall-thick walls in Y."""
    out, y = [], D
    c2 = 2 * rules.clearance
    for c in (c for c in game.components if c.loose):
        x, d, z = c.xyz
        if z > U + 1e-9:
            raise ValueError(f"{c.id}: {z} mm tall, only {U:.1f} mm under the items on top")
        fits = [(a + c2, b + c2) for a, b in ((x, d), (d, x)) if a + c2 + 2 * MIN_FRAME_WALL <= W + 1e-9]
        if not fits:
            raise ValueError(f"{c.id}: {x}x{d} mm plus a frame doesn't fit the box interior {W:.1f}x{D:.1f}")
        ix, iy = min(fits, key=lambda f: f[1])
        dd = iy + 2 * rules.wall
        for i in range(c.count):
            y -= dd
            out.append(Reserved(c.id if c.count == 1 else f"{c.id}#{i + 1}", 0.0, y, W, dd, z,
                                ix, iy, min(rules.frame_height, z)))
    if y < 0:
        raise ValueError(f"loose objects need {D - y:.1f} mm of box length, only {D:.1f}")
    return out


def _place_fill(t: TrayPlan, layout: Layout, h: float) -> Placement:
    """Give a fill tray the largest free rectangle and size its single well to the interior."""
    if not layout.free:
        raise ValueError(f"fill tray {t.id}: no free floor area left")
    rect = max(layout.free, key=lambda f: f[2] * f[3])
    x, y, w, d, li = rect
    ix, iy = w - 2 * t.wall, d - 2 * t.wall
    for i, s, l, _ in t.items:
        if not ((s <= ix + 1e-9 and l <= iy + 1e-9) or (s <= iy + 1e-9 and l <= ix + 1e-9)):
            raise ValueError(f"{i}: {s:.1f}x{l:.1f} mm doesn't fit fill tray {t.id} ({ix:.1f}x{iy:.1f} inside)")
    if ix < t.wells[0].x - 1e-9 and iy < t.wells[0].x - 1e-9:
        raise ValueError(f"fill tray {t.id}: largest free area {w:.1f}x{d:.1f} is too small")
    layout.free.remove(rect)
    t.wells = [Well("contents", "object", ix, iy, t.wells[0].content_z)]
    t.w, t.d = w, d
    return Placement(t, x, y, w, d, False, li, -1, 0.0, h)


def _overlap(a, b) -> bool:
    ax, ay, aw, ad = a
    bx, by, bw, bd = b
    return ax < bx + bw - 1e-6 and bx < ax + aw - 1e-6 and ay < by + bd - 1e-6 and by < ay + ad - 1e-6


def _snug(layout: Layout, W: float, D: float, gap_max: float) -> None:
    """Close gaps up to gap_max between trays, frames and box walls by growing trays (thicker walls)."""
    rects = lambda: [(p.x, p.y, p.w, p.d) for p in layout.placements] + [(r.x, r.y, r.w, r.d) for r in layout.reserved]
    for p in layout.placements:
        others = [r for r in rects() if r != (p.x, p.y, p.w, p.d)]
        span_y = [o for o in others if o[1] < p.y + p.d - 1e-6 and p.y < o[1] + o[3] - 1e-6]
        right = min([W] + [o[0] for o in span_y if o[0] >= p.x + p.w - 1e-6]) - (p.x + p.w)
        left = p.x - max([0.0] + [o[0] + o[2] for o in span_y if o[0] + o[2] <= p.x + 1e-6])
        if 1e-6 < right <= gap_max:
            p.w += right
        if 1e-6 < left <= gap_max:
            p.x, p.w = p.x - left, p.w + left
        others = [r for r in rects() if r != (p.x, p.y, p.w, p.d)]
        span_x = [o for o in others if o[0] < p.x + p.w - 1e-6 and p.x < o[0] + o[2] - 1e-6]
        up = min([D] + [o[1] for o in span_x if o[1] >= p.y + p.d - 1e-6]) - (p.y + p.d)
        down = p.y - max([0.0] + [o[1] + o[3] for o in span_x if o[1] + o[3] <= p.y + 1e-6])
        if 1e-6 < up <= gap_max:
            p.d += up
        if 1e-6 < down <= gap_max:
            p.y, p.d = p.y - down, p.d + down
        if p.tray.fill:                                   # the fill well follows its tray
            w = p.tray.wells[0]
            p.tray.wells = [Well(w.label, w.kind, p.w - 2 * p.tray.wall, p.d - 2 * p.tray.wall, w.content_z)]
            p.tray.w, p.tray.d = p.w, p.d
    layout.free = [f for f in layout.free if not any(_overlap(f[:4], r) for r in rects())]


def solve(game: Game, rules: Rules, printer: Printer) -> Layout:
    planned = plan_trays(game, rules)
    trays = [t for t in planned if not t.fill]
    fills = [t for t in planned if t.fill]
    W = game.box.inner_xyz[0] - rules.box_margin
    D = game.box.inner_xyz[1] - rules.box_margin
    U = usable_height(game, rules)
    reserved = _reserve(game, rules, W, D, U)
    D = min((r.y for r in reserved), default=D)          # trays pack in front of the loose strips

    layers = []
    remaining = trays
    while remaining:
        placed, left, shelves = _best_pack(remaining, W, D)
        if not placed:
            names = ", ".join(f"{t.id} {t.w:.1f}x{t.d:.1f}" for t in left)
            raise ValueError(f"trays larger than the box interior {W:.1f}x{D:.1f}: {names}")
        layers.append((placed, shelves))
        remaining = left

    layout = Layout((W, D), rules.box_margin / 2, U, [], 0.0, reserved=reserved)
    z = 0.0
    for li, (placed, shelves) in enumerate(layers):
        top = li == len(layers) - 1
        h = U - z if top else max(p.tray.content_z for p in placed) + rules.floor
        if max(p.tray.content_z for p in placed) + rules.floor > h + 1e-9:
            raise ValueError(f"layers don't fit in {U:.1f} mm of usable height")
        layout.fill += sum(p.w * p.d for p in placed) / (W * D) / len(layers)
        layout.free += _free_space(placed, shelves, W, D, li)
        if rules.stretch:
            _stretch(placed, shelves, W, D)
        for p in placed:
            p.layer, p.z, p.h = li, z, h
        layout.placements += placed
        z += h

    if fills:
        if rules.stretch:
            raise ValueError("fill trays need rules.stretch: false (stretching leaves no free area)")
        if len(layers) > 1:
            raise ValueError("fill trays need the other trays to fit in one layer")
        if not layers:
            layout.free = [(0.0, 0.0, W, D, 0)]
        for t in fills:
            p = _place_fill(t, layout, U)
            layout.fill += p.w * p.d / (W * D)
            layout.placements.append(p)
    if not rules.stretch and rules.snug_max > 0:
        _snug(layout, W, D, rules.snug_max)

    for p in layout.placements:
        grown = max(p.w - (p.tray.d if p.rotated else p.tray.w), p.d - (p.tray.w if p.rotated else p.tray.d)) / 2
        if grown > 10:
            layout.warnings.append(f"tray {p.tray.id}: stretching adds solid walls up to {grown:.0f} mm thick "
                                   f"(filament); consider regrouping or rules.stretch: false")
    if len(layers) > 1:
        layout.warnings.append(f"{len(layers)} layers: lower trays are covered by upper ones")
    bed = printer.beds[printer.bed]
    for p in layout.placements:
        x, y, _ = p.size
        if not (x <= bed[0] and y <= bed[1]) and not (y <= bed[0] and x <= bed[1]):
            layout.warnings.append(f"tray {p.tray.id} {x:.1f}x{y:.1f} exceeds the {printer.bed} bed {bed[0]}x{bed[1]}")
    return layout
