"""Exercise the installed application through its native widgets, model readers and exporters."""
import json
from concurrent.futures import ThreadPoolExecutor
from math import pi
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter, sleep
from zipfile import ZipFile

import numpy as np
import rhino3dm as rhino
from PySide6.QtCore import QCoreApplication, QTimer, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtTest import QTest

import exports
from drawing import PAPER, Sheet, floor_requests, make_scene, plane_equation, request, rotate_plane, sheet_for
from model import Builder, Layer, Model, ModelObject, mesh_array, open_model
from project import Project
from tiling import plan_tiles
from viewport import SheetViewport


def wait_for(predicate, timeout=45):
    end = monotonic() + timeout
    while monotonic() < end:
        QCoreApplication.processEvents()
        if predicate():
            return
        sleep(.02)
    raise AssertionError("The native window did not complete its task.")


def rhino_fixture(path):
    file = rhino.File3dm()
    file.Settings.ModelUnitSystem = rhino.UnitSystem.Meters
    sphere = rhino.Sphere(rhino.Point3d(0, 0, 2), 2)
    box = rhino.BoundingBox(rhino.Point3d(3, 0, 0), rhino.Point3d(5, 2, 3))
    for brep in (rhino.Brep.CreateFromSphere(sphere), rhino.Brep.CreateFromBoundingBox(box)):
        assert all(face.GetMesh(rhino.MeshType.Render) is None for face in brep.Faces)
        file.Objects.AddBrep(brep)
    assert file.Write(str(path), 8)


def mixed_visibility(path):
    document = rhino.File3dm()
    document.Settings.ModelUnitSystem = rhino.UnitSystem.Meters
    sphere = rhino.Sphere(rhino.Point3d(0, 0, 2), 2)
    document.Objects.AddBrep(rhino.Brep.CreateFromSphere(sphere))
    screen = rhino.Mesh()
    for x, y in ((0, -3), (3, -3), (3, 3), (0, 3)):
        screen.Vertices.Add(x, y, 8)
    screen.Faces.AddFace(0, 1, 2, 3)
    document.Objects.AddMesh(screen)
    assert document.Write(str(path), 8)
    project, model = open_model(path, None)
    project.settings["view"] = "plan"
    frame = request(model, make_scene(model), project.manifest, project.working)
    assert len(frame["depthCurves"]) and not frame["warnings"]
    origin_x, _, scale = frame["mapping"]
    boundary = origin_x - model.datum[0] * scale
    assert np.max(frame["depthCurves"][:, ::2]) < boundary + .05


def mixed_archive_and_blocks(path):
    from _brep_archive import mesh_buffers
    from cad import overlap_groups

    document = rhino.File3dm()
    document.Settings.ModelUnitSystem = rhino.UnitSystem.Meters
    mesh = rhino.Mesh()
    for vertex in ((0, 0, 0), (3, 0, 0), (3, 2, 0), (0, 2, 0), (0, 0, 2)):
        mesh.Vertices.Add(*vertex)
    mesh.Faces.AddFace(0, 1, 2, 3)
    mesh.Faces.AddFace(0, 1, 4)
    attributes = rhino.ObjectAttributes()
    attributes.ColorSource = rhino.ObjectColorSource.ColorFromObject
    attributes.ObjectColor = (12, 34, 56, 255)
    document.Objects.AddMesh(mesh, attributes)
    sphere = rhino.Brep.CreateFromSphere(rhino.Sphere(rhino.Point3d(0, 0, 1), 1))
    member = rhino.ObjectAttributes()
    member.ColorSource = rhino.ObjectColorSource.ColorFromParent
    definition = document.InstanceDefinitions.Add("Round fitting", "", "", "", rhino.Point3d(0, 0, 0), (sphere,), (member,))
    definition_id = document.InstanceDefinitions[definition].Id
    for index in range(12):
        x, y = ((index - 1) * 5, 0) if index else (0, 3)
        reference = rhino.InstanceReference(definition_id, rhino.Transform.Translation(x, y, 0))
        document.Objects.AddInstanceObject(reference, attributes)
    assert document.Write(str(path), 8)
    archive = mesh_buffers(path.read_bytes())
    assert not archive["complete"] and np.array_equal(archive["triangles"], mesh_array(mesh))
    project, model = open_model(path, None)
    instances = [obj for obj in model.objects if obj.cad]
    assert len(instances) == 12 and len({id(obj.cad.source) for obj in instances}) == 1
    assert all(obj.color == (12, 34, 56) for obj in instances)
    assert len({obj.id for obj in instances}) == 12
    placed = [(i, obj.cad.placed(model.units, model.datum)) for i, obj in enumerate(instances)]
    groups = list(overlap_groups(placed, np.array([1, 0, 0]), np.array([0, 0, 1])))
    assert sorted(map(len, groups)) == [1] * 10 + [2]
    project.settings.update(view="elevation", viewHeadings={"elevation": 0})
    scene = make_scene(model)
    frame = request(model, scene, project.manifest, project.working)
    assert not frame["warnings"] and len(frame["depthCurves"])
    floor_work = {**project.working, "settings": dict(project.settings, view="plan", storey=.75)}
    completed = []
    levels = floor_requests(model, scene, project.manifest, floor_work, lambda count, total: completed.append((count, total)))
    first = next(levels)
    assert len(completed) == 1 and completed[0][1] > 2
    assert all(level["denominator"] == first["denominator"] for level in levels)

    incomplete = Builder("Partly damaged mesh", 1)
    incomplete.add(Layer("model", "Model"), "Mesh", np.concatenate((mesh_array(mesh), np.full((1, 3, 3), np.nan))), [])
    repaired = incomplete.finish()
    assert repaired.triangle_count == 3 and "non-finite" in repaired.warnings[0]


