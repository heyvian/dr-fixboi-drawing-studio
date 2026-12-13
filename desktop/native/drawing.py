"""Native drawing requests, shared paper coordinates, and vector sheet construction."""
from collections import defaultdict
from copy import copy
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import atan2, ceil, cos, degrees, floor, hypot, log10, pi, radians, sin
import re

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from _drawing_engine import Scene
from site_section import read_site_section, site_drawing

PAPER = {
    "letter": (215.9, 279.4), "tabloid": (279.4, 431.8),
    "a4": (210, 297), "a3": (297, 420), "a2": (420, 594), "a1": (594, 841), "a0": (841, 1189),
    **{f"arch-{name.lower()}": (width * 25.4, height * 25.4) for name, width, height in (
        ("A", 9, 12), ("B", 12, 18), ("C", 18, 24), ("D", 24, 36), ("E", 36, 48),
        ("E1", 30, 42), ("E2", 26, 38), ("E3", 27, 39),
    )}
}
SCALES = ("auto", "1", "2", "4", "5", "10", "20", "25", "50", "100", "200", "250",
          "500", "1000", "2000", "2500", "5000")
VIEWS = {"axo": "Axonometric", "plan": "Plan", "elevation": "Elevation", "aligned": "Cut", "nav": "Captured"}
DEFAULT_WIDTHS = [0.2, 0.15, 0.1]


def make_scene(model):
    no_caps = np.empty((0, 3, 3))
    no_strokes = np.empty((0, 4, 3))
    objects = [(obj.triangles, obj.lines, no_caps if obj.cut_faces is None else obj.cut_faces,
                no_strokes if obj.clipped_strokes is None else obj.clipped_strokes) for obj in model.objects]
    return Scene(objects, [obj.clipped_strokes is not None for obj in model.objects])


def resolved_mesh(model, scene, quality):
    if quality == "fast" or not any(obj.cad for obj in model.objects):
        return model, scene
    cached = getattr(model, "refined", None)
    if cached is None:
        @lru_cache(maxsize=16)
        def instance_mesh(source):
            with source.lock:
                from cad import tessellate
                return tessellate(source.get_shape(), .0008 / model.units)

        objects = []
        for obj in model.objects:
            if obj.cad:
                try:
                    cad = obj.cad
                    mesh = instance_mesh(cad.source) if cad.source.instanced else cad.mesh(model.units, tolerance=.0008)
                    obj = replace(obj, triangles=cad.refined_mesh(model.units, model.datum, mesh))
                except (ValueError, RuntimeError, ImportError):
                    pass
            objects.append(obj)
        refined = copy(model)
        refined.objects = objects
        cached = model.refined = refined, make_scene(refined)
    return cached


def perspective_for(model, project):
    default_target = (model.low + model.high) / 2
    camera = ((project.manifest.get("navigation") or {}).get("camera") or {})
    return {"target": default_target.tolist(), "az": radians(225), "el": .57,
            "halfHeight": max(1.0, np.linalg.norm(model.high - model.low) * .56),
            **camera}


def cut_plane(settings):
    planes = settings["planes"]
    return next((p for p in planes if p["id"] == settings.get("selected")), planes[0] if planes else None)


def camera_for(working):
    settings = working["settings"]
    view = settings.get("view", "axo")
    base = working.get("base") or {}
    if view == "nav" and base:
        return base
    if view == "aligned" and (plane := cut_plane(settings)):
        flip = -1 if plane.get("flip") else 1
        tilt = plane_tilt(plane)
        az = -pi / 2 if abs(tilt) == 90 else radians(plane["angle"]) + (pi if flip < 0 else 0)
        return {"az": az, "el": radians(tilt) * flip}
    heading = settings.get("viewHeadings", {}).get(view)
    locked = base if settings.get("orbitLocked") else {}
    if view == "plan":
        az = locked.get("az", -pi / 2) if heading is None else radians(heading - 90)
        return {"az": az, "el": pi / 2}
    if view == "elevation":
        az = locked.get("az", radians(90 + settings.get("elevation", 225)))
        return {"az": az if heading is None else radians(90 + heading), "el": 0}
    az = locked.get("az", radians(90 + settings.get("azimuth", 5) * 45))
    return {"az": az if heading is None else radians(90 + heading), "el": .57}


