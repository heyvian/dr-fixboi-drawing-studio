"""Non-destructive clipping volumes for curved CAD bodies, meshes, and curves."""
from copy import copy
from dataclasses import replace
import json

import numpy as np

from _drawing_engine import MeshClip
from cad import PlacedCadBody, closed_solid, tessellate, transform_shape


def bounds(points):
    points = points.reshape(-1, 3)
    return points.min(axis=0), points.max(axis=0)


def overlaps(a, b):
    return np.all(a[0] <= b[1] + 1e-8) and np.all(a[1] >= b[0] - 1e-8)


def volume_overlap(limits, kind, box):
    if not overlaps(limits, box):
        return False, False
    low, high = box
    if kind == "box":
        return True, bool(np.all(limits[0] >= low) and np.all(limits[1] <= high))
    if kind != "spheroid":
        return True, False
    centre, radii = (low + high) / 2, (high - low) / 2
    a, b = (limits[0] - centre) / radii, (limits[1] - centre) / radii
    closest = np.maximum(np.maximum(a, -b), 0)
    furthest = np.maximum(np.abs(a), np.abs(b))
    # Stay clear of the area between the true ellipsoid and its drawing mesh.
    return closest @ closest <= 1.000001, furthest @ furthest < .9


def mesh_shape(triangles):
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.TopoDS import TopoDS_Compound
    from OCP.gp import gp_Pnt

    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for triangle in triangles:
        if np.linalg.norm(np.cross(triangle[1] - triangle[0], triangle[2] - triangle[0])) < 1e-12:
            continue
        wire = BRepBuilderAPI_MakePolygon(*(gp_Pnt(*p) for p in triangle), True)
        if wire.IsDone():
            face = BRepBuilderAPI_MakeFace(wire.Wire(), True)
            if face.IsDone():
                builder.Add(compound, face.Face())
    return closed_solid(compound)


def volume_shape(volume, model):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeSphere
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.gp import gp_Pnt

    center, size = np.asarray(volume["center"]), np.asarray(volume["size"])
    kind = volume["kind"]
    if kind == "box":
        return BRepPrimAPI_MakeBox(gp_Pnt(*(center - size / 2)), *size).Shape()
    matrix = np.eye(4)
    if kind == "spheroid":
        if np.allclose(size, size[0], atol=1e-9, rtol=1e-9):
            return BRepPrimAPI_MakeSphere(gp_Pnt(*center), size[0] / 2).Shape()
        shape = BRepPrimAPI_MakeSphere(1).Shape()
        original_center = np.zeros(3)
        factor = size / 2
    else:
        obj = next((obj for obj in model.objects if obj.id == volume["objectId"]), None)
        if not obj or not len(obj.triangles):
            raise ValueError("The source clipping object is missing from this revision.")
        low, high = bounds(obj.triangles)
        if min(high - low) <= 1e-8:
            raise ValueError(f"Clipping object {obj.name} has no enclosed volume.")
        original_center = (high + low) / 2
        factor = size / (high - low)
        shape = closed_solid(obj.cad.placed(model.units, model.datum)) if obj.cad else mesh_shape(obj.triangles)
        if not TopExp_Explorer(shape, TopAbs_SOLID).More():
            raise ValueError(f"Choose a closed object to use {obj.name} as a clipping volume.")
    matrix[:3, :3] = np.diag(factor)
    matrix[:3, 3] = center - factor * original_center
    return transform_shape(shape, matrix)


def curve_pieces(lines, cutter, keep_inside):
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    clips = IntCurvesFace_ShapeIntersector()
    clips.Load(cutter, 1e-8)
    inside = BRepClass3d_SolidClassifier(cutter)
    result = []
    for a, b in lines:
        direction = b - a
        length = np.linalg.norm(direction)
        if length <= 1e-10:
            continue
        unit = direction / length
        clips.Perform(gp_Lin(gp_Pnt(*a), gp_Dir(*unit)), 0, float(length))
        breaks = [0, length]
        if clips.IsDone():
            breaks.extend(clips.WParameter(i) for i in range(1, clips.NbPnt() + 1))
        breaks.sort()
        for start, end in zip(breaks, breaks[1:]):
            if end - start < 1e-8:
                continue
            inside.Perform(gp_Pnt(*(a + unit * ((start + end) / 2))), 1e-8)
            retained = inside.State() in (TopAbs_IN, TopAbs_ON)
            if retained == keep_inside:
                result.append((a + unit * start, a + unit * end))
    return np.asarray(result).reshape(-1, 2, 3)


