"""Native model readers and the shared Drawing Studio coordinate system."""
from collections import Counter
from functools import cached_property, lru_cache
from dataclasses import InitVar, dataclass, field
from io import BytesIO
import base64
import gzip
import json
import mimetypes
from pathlib import Path
import re
import struct
from urllib.parse import unquote

import numpy as np

from project import Project

UNITS = {"mm": .001, "cm": .01, "m": 1, "in": .0254, "ft": .3048}
RHINO_UNITS = {
    1: 1e-6, 2: .001, 3: .01, 4: 1, 5: 1000, 6: 2.54e-8, 7: 2.54e-5,
    8: .0254, 9: .3048, 10: 1609.344, 12: 1e-10, 13: 1e-9, 14: .1,
    15: 10, 16: 100, 17: 1e6, 18: 1e9, 19: .9144, 20: .0254 / 72,
    21: .0254 / 6, 22: 1852, 23: 1.4959787e11, 24: 9.4607304725808e15, 25: 3.08567758e16
}
DEFAULT_COLOR = (140, 153, 145)


@dataclass(frozen=True)
class Layer:
    key: str
    path: str
    color: tuple = DEFAULT_COLOR
    weight: float = 0

    @property
    def label(self):
        return self.path.replace("::", " › ")


@dataclass
class ModelObject:
    id: str
    name: str
    layer: Layer
    triangles: np.ndarray
    lines: np.ndarray
    color: tuple | None = None
    glazing: bool = False
    cad: object = None
    cut_faces: np.ndarray | None = None
    clipped_strokes: np.ndarray | None = None

    @cached_property
    def triangle_bounds(self):
        return self.triangles.min(axis=(0, 1)), self.triangles.max(axis=(0, 1))

    @cached_property
    def bounds(self):
        if not len(self.triangles):
            return self.lines.min(axis=(0, 1)), self.lines.max(axis=(0, 1))
        low, high = self.triangle_bounds
        if len(self.lines):
            low = np.minimum(low, self.lines.min(axis=(0, 1)))
            high = np.maximum(high, self.lines.max(axis=(0, 1)))
        return low, high


@dataclass
class Model:
    name: str
    objects: list
    datum: list
    units: float
    warnings: list = field(default_factory=list)
    registry: list = field(default_factory=list)
    storey: float = 3.5
    source_bounds: InitVar[np.ndarray | None] = None

    def __post_init__(self, source_bounds):
        if not self.objects:
            raise ValueError("The file contains no valid geometry that can be drawn.")
        if source_bounds is None:
            arrays = [a for obj in self.objects for a in (obj.triangles, obj.lines) if len(a)]
            if not arrays:
                raise ValueError("The file contains no valid geometry that can be drawn.")
            self.low = np.min([a.min(axis=(0, 1)) for a in arrays], axis=0)
            self.high = np.max([a.max(axis=(0, 1)) for a in arrays], axis=0)
        else:
            drawing_bounds = drawing_coordinates(source_bounds, self.units, self.datum)
            self.low, self.high = drawing_bounds.min(axis=0), drawing_bounds.max(axis=0)
        if not np.isfinite([self.low, self.high]).all():
            raise ValueError("The file contains coordinates outside the supported range.")
        self.layers = list(dict.fromkeys(obj.layer for obj in self.objects))
        self.triangle_count = sum(len(obj.triangles) for obj in self.objects)


def drawing_coordinates(points, units, datum):
    """Transform directly into the contiguous, double-precision array the engine reads."""
    relative = np.empty(points.shape, dtype=np.float64)
    for axis, source in enumerate((0, 2, 1)):
        column = relative[..., axis]
        np.multiply(points[..., source], units, out=column)
        column -= datum[source]
    relative[..., 0] *= -1
    return relative


def normalize_triangle_buffer(triangles, units, datum):
    """Normalize non-overlapping archive mesh slices with bounded scratch space."""
    triangles *= units
    triangles -= datum
    for start in range(0, len(triangles), 65_536):
        chunk = triangles[start:start + 65_536]
        east = chunk[..., 1].copy()
        chunk[..., 0] *= -1
        chunk[..., 1] = chunk[..., 2]
        chunk[..., 2] = east