def camera_axes(camera):
    az, el = camera["az"], camera["el"]
    right = np.asarray([sin(az), 0, -cos(az)])
    back = np.asarray([cos(el) * cos(az), sin(el), cos(el) * sin(az)])
    return right, np.cross(back, right), back


def plane_tilt(plane):
    value = plane.get("tilt")
    return float(np.clip(value, -90, 90)) if isinstance(value, (int, float)) and np.isfinite(value) else 90 if plane["axis"] == "horizontal" else 0


def plane_datum(plane, storey):
    return (plane.get("floor") or 0) * storey if plane["axis"] == "horizontal" else 0


def plane_equation(plane, storey):
    sign = -1 if plane.get("flip") else 1
    tilt = plane_tilt(plane)
    if abs(tilt) == 90:
        normal = [0, 1 if tilt > 0 else -1, 0]
    else:
        angle, elevation = radians(plane["angle"]), radians(tilt)
        normal = [cos(angle) * cos(elevation), sin(elevation), sin(angle) * cos(elevation)]
    return [*(value * sign for value in normal), (plane["offset"] + plane_datum(plane, storey) * normal[1]) * sign]


def rotate_plane(plane, camera, delta, pivot, storey):
    normal = np.asarray(plane_equation({**plane, "flip": False}, storey)[:3])
    right, up, back = camera_axes(camera)
    x, y, z = normal @ right, normal @ up, normal @ back
    c, s = cos(delta), sin(delta)
    direction = right * (x * c + y * s) + up * (y * c - x * s) + back * z
    direction /= np.linalg.norm(direction)
    nx, ny, nz = direction
    return dict(plane, angle=degrees(atan2(nz, nx)) % 360, tilt=degrees(atan2(ny, hypot(nx, nz))),
                offset=float(direction @ pivot - plane_datum(plane, storey) * ny))


def paper_for(manifest, settings):
    choice = settings.get("paper", "letter")
    size = PAPER.get(choice)
    if size is None:
        preset = next((p for p in manifest["drawings"].get("papers", []) if p.get("id") == choice), None)
        size = sorted((preset["width"] * 25.4, preset["height"] * 25.4)) if preset else PAPER["letter"]
    return size if settings.get("orientation") == "portrait" else size[::-1]


def object_color(obj, working):
    return QColor(*obj.color) if obj.color else QColor(working.get("layerColours", {}).get(
        obj.layer.key, QColor(*obj.layer.color).name()))


def title_for(model, working, suffix=""):
    settings = working["settings"]
    titles = list(working.get("titles", [])) + [""] * 3
    view = settings.get("view", "axo")
    suggested = VIEWS.get(view, "Axonometric")
    if view == "nav":
        suggested = "Captured view"
    if view == "aligned" and cut_plane(settings):
        suggested = "Plan section" if cut_plane(settings)["axis"] == "horizontal" else "Section"
        if settings.get("sectionProjection") == "perspective":
            suggested = ("Plan" if cut_plane(settings)["axis"] == "horizontal" else "Section") + " perspective"
    if view == "plan" and settings.get("planSheet") == "floors":
        suggested = "Floor plans"
    label = settings.get("viewTitle", "").strip()
    parts = [titles[0].strip() or model.name, label or (suggested if not suffix else ""), suffix]
    identification = " · ".join(part for part in [titles[1].strip(), f"REV {titles[2].strip()}" if titles[2].strip() else ""] if part)
    return " · ".join(part for part in parts if part), identification, suggested


