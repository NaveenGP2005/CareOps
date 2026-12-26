"""Grid A* path planner over `plant_room.pgm` with dynamic obstacle replanning."""

import heapq
import math
from pathlib import Path

import yaml


class OccupancyGridPlanner:
    """Coarse-inflated A* planner running directly on `plant_room.pgm` for LOOPBACK_2D."""

    def __init__(
        self,
        *,
        width: int,
        height: int,
        resolution: float,
        origin_x: float,
        origin_y: float,
        occupied: bytearray,
        inflation_cells: int = 1,
    ) -> None:
        self.width = width
        self.height = height
        self.resolution = resolution
        self.origin_x = origin_x
        self.origin_y = origin_y
        self._base_occupied = occupied
        self._dynamic_obstacles: list[tuple[float, float, float]] = []
        self._inflation_cells = inflation_cells

    @classmethod
    def from_map_yaml(cls, yaml_path: Path | str, *, step_downsample: int = 4) -> (
        "OccupancyGridPlanner"
    ):
        ypath = Path(yaml_path)
        meta = yaml.safe_load(ypath.read_text(encoding="utf-8"))
        pgm_path = ypath.parent / str(meta["image"])
        res = float(meta["resolution"])
        ox, oy = float(meta["origin"][0]), float(meta["origin"][1])

        raw = pgm_path.read_bytes()
        # Parse binary P5 PGM header skipping comments.
        idx = 0
        tokens: list[bytes] = []
        while len(tokens) < 4:
            while idx < len(raw) and raw[idx : idx + 1] in (b" ", b"\t", b"\r", b"\n"):
                idx += 1
            if raw[idx : idx + 1] == b"#":
                while idx < len(raw) and raw[idx : idx + 1] != b"\n":
                    idx += 1
                continue
            start = idx
            while idx < len(raw) and raw[idx : idx + 1] not in (b" ", b"\t", b"\r", b"\n"):
                idx += 1
            tokens.append(raw[start:idx])
        idx += 1  # single whitespace byte before pixel data
        w_px = int(tokens[1])
        h_px = int(tokens[2])
        pixels = raw[idx:]

        ds = max(1, step_downsample)
        gw = w_px // ds
        gh = h_px // ds
        occ = bytearray(gw * gh)
        for gy in range(gh):
            for gx in range(gw):
                blocked = False
                for dy in range(ds):
                    # flip PGM top-down row to world bottom-up row
                    py = h_px - 1 - (gy * ds + dy)
                    row_off = py * w_px
                    for dx in range(ds):
                        px = gx * ds + dx
                        if pixels[row_off + px] < 128:
                            blocked = True
                            break
                    if blocked:
                        break
                occ[gy * gw + gx] = 1 if blocked else 0

        return cls(
            width=gw,
            height=gh,
            resolution=res * ds,
            origin_x=ox,
            origin_y=oy,
            occupied=occ,
            inflation_cells=1,
        )

    def clear_dynamic_obstacles(self) -> None:
        self._dynamic_obstacles.clear()

    def add_dynamic_obstacle(self, x: float, y: float, radius_m: float = 0.45) -> None:
        self._dynamic_obstacles.append((x, y, radius_m))

    def _to_cell(self, x: float, y: float) -> tuple[int, int]:
        gx = max(0, min(self.width - 1, int((x - self.origin_x) / self.resolution)))
        gy = max(0, min(self.height - 1, int((y - self.origin_y) / self.resolution)))
        return gx, gy

    def _to_world(self, gx: int, gy: int) -> tuple[float, float]:
        x = self.origin_x + (gx + 0.5) * self.resolution
        y = self.origin_y + (gy + 0.5) * self.resolution
        return x, y

    def _build_grid(self) -> bytearray:
        grid = bytearray(self._base_occupied)
        for ox, oy, rad in self._dynamic_obstacles:
            cells_r = int(math.ceil(rad / self.resolution))
            cx, cy = self._to_cell(ox, oy)
            for dy in range(-cells_r, cells_r + 1):
                for dx in range(-cells_r, cells_r + 1):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < self.width and 0 <= ny < self.height and (
                        math.hypot(dx * self.resolution, dy * self.resolution) <= rad
                    ):
                        grid[ny * self.width + nx] = 1
        return grid

    def plan(
        self,
        start: tuple[float, float],
        goal: tuple[float, float],
    ) -> list[tuple[float, float]] | None:
        """Return world-frame polyline from `start` to `goal`, or `None` if blocked."""
        grid = self._build_grid()
        s = self._to_cell(start[0], start[1])
        g = self._to_cell(goal[0], goal[1])

        def _is_blocked(cx: int, cy: int) -> bool:
            if (cx, cy) == s or (cx, cy) == g:
                return False
            return grid[cy * self.width + cx] == 1

        open_heap: list[tuple[float, tuple[int, int]]] = [(0.0, s)]
        came_from: dict[tuple[int, int], tuple[int, int]] = {}
        g_score: dict[tuple[int, int], float] = {s: 0.0}
        neighbors = (
            (-1, 0, 1.0),
            (1, 0, 1.0),
            (0, -1, 1.0),
            (0, 1, 1.0),
            (-1, -1, 1.414),
            (1, -1, 1.414),
            (-1, 1, 1.414),
            (1, 1, 1.414),
        )

        while open_heap:
            _, cur = heapq.heappop(open_heap)
            if cur == g:
                path: list[tuple[float, float]] = [goal]
                node = cur
                while node in came_from:
                    path.append(self._to_world(node[0], node[1]))
                    node = came_from[node]
                path.reverse()
                return path
            for dx, dy, cost in neighbors:
                nx, ny = cur[0] + dx, cur[1] + dy
                if not (0 <= nx < self.width and 0 <= ny < self.height):
                    continue
                if _is_blocked(nx, ny):
                    continue
                tentative = g_score[cur] + cost
                nxt = (nx, ny)
                if tentative < g_score.get(nxt, float("inf")):
                    came_from[nxt] = cur
                    g_score[nxt] = tentative
                    h = math.hypot(g[0] - nx, g[1] - ny)
                    heapq.heappush(open_heap, (tentative + h, nxt))
        return None