class Builder:
    def __init__(self, name, units, reference=None):
        self.name = name
        self.units = units
        self.reference = reference if isinstance(reference, dict) else {}
        self.objects = []
        self.warnings = Counter()
        self.registry = []
        self.mutable_triangles = set()

    def add(self, layer, name, triangles, lines, *, id=None, color=None, glazing=False, cad=None, own_triangles=False):
        triangles = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
        lines = np.asarray(lines, dtype=np.float64).reshape(-1, 2, 3)
        if not len(triangles) and not len(lines):
            return
        if id is None:
            id = json.dumps([layer.key, name, len(self.objects)], ensure_ascii=False, separators=(",", ":"))
        self.objects.append(ModelObject(id, name, layer, triangles, lines, color, glazing, cad))
        if own_triangles:
            self.mutable_triangles.add(id)

    def finish(self):
        def extents():
            arrays = [a for obj in self.objects for a in (obj.triangles, obj.lines) if len(a)]
            if not arrays:
                raise ValueError("The file contains no visible geometry that can be drawn.")
            return (np.min([a.min(axis=(0, 1)) for a in arrays], axis=0),
                    np.max([a.max(axis=(0, 1)) for a in arrays], axis=0))

        low, high = extents()
        skipped = 0
        if not np.isfinite([low, high]).all():
            for obj in self.objects:
                for key in ("triangles", "lines"):
                    primitives = getattr(obj, key)
                    valid = np.isfinite(primitives).all(axis=(1, 2))
                    count = len(primitives) - np.count_nonzero(valid)
                    if count:
                        setattr(obj, key, primitives[valid])
                        skipped += count
            self.objects = [obj for obj in self.objects if len(obj.triangles) or len(obj.lines)]
            low, high = extents()
        datum = self.reference.get("datum")
        if not isinstance(datum, list) or len(datum) != 3 or not np.isfinite(datum).all():
            mid = (low + high) * self.units / 2
            datum = [mid[0], mid[1], low[2] * self.units]
        for obj in self.objects:
            if obj.id in self.mutable_triangles:
                normalize_triangle_buffer(obj.triangles, self.units, datum)
            else:
                obj.triangles = drawing_coordinates(obj.triangles, self.units, datum)
            obj.lines = drawing_coordinates(obj.lines, self.units, datum)
        warnings = [f"{count} {kind} object{'s' if count != 1 else ''} could only show edges or could not be drawn."
                    for kind, count in self.warnings.items()]
        if skipped:
            warnings.append(f"Ignored {skipped:,} triangles or line segments with non-finite coordinates.")
        return Model(self.name, self.objects, datum, self.units, warnings, self.registry, source_bounds=np.stack((low, high)))


def point(value):
    return value.X, value.Y, value.Z


def mesh_array(mesh):
    vertices = np.asarray([point(v) for v in mesh.Vertices], dtype=np.float64).reshape(-1, 3)
    faces = np.asarray(list(mesh.Faces), dtype=np.int64).reshape(-1, 4)
    quads = faces[faces[:, 2] != faces[:, 3]]
    indices = np.concatenate((faces[:, :3], quads[:, [0, 2, 3]]))
    valid = np.logical_and(indices >= 0, indices < len(vertices)).all(axis=1)
    return vertices[indices[valid]]


def curve_array(curve):
    import rhino3dm as r

    if isinstance(curve, r.LineCurve):
        vertices = np.asarray([point(curve.PointAtStart), point(curve.PointAtEnd)])
    elif isinstance(curve, r.PolylineCurve):
        vertices = np.asarray([point(curve.Point(i)) for i in range(curve.PointCount)])
    else:
        domain = curve.Domain
        count = 1 if curve.IsLinear(1e-6) else min(600, max(8, curve.SpanCount * (1 if curve.Degree <= 1 else 16)))
        vertices = np.asarray([point(curve.PointAt(t)) for t in np.linspace(domain.T0, domain.T1, count + 1)])
    return np.stack((vertices[:-1], vertices[1:]), axis=1)