def clipped_panel():
    # A rectangular hole crosses the triangulation diagonal of a flat wall.
    mesh = np.array([[[-2, -2, 0], [2, -2, 0], [2, 2, 0]], [[-2, -2, 0], [2, 2, 0], [-2, 2, 0]]])
    pane = ModelObject("panel", "Panel", Layer("panel", "Panel"), mesh, np.empty((0, 2, 3)))
    model = Model("Panel", [pane], [0, 0, 0], 1)
    project = Project.new("Panel", b"")
    project.working["base"] = {"az": pi / 2, "el": 0, "target": [0, 0, 0], "halfHeight": 3}
    project.settings.update(view="nav", scale="50", volumeMode="outside",
                            volumes=[dict(id=1, kind="box", center=[.7, -.5, 0], size=[1.5, 1, 2])])
    scene = make_scene(model)
    frame = request(model, scene, project.manifest, project.working)
    x, y, scale = frame["mapping"]
    strokes = ((frame["ink"][:, :4] - [x, y, x, y]) / [scale, -scale, scale, -scale]).reshape(-1, 2, 2)
    for stroke in strokes:
        # Only the perimeter of the panel and the cut rectangle belong in the ink.
        assert any(np.allclose(stroke[:, axis], level) for axis, levels in enumerate(([-2, 2, -.05, 1.45], [-2, 2, -1, 0]))
                   for level in levels), f"Clipping generated a false stroke: {stroke}"
    assert np.isclose(np.linalg.norm(strokes[:, 1] - strokes[:, 0], axis=1).sum(), 21)
    project.settings["placement"] = {"ground": True, "x": 0, "y": 0}
    ground = request(model, scene, project.manifest, project.working)["mapping"]
    project.settings["placement"].update(x=5, y=-7)
    moved = request(model, scene, project.manifest, project.working)["mapping"]
    assert np.allclose(np.subtract(moved, ground), [5, -7, 0])


