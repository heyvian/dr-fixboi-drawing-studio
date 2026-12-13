"""Plan scale-preserving poster tiles in physical paper units."""
from dataclasses import dataclass
from math import ceil, isfinite


@dataclass(frozen=True)
class Tile:
    x: float
    y: float
    width: float
    height: float
    trim_width: float
    trim_height: float
    rotated: bool


@dataclass(frozen=True)
class TilePlan:
    width: float
    height: float
    margin: float
    tiles: list[Tile]
    mixed: bool


def plan_tiles(width, height, short, long, orientation, margin, overlap):
    sizes = [(long, short), (short, long)]
    usable = [(w - 2 * margin, h - 2 * margin) for w, h in sizes]
    if (not all(map(isfinite, (width, height, short, long, margin, overlap))) or
            min(width, height, short - 2 * margin - overlap) <= 0 or margin < 0 or overlap < 0):
        raise ValueError("The margin and overlap must leave room for artwork on each tile.")

    def count(span, capacity):
        return max(1, ceil((span - overlap) / (capacity - overlap) - 1e-9))

    best = None
    for vertical in (False, True) if orientation == "auto" else (False,):
        across, down = (height, width) if vertical else (width, height)
        capacities = [(h, w) for w, h in usable] if vertical else usable
        landscape, portrait = (count(down, h) for _, h in capacities)
        options = []
        if orientation != "portrait":
            options.append((landscape, 0))
        if orientation != "landscape":
            options.append((0, portrait))
        if orientation == "auto":
            for rows in range(1, landscape):
                remaining = down - rows * (capacities[0][1] - overlap)
                options.append((rows, count(remaining, capacities[1][1])))
        for bands in options:
            totals = [rows * count(across, w) for rows, (w, _) in zip(bands, capacities)]
            score = (sum(totals), all(bands))
            if best is None or score < best[0]:
                best = score, bands, capacities, across, down, vertical, int(totals[1] > totals[0])

    (_, mixed), bands, capacities, across, down, vertical, physical = best
    tiles = []
    s = 0
    for kind, rows in enumerate(bands):
        w, h = capacities[kind]
        columns = count(across, w)
        for row in range(rows):
            for column in range(columns):
                t = column * (w - overlap)
                cw, ch = min(w, across - t), min(h, down - s)
                tw = w - overlap if column + 1 < columns else cw
                last_row = kind == (1 if bands[1] else 0) and row + 1 == rows
                th = ch if last_row else h - overlap
                dimensions = (s, t, ch, cw, th, tw) if vertical else (t, s, cw, ch, tw, th)
                tiles.append(Tile(*dimensions, rotated=kind != physical))
            s += h - overlap
    tiles.sort(key=lambda tile: (tile.y, tile.x))
    return TilePlan(*sizes[physical], margin, tiles, mixed)


def trim_lines(tile, width, height, margin, marks):
    if marks == "none":
        return []

    def spans(length, extent):
        if marks == "full":
            return [(-margin, extent + margin)]
        return [(-margin, min(3, length / 2)), (max(length - 3, length / 2), length + margin)]

    return ([(x, a, x, b) for x in (0, tile.trim_width) for a, b in spans(tile.trim_height, height)] +
            [(a, y, b, y) for y in (0, tile.trim_height) for a, b in spans(tile.trim_width, width)])