def rhino_layers(layers, reference):
    registry = {entry["key"]: entry for entry in reference.get("layers", []) if
                isinstance(entry, dict) and all(isinstance(entry.get(k), str) for k in ("key", "path", "id"))}
    by_id = {entry["id"]: entry["key"] for entry in registry.values()}
    by_path = {entry["path"]: entry["key"] for entry in registry.values()}
    used = set()
    keys = {}
    for index, id, _, _, _ in layers:
        if id in by_id and by_id[id] not in used:
            keys[index] = by_id[id]
            used.add(by_id[id])
    for index, id, path, _, _ in layers:
        key = keys.get(index)
        if not key:
            key = by_path.get(path)
            if not key or key in used:
                key, suffix = path, 2
                while key in registry or key in used:
                    key = f"{path} ({suffix})"
                    suffix += 1
            used.add(key)
        keys[index] = key
        registry[key] = {"key": key, "id": id, "path": path}
    return {index: Layer(keys[index], path, color, weight)
            for index, _, path, color, weight in layers}, list(registry.values())


def glazing_name(path):
    return bool(re.search(r"\b(glass|glazing|panes?|vitrines?)\b", path, re.I) and not re.search(
        r"\b(frames?|mullions?|transoms?|sills?|hardware|trim)\b", path.split("::")[-1], re.I))


def open_plain_rhino_meshes(project, reference, result):
    triangles = result["triangles"]
    units = UNITS.get(project.manifest.get("units"), RHINO_UNITS.get(result["units"], 1))
    metadata, registry = rhino_layers(result["layers"], reference)
    low, high = triangles.min(axis=(0, 1)), triangles.max(axis=(0, 1))
    default = Layer("Default", "Default")
    layer_glazing = {index: glazing_name(layer.path) for index, layer in metadata.items()}
    lines = np.empty((0, 2, 3))
    offset = 0
    objects = []
    for count, index, id, name in result["objects"]:
        layer = metadata.get(index, default)
        objects.append(ModelObject("/" + id, name or layer.path, layer, triangles[offset:offset + count],
                                   lines, glazing=layer_glazing.get(index, False)))
        offset += count
    if not np.isfinite([low, high]).all():
        builder = Builder(project.name, units, reference)
        builder.objects, builder.registry = objects, registry
        return builder.finish()
    midpoint = (low + high) * units / 2
    datum = reference.get("datum", [midpoint[0], midpoint[1], low[2] * units])
    normalize_triangle_buffer(triangles, units, datum)
    return Model(project.name, objects, datum, units, registry=registry, source_bounds=np.stack((low, high)))