def request(model, scene, manifest, working, *, floor_height=None, denominator=None):
    settings = working["settings"]
    source_model = model
    quality = working.get("geometryQuality", "detail")
    model, scene = resolved_mesh(model, scene, quality)
    clipping_warnings = []
    if settings.get("volumes"):
        from cutting import clip_model
        clipped, clipping_warnings = clip_model(model, settings["volumes"], settings.get("volumeMode"), quality)
        if clipped is not model:
            scene = getattr(clipped, "clipped_scene", None)
            if scene is None:
                scene = clipped.clipped_scene = make_scene(clipped)
            model = clipped
    camera = camera_for(working)
    base = working.get("base") or {}
    placement = settings.get("placement", {})
    framed = settings.get("view") == "nav" and not placement.get("fit")
    width, height = paper_for(manifest, settings)
    storey = settings.get("storey", model.storey)
    planes = [plane_equation(p, storey) for p in settings["planes"]]
    if floor_height is not None:
        planes = [equation for plane, equation in zip(settings["planes"], planes) if plane["axis"] == "vertical"] + [[0, 1, 0, floor_height]]
        camera = {"az": camera["az"], "el": pi / 2}
    perspective = [0, 0, .5, .5, 0, 0, -float("inf")]
    camera_fallback = False
    if floor_height is None and settings.get("view") == "aligned" and settings.get("sectionProjection") == "perspective":
        plane = cut_plane(settings)
        if plane:
            equation = plane_equation(plane, storey)
            perspective[:4] = [float(settings.get("sectionLens", 35)), equation[3],
                               *settings.get("sectionPoint", [.5, .5])]
            if settings.get("sectionOrigin") == "camera":
                captured = settings.get("sectionCamera") or base
                camera_fallback = True
                if captured and all(key in captured for key in ("az", "el", "halfWidth", "target")):
                    _, _, back = camera_axes(captured)
                    eye = np.asarray(captured["target"]) + back * captured["halfWidth"] * perspective[0] / 18
                    right, up, direction = camera_axes(camera)
                    perspective[4:] = [eye @ right, -(eye @ up), eye @ direction]
                    camera_fallback = perspective[6] <= perspective[1] + 1e-7
    hidden = set(working.get("hiddenLayers", ()))
    styles = [0 if obj.layer.key in hidden else 2 if obj.glazing and settings.get("glazing") else 1
              for obj in model.objects]
    exact, edges, warnings, curves, outlines, depth_curves = [], [], list(clipping_warnings), {}, {}, {}
    if camera_fallback:
        warnings.append("The camera is behind the cut or unavailable. Using the point on the sheet.")
    if planes and quality == "detail":
        for index, obj in enumerate(model.objects):
            if not obj.cad or not styles[index] or not len(obj.triangles):
                continue
            low, high = obj.triangle_bounds
            for plane_index, plane in enumerate(planes):
                normal = np.asarray(plane[:3])
                if normal @ np.where(normal >= 0, low, high) > plane[3]:
                    continue
                if normal @ np.where(normal < 0, low, high) < plane[3]:
                    continue
                try:
                    lines, cubics = obj.cad.cut(plane, model.units, model.datum)
                except (ValueError, RuntimeError, ImportError):
                    warnings.append(f"{obj.name} used its mesh for the section.")
                    continue
                exact.append((plane_index, index))
                edges.extend((*segment.reshape(-1), plane_index, index) for segment in lines)
                if len(cubics) and all(np.all(cubics @ np.asarray(side[:3]) <= side[3] + 1e-7)
                                       for j, side in enumerate(planes) if j != plane_index):
                    curves[plane_index, index] = cubics
    if quality == "detail" and not perspective[0]:
        solids = [(index, obj) for index, obj in enumerate(model.objects) if styles[index] and len(obj.triangles)]
        cad_solids = [(index, obj) for index, obj in solids if obj.cad and styles[index] == 1]
        if cad_solids:
            from cad import visible_curves
            az, el = camera["az"], camera["el"]
            right = [sin(az), 0, -cos(az)]
            back = [cos(el) * cos(az), sin(el), cos(el) * sin(az)]
            try:
                mixed = len(cad_solids) != len(solids)
                paths = visible_curves([(index, obj.cad.placed(model.units, model.datum)) for index, obj in cad_solids],
                                       right, back, planes, spatial=mixed)
                if mixed:
                    depth_curves = paths
                else:
                    outlines = paths
            except (RuntimeError, ValueError):
                warnings.append("A CAD view used mesh outlines.")
    chosen = settings.get("scale", "auto")
    scale = denominator if denominator is not None else float(chosen) if str(chosen).isdigit() else 0
    pens = settings.get("pens", {})
    result = scene.render(
        camera["az"], camera["el"], width, height, scale, planes, styles,
        base.get("target", [0, 0, 0]), base.get("halfHeight", 0) if framed else 0,
        placement.get("x", 0), placement.get("y", 0), bool(placement.get("ground")),
        bool(placement.get("center")), bool(pens.get("silhouette") or pens.get("componentOutlines")),
        settings.get("mode") in ("flat", "color"), exact, edges, list(outlines) + list(depth_curves), quality != "fast",
        perspective, [(*cubic.reshape(-1), index) for index, cubics in depth_curves.items() for cubic in cubics]
    )
    result.update({"paper": (width, height), "camera": camera, "cadSections": len(exact),
                   "curves": curves, "outlines": outlines, "warnings": warnings, "model": model})
    is_section = settings.get("view") == "aligned" and cut_plane(settings) is not None
    site_view = floor_height is None and abs(camera["el"]) <= 1e-7 and (is_section or settings.get("view") == "elevation")
    station = plane_equation(cut_plane(settings), storey)[3] if site_view and is_section else 0
    site = read_site_section(settings.get("siteSection")) if site_view and settings.get("siteSection") else {}
    result.update(siteView=site_view, siteStation=station,
                  site=site_drawing(site, source_model, camera, camera_axes(camera), station,
                                    result["mapping"], width, height) if site else [])
    return result


