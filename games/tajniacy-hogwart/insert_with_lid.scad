// Print file: the one-piece insert plus the bits lid beside it (bed 256x256: 154 + 6 + 71 = 231 wide).
import("out/insert_one_piece.stl");
translate([160, 0, 0]) translate([0, -80.9, 0]) import("out/bits_lid.stl");   // lid as BIT exports it (y 80.9-158.5)