def cap_triangles(operation, cutter, shape, tolerance):
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS_Compound

    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    boundary = TopExp_Explorer(cutter, TopAbs_FACE)
    used = set()
    builder, caps = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(caps)
    while boundary.More():
        original = boundary.Current()
        for changed in (original, *operation.Modified(original), *operation.Generated(original)):
            index = faces.FindIndex(changed)
            if index and index not in used:
                used.add(index)
                builder.Add(caps, faces.FindKey(index))
        boundary.Next()
    return tessellate(caps, tolerance) if used else None


def clip_model(model, volumes, mode, quality):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    signature = json.dumps([volumes, mode, quality], separators=(",", ":"), sort_keys=True)
    existing = getattr(model, "cut_variant", None)
    if existing and existing[0] == signature:
        return existing[1]
    keep_inside = mode != "outside"
    warning = []
    cutter = None
    extents, omit = [], set()
    for item in volumes:
        try:
            solid = volume_shape(item, model)
            if cutter is not None:
                fused = BRepAlgoAPI_Fuse(cutter, solid)
                if not fused.IsDone() or fused.Shape().IsNull():
                    raise ValueError("The clipping volumes could not be combined.")
                cutter = fused.Shape()
            else:
                cutter = solid
            center, size = np.asarray(item["center"]), np.asarray(item["size"])
            extents.append((item["kind"], (center - size / 2, center + size / 2)))
            if item.get("objectId"):
                omit.add(item["objectId"])
        except (KeyError, ValueError, RuntimeError) as error:
            warning.append(str(error))
    if cutter is None:
        return model, warning
    clipped = []
    mesh_clip = None
    boolean = BRepAlgoAPI_Common if keep_inside else BRepAlgoAPI_Cut
    for obj in model.objects:
        if obj.id in omit:
            continue
        arrays = [a.reshape(-1, 3) for a in (obj.triangles, obj.lines) if len(a)]
        limits = bounds(np.concatenate(arrays))
        relations = [volume_overlap(limits, kind, box) for kind, box in extents]
        if not any(intersects for intersects, _ in relations):
            if not keep_inside:
                clipped.append(obj)
            continue
        if any(contained for _, contained in relations):
            if keep_inside:
                clipped.append(obj)
            continue
        try:
            if not obj.cad or quality != "detail":
                if mesh_clip is None:
                    span = min(np.min(high - low) for _, (low, high) in extents)
                    resolution = {"fast": .004, "medium": .002, "detail": .001}[quality]
                    mesh_clip = MeshClip(tessellate(cutter, max(1e-5, span * resolution)))
                triangles, lines, caps, strokes = mesh_clip.apply(obj.triangles, obj.lines, keep_inside)
                if len(triangles) or len(lines):
                    clipped.append(replace(obj, triangles=triangles.reshape(-1, 3, 3), lines=lines.reshape(-1, 2, 3),
                                           cad=None, cut_faces=caps.reshape(-1, 3, 3),
                                           clipped_strokes=strokes.reshape(-1, 4, 3)))
                continue
            lines = curve_pieces(obj.lines, cutter, keep_inside) if len(obj.lines) else obj.lines
            source = None
            caps = None
            triangles = np.empty((0, 3, 3))
            if len(obj.triangles):
                original = closed_solid(obj.cad.placed(model.units, model.datum))
                result = boolean(original, cutter)
                if not result.IsDone():
                    raise ValueError("The Boolean operation could not be completed.")
                shape = result.Shape()
                if not shape.IsNull() and TopExp_Explorer(shape, TopAbs_FACE).More():
                    tolerance = .00025
                    triangles = tessellate(shape, tolerance)
                    caps = cap_triangles(result, cutter, shape, tolerance)
                    source = PlacedCadBody(shape)
            if len(triangles) or len(lines):
                clipped.append(replace(obj, triangles=triangles, lines=lines, cad=source, cut_faces=caps))
        except (ValueError, RuntimeError) as error:
            warning.append(f"Could not clip {obj.name}. {error}")
            if not keep_inside:
                clipped.append(obj)
    model_variant = copy(model)
    model_variant.objects = clipped
    # Do not retain refinement or clipping caches on the short-lived variant.
    model_variant.__dict__.pop("refined", None)
    model_variant.__dict__.pop("cut_variant", None)
    model_variant.__dict__.pop("_buffers", None)
    model.cut_variant = signature, (model_variant, warning)
    return model_variant, warning
