"""Section profiles for selected terrain/water layers and view-local traces."""
from collections import defaultdict
from math import cos, isfinite
import re

import numpy as np

TOLERANCE = 1e-7
MATERIALS = {
    "ground": {"fill": "#e9e0d3", "hatch": "#a08b73", "line": "#614f3d", "spacing": 3, "weight": .5},
    "water": {"fill": "#deedf3", "hatch": "#719bad", "line": "#356679", "spacing": 2, "weight": .2},
}


def read_site_section(saved):
    settings = {}
    saved = saved if isinstance(saved, dict) else {}
    for kind, defaults in MATERIALS.items():
        item = saved.get(kind, {})
        if not isinstance(item, dict):
            item = {}

        def bounded(key, default, low, high):
            value = item.get(key)
            return min(max(value, low), high) if isinstance(value, (int, float)) and isfinite(value) else default

        modes = ("off", "layer", "trace", "level") if kind == "ground" else ("off", "layer", "trace")
        trace = item.get("trace")
        if isinstance(trace, dict):
            points = trace.get("points")
            finite = lambda value: isinstance(value, (int, float)) and isfinite(value)
            if not (finite(trace.get("az")) and finite(trace.get("station")) and isinstance(points, list)
                    and len(points) >= 2 and all(isinstance(p, list) and len(p) == 2 and all(map(finite, p)) for p in points)):
                trace = None
        else:
            trace = None

        settings[kind] = {
            "mode": item["mode"] if item.get("mode") in modes else "off",
            "layer": item["layer"] if isinstance(item.get("layer"), str) else "",
            "level": bounded("level", 0, -1e7, 1e7),
            "depth": bounded("depth", 1, .001, 1e7),
            "treatment": item["treatment"] if item.get("treatment") in ("line", "hatch", "solid", "both") else "hatch",
            **{key: item[key] if re.fullmatch(r"#[0-9a-fA-F]{6}", str(item.get(key))) else defaults[key]
               for key in ("fill", "hatch", "line")},
            "spacing": bounded("spacing", defaults["spacing"], .5, 30),
            "weight": bounded("weight", defaults["weight"], .05, 3),
            "trace": trace,
        }
    return settings


def layer_suggested(label, kind):
    keywords = (r"\b(terrain|topo(?:graphy)?|ground|grade|landform|dtm|dem)\b" if kind == "ground"
                else r"\b(water(?:line|body)?|canal|river|lake|pond|pool|reservoir)\b")
    return bool(re.search(keywords, label.replace("_", " "), re.IGNORECASE))


def trace_matches(trace, camera, station):
    return (trace is not None and abs(trace["station"] - station) < .0001
            and cos(trace["az"] - camera["az"]) > 1 - 1e-10)


def layer_edges(model, layer, right, normal, station):
    for obj in model.objects:
        if obj.layer.key != layer or not len(obj.triangles):
            continue
        distances = obj.triangles @ normal - station
        mask = ((distances.min(axis=1) <= TOLERANCE) & (distances.max(axis=1) >= -TOLERANCE)
                & (np.abs(distances).max(axis=1) > TOLERANCE))
        edges = []
        for triangle, distance in zip(obj.triangles[mask], distances[mask]):
            hits = []
            for i in range(3):
                j = (i + 1) % 3
                a, b = distance[i], distance[j]
                if abs(a) <= TOLERANCE:
                    hits.append(triangle[i])
                elif (a < -TOLERANCE and b > TOLERANCE) or (a > TOLERANCE and b < -TOLERANCE):
                    hits.append(triangle[i] + (triangle[j] - triangle[i]) * a / (a - b))
            if len(hits) == 2:
                edges.append(tuple((float(point @ right), float(point[1])) for point in hits))
        yield edges


def mix(a, b, t):
    return tuple(u + (v - u) * t for u, v in zip(a, b))


def upper_profile(edges):
    """Sweep across the section and keep the upper envelope of overlapping profiles."""
    changes = defaultdict(lambda: ([], []))
    for a, b in edges:
        a, b = sorted((tuple(a), tuple(b)))
        if b[0] - a[0] > TOLERANCE:
            changes[a[0]][0].append((a, b))
            changes[b[0]][1].append((a, b))
    positions = sorted(changes)
    active, profile = {}, []
    for start, stop in zip(positions, positions[1:]):
        added, removed = changes[start]
        for edge in removed:
            active.pop(edge, None)
        for edge in added:
            active[edge] = None
        if stop - start <= TOLERANCE or not active:
            continue
        heights = [(mix(a, b, (start - a[0]) / (b[0] - a[0]))[1],
                    mix(a, b, (stop - a[0]) / (b[0] - a[0]))[1]) for a, b in active]
        for j, (a, b) in enumerate(heights):
            lo, hi = 0, 1
            for k, (c, d) in enumerate(heights):
                if j == k:
                    continue
                da, db = a - c, b - d
                if ((da < -TOLERANCE and db < -TOLERANCE) or
                        (abs(da) <= TOLERANCE and abs(db) <= TOLERANCE and k < j)):
                    hi = lo
                    break
                if da < -TOLERANCE:
                    lo = max(lo, da / (da - db))
                if db < -TOLERANCE:
                    hi = min(hi, da / (da - db))
                if hi <= lo:
                    break
            if hi > lo:
                profile.append((mix((start, a), (stop, b), lo), mix((start, a), (stop, b), hi)))
    return profile


