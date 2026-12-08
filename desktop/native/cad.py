"""Convert Rhino's original trim curves and surfaces into Open CASCADE faces."""
import base64
from itertools import groupby
from threading import Lock

import numpy as np


class CadBody:
    def __init__(self, brep, matrix):
        self.brep = brep
        self.matrix = matrix
        self.shape = None
        self.lock = Lock()

    def get_shape(self):
        if self.shape is None:
            self.shape = shape_from_rhino(self.brep)
        return self.shape

    def model_coordinates(self, points):
        return points @ self.matrix[:3, :3].T + self.matrix[:3, 3]

    def mesh(self, metres_per_unit):
        return tessellate(self.get_shape(), .0008 / metres_per_unit)

    def cut(self, equation, units, datum):
        normal = np.asarray([-equation[0], equation[2], equation[1]])
        local = units * (self.matrix[:3, :3].T @ normal)
        level = equation[3] + normal @ datum - units * (normal @ self.matrix[:3, 3])
        origin = local * (level / (local @ local))
        with self.lock:
            raw, curves = section(self.get_shape(), local, origin, .0002 / units, curved=True)

        def to_drawing(points):
            return (self.model_coordinates(points) * units - datum)[..., [0, 2, 1]] * [-1, 1, 1]

        return to_drawing(raw), to_drawing(curves)


def knot_vectors(knots, values_type, counts_type):
    grouped = [(value, len(list(repetitions))) for value, repetitions in groupby(knots)]
    values, counts = values_type(1, len(grouped)), counts_type(1, len(grouped))
    for i, (value, count) in enumerate(grouped, 1):
        values.SetValue(i, value)
        counts.SetValue(i, count)
    return values, counts


def shape_from_rhino(brep):
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.Geom import Geom_BSplineSurface
    from OCP.Geom2d import Geom2d_BSplineCurve
    from OCP.Geom2dAPI import Geom2dAPI_PointsToBSpline
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TColgp import TColgp_Array1OfPnt2d, TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal, TColStd_Array2OfReal
    from OCP.TopoDS import TopoDS_Compound
    from OCP.gp import gp_Pnt, gp_Pnt2d
    import _brep_archive

    encoded = brep.Encode()
    faces = _brep_archive.surfaces(base64.b64decode(encoded["data"]), encoded["archive3dm"], encoded["opennurbs"] & 0xffffffff)
    if not faces:
        raise ValueError("Rhino returned no surfaces for this B-rep.")

    def knots(values):
        return knot_vectors(values, TColStd_Array1OfReal, TColStd_Array1OfInteger)

    def wire(surface, trims):
        builder = BRepBuilderAPI_MakeWire()
        edges = 0
        for trim in trims:
            if "samples" in trim:
                samples = trim["samples"]
                if max(abs(u - samples[0][0]) + abs(v - samples[0][1]) for u, v in samples) < 1e-9:
                    continue
                points = TColgp_Array1OfPnt2d(1, len(samples))
                for i, point in enumerate(samples, 1):
                    points.SetValue(i, gp_Pnt2d(*point))
                approximation = Geom2dAPI_PointsToBSpline(points)
                if not approximation.IsDone():
                    raise ValueError("A Rhino trim could not be mapped into the NURBS parameter space.")
                curve = approximation.Curve()
            else:
                points = TColgp_Array1OfPnt2d(1, len(trim["poles"]))
                weights = TColStd_Array1OfReal(1, len(trim["poles"]))
                for i, (point, weight) in enumerate(zip(trim["poles"], trim["weights"]), 1):
                    points.SetValue(i, gp_Pnt2d(*point))
                    weights.SetValue(i, weight)
                values, counts = knots(trim["knots"])
                curve = Geom2d_BSplineCurve(points, weights, values, counts, trim["degree"], False)
            edge = BRepBuilderAPI_MakeEdge(curve, surface)
            if edge.IsDone():
                builder.Add(edge.Edge())
                if not builder.IsDone():
                    raise ValueError("The Rhino trim edges could not be joined.")
                edges += 1
        if not edges:
            raise ValueError("The Rhino face has no usable trim loop.")
        return builder.Wire()

    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    for data in faces:
        nu, nv = len(data["poles"]), len(data["poles"][0])
        poles, weights = TColgp_Array2OfPnt(1, nu, 1, nv), TColStd_Array2OfReal(1, nu, 1, nv)
        for i, row in enumerate(data["poles"], 1):
            for j, point in enumerate(row, 1):
                poles.SetValue(i, j, gp_Pnt(*point))
                weights.SetValue(i, j, data["weights"][i - 1][j - 1])
        u_knots, u_counts = knots(data["knots"][0])
        v_knots, v_counts = knots(data["knots"][1])
        surface = Geom_BSplineSurface(poles, weights, u_knots, v_knots, u_counts, v_counts, *data["degrees"], False, False)
        outers = [l for l in data["loops"] if l["outer"]]
        if len(outers) > 1:
            raise ValueError("The Rhino surface has more than one outer trim loop.")
        if outers:
            face = BRepBuilderAPI_MakeFace(surface, wire(surface, outers[0]["trims"]), True)
        else:
            face = BRepBuilderAPI_MakeFace(surface, 1e-7)
        for loop in data["loops"]:
            if not loop["outer"]:
                face.Add(wire(surface, loop["trims"]))
        if not face.IsDone():
            raise ValueError("The Rhino face could not be reconstructed from its trims.")
        native = face.Face()
        BRepLib.BuildCurves3d_s(native)
        repair = ShapeFix_Face(native)
        repair.Perform()
        native = repair.Face()
        if data["reversed"]:
            native.Reverse()
        builder.Add(compound, native)
    return compound


