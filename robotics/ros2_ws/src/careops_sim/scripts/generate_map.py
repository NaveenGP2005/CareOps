"""Generate deterministic `plant_room.pgm` (480x280 @ 0.05 m/px) aligned with seed.py."""

from pathlib import Path

RESOLUTION = 0.05
WIDTH_M = 24.0
HEIGHT_M = 14.0
WIDTH_PX = int(round(WIDTH_M / RESOLUTION))   # 480
HEIGHT_PX = int(round(HEIGHT_M / RESOLUTION)) # 280


def _world_to_px(x_m: float, y_m: float) -> tuple[int, int]:
    col = max(0, min(WIDTH_PX - 1, int(round(x_m / RESOLUTION))))
    # PGM row 0 is top edge (y = HEIGHT_M)
    row = max(0, min(HEIGHT_PX - 1, HEIGHT_PX - 1 - int(round(y_m / RESOLUTION))))
    return col, row


def _fill_rect(grid: bytearray, x0: float, y0: float, x1: float, y1: float, val: int) -> None:
    c0, r1 = _world_to_px(x0, y0)
    c1, r0 = _world_to_px(x1, y1)
    for r in range(min(r0, r1), max(r0, r1) + 1):
        base = r * WIDTH_PX
        for c in range(min(c0, c1), max(c0, c1) + 1):
            grid[base + c] = val


def generate_map(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    # 254 = free space, 0 = occupied wall/asset footprint, 205 = unknown (unused here)
    grid = bytearray([254] * (WIDTH_PX * HEIGHT_PX))

    # Outer walls (0.15 m thick)
    _fill_rect(grid, 0.0, 0.0, WIDTH_M, 0.15, 0)
    _fill_rect(grid, 0.0, HEIGHT_M - 0.15, WIDTH_M, HEIGHT_M, 0)
    _fill_rect(grid, 0.0, 0.0, 0.15, HEIGHT_M, 0)
    _fill_rect(grid, WIDTH_M - 0.15, 0.0, WIDTH_M, HEIGHT_M, 0)

    # Unused top-right area (x > 10.0, y > 8.0) marked occupied/outside plant rooms
    _fill_rect(grid, 10.0, 8.0, WIDTH_M, HEIGHT_M, 0)

    # Partition wall between ROOM_MECH_A & ROOM_MECH_B (x=12.0), doorway y in [2.0, 4.5]
    _fill_rect(grid, 11.92, 0.0, 12.08, 2.0, 0)
    _fill_rect(grid, 11.92, 4.5, 12.08, 8.0, 0)

    # Partition wall between ROOM_MECH_A & ROOM_ELEC_C (y=8.0), doorway x in [1.5, 4.0]
    _fill_rect(grid, 0.0, 7.92, 1.5, 8.08, 0)
    _fill_rect(grid, 4.0, 7.92, 10.0, 8.08, 0)

    # Physical asset footprints offset safely behind seeded inspection waypoints
    # ROOM_MECH_A
    _fill_rect(grid, 3.7, 0.6, 4.7, 1.4, 0)   # CHW-PUMP-01 body (wp at 4.2, 2.1)
    _fill_rect(grid, 5.9, 0.6, 6.9, 1.4, 0)   # CHW-PUMP-02 body (wp at 6.4, 2.1)
    _fill_rect(grid, 9.9, 3.8, 11.4, 5.8, 0)  # CHILLER-01 body (wp at 9.2, 4.8)
    _fill_rect(grid, 4.4, 6.2, 6.2, 6.7, 0)   # HEADER-MAIN-01 skid (wp at 5.3, 5.5)

    # ROOM_MECH_B
    _fill_rect(grid, 14.2, 0.7, 15.8, 1.8, 0) # AHU-OT-01 (wp at 15.0, 2.8)
    _fill_rect(grid, 17.7, 0.7, 19.3, 1.8, 0) # AHU-ICU-01 (wp at 18.5, 2.8)
    _fill_rect(grid, 22.3, 4.6, 23.3, 5.8, 0) # DOM-PUMP-01 (wp at 21.5, 5.2)

    # ROOM_ELEC_C
    _fill_rect(grid, 2.8, 12.1, 4.0, 13.1, 0) # UPS-CRIT-01 (wp at 3.4, 11.2)
    _fill_rect(grid, 6.3, 12.1, 7.7, 13.1, 0) # PANEL-MDB-01 (wp at 7.0, 11.2)

    pgm_path = out_dir / "plant_room.pgm"
    header = f"P5\n{WIDTH_PX} {HEIGHT_PX}\n255\n".encode("ascii")
    pgm_path.write_bytes(header + bytes(grid))
    return pgm_path


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "maps"
    path = generate_map(target)
    print(f"Generated {path} ({WIDTH_PX}x{HEIGHT_PX} @ {RESOLUTION} m/px)")

