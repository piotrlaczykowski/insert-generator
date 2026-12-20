"""game.yaml / printer.yaml schema.

Hard rule: a dimension nobody measured is null. Nothing here invents defaults for
physical sizes; `checklist.missing()` lists every null that blocks a build.
"""
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt, model_validator

Dim = PositiveFloat | None
XY = tuple[Dim, Dim]
XYZ = tuple[Dim, Dim, Dim]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rules(Strict):
    wall: PositiveFloat
    divider: PositiveFloat
    floor: PositiveFloat
    clearance: float = Field(ge=0)
    box_margin: float = Field(ge=0)
    top_clearance: float = Field(ge=0)
    stretch: bool
    lid_wall: PositiveFloat = 2.0        # walls of a lidded tray: room for the sliding lid's grooves and detents
    lid_thickness: PositiveFloat = 1.6   # BIT lid; the tray body is this much lower so tray + lid = tray height
    snug_max: float = Field(default=5.0, ge=0)   # gaps up to this wide are closed by growing the neighbouring tray
    frame_height: PositiveFloat = 15.0  # floorless frame that holds a loose object in place


class Slicer(Strict):
    machine: str
    process: str
    filament: str
    filament_diameter: PositiveFloat
    filament_density: PositiveFloat


class Printer(Strict):
    name: str
    nozzle: PositiveFloat
    beds: dict[str, tuple[PositiveFloat, PositiveFloat]]
    bed: str
    rules: Rules
    slicer: Slicer | None = None

    @model_validator(mode="after")
    def _bed_exists(self):
        if self.bed not in self.beds:
            raise ValueError(f"bed '{self.bed}' not in beds {list(self.beds)}")
        return self


class Box(Strict):
    inner_xyz: XYZ                       # interior of the box bottom; Z = floor to rim
    # Publisher/BGG numbers: outer and approximate. Sanity check only, never geometry.
    reference: dict | None = None


class OnTop(Strict):
    id: str
    name: str
    xyz: XYZ


class Stack(Strict):
    count: PositiveInt                   # how many pieces were in the measured stack
    height: Dim


class Component(Strict):
    id: str
    name: str
    kind: Literal["cards", "tokens", "object"]
    count: PositiveInt = 1
    size_xy: XY | None = None            # one card / token (round token: [d, d])
    stack: Stack | None = None
    xyz: XYZ | None = None               # objects only
    orientation: Literal["auto", "flat", "upright"] = "auto"
    loose: bool = False                  # object lies on the box floor in no tray; the trays leave room for it
    note: str | None = None

    @model_validator(mode="after")
    def _fields_for_kind(self):
        if self.kind == "object":
            if self.xyz is None:
                raise ValueError(f"{self.id}: objects need xyz")
        elif self.size_xy is None or self.stack is None:
            raise ValueError(f"{self.id}: {self.kind} need size_xy and stack")
        if self.orientation == "upright" and self.kind == "object":
            raise ValueError(f"{self.id}: objects can't be upright (give their xyz as stored)")
        if self.loose and self.kind != "object":
            raise ValueError(f"{self.id}: only objects can be loose")
        return self


class Tray(Strict):
    id: str
    name: str | None = None
    # One entry per compartment; a list shares one compartment (stacked together).
    compartments: list[str | list[str]] = []
    # Instead of compartments: several rows of compartments, front (low Y) to back, each laid along X.
    rows: list[list[str | list[str]]] = []
    # Components whose compartment is turned 90 deg: long side along X (e.g. an upright slot behind a row).
    turn: list[str] = []
    # fill: one open compartment, as large as the biggest free floor area the other trays leave;
    # its components lie in it loose and are only checked to fit.
    fill: bool = False
    lid: Literal["sliding"] | None = None
    # Lock the tray's orientation in the box: false keeps its X (the row of wells) along the box's short side.
    rotate: bool | None = None

    @model_validator(mode="after")
    def _has_compartments(self):
        if self.compartments and self.rows:
            raise ValueError(f"tray {self.id}: give compartments or rows, not both")
        if self.fill and (self.rows or self.turn):
            raise ValueError(f"tray {self.id}: a fill tray has no rows or turned compartments")
        if not self.compartments and not self.rows and not self.fill:
            raise ValueError(f"tray {self.id}: compartments are empty (only a fill tray may have none)")
        if self.rows and not all(self.rows):
            raise ValueError(f"tray {self.id}: empty row")
        if stray := set(self.turn) - {i for g in self.groups() for i in g}:
            raise ValueError(f"tray {self.id}: turn names components not in this tray: {sorted(stray)}")
        return self

    def row_groups(self) -> list[list[list[str]]]:
        """Compartment groups per row; plain compartments are one row."""
        rows = self.rows or [self.compartments]
        return [[[c] if isinstance(c, str) else c for c in row] for row in rows]

    def groups(self) -> list[list[str]]:
        return [g for row in self.row_groups() for g in row]


class Game(Strict):
    name: str
    slug: str
    edition: str | None = None
    box: Box
    on_top: list[OnTop] = []
    components: list[Component]
    trays: list[Tray]
    rules: dict = {}                     # overrides of printer.yaml rules
    notes: list[str] = []

    @model_validator(mode="after")
    def _references(self):
        ids = [c.id for c in self.components]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate component ids")
        used = [i for t in self.trays for g in t.groups() for i in g]
        unknown = set(used) - set(ids)
        if unknown:
            raise ValueError(f"trays reference unknown components: {sorted(unknown)}")
        dupes = {i for i in used if used.count(i) > 1}
        if dupes:
            raise ValueError(f"components in more than one compartment: {sorted(dupes)}")
        loose = {c.id for c in self.components if c.loose}
        if in_tray := loose & set(used):
            raise ValueError(f"loose components can't be in a tray: {sorted(in_tray)}")
        if unplaced := set(ids) - set(used) - loose:
            raise ValueError(f"components not in any tray: {sorted(unplaced)}")
        for t in self.trays:
            if t.fill:
                continue
            for g in t.groups():
                kinds = {self.component(i).kind for i in g}
                if len(g) > 1 and kinds != {"cards"} and kinds != {"tokens"}:
                    raise ValueError(f"tray {t.id}: a shared compartment must hold one kind of stackable pieces")
        return self

    def component(self, cid: str) -> Component:
        return next(c for c in self.components if c.id == cid)


def load_printer(path: Path) -> Printer:
    return Printer.model_validate(yaml.safe_load(path.read_text()))


def load_game(path: Path) -> Game:
    return Game.model_validate(yaml.safe_load(path.read_text()))


def effective_rules(printer: Printer, game: Game) -> Rules:
    return Rules.model_validate(printer.rules.model_dump() | game.rules)