def tessellate(shape, deflection):
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    mesh = BRepMesh_IncrementalMesh(shape, deflection, False, .32, True)
    if not mesh.IsDone():
        raise ValueError("The CAD kernel could not tessellate the B-rep.")
    triangles = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation:
            transform = location.Transformation()
            nodes = [triangulation.Node(i).Transformed(transform).Coord()
                     for i in range(1, triangulation.NbNodes() + 1)]
            indices = [triangulation.Triangle(i).Get() for i in range(1, triangulation.NbTriangles() + 1)]
            index = np.asarray(indices, dtype=int) - 1
            if face.Orientation() == TopAbs_REVERSED:
                index = index[:, [0, 2, 1]]
            triangles.append(np.asarray(nodes)[index])
        explorer.Next()
    if not triangles:
        raise ValueError("The B-rep tessellation did not contain faces.")
    return np.concatenate(triangles)


def cubic_spans(curve, tolerance):
    from OCP.gp import gp_Pnt, gp_Vec

    def tangent(parameter):
        point, derivative = gp_Pnt(), gp_Vec()
        curve.D1(parameter, point, derivative)
        return np.asarray(point.Coord()), np.asarray(derivative.Coord())

    result = []
    start, end = curve.FirstParameter(), curve.LastParameter()
    pending = [(start, end, 0)]
    while pending:
        a, b, level = pending.pop()
        p0, d0 = tangent(a)
        p3, d3 = tangent(b)
        p1, p2 = p0 + d0 * (b - a) / 3, p3 - d3 * (b - a) / 3
        for t in (.25, .5, .75):
            s = 1 - t
            bezier = s ** 3 * p0 + 3 * s ** 2 * t * p1 + 3 * s * t ** 2 * p2 + t ** 3 * p3
            exact = np.asarray(curve.Value(a + (b - a) * t).Coord())
            if np.linalg.norm(exact - bezier) > tolerance:
                if level >= 14:
                    raise ValueError("The curve could not be approximated to the drawing tolerance.")
                midpoint = (a + b) / 2
                pending.extend([(midpoint, b, level + 1), (a, midpoint, level + 1)])
                break
        else:
            result.append((p0, p1, p2, p3))
    return result


def section(shape, world_normal, world_origin, deflection, curved=False):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    operation = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(*world_origin), gp_Dir(*world_normal)), False)
    operation.Approximation(True)
    operation.Build()
    if not operation.IsDone():
        raise ValueError("The CAD kernel could not intersect the B-rep with this plane.")
    explorer = TopExp_Explorer(operation.Shape(), TopAbs_EDGE)
    lines, curves = [], []
    all_curves = curved
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        curve = BRepAdaptor_Curve(edge)
        sample = GCPnts_QuasiUniformDeflection(curve, deflection)
        if sample.IsDone() and sample.NbPoints() >= 2:
            points = np.asarray([sample.Value(i).Coord() for i in range(1, sample.NbPoints() + 1)])
            lines.append(np.stack((points[:-1], points[1:]), axis=1))
            if all_curves:
                try:
                    curves.extend(cubic_spans(curve, deflection / 4))
                except (RuntimeError, ValueError):
                    all_curves = False
        explorer.Next()
    segments = np.concatenate(lines) if lines else np.empty((0, 2, 3))
    if not curved:
        return segments
    return segments, np.asarray(curves if all_curves else []).reshape(-1, 4, 3)
