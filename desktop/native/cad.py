"""Convert Rhino's original trim curves and surfaces into Open CASCADE faces."""
import base64
from copy import copy
from itertools import groupby
from threading import Lock

import numpy as np

from model import drawing_coordinates


class CadGeometry:
    def __init__(self, brep):
        self.brep = brep
        self.shape = None
        self.lock = Lock()
        self.instanced = False

    def get_shape(self):
        if self.shape is None:
            self.shape = shape_from_rhino(self.brep)
            self.brep = None
        return self.shape


class CadBody:
    def __init__(self, brep, matrix):
        self.source = CadGeometry(brep)
        self.matrix = matrix

    def instance(self, matrix):
        self.source.instanced = True
        body = copy(self)
        body.matrix = matrix
        return body

    def model_coordinates(self, points):
        return points @ self.matrix[:3, :3].T + self.matrix[:3, 3]

    def mesh(self, metres_per_unit, tolerance=.004):
        with self.source.lock:
            return tessellate(self.source.get_shape(), tolerance / metres_per_unit)

    def placed(self, units, datum):
        axes = np.asarray([[-1, 0, 0], [0, 0, 1], [0, 1, 0]])
        placement = np.eye(4)
        placement[:3, :3] = axes @ self.matrix[:3, :3] * units
        placement[:3, 3] = axes @ (self.matrix[:3, 3] * units - datum)
        with self.source.lock:
            return transform_shape(self.source.get_shape(), placement)

    def refined_mesh(self, units, datum, raw):
        return drawing_coordinates(self.model_coordinates(raw), units, datum)

    def cut(self, equation, units, datum):
        normal = np.asarray([-equation[0], equation[2], equation[1]])
        local = units * (self.matrix[:3, :3].T @ normal)
        level = equation[3] + normal @ datum - units * (normal @ self.matrix[:3, 3])
        origin = local * (level / (local @ local))
        with self.source.lock:
            raw, curves = section(self.source.get_shape(), local, origin, .0002 / units, curved=True)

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
    if len(faces) == 1 and "sphere" in faces[0]:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
        x, y, z, radius = faces[0]["sphere"]
        return BRepPrimAPI_MakeSphere(gp_Pnt(x, y, z), radius).Shape()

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
    result = []
    start, end = curve.FirstParameter(), curve.LastParameter()
    pending = [(start, end, 0)]
    while pending:
        a, b, level = pending.pop()
        # HLR can produce curves with nonuniform or singular parameter derivatives.
        # Fit a cubic through four evaluated points and subdivide to drawing tolerance.
        p0, first, second, p3 = (np.asarray(curve.Value(a + (b - a) * t).Coord())
                                  for t in (0, 1 / 3, 2 / 3, 1))
        q1, q2 = (27 * first - 8 * p0 - p3) / 6, (27 * second - p0 - 8 * p3) / 6
        p1, p2 = (2 * q1 - q2) / 3, (2 * q2 - q1) / 3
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


class PlacedCadBody:
    """A CAD object already stored in drawing coordinates (metres)."""

    def __init__(self, shape):
        self.shape = shape
        self.lock = Lock()

    def placed(self, _units, _datum):
        return self.shape

    def cut(self, equation, _units, _datum):
        normal = np.asarray(equation[:3])
        origin = normal * (equation[3] / (normal @ normal))
        with self.lock:
            return section(self.shape, normal, origin, .0002, curved=True)


def transform_shape(shape, matrix):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform, BRepBuilderAPI_Transform
    from OCP.gp import gp_GTrsf, gp_Mat, gp_Trsf, gp_XYZ

    axes = matrix[:3, :3]
    factor = np.linalg.norm(axes[:, 0])
    if np.allclose(axes.T @ axes, np.eye(3) * factor ** 2, rtol=1e-7, atol=factor ** 2 * 1e-8):
        transform = gp_Trsf()
        transform.SetValues(*matrix[:3].reshape(-1))
        return BRepBuilderAPI_Transform(shape, transform, True, False).Shape()
    general = gp_GTrsf(gp_Mat(*axes.reshape(-1)), gp_XYZ(*matrix[:3, 3]))
    return BRepBuilderAPI_GTransform(shape, general, True).Shape()


def closed_solid(shape):
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound

    if not shape.IsNull() and TopExp_Explorer(shape, TopAbs_SOLID).More():
        return shape
    sew = BRepBuilderAPI_Sewing(2e-7)
    sew.Add(shape)
    sew.Perform()
    sewn = sew.SewedShape()
    shells = TopExp_Explorer(sewn, TopAbs_SHELL)
    builder, output = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(output)
    count = 0
    while shells.More():
        shell = TopoDS.Shell_s(shells.Current())
        if not BRep_Tool.IsClosed_s(shell):
            return shape
        solid = BRepBuilderAPI_MakeSolid(shell).Solid()
        if not BRepLib.OrientClosedSolid_s(solid):
            return shape
        builder.Add(output, solid)
        count += 1
        shells.Next()
    return output if count else shape