def floor_requests(model, scene, manifest, working, progress=None):
    settings = working["settings"]
    storey = settings.get("storey", model.storey)
    heights = [model.low[1] + n * storey + min(1.2, storey * .5)
               for n in range(min(60, max(1, ceil((model.high[1] - model.low[1]) / storey))))]
    highest = request(model, scene, manifest, working, floor_height=heights[-1])
    if progress:
        progress(1, len(heights))
    # The top floor determines the common scale. Retain it and render the remaining pages in
    # output order so a floor set never holds every depth buffer or drawing in memory.
    for count, height in enumerate(heights[:-1], 2):
        yield request(model, scene, manifest, working, floor_height=height, denominator=highest["denominator"])
        if progress:
            progress(count, len(heights))
    yield highest


def stroke_path(rows):
    path = QPainterPath()
    path.reserve(len(rows) * 2)
    for x1, y1, x2, y2 in rows:
        path.moveTo(x1, y1)
        path.lineTo(x2, y2)
    return path


def polygon_path(points):
    path = QPainterPath(QPointF(*points[0]))
    for point in points[1:]:
        path.lineTo(*point)
    path.closeSubpath()
    return path


def contours(cuts):
    groups = defaultdict(list)
    for x1, y1, x2, y2, plane, obj in cuts:
        p, q = (round(x1, 5), round(y1, 5)), (round(x2, 5), round(y2, 5))
        if p != q:
            groups[int(plane), int(obj)].append((p, q))
    for pairs in groups.values():
        links = defaultdict(set)
        for p, q in pairs:
            links[p].add(q)
            links[q].add(p)
        loops = []
        for start in tuple(links):
            while links[start]:
                loop = [start]
                while links[loop[-1]]:
                    p = loop[-1]
                    q = links[p].pop()
                    links[q].discard(p)
                    if q == start:
                        if len(loop) >= 3:
                            loops.append(loop)
                        break
                    if q in loop:
                        break
                    loop.append(q)
        if loops:
            yield loops


def hatch_path(loops, spacing, ascending):
    slope = 0 if ascending is None else 1 if ascending else -1
    sides = [(*a, *b) for loop in loops for a, b in zip(loop, loop[1:] + loop[:1])]
    bounds = [y - slope * x for loop in loops for x, y in loop]
    path = QPainterPath()
    step = max(.5, spacing) * (2 ** .5 if slope else 1)
    for i in range(ceil(min(bounds) / step), floor(max(bounds) / step) + 1):
        level = i * step
        crossings = []
        for x, y, x2, y2 in sides:
            start, end = y - slope * x, y2 - slope * x2
            if min(start, end) <= level < max(start, end):
                crossings.append(x + (x2 - x) * (level - start) / (end - start))
        crossings.sort()
        for left, right in zip(crossings[::2], crossings[1::2]):
            path.moveTo(left, left * slope + level)
            path.lineTo(right, right * slope + level)
    return path