def close_geometry():
    # A steep panel covers the middle of a wire only 10 mm behind it. Wires on
    # the panel and in front of it must remain continuous at the same scale.
    slope = .82
    def panel_at(left, right, bottom, top):
        a, b, c, d = [(x, y, slope * x) for x, y in [(left, bottom), (right, bottom), (right, top), (left, top)]]
        return [[a, b, c], [a, c, d]]

    # The second row is thinner than one depth sample and has a real opening in the middle.
    faces = panel_at(-3, 3, -1, 1) + panel_at(-3, -.5, 1.24, 1.28) + panel_at(.5, 3, 1.24, 1.28)
    panel = ModelObject("panel", "Panel", Layer("panel", "Panel"), np.array(faces), np.empty((0, 2, 3)))
    wires = np.array([[(x, y, slope * x + offset) for x in (-extent, extent)]
                      for y, offset, extent in ((.14, -.01, 4), (-.41, 0, 2.5), (.7, .01, 2.5), (1.26, -.01, 4))])
    details = ModelObject("wires", "Wires", Layer("wires", "Wires"), np.empty((0, 3, 3)), wires)
    model = Model("Close panel", [panel, details], [0, 0, 0], 1)
    project = Project.new("Close panel", b"")
    project.working["base"] = {"az": pi / 2, "el": 0, "target": [0, 0, 0], "halfHeight": 3}
    project.settings.update(view="nav", scale="500")
    scene = make_scene(model)
    for quality in ("fast", "medium", "detail"):
        project.working["geometryQuality"] = quality
        frame = request(model, scene, project.manifest, project.working)
        origin_x, origin_y, scale = frame["mapping"]
        ink = frame["ink"][frame["ink"][:, 5] == 1]
        for y, expected in ((.14, [[-4, -3], [3, 4]]), (-.41, [[-2.5, 2.5]]), (.7, [[-2.5, 2.5]]),
                            (1.26, [[-4, -3], [-.5, .5], [3, 4]])):
            spans = (ink[np.isclose(ink[:, 1], origin_y - y * scale)][:, [0, 2]] - origin_x) / scale
            assert spans.shape == (len(expected), 2) and np.allclose(spans, expected, atol=.03), (quality, y, spans)


def tiled_output(temp):
    short, long = PAPER["arch-e"]
    sheet = Sheet(long, short, QColor("#ffffff"), "Tiling test", 100)
    stroke = QPainterPath()
    stroke.moveTo(12, 12)
    stroke.lineTo(long - 30, short - 30)
    sheet.add("Pen 1", stroke, QColor("#000000"), .2)
    options = (*PAPER["tabloid"], 6.4, 12.7)
    plan = plan_tiles(long, short, *options[:2], "auto", *options[2:])
    reference = plan_tiles(long, short, *options[:2], "landscape", *options[2:])
    assert plan.mixed and len(plan.tiles) == 11 and len(reference.tiles) == 12
    assert abs(sum(tile.trim_width * tile.trim_height for tile in plan.tiles) - long * short) < .01
    assert all(tile.width >= tile.trim_width and tile.height >= tile.trim_height for tile in plan.tiles)
    pdf_file, zip_file = temp / "tiled.pdf", temp / "tiles.zip"
    exports.pdf(pdf_file, exports.tiled_sheets([sheet], plan, "full"))
    pdf = pdf_file.read_bytes()
    assert re.search(rb"/Count\s+11\b", pdf) and b"/Subtype /Image" not in pdf
    boxes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
    assert len(boxes) == 11 and all((float(w), float(h)) == (1224, 792) for w, h in boxes)
    def interrupted_pages():
        yield sheet
        raise ValueError("Deliberate page generation failure")

    try:
        exports.pdf(pdf_file, interrupted_pages())
    except ValueError as error:
        assert "Deliberate page generation failure" in str(error)
    else:
        raise AssertionError("A failed floor export should report its error.")
    assert pdf_file.read_bytes() == pdf, "an incomplete floor export replaced an existing PDF"
    exports.tile_archive(zip_file, exports.tiled_sheets([sheet], plan, "edge"), "svg", 11, 72)
    with ZipFile(zip_file) as archive:
        assert len(archive.namelist()) == 11 and archive.testzip() is None
        first = archive.read(archive.namelist()[0])
        assert b"clipPath" in first and b"Tile assembly" in first
    psd_file = temp / "tile.psd"
    exports.psd(psd_file, next(exports.tiled_sheets([sheet], plan, "none")), 72)
    from psd_tools import PSDImage
    assert PSDImage.open(psd_file).size == (1224, 792)