def read_rhino(project):
    import rhino3dm as r

    reference = project.manifest.get("sourceReference") or {}
    mesh_by_id = {}
    if len(project.model_bytes) > 1024 * 1024:
        from _brep_archive import mesh_buffers

        archived_meshes = mesh_buffers(project.model_bytes)
        if archived_meshes is not None:
            if archived_meshes["complete"]:
                return open_plain_rhino_meshes(project, reference, archived_meshes)
            offset = 0
            for count, _, key, _ in archived_meshes["objects"]:
                mesh_by_id[key.lower()] = archived_meshes["triangles"][offset:offset + count]
                offset += count
    doc = r.File3dm.FromByteArray(project.model_bytes)
    if doc is None:
        raise ValueError("This does not look like a Rhino .3dm file.")
    units = UNITS.get(project.manifest.get("units"), RHINO_UNITS.get(int(doc.Settings.ModelUnitSystem), 1))
    builder = Builder(project.name, units, reference)
    layers = list(doc.Layers)
    metadata, builder.registry = rhino_layers([
        (layer.Index, str(layer.Id), layer.FullPath or layer.Name or "Default", tuple(layer.Color[:3]), layer.PlotWeight)
        for layer in layers
    ], reference)
    originals = {layer.Index: layer for layer in layers}
    parents = {layer.Id: layer for layer in layers}
    materials = list(doc.Materials)
    definitions = {item.Id: item for item in doc.InstanceDefinitions}
    default = Layer("Default", "Default")
    block_geometry = {}
    cache_bytes = 0
    empty_mesh = np.empty((0, 3, 3))
    empty_lines = np.empty((0, 2, 3))
    identity = np.eye(4)

    @lru_cache(maxsize=512)
    def block_members(definition_id):
        return tuple(doc.Objects.FindId(member) for member in definitions[definition_id].GetObjectIds())

    def visible(layer):
        for _ in range(32):
            if layer is None:
                return True
            if not layer.Visible:
                return False
            layer = parents.get(layer.ParentLayerId)
        return False

    def geometry(shape, triangles, lines):
        from cad import CadBody

        if isinstance(shape, r.Mesh):
            triangles.append(mesh_array(shape))
        elif isinstance(shape, r.Brep):
            cad = CadBody(shape.Duplicate(), identity)
            missing = False
            for face in shape.Faces:
                mesh = face.GetMesh(r.MeshType.Render) or face.GetMesh(r.MeshType.Any)
                if mesh is not None:
                    triangles.append(mesh_array(mesh))
                else:
                    missing = True
            if missing:
                try:
                    triangles[:] = [cad.mesh(units)]
                except (ValueError, RuntimeError, ImportError):
                    builder.warnings["Brep"] += 1
                    lines.extend(curve_array(edge) for edge in shape.Edges)
            return cad
        elif isinstance(shape, r.Extrusion):
            mesh = shape.GetMesh(r.MeshType.Render) or shape.GetMesh(r.MeshType.Any)
            if mesh is not None:
                triangles.append(mesh_array(mesh))
                return CadBody(shape.ToBrep(True), identity)
            else:
                return geometry(shape.ToBrep(True), triangles, lines)
        elif isinstance(shape, r.Curve):
            lines.append(curve_array(shape))
        else:
            builder.warnings[type(shape).__name__] += 1

    def add(item, matrix, path="", inherited=None, depth=0):
        nonlocal cache_bytes
        attributes = item.Attributes
        original = originals.get(attributes.LayerIndex)
        if not attributes.Visible or not visible(original):
            return
        layer = metadata.get(attributes.LayerIndex, default)
        id = f"{path}/{attributes.Id}"
        shape = item.Geometry
        material_index = (attributes.MaterialIndex
                          if attributes.MaterialSource == r.ObjectMaterialSource.MaterialFromObject
                          else original.RenderMaterialIndex if original else -1)
        material = materials[material_index] if 0 <= material_index < len(materials) else None
        if attributes.MaterialSource == r.ObjectMaterialSource.MaterialFromParent and inherited:
            material = inherited[1]
        color = None
        if attributes.ColorSource == r.ObjectColorSource.ColorFromObject:
            color = tuple(attributes.ObjectColor[:3])
        elif attributes.ColorSource == r.ObjectColorSource.ColorFromMaterial and material:
            color = tuple(material.DiffuseColor[:3])
        elif attributes.ColorSource == r.ObjectColorSource.ColorFromParent and inherited:
            color = inherited[0]
        if isinstance(shape, r.InstanceReference):
            definition = definitions.get(shape.ParentIdefId)
            if definition is None or depth >= 32:
                builder.warnings["Block reference"] += 1
                return
            transform = np.asarray(shape.Xform.ToFloatArray(True), dtype=np.float64).reshape(4, 4)
            next_matrix = matrix @ transform
            for child in block_members(shape.ParentIdefId):
                if child:
                    add(child, next_matrix, id, (color or layer.color, material), depth + 1)
            return
        cached = block_geometry.get(attributes.Id) if depth else None
        archived_mesh = None
        if cached is None:
            triangles, lines = [], []
            warnings_before = builder.warnings.copy() if depth else None
            archived_mesh = mesh_by_id.get(str(attributes.Id)) if isinstance(shape, r.Mesh) and not depth else None
            if archived_mesh is None:
                cad = geometry(shape, triangles, lines)
            else:
                triangles.append(archived_mesh)
                cad = None
            mesh = np.concatenate(triangles) if len(triangles) > 1 else (triangles[0] if triangles else empty_mesh)
            curves = np.concatenate(lines) if len(lines) > 1 else (lines[0] if lines else empty_lines)
            if depth and len(block_geometry) < 512 and cache_bytes + mesh.nbytes + curves.nbytes <= 64 * 1024 ** 2:
                block_geometry[attributes.Id] = (mesh, curves, cad, builder.warnings - warnings_before)
                cache_bytes += mesh.nbytes + curves.nbytes
        else:
            mesh, curves, cad, warnings = cached
            builder.warnings.update(warnings)
        if not len(mesh) and not len(curves):
            return

        glazing = material.Transparency > .05 if material else glazing_name(layer.path)
        if depth:
            mesh = mesh @ matrix[:3, :3].T + matrix[:3, 3]
            curves = curves @ matrix[:3, :3].T + matrix[:3, 3]
        builder.add(layer, attributes.Name or layer.path, mesh, curves, id=id, color=color,
                    glazing=glazing, cad=cad.instance(matrix) if depth and cad else cad,
                    own_triangles=archived_mesh is not None)

    def load_objects():
        for item in doc.Objects:
            if not item.Attributes.IsInstanceDefinitionObject:
                add(item, identity)

    load_objects()
    # Only the drawing arrays and standalone B-rep copies are needed after import.
    block_members.cache_clear()
    block_geometry.clear()
    mesh_by_id.clear()
    definitions.clear()
    materials.clear()
    originals.clear()
    parents.clear()
    layers.clear()
    del doc
    return builder.finish()


