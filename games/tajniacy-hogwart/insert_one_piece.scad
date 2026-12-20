// Final insert as one piece: trays + rack frame at their places in the box (from assembly.scad), fused.
// The bits box is turned 180 deg so its sliding lid comes out towards the rack (the card tray would block it).
// Finger notch for the large-card slot: through the divider behind the map cards (box X 67.0-88.1), down to z 40.
module notch(x0, x1, y0, y1, zb, r = 5)
    hull() {
        for (x = [x0 + r, x1 - r]) translate([x, y0, zb + r]) rotate([-90, 0, 0]) cylinder(r = r, h = y1 - y0, $fn = 48);
        translate([x0, y0, 69]) cube([x1 - x0, y1 - y0, 1]);
    }
translate([-0.5, -0.5, 0]) difference() {
    union() {
        translate([0.5, 0.5, 0]) import("out/main.stl");
        translate([80.7, 75.4, 0]) rotate([0, 0, 90]) import("out/stand.stl");
        translate([80.7 + 73.8, 75.4 + 78.9, 0]) rotate([0, 0, 180]) import("out/bits.stl");
        translate([0.5, 154.3, 0]) import("out/hourglass_rack_frame.stl");
    }
    notch(67.0, 88.1, 67.6, 69.9, 40);
}
// Rebuild after `insertgen build`: openscad -o out/insert_one_piece.stl insert_one_piece.scad (and .3mf), then insert_with_lid.scad.