def hatch_surfaces(triangles, spacing, ascending):
    """Intersect the visible triangles with hatch lines and join overlapping intervals."""
    slope = 1 if ascending else -1
    step = max(.5, spacing) * 2 ** .5
    across = triangles[:, :, 1] - slope * triangles[:, :, 0]
    first, last = np.ceil(across.min(axis=1) / step), np.floor(across.max(axis=1) / step)
    path = QPainterPath()
    for index in range(int(first.min()), int(last.max()) + 1):
        level = index * step
        active = (first <= index) & (last >= index)
        if not active.any():
            continue
        x, depth = triangles[active, :, 0], across[active]
        next_x, next_depth = np.roll(x, -1, axis=1), np.roll(depth, -1, axis=1)
        intersects = (depth <= level) != (next_depth <= level)
        at = np.zeros_like(depth)
        np.divide(level - depth, next_depth - depth, out=at, where=intersects)
        crossings = x + (next_x - x) * at
        low = np.where(intersects, crossings, np.inf).min(axis=1)
        high = np.where(intersects, crossings, -np.inf).max(axis=1)
        spans = sorted(zip(low[high > low], high[high > low]))
        if not spans:
            continue
        begin, end = spans[0]
        for start, stop in spans[1:]:
            if start > end + 1e-5:
                path.moveTo(begin, begin * slope + level)
                path.lineTo(end, end * slope + level)
                begin = start
            end = max(end, stop)
        path.moveTo(begin, begin * slope + level)
        path.lineTo(end, end * slope + level)
    return path


def label_path(text, x, y, size=2.5, right=False):
    # Generate outlines at 10x so small labels keep fractional millimetre dimensions.
    font = QFont("Sans Serif")
    font.setPixelSize(round(size * 10))
    outline = QPainterPath()
    outline.addText(0, 0, font, text)
    from PySide6.QtGui import QTransform
    width = outline.boundingRect().width() / 10
    return QTransform().translate(x - width if right else x, y).scale(.1, .1).map(outline)


@dataclass
class Mark:
    path: QPainterPath
    color: QColor
    width: float = 0


@dataclass
class Sheet:
    width: float
    height: float
    paper: QColor
    title: str
    denominator: int
    layers: dict = field(default_factory=dict)

    def add(self, layer, path, color, width=0):
        if not path.isEmpty():
            self.layers.setdefault(layer, []).append(Mark(path, color, width))

    def snapshot(self):
        # Qt's implicitly shared values have independent wrappers in the export thread.
        layers = {name: [Mark(QPainterPath(mark.path), QColor(mark.color), mark.width) for mark in marks]
                  for name, marks in self.layers.items()}
        return Sheet(self.width, self.height, QColor(self.paper), self.title, self.denominator, layers)

    @property
    def drawing_rect(self):
        return QRectF(8, 8, self.width - 16, self.height - 24)

    def layer_clip(self, name):
        return None if name == "Title and scale" else self.drawing_rect

    def paint(self, painter, *, layers=None, paper=True, annotations=True, artwork_offset=None):
        if paper:
            painter.fillRect(QRectF(0, 0, self.width, self.height), self.paper)
        for name, marks in self.layers.items():
            if (layers is not None and name not in layers) or (not annotations and name == "Title and scale"):
                continue
            painter.save()
            clip = self.layer_clip(name)
            if clip is not None:
                painter.setClipRect(clip, Qt.ClipOperation.IntersectClip)
            if name != "Title and scale":
                if artwork_offset is not None:
                    painter.translate(artwork_offset)
            for mark in marks:
                if mark.width:
                    pen = QPen(mark.color, mark.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin)
                    painter.strokePath(mark.path, pen)
                else:
                    painter.fillPath(mark.path, mark.color)
            painter.restore()