def read_obj(project):
    builder = Builder(project.name, UNITS.get(project.manifest.get("units"), 1))
    vertices, triangles, lines = [], [], []
    layer = Layer("OBJ", "OBJ")

    def flush():
        builder.add(layer, layer.path, triangles, lines)
        triangles.clear()
        lines.clear()

    for line in project.model_bytes.decode("utf-8-sig", errors="replace").splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        kind, *values = fields
        if kind == "v" and len(values) >= 3:
            vertices.append([float(axis) for axis in values[:3]])
        elif kind in ("o", "g"):
            flush()
            key = " ".join(values) or "OBJ"
            layer = Layer(key, key)
        elif kind in ("f", "l"):
            indices = [int(value.partition("/")[0]) for value in values]
            points = [vertices[index if index < 0 else index - 1] for index in indices
                      if index and -len(vertices) <= index <= len(vertices)]
            if kind == "f":
                triangles.extend((points[0], a, b) for a, b in zip(points[1:], points[2:]))
            else:
                lines.extend(zip(points, points[1:]))
    flush()
    return builder.finish()


def portable_gltf(path, data):
    document = json.loads(data)
    for category in ("buffers", "images"):
        for item in document.get(category, []):
            uri = item.get("uri")
            if not uri or uri.startswith("data:"):
                continue
            sidecar = (path.parent / unquote(uri)).resolve()
            if not sidecar.is_relative_to(path.parent.resolve()) or not sidecar.is_file():
                raise ValueError(f"Could not find the glTF file {uri} beside the selected model.")
            media = item.get("mimeType") or mimetypes.guess_type(sidecar.name)[0] or "application/octet-stream"
            item["uri"] = f"data:{media};base64," + base64.b64encode(sidecar.read_bytes()).decode("ascii")
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()


def read_gltf(project, file_type):
    import trimesh

    scene = trimesh.load_scene(BytesIO(project.model_bytes), file_type=file_type, process=False)
    builder = Builder(project.name, UNITS.get(project.manifest.get("units"), 1))
    for node in scene.graph.nodes_geometry:
        matrix, geometry = scene.graph[node]
        mesh = scene.geometry[geometry]
        if not isinstance(mesh, trimesh.Trimesh):
            continue
        vertices = trimesh.transform_points(mesh.vertices, matrix)
        # glTF is Y-up, while Builder takes Rhino Z-up.
        vertices = vertices[:, [0, 2, 1]] * [1, -1, 1]
        material = getattr(mesh.visual, "material", None)
        color = tuple(int(v) for v in getattr(material, "main_color", (*DEFAULT_COLOR, 255)))
        label = (getattr(material, "name", None) or str(node))
        glazing = color[3] < 242 or getattr(material, "alphaMode", None) == "BLEND"
        layer = Layer(label + (" · glazing" if glazing else ""), label, color[:3])
        builder.add(layer, str(node), vertices[mesh.faces], [], glazing=glazing)
    return builder.finish()