def plane_rotation():
    # Rotate about a non-origin point of a floor-based cut and keep the same pivot.
    plane = {"axis": "horizontal", "floor": 2, "angle": 0, "offset": 1, "flip": True}
    pivot = np.array([2., 8., -3.])
    sloped = rotate_plane(plane, {"az": pi / 2, "el": 0}, pi / 4, pivot, 3.5)
    eq = plane_equation(sloped, 3.5)
    assert np.isclose(np.array(eq[:3]) @ pivot, eq[3]) and np.isclose(sloped["tilt"], 45)
    yawed = rotate_plane({"axis": "vertical", "angle": 0, "offset": 2}, {"az": 0, "el": pi / 2}, pi / 4, pivot, 3.5)
    assert not np.isclose(yawed["angle"], 0) and abs(yawed["tilt"]) < 1e-7


def sheet_pan_preview():
    viewport = SheetViewport()
    viewport.resize(480, 400)
    sheet = Sheet(200, 140, QColor("white"), "Pan test", 50)
    for layer, rect, colour in (("Drawing", (30, 30, 12, 12), "#d31b1b"),
                                ("Drawing", (153, 18, 17, 12), "#d31b1b"),
                                ("Title and scale", (105, 126, 12, 8), "#187f41")):
        path = QPainterPath()
        path.addRect(QRectF(*rect))
        sheet.add(layer, path, QColor(colour))
    viewport.set_sheet(sheet)
    viewport.moved.connect(viewport.preview_pan)
    viewport.show()
    viewport.grab()

    def on_page(x, y):
        return (viewport.paper_origin() + QPointF(x, y) * viewport.factor).toPoint()

    def color(frame, point):
        device_point = (QPointF(point) * frame.devicePixelRatio()).toPoint()
        return frame.pixelColor(device_point).name()

    start = on_page(68, 67)
    offset = QPoint(75, 40)
    anchor = on_page(36, 36)
    before = viewport.grab().toImage()
    assert color(before, anchor) == "#d31b1b"
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(viewport, start + offset)
    during = viewport.grab().toImage()
    assert color(during, anchor + offset) == "#d31b1b"
    assert color(during, anchor) == "#ffffff"
    assert color(during, on_page(110, 131)) == "#187f41"
    assert color(during, on_page(196, 42)) == "#ffffff"
    assert color(during, on_page(2, 132)) == "#ffffff"
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=start + offset)
    assert color(viewport.grab().toImage(), anchor + offset) == "#d31b1b"
    viewport.close()


def optics_clipping(window):
    window.open_path(None)
    wait_for(lambda: not window.importing)
    assert window.model.triangle_count > 350_000
    window.capture_view()
    window.tabs.setCurrentWidget(window.cut_tabs)
    window.quality.setCurrentIndex(window.quality.findData("detail"))
    # Recreate the reported case with a second cutter selected and keep-inside enabled.
    for kind, values in (("box", (-9, 0, 46, 12, 16, 32)),
                         ("spheroid", (0, 0, 48.175, 30.316, 16.978, 57.810))):
        window.volume_kind.setCurrentIndex(window.volume_kind.findData(kind))
        window.add_cut_object()
        for field, value in zip(window.volume_values, values):
            field.setValue(value)
    assert window.cut_objects.currentData() == "volume:2" and window.volume_mode.currentData() == "outside"
    window.volume_mode.setCurrentIndex(window.volume_mode.findData("inside"))
    window.cut_treatment.setCurrentIndex(window.cut_treatment.findData("crosshatch"))
    window.change_pen(0, "colors", "#503070")
    assert "#503070" in window.pen_colors[0].accessibleName() and not window.pen_colors[0].icon().isNull()

    heartbeats = []
    timer = QTimer(window, interval=40)
    timer.timeout.connect(lambda: heartbeats.append(monotonic()))
    wait_for(lambda: window.rendering)
    start = monotonic()
    timer.start()
    try:
        wait_for(lambda: not window.rendering)
    finally:
        timer.stop()
    assert len(heartbeats) >= 2, "The window did not process events while clipping the sample."
    assert window.current_frame is not None and not window.current_frame["warnings"]
    assert window.current_sheet.layers["Clipping object hatch"]
    assert window.sheet_view.guide is not None and window.export.isEnabled() and window.print_action.isEnabled()
    elapsed = round(monotonic() - start, 3)
    assert len(window.sheet_view.cut_outline[0]) == 3 and not window.viewport.cut_outline[1]

    window.volume_kind.setCurrentIndex(window.volume_kind.findData("plane"))
    window.add_cut_object()
    assert window.cut_objects.count() == 3 and window.cut_objects.currentData() == "plane:1"
    assert window.plane_group.isVisible() and window.sheet_view.cut_outline[1]
    window.cut_objects.setCurrentIndex(window.cut_objects.findData("volume:2"))
    assert window.volume_group.isVisible() and not window.plane_group.isVisible()
    assert not window.sheet_view.cut_outline[1]
    window.tabs.setCurrentIndex(0)
    assert window.sheet_view.cut_outline is None and window.viewport.cut_outline is None
    return elapsed