def shape_bounds(shape):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    if box.IsVoid() or box.IsOpen():
        return None
    limits = np.asarray(box.Get()).reshape(2, 3)
    return limits if np.isfinite(limits).all() else None


def apply_halfspaces(shape, planes):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeHalfSpace
    from OCP.TopoDS import TopoDS_Shape
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    if not planes:
        return shape
    limits = shape_bounds(shape)
    if limits is not None:
        low, high = limits
        crossing_planes = []
        for plane in planes:
            normal, level = np.asarray(plane[:3]), plane[3]
            # A strictly separated analytical bound makes the halfspace Boolean redundant.
            if normal @ np.where(normal >= 0, low, high) > level + 1e-6:
                return TopoDS_Shape()
            if normal @ np.where(normal >= 0, high, low) >= level - 1e-6:
                crossing_planes.append(plane)
        planes = crossing_planes
    shape = closed_solid(shape)
    for x, y, z, level in planes:
        normal = np.asarray([x, y, z])
        point = normal * (level / (normal @ normal))
        face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*point), gp_Dir(*normal))).Face()
        kept = gp_Pnt(*(point - normal))
        halfspace = BRepPrimAPI_MakeHalfSpace(face, kept).Solid()
        operation = BRepAlgoAPI_Common(shape, halfspace)
        if not operation.IsDone():
            raise ValueError("The CAD kernel could not trim this drawing view.")
        shape = operation.Shape()
        if shape.IsNull():
            break
    return shape


def overlap_groups(shapes, right, back):
    """Find sets of shapes that could hide one another in an orthographic projection."""
    if len(shapes) < 8:
        return [shapes]
    axes = np.stack((right, np.cross(back, right)), axis=1)
    bounds = []
    for i, (_, shape) in enumerate(shapes):
        limits = shape_bounds(shape)
        if limits is None:
            return [shapes]
        low, high = limits
        midpoint = ((low + high) * .5) @ axes
        reach = ((high - low) * .5) @ np.abs(axes) + 1e-6
        bounds.append((*(midpoint - reach), *(midpoint + reach), i))

    parents = list(range(len(shapes)))

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    active = []
    for bound in sorted(bounds):
        x0, y0, _, y1, i = bound
        active = [other for other in active if other[2] >= x0]
        for _, low, _, high, j in active:
            if low <= y1 and high >= y0:
                parents[root(j)] = root(i)
        active.append(bound)

    groups = {}
    for i, shape in enumerate(shapes):
        groups.setdefault(root(i), []).append(shape)
    return groups.values()


def visible_curves(shapes, right, back, planes, spatial=False):
    """Return projected visible hard edges and silhouettes of the original CAD surfaces."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape, HLRBRep_TypeOfResultingEdge
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    valid_shapes = []
    for index, shape in shapes:
        if planes:
            shape = apply_halfspaces(BRepBuilderAPI_Copy(shape).Shape(), planes)
        if shape.IsNull() or not TopExp_Explorer(shape, TopAbs_FACE).More():
            continue
        valid_shapes.append((index, shape))
    if not valid_shapes:
        return {}
    projector = HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*back), gp_Dir(*right)))
    curves = {}
    # Separated projected bounds cannot occlude one another. Each intersecting set still
    # uses the exact CAD algorithm and the original surfaces, including partial overlaps.
    for group in overlap_groups(valid_shapes, right, back):
        algorithm = HLRBRep_Algo()
        # HLR can modify its inputs. Copy just the active group when there was no section to clip.
        drawing_group = group if planes else [(index, BRepBuilderAPI_Copy(shape).Shape()) for index, shape in group]
        for _, shape in drawing_group:
            algorithm.Add(shape)
        algorithm.Projector(projector)
        algorithm.Update()
        algorithm.Hide()
        projected = HLRBRep_HLRToShape(algorithm)
        for index, shape in drawing_group:
            result = []
            for kind in (HLRBRep_TypeOfResultingEdge.HLRBRep_Sharp, HLRBRep_TypeOfResultingEdge.HLRBRep_OutLine):
                edges = projected.CompoundOfEdges(shape, kind, True, spatial)
                if edges.IsNull():
                    continue
                explorer = TopExp_Explorer(edges, TopAbs_EDGE)
                while explorer.More():
                    curve = BRepAdaptor_Curve(TopoDS.Edge_s(explorer.Current()))
                    result.extend(cubic_spans(curve, .00005))
                    explorer.Next()
            paths = np.asarray(result).reshape(-1, 4, 3)
            curves[index] = paths if spatial else paths[..., :2]
    return {index: curves[index] for index, _ in valid_shapes}