def sheet_for(model, working, result, floor_label=""):
    model = result["model"]
    settings = working["settings"]
    pens = settings.get("pens", {})
    widths = pens.get("widths", DEFAULT_WIDTHS)
    colors = pens.get("colors", ["#000000"] * len(widths))
    width, height = result["paper"]
    title, identification, _ = title_for(model, working, floor_label)
    denominator = round(result["denominator"])
    sheet = Sheet(width, height, QColor(pens.get("paper", "#ffffff")), title, denominator)
    mode = pens.get("mode", "distance")
    treatment = settings.get("cutTreatment", "solid")
    cut_color = QColor(settings.get("cutColor", "#000000"))
    colored = result["fills"]
    if len(colored):
        last = None
        path = QPainterPath()
        palette = {}
        for x1, y1, x2, y2, x3, y3, _, object in colored:
            index = int(object)
            if index not in palette:
                palette[index] = object_color(model.objects[index], working)
            color = palette[index]
            if last is None or color != last or path.elementCount() >= 12000:
                if last is not None:
                    sheet.add("Colour fills", path, last)
                last, path = color, QPainterPath()
            path.moveTo(x1, y1)
            path.lineTo(x2, y2)
            path.lineTo(x3, y3)
            path.closeSubpath()
        sheet.add("Colour fills", path, last)

    for kind, style, lines, areas in result.get("site", []):
        name = kind.capitalize()
        if style["treatment"] in ("solid", "both"):
            for loops in areas:
                fill = QPainterPath()
                fill.setFillRule(Qt.FillRule.OddEvenFill)
                for loop in loops:
                    fill.addPath(polygon_path(loop))
                sheet.add(f"{name} fill", fill, QColor(style["fill"]))
        if style["treatment"] in ("hatch", "both"):
            hatch = QPainterPath()
            for loops in areas:
                hatch.addPath(hatch_path(loops, style["spacing"], True if kind == "ground" else None))
            sheet.add(f"{name} hatch", hatch, QColor(style["hatch"]), .13)
        sheet.add(f"{name} boundary", stroke_path(lines), QColor(style["line"]), style["weight"])

    if treatment != "none" and len(result["cutSurfaces"]):
        triangles = result["cutSurfaces"].reshape(-1, 3, 2)
        if treatment == "solid":
            cut_path = QPainterPath()
            cut_path.setFillRule(Qt.FillRule.WindingFill)
            for a, b, c in triangles:
                if (b[0] - a[0]) * (c[1] - a[1]) < (b[1] - a[1]) * (c[0] - a[0]):
                    b, c = c, b
                cut_path.addPath(polygon_path((a, b, c)))
            sheet.add("Clipping object fill", cut_path, cut_color)
        else:
            spacing = settings.get("hatchSpacing", 2)
            sheet.add("Clipping object hatch", hatch_surfaces(triangles, spacing, True), cut_color, min(widths))
            if treatment == "crosshatch":
                sheet.add("Clipping object hatch", hatch_surfaces(triangles, spacing, False), cut_color, min(widths))

    ink = result["ink"]
    if len(ink):
        if mode == "component":
            assignments = np.asarray([pens.get("components", {}).get(obj.layer.key, len(widths) // 2)
                                      for obj in model.objects], dtype=int)
            bands = assignments[ink[:, 5].astype(int)].clip(0, len(widths) - 1)
        elif mode == "rhino":
            weights = np.asarray([obj.layer.weight for obj in model.objects])
            plot_widths = weights[ink[:, 5].astype(int)]
            valid = plot_widths > 0
            for weight in np.unique(plot_widths[valid]):
                sheet.add("Rhino print widths", stroke_path(ink[plot_widths == weight, :4]), QColor(colors[0]), weight)
            ink = ink[~valid]
            bands = np.zeros(len(ink), dtype=int)
        elif mode == "profile":
            bands = np.full(len(ink), (len(widths) - 1) // 2, dtype=int)
        else:
            boundaries = pens.get("depthBreaks", [100 * i / len(widths) for i in range(1, len(widths))])
            distance = 100 * (result["near"] - ink[:, 4]) / max(1e-9, result["near"] - result["far"])
            bands = np.searchsorted(boundaries, distance).clip(0, len(widths) - 1)
        for index, line_width in enumerate(widths):
            sheet.add(f"Pen {index + 1} · {line_width:g} mm", stroke_path(ink[bands == index, :4]),
                      QColor(colors[index]), line_width)
    if result["outlines"]:
        x, y, scale = result["mapping"]
        for index, curves in result["outlines"].items():
            paths = QPainterPath()
            for a, b, c, d in curves * [scale, -scale] + [x, y]:
                paths.moveTo(*a)
                paths.cubicTo(*b, *c, *d)
            pen = min(len(widths) - 1, pens.get("components", {}).get(model.objects[index].layer.key, 0)) if mode == "component" else 0
            sheet.add(f"Pen {pen + 1} · {widths[pen]:g} mm", paths, QColor(colors[pen]), widths[pen])
    if len(result["depthCurves"]):
        paths = QPainterPath()
        for x1, y1, x2, y2, x3, y3, x4, y4 in result["depthCurves"]:
            paths.moveTo(x1, y1)
            paths.cubicTo(x2, y2, x3, y3, x4, y4)
        sheet.add(f"Pen 1 · {widths[0]:g} mm", paths, QColor(colors[0]), widths[0])

    if treatment != "none":
        for loops in contours(result["cuts"]):
            if treatment == "solid":
                path = QPainterPath()
                path.setFillRule(Qt.FillRule.OddEvenFill)
                for loop in loops:
                    path.addPath(polygon_path(loop))
                sheet.add("Section fill", path, cut_color)
            else:
                spacing = settings.get("hatchSpacing", 2)
                sheet.add("Section hatch", hatch_path(loops, spacing, True), cut_color, min(widths))
                if treatment == "crosshatch":
                    sheet.add("Section hatch", hatch_path(loops, spacing, False), cut_color, min(widths))
    curve_groups = result["curves"]
    cuts = result["cuts"][:, :4] if not curve_groups else [
        line[:4] for line in result["cuts"] if (int(line[4]), int(line[5])) not in curve_groups]
    edges = stroke_path(cuts)
    if curve_groups:
        az, el = result["camera"]["az"], result["camera"]["el"]
        right = np.asarray([sin(az), 0, -cos(az)])
        back = [cos(el) * cos(az), sin(el), cos(el) * sin(az)]
        axes = np.stack((right, -np.cross(back, right)), axis=1)
        x, y, scale = result["mapping"]
        for cubics in curve_groups.values():
            for a, b, c, d in cubics @ axes * scale + [x, y]:
                edges.moveTo(*a)
                edges.cubicTo(*b, *c, *d)
    sheet.add("Section edges", edges, cut_color, max(widths))
    annotate(sheet, settings, title, identification, result["camera"])
    return sheet


def annotate(sheet, settings, title, identification, camera):
    ink = QColor("#eeeeee") if sheet.paper.lightnessF() < .45 else QColor("#181719")
    layer = "Title and scale"
    x, y = sheet.width - 8, sheet.height - 8
    sheet.add(layer, stroke_path([(8, y - 5, x, y - 5)]), ink, .12)
    sheet.add(layer, label_path(title, 8, y), ink)
    if identification:
        sheet.add(layer, label_path(identification, 8, y + 3.5), ink)
    sheet.add(layer, label_path(f"1:{sheet.denominator}", x, y, right=True), ink)
    bar = settings.get("showScaleBar", True)
    if bar:
        capacity = sheet.denominator * .026
        magnitude = 10 ** floor(log10(capacity))
        metres = next(value * magnitude for value in (5, 2, 1) if value * magnitude <= capacity)
        length = metres * 1000 / sheet.denominator
        right = x - 18
        left = right - length
        sheet.add(layer, stroke_path([(left, y, right, y), (left, y - .7, left, y + .7),
                                      (right, y - .7, right, y + .7)]), ink, .15)
        sheet.add(layer, label_path("0", left, y - 1, 1.8), ink)
        sheet.add(layer, label_path(f"{metres:g} m", right, y - 1, 1.8, True), ink)
    if settings.get("showNorthArrow", True) and abs(camera["el"]) > .01:
        angle = camera["az"]
        center = x - (51 if bar else 26)
        dx, dy = -2.8 * cos(angle), 2.8 * sin(camera["el"]) * sin(angle)
        sheet.add(layer, stroke_path([(center - dx, y - dy, center + dx, y + dy)]), ink, .18)
        sheet.add(layer, label_path("N", center + dx, y + dy - 1, 1.8), ink)