def site_materials(window, folder):
    source = folder / "site.obj"
    source.write_text("o Terrain\nv -6 -4 0\nv 6 -4 1\nv 6 4 1\nv -6 4 0\nf 1 2 3 4\n"
                      "o Pond\nv -3 -2 1.5\nv 3 -2 1.5\nv 3 2 1.5\nv -3 2 1.5\nf 5 6 7 8\n"
                      "o Building\nv -2 0 0\nv 2 0 0\nv 2 0 6\nv -2 0 6\nf 9 10 11 12\n", encoding="utf-8")
    window.open_path(source)
    wait_for(lambda: not window.importing)
    window.project.settings.update(view="elevation", viewHeadings={"elevation": 0})
    window.show_mode("draw")
    window.tabs.setCurrentIndex(3)
    window.cut_tabs.setCurrentIndex(2)
    wait_for(lambda: window.current_frame and window.current_frame["siteView"])

    ground = window.site_controls.groups["ground"]
    water = window.site_controls.groups["water"]
    for controls, label in ((ground, "Terrain"), (water, "Pond")):
        fields = controls[1]
        fields["mode"].setCurrentIndex(fields["mode"].findData("layer"))
        index = fields["layer"].findData(label)
        assert index >= 0 and "Suggested" in fields["layer"].itemText(index)
        fields["layer"].setCurrentIndex(index)
    wait_for(lambda: "Water hatch" in window.current_sheet.layers)
    assert window.current_sheet.layers["Ground boundary"][0].width == .5

    ground[1]["mode"].setCurrentIndex(ground[1]["mode"].findData("trace"))
    wait_for(ground[3].isEnabled)
    ground[3].click()
    viewport = window.sheet_view
    origin, rect = viewport.paper_origin(), window.current_sheet.drawing_rect
    points = [(rect.x() + rect.width() * x, rect.y() + rect.height() * y)
              for x, y in ((.25, .65), (.5, .72), (.75, .65))]
    for x, y in points:
        position = (origin + QPointF(x, y) * viewport.factor).toPoint()
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
    assert viewport.can_finish_trace()
    QTest.keyClick(viewport, Qt.Key.Key_Return)
    wait_for(lambda: "Ground boundary" in window.current_sheet.layers and not window.rendering and not window.render_timer.isActive())
    assert len(window.project.settings["siteSection"]["ground"]["trace"]["points"]) == 3
    export = folder / "site.svg"
    exports.svg(export, window.current_sheet)
    assert "Ground boundary" in export.read_text(encoding="utf-8")
    saved = folder / "site.fixboi"
    window.project.save(saved)
    assert Project.read(saved).settings["siteSection"] == window.project.settings["siteSection"]