def read_ifc(project):
    import ifcopenshell
    import ifcopenshell.geom

    model = ifcopenshell.file.from_string(project.model_bytes.decode("utf-8-sig"))
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    builder = Builder(project.name, UNITS.get(project.manifest.get("units"), 1))
    for shape in ifcopenshell.geom.iterate(settings, model, num_threads=4):
        geometry = shape.geometry
        points = np.asarray(geometry.verts, dtype=np.float64).reshape(-1, 3)
        faces = np.asarray(geometry.faces, dtype=np.int64).reshape(-1, 3)
        layer = Layer(shape.type, shape.type)
        builder.add(layer, shape.name or shape.type, points[faces], [], id=str(shape.guid))
    return builder.finish()


def read_sample(sample_data):
    with gzip.open(sample_data, "rb") as file:
        manifest_length, solid_count, glass_count, line_count = struct.unpack("<4I", file.read(16))
        manifest = json.loads(file.read(manifest_length))
        solid, glass, lines = (
            np.frombuffer(file.read(count * 12), dtype="<f4").reshape(-1, 3)
            for count in (solid_count, glass_count, line_count)
        )
    layers = {row["key"]: Layer(row["key"], row["label"], tuple(round(v * 255) for v in row["color"]))
              for row in manifest["layers"]}
    starts = manifest["groups"]
    ends = starts[1:] + [{"solid": 10 * solid_count, "glass": 10 * glass_count, "lines": 10 * line_count}]
    cutters = iter(manifest["cutters"])
    objects = []
    for index, (entry, end) in enumerate(zip(starts, ends)):
        glazing = end["glass"] > entry["glass"]
        attr, faces = ("glass", glass) if glazing else ("solid", solid)
        triangles = faces[entry[attr] // 10:end[attr] // 10].reshape(-1, 3, 3)
        segments = lines[entry["lines"] // 10:end["lines"] // 10].reshape(-1, 2, 3)
        if len(triangles) or len(segments):
            id = next(cutters)["id"] if len(triangles) else f"line-{index}"
            objects.append(ModelObject(id, entry["name"], layers[entry["layer"]], triangles, segments, glazing=glazing))
    return Model(manifest["name"], objects, manifest["datum"], 1, manifest["warnings"],
                 storey=manifest["defaultStoreyHeight"])


def read_model(project, sample_data):
    source = project.manifest["source"]
    if source["type"] == "optics-sample":
        return read_sample(sample_data)
    extension = Path(source["name"]).suffix.lower()
    if extension in (".gltf", ".glb"):
        return read_gltf(project, extension[1:])
    return {".3dm": read_rhino, ".obj": read_obj, ".ifc": read_ifc}[extension](project)


def open_model(path, sample_path, previous=None):
    if path is None:
        project = Project.new("The Optics Building", b"", sample=True)
    elif path.suffix.lower() == ".fixboi":
        project = Project.read(path)
    else:
        data = path.read_bytes()
        if path.suffix.lower() == ".gltf":
            data = portable_gltf(path, data)
        if previous is not None:
            project = previous.replace_model(path, data)
        else:
            project = Project.new(path.name, data, path.stat().st_mtime_ns // 1_000_000)
    model = read_model(project, sample_path)
    if previous is None and path is not None and path.suffix.lower() == ".fixboi":
        return project, model
    if model.registry:
        project.manifest["sourceReference"] = {
            "datum": model.datum, "layers": model.registry, "metresPerUnit": model.units
        }
    project.working.setdefault("metresPerUnit", model.units)
    project.working.setdefault("frameScale", model.units)
    project.settings.setdefault("storey", model.storey)
    return project, model