def water_contours(edges):
    points, neighbours = {}, defaultdict(set)
    for a, b in edges:
        u, v = (tuple(round(value * 100000) for value in point) for point in (a, b))
        if u == v:
            continue
        points.setdefault(u, a)
        points.setdefault(v, b)
        neighbours[u].add(v)
        neighbours[v].add(u)
    used, closed, open_edges = set(), [], []
    for start in points:
        if start in used:
            continue
        group, todo = [], [start]
        while todo:
            node = todo.pop()
            if node in used:
                continue
            used.add(node)
            group.append(node)
            todo.extend(neighbours[node])
        if len(group) >= 3 and all(len(neighbours[node]) == 2 for node in group):
            current, previous, loop = start, None, []
            while not loop or current != start:
                loop.append(points[current])
                current, previous = next(iter(neighbours[current] - {previous})), current
            closed.append(loop)
        else:
            open_edges.extend((points[u], points[v]) for u in group for v in neighbours[u] if u < v)
    return closed, open_edges


def regions(kind, item, model, right, normal, camera, station, left_edge, right_edge, bottom):
    layer = list(layer_edges(model, item["layer"], right, normal, station)) if item["mode"] == "layer" else []
    trace = item["trace"]
    profile = trace["points"] if trace_matches(trace, camera, station) else []
    traced = list(zip(profile, profile[1:]))
    if kind == "ground":
        lines = ([((left_edge, item["level"]), (right_edge, item["level"]))] if item["mode"] == "level" else
                 upper_profile(edge for edges in layer for edge in edges) if item["mode"] == "layer" else traced)
        areas = []
        for a, b in lines:
            da, db = a[1] - bottom, b[1] - bottom
            if max(da, db) <= 0 or abs(b[0] - a[0]) <= TOLERANCE:
                continue
            if da < 0:
                a = mix(a, b, da / (da - db))
            elif db < 0:
                b = mix(a, b, da / (da - db))
            areas.append([[a, b, (b[0], bottom), (a[0], bottom)]])
        return lines, areas
    if item["mode"] == "layer":
        sections = [water_contours(edges) for edges in layer]
        surfaces = upper_profile(edge for _, open_edges in sections for edge in open_edges)
        areas = [closed for closed, _ in sections if closed]
        depth = item["depth"]
        areas.extend([[a, b, (b[0], b[1] - depth), (a[0], a[1] - depth)]] for a, b in surfaces)
        return upper_profile(edge for edges in layer for edge in edges), areas

    lines, areas = [], []
    level = item["level"]
    basin = None
    for a, b in traced:
        da, db = level - a[1], level - b[1]
        if da <= 0 < db:
            basin = [mix(a, b, da / (da - db))]
        if basin is None:
            continue
        if db > 0:
            basin.append(b)
        else:
            end = mix(a, b, da / (da - db))
            if abs(end[0] - basin[0][0]) > TOLERANCE:
                lines.append((basin[0], end))
                areas.append([[*basin, end]])
            basin = None
    return lines, areas


def clip_site_polygon(points, bounds):
    for axis, side, sign in bounds:
        if not points:
            break
        result = []
        for a, b in zip(points, points[1:] + points[:1]):
            da, db = (a[axis] - side) * sign, (b[axis] - side) * sign
            if da <= 0:
                result.append(a)
            if (da < 0 < db) or (db < 0 < da):
                result.append(mix(a, b, da / (da - db)))
        points = result
    return points


def clip_site_line(a, b, bounds):
    for axis, side, sign in bounds:
        da, db = (a[axis] - side) * sign, (b[axis] - side) * sign
        if da > 0 and db > 0:
            return None
        if da > 0:
            a = mix(a, b, da / (da - db))
        elif db > 0:
            b = mix(a, b, da / (da - db))
    return (*a, *b)


def site_drawing(settings, model, camera, basis, station, mapping, width, height):
    ox, oy, scale = mapping
    if scale <= 0:
        return []
    left, top, right, bottom = (8, 8, width - 8, height - 16)
    bounds = ((0, left, -1), (0, right, 1), (1, top, -1), (1, bottom, 1))

    def project(point):
        return ox + point[0] * scale, oy - point[1] * scale

    result = []
    for kind, style in settings.items():
        if style["mode"] == "off":
            continue
        lines, areas = regions(kind, style, model, basis[0], basis[2], camera, station,
                               (left - ox) / scale, (right - ox) / scale, (oy - bottom) / scale)
        lines = [line for a, b in lines if (line := clip_site_line(project(a), project(b), bounds)) is not None]
        clipped = [[polygon for loop in group
                    if len(polygon := clip_site_polygon([project(p) for p in loop], bounds)) >= 3] for group in areas]
        if lines or any(clipped):
            result.append((kind, style, lines, [group for group in clipped if group]))
    return result