def self_test(report, Window, application, project_in=None, project_out=None):
    # The test drives the actual widgets and drawing pipeline. It can run without a windowing
    # session on hosted build workers, where hardware OpenGL may be unavailable.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = application()
    window = app.window = Window()
    window.show()
    outcomes = {}
    clipped_panel()
    sheet_pan_preview()
    outcomes["clean_clipped_panel_and_fixed_paper_pan"] = True
    close_geometry()
    outcomes["close_geometry_visibility"] = True
    plane_rotation()
    outcomes["plane_gumball_pivot"] = True
    if project_in is not None:
        original = Project.read(project_in)
        window.open_path(project_in)
        wait_for(lambda: not window.importing)
        assert window.project is not None, window.statusBar().currentMessage()
        window.show_mode("draw")
        wait_for(lambda: window.current_sheet is not None)
        assert window.project.manifest["drawings"] == original.manifest["drawings"]
        assert window.project.model_bytes == original.model_bytes
        if project_out is not None:
            window.project.save(project_out)
        outcomes["cross_platform_project"] = True
    with TemporaryDirectory(prefix="native-drawing-studio-") as temp:
        temp = Path(temp)
        tiled_output(temp)
        outcomes["arch_e_tiled_at_original_scale"] = True
        mixed_archive_and_blocks(temp / "mixed-blocks.3dm")
        outcomes["mixed_archive_shared_block_geometry"] = True
        site_materials(window, temp)
        outcomes["site_materials_and_traces"] = True
        source = temp / "original-breps.3dm"
        rhino_fixture(source)
        window.open_path(source)
        wait_for(lambda: not window.importing)
        assert window.model is not None, window.statusBar().currentMessage()
        assert len(window.model.objects) == 2 and not window.model.warnings, window.model.warnings
        assert window.model.triangle_count > 500
        assert all(obj.cad is not None for obj in window.model.objects)
        assert window.linked == source
        outcomes["native_brep_triangles"] = window.model.triangle_count
        sphere = window.model.objects[0].triangles
        hit = window.scene.pick((sphere.min(axis=(0, 1)) + sphere.max(axis=(0, 1))) / 2,
                                [0, 1, 0], [1, 1], [])
        assert hit is not None and abs(hit[1] - sphere[..., 1].max()) < .01

        work, project = window.project.working, window.project
        for projection in ("axo", "plan", "elevation", "nav"):
            project.settings["view"] = projection
            outline = request(window.model, window.scene, project.manifest, work)
            assert outline["outlines"] and not outline["warnings"], (projection, outline["warnings"])
        project.settings["view"] = "axo"
        mesh_view = request(window.model, window.scene, project.manifest, {**work, "geometryQuality": "medium"})
        assert not mesh_view["outlines"] and len(mesh_view["ink"])
        assert len(mesh_view["model"].objects[0].triangles) > len(window.model.objects[0].triangles)
        outcomes["curved_visible_silhouettes"] = True
        mixed_visibility(temp / "mesh-occlusion.3dm")
        outcomes["mesh_occlusion_of_curved_silhouettes"] = True
        project.settings.update(view="aligned", paper="a3", viewTitle="Native B-rep test",
                                planes=[dict(id=1, axis="horizontal", angle=0, offset=1, flip=False, floor=None)],
                                selected=1, cutTreatment="crosshatch", showNorthArrow=False, showScaleBar=False)
        start = perf_counter()
        frame = request(window.model, window.scene, project.manifest, work)
        outcomes["section_seconds"] = perf_counter() - start
        outcomes["original_surface_sections"] = frame["cadSections"]
        assert frame["cadSections"] == 2 and not frame["warnings"] and len(frame["cuts"]) > 10
        assert frame["curves"], "detail mode returned curved pen paths"
        perspective = dict(work, settings=dict(project.settings, sectionProjection="perspective", sectionLens=22))
        recessed = request(window.model, window.scene, project.manifest, perspective)
        assert recessed["curves"]
        assert not np.array_equal(recessed["ink"], frame["ink"])
        assert np.allclose(recessed["cuts"], frame["cuts"])
        camera_perspective = dict(perspective, settings=dict(perspective["settings"], sectionOrigin="camera",
            sectionCamera={"az": 0, "el": pi / 2, "target": [1, 5, 0], "halfWidth": 3}))
        camera_frame = request(window.model, window.scene, project.manifest, camera_perspective)
        assert not camera_frame["warnings"] and not np.array_equal(camera_frame["ink"], recessed["ink"])
        assert np.allclose(camera_frame["cuts"], recessed["cuts"])
        preview = request(window.model, window.scene, project.manifest, {**work, "geometryQuality": "fast"})
        assert len(preview["cuts"]) and preview["cadSections"] == 0 and not preview["curves"]
        # Compute the physical radius of the sphere's y=1 section after projection.
        sphere_edges = frame["cuts"][frame["cuts"][:, 5] == 0, :4].reshape(-1, 2)
        centre = (sphere_edges.min(axis=0) + sphere_edges.max(axis=0)) / 2
        radius = np.linalg.norm(sphere_edges - centre, axis=1) * frame["denominator"] / 1000
        assert np.allclose(radius, np.sqrt(3), atol=.0015), radius
        volume_case = dict(work, settings=dict(project.settings))
        box = window.model.objects[1].triangles
        centre = ((box.min(axis=(0, 1)) + box.max(axis=(0, 1))) / 2).tolist()
        volume_case["settings"].update(
            volumes=[dict(kind="spheroid", id=1, center=centre, size=[1, 1, 1])], volumeMode="inside",
            planes=[dict(id=1, axis="horizontal", angle=0, offset=centre[1], flip=False, floor=None)])
        clipped = request(window.model, window.scene, project.manifest, volume_case)
        assert len(clipped["model"].objects) == 1 and not clipped["warnings"]
        assert clipped["curves"], "spheroid clipping produced a curved CAD section"
        diameter = np.ptp(clipped["cuts"][:, :4].reshape(-1, 2), axis=0) * clipped["denominator"] / 1000
        assert np.allclose(diameter, 1, atol=.0015), diameter
        outcomes["curved_spheroid_clip"] = True
        volume_case["settings"].update(view="axo", planes=[])
        cap_view = request(window.model, window.scene, project.manifest, volume_case)
        assert len(cap_view["cutSurfaces"]) and not cap_view["warnings"]
        assert "Clipping object hatch" in sheet_for(window.model, volume_case, cap_view).layers
        volume_case["settings"]["cutTreatment"] = "solid"
        assert "Clipping object fill" in sheet_for(window.model, volume_case, cap_view).layers
        outcomes["clipping_object_fills_and_hatches"] = True
        for source_index, target_index in ((0, 1), (1, 0)):
            geometry = window.model.objects[target_index].triangles
            position = ((geometry.min(axis=(0, 1)) + geometry.max(axis=(0, 1))) / 2).tolist()
            volume_case["settings"].update(view="axo", planes=[], volumes=[
                dict(kind="model", id=1, center=position, size=[1, 1, 1], objectId=window.model.objects[source_index].id)
            ])
            model_clip = request(window.model, window.scene, project.manifest, volume_case)
            assert not model_clip["warnings"]
            assert [item.id for item in model_clip["model"].objects] == [window.model.objects[target_index].id]
        outcomes["imported_cad_clipping_objects"] = True

        window.show_mode("draw")
        wait_for(lambda: window.current_sheet is not None)
        assert window.current_sheet.title.endswith("Native B-rep test")
        search = window.settings_search
        search.focus_query()
        search.query.setText("crosshatch")
        treatment = window.cut_treatment.currentData()
        QTest.keyClick(search.query, Qt.Key.Key_Return)
        assert window.tabs.currentWidget() is window.cut_tabs and window.cut_tabs.currentIndex() == 1
        assert window.cut_treatment.currentData() == treatment
        window.cut_tabs.setCurrentIndex(0)
        search.focus_query()
        search.query.setText("view title")
        QTest.keyClick(search.query, Qt.Key.Key_Return)
        assert window.tabs.currentIndex() == 1 and window.focusWidget() is window.titles[3]
        outcomes["settings_search"] = True
        QTest.keyClicks(window.titles[3], " edited")
        assert window.current_sheet.title.endswith("Native B-rep test edited")
        svg_file, pdf_file, psd_file = (temp / ("test." + extension) for extension in ("svg", "pdf", "psd"))
        sheet = window.current_sheet
        exports.svg(svg_file, sheet)
        exports.pdf(pdf_file, [sheet])
        exports.psd(psd_file, sheet, 72)
        svg = svg_file.read_text(encoding="utf-8")
        assert "Section hatch" in svg
        assert re.search(r'data-layer="Section edges"[^>]*>.*?<path[^>]* C[-0-9]', svg)
        assert b"/Subtype /Image" not in pdf_file.read_bytes() and pdf_file.read_bytes().startswith(b"%PDF-")
        from psd_tools import PSDImage
        psd = PSDImage.open(psd_file)
        assert "Section hatch" in [layer.name for layer in psd.descendants()]

        for size, width, height in (("a1", 841, 594), ("a0", 1189, 841)):
            window.paper_size.setCurrentIndex(window.paper_size.findData(size))
            wait_for(lambda: window.current_sheet.width == width and window.current_sheet.height == height)
            exports.pdf(pdf_file, [window.current_sheet])
            media = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([0-9.]+)\s+([0-9.]+)\s*\]", pdf_file.read_bytes())
            assert media and np.allclose(np.array(media.groups(), dtype=float) * 25.4 / 72, [width, height], atol=.6)
        outcomes["large_paper_presets"] = ["A1", "A0"]

        saved = temp / "round-trip.fixboi"
        project.save(saved)
        assert Project.read(saved).manifest == project.manifest
        assert Project.read(saved).model_bytes == source.read_bytes()
        assert not any("WebEngine" in name or "WebChannel" in name for name in sys.modules)

        # A plugin snapshot is replaced atomically. Detect the replacement and apply it through
        # the same file-watch controls used for a Rhino save.
        replacement = temp / "snapshot.3dm"
        rhino_fixture(replacement)
        replacement.replace(source)
        window.inspect_link()
        window.inspect_link()
        assert window.apply_link.isVisible()
        window.update_linked()
        wait_for(lambda: not window.importing)
        assert not window.banner.isVisible()
        assert window.project.settings["viewTitle"].endswith(" edited")
        assert window.progress.begin("Preparing floor set…", window.model, "fast", window.project.working, floors=True)
        window.progress.set_floor(2, 4)
        assert "2 of 4 sheets" in window.statusBar().currentMessage()
        window.progress.finish(remember=False)
        outcomes["rhino_snapshot_replacement"] = True
        outcomes["exports"] = ["editable SVG", "vector PDF", "layered PSD"]
        outcomes["project_round_trip"] = True
        outcomes["section_perspective"] = True
        wait_for(lambda: not window.rendering and not window.render_timer.isActive())
        outcomes["optics_two_object_clip_seconds"] = optics_clipping(window)
        sample_file = temp / "sample.fixboi"
        window.store_camera()
        window.project.save(sample_file)
        sample_project = Project.read(sample_file)
        assert sample_project.manifest == window.project.manifest
        assert isinstance(sample_project.working["base"]["halfHeight"], float)
        outcomes["sample_project_saved"] = True
        window.close()
        app.processEvents()
    Path(report).write_text(json.dumps(outcomes, indent=2) + "\n", encoding="utf-8")


def benchmark(path, repetitions=5):
    start = perf_counter()
    project, model = open_model(path, None)
    import_seconds = perf_counter() - start
    start = perf_counter()
    scene = make_scene(model)
    setup_seconds = perf_counter() - start
    common = {"paper": "tabloid", "planes": [], "scale": "auto", "placement": {"fit": True},
              "pens": {"silhouette": True, "widths": [.5, .25]}}
    aligned = dict(id=1, axis="vertical", angle=90, offset=0, flip=False, floor=None)
    floors = [model.high[1] * (i + 1) / 5 for i in range(4)]
    cases = (
        ("Hidden-line removal", dict(common, view="nav"), {"az": pi / 4, "el": pi / 5}, ()),
        ("Section cut", dict(common, view="aligned", selected=1, planes=[aligned]), None, ()),
        ("Four floor drawings", dict(common, view="plan", viewHeadings={"plan": 180}), None, floors),
    )
    results = []
    for quality in ("fast", "medium"):
        for label, settings, base, levels in cases:
            work = {"settings": settings, "base": base, "geometryQuality": quality}
            times = []
            with ThreadPoolExecutor(max_workers=4) as pool:
                for trial in range(repetitions + 1):
                    start = perf_counter()
                    if levels:
                        pending = [pool.submit(request, model, scene, project.manifest, work, floor_height=level)
                                   for level in levels]
                        frames = [job.result() for job in pending]
                    else:
                        frames = [request(model, scene, project.manifest, work)]
                    elapsed = perf_counter() - start
                    assert all(len(frame["ink"]) or len(frame["cuts"]) or frame["outlines"] for frame in frames)
                    if trial:
                        times.append(elapsed)
            results.append({"operation": label, "quality": quality, "medianSeconds": float(np.median(times)),
                            "visibleStrokes": sum(len(frame["ink"]) for frame in frames)})
    return {"triangles": model.triangle_count, "platform": sys.platform, "repetitions": repetitions,
            "importSeconds": import_seconds, "engineSetupSeconds": setup_seconds, "results": results}
