"""Write editable SVG, vector PDF, and Photoshop layers from the same native sheet."""
from itertools import chain
from pathlib import Path
from math import ceil, floor
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from PySide6.QtCore import QIODevice, QMarginsF, QRectF, QSaveFile, QSizeF
from PySide6.QtGui import QColor, QFont, QImage, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter, QTransform
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QDialog

from drawing import Sheet
from tiling import trim_lines

PSD_MAX_PIXELS = 48_000_000


def draw_pages(device, sheets, *, paper=True, annotations=True):
    sheets = iter(sheets)
    size = next(sheets)
    page = QPageSize(QSizeF(size.width, size.height), QPageSize.Unit.Millimeter, "Drawing Studio",
                     QPageSize.SizeMatchPolicy.ExactMatch)
    device.setPageLayout(QPageLayout(page, QPageLayout.Orientation.Portrait, QMarginsF(),
                                     QPageLayout.Unit.Millimeter))
    painter = QPainter()
    if not painter.begin(device):
        raise OSError("Could not start printing the drawing.")
    try:
        for index, sheet in enumerate(chain((size,), sheets)):
            if index and not device.newPage():
                raise OSError("Could not write the next sheet.")
            painter.save()
            painter.scale(device.logicalDpiX() / 25.4, device.logicalDpiY() / 25.4)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            sheet.paint(painter, paper=paper, annotations=annotations)
            painter.restore()
    finally:
        painter.end()


def pdf(path, sheets, *, paper=True, annotations=True):
    sheets = iter(sheets)
    first = next(sheets)
    file = QSaveFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    try:
        device = QPdfWriter(file)
        device.setResolution(720)
        device.setTitle(first.title)
        device.setCreator("Dr. FixBoi’s Drawing Studio")
        draw_pages(device, chain((first,), sheets), paper=paper, annotations=annotations)
        del device
        if file.size() < 500:
            raise OSError("The drawing PDF could not be written.")
    except BaseException:
        file.cancelWriting()
        raise
    if not file.commit():
        raise OSError(file.errorString())


def choose_printer(parent, width, height, tiled=False):
    device = QPrinter(QPrinter.PrinterMode.HighResolution)
    if tiled:
        device.setFullPage(True)
    page = QPageSize(QSizeF(width, height), QPageSize.Unit.Millimeter,
                     "Drawing Studio", QPageSize.SizeMatchPolicy.ExactMatch)
    device.setPageSize(page)
    dialog = QPrintDialog(device, parent)
    return device if dialog.exec() == QDialog.DialogCode.Accepted else None


class TiledSheet(Sheet):
    def __init__(self, source, plan, tile, marks, label):
        super().__init__(plan.width, plan.height, source.paper, source.title, source.denominator)
        margin = plan.margin
        transform = QTransform()
        transform.translate(plan.width - margin if tile.rotated else margin, margin)
        if tile.rotated:
            transform.rotate(90)
        trim = QPainterPath()
        w, h = (plan.height, plan.width) if tile.rotated else (plan.width, plan.height)
        for x1, y1, x2, y2 in trim_lines(tile, w - 2 * margin, h - 2 * margin, margin, marks):
            trim.moveTo(x1, y1)
            trim.lineTo(x2, y2)
        local_trim = transform.map(trim)
        transform.translate(-tile.x, -tile.y)
        source_rect = QRectF(tile.x, tile.y, tile.width, tile.height)
        self.crop = transform.mapRect(source_rect)
        self.artwork_clip = transform.mapRect(source_rect.intersected(source.drawing_rect))
        for name, entries in source.layers.items():
            for mark in entries:
                padding = mark.width / 2 + .01
                bounds = mark.path.boundingRect().adjusted(-padding, -padding, padding, padding)
                if source_rect.intersects(bounds):
                    self.add(name, transform.map(mark.path), mark.color, mark.width)
        self.add("Tile assembly", local_trim, QColor("#999999" if marks == "full" else "#555555"), .15)
        if margin >= 4:
            font = QFont("Sans Serif")
            font.setPixelSize(24)
            caption = QPainterPath()
            caption.addText(0, 0, font, label)
            caption = QTransform.fromScale(.1, .1).map(caption)
            caption.translate(margin, self.height - margin + 2.9)
            self.add("Tile assembly", caption, QColor("#555555"))

    def layer_clip(self, name):
        if name == "Tile assembly":
            return None
        if name == "Title and scale":
            return self.crop
        return self.artwork_clip


def tiled_sheets(sheets, plan, marks):
    for floor, sheet in enumerate(sheets, 1):
        for index, tile in enumerate(plan.tiles, 1):
            label = f"Tile {index} / {len(plan.tiles)}   |   Sheet {floor}   |   1:{sheet.denominator}"
            yield TiledSheet(sheet, plan, tile, marks, label)


def tile_archive(path, sheets, kind, count, ppi, **options):
    target = Path(path)
    with NamedTemporaryFile(dir=target.parent, suffix=".zip", delete=False) as pending:
        archive = Path(pending.name)
    try:
        with TemporaryDirectory() as staging, ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=2) as output:
            for index, sheet in enumerate(sheets, 1):
                name = f"{target.stem}-tile-{index:0{max(2, len(str(count)))}d}.{kind}"
                tile = Path(staging, name)
                if kind == "svg":
                    svg(tile, sheet, **options)
                else:
                    psd(tile, sheet, ppi, **options)
                output.write(tile, name)
                tile.unlink()
        archive.replace(target)
    finally:
        archive.unlink(missing_ok=True)


def path_data(path):
    def point(e):
        return f"{e.x:.5f} {e.y:.5f}"

    commands, index = [], 0
    while index < path.elementCount():
        element = path.elementAt(index)
        if element.isMoveTo():
            commands.append(f"M{point(element)}")
        elif element.isLineTo():
            commands.append(f"L{point(element)}")
        elif element.type == QPainterPath.ElementType.CurveToElement:
            commands.append(f"C{point(element)} {point(path.elementAt(index + 1))} {point(path.elementAt(index + 2))}")
            index += 2
        index += 1
    return " ".join(commands)


def svg(path, sheet, *, paper=True, annotations=True):
    ET.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
    layer_ns = "{http://www.inkscape.org/namespaces/inkscape}"
    points_per_mm = 72 / 25.4
    transform = QTransform.fromScale(points_per_mm, points_per_mm)
    width, height = sheet.width * points_per_mm, sheet.height * points_per_mm
    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": f"{sheet.width:g}mm",
        "height": f"{sheet.height:g}mm", "viewBox": f"0 0 {width:.8f} {height:.8f}",
        "data-poly-nation-export": "2"
    })
    ET.SubElement(root, "title").text = f"{sheet.title} · 1:{sheet.denominator}"
    order = 0
    if paper:
        layer = ET.SubElement(root, "g", {"id": "PN_01_Paper", layer_ns + "groupmode": "layer",
                                         layer_ns + "label": "Paper"})
        ET.SubElement(layer, "rect", width=str(width), height=str(height), fill=sheet.paper.name())
        order += 1
    defs = ET.SubElement(root, "defs")
    clips = {}
    for name, marks in sheet.layers.items():
        if name == "Title and scale" and not annotations:
            continue
        order += 1
        slug = re.sub(r"[^A-Za-z0-9]+", "_", name.replace(".", "p")).strip("_")
        attributes = {"id": f"PN_{order:02d}_{slug}", "data-layer": name,
                      layer_ns + "groupmode": "layer", layer_ns + "label": name}
        layer = ET.SubElement(root, "g", attributes)
        strokes = layer
        if (crop := sheet.layer_clip(name)) is not None:
            bounds = crop.getRect()
            if bounds not in clips:
                clip_id = "drawing-area" if not clips else f"drawing-area-{len(clips)}"
                clips[bounds] = clip_id
                clip = ET.SubElement(defs, "clipPath", id=clip_id)
                ET.SubElement(clip, "rect", {key: str(value * points_per_mm)
                              for key, value in zip(("x", "y", "width", "height"), bounds)})
            strokes = ET.SubElement(layer, "g", {"clip-path": f"url(#{clips[bounds]})"})
        for mark in marks:
            style = {"d": path_data(transform.map(mark.path))}
            if mark.width:
                style.update({"fill": "none", "stroke": mark.color.name(), "stroke-width": f"{mark.width * points_per_mm:.8f}",
                              "stroke-linejoin": "round"})
            else:
                style.update({"fill": mark.color.name(), "fill-rule": "evenodd"})
            ET.SubElement(strokes, "path", style)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def psd_size(sheet, ppi):
    scale = ppi / 25.4
    return round(sheet.width * scale), round(sheet.height * scale)


def psd(path, sheet, ppi=300, *, paper=True, annotations=True):
    from PIL import Image, ImageCms
    from psd_tools import PSDImage
    from psd_tools.api.layers import Group, PixelLayer
    from psd_tools.constants import Resource
    from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo

    scale = ppi / 25.4
    size = psd_size(sheet, ppi)
    if size[0] * size[1] > PSD_MAX_PIXELS:
        raise ValueError("Choose a lower PSD resolution for this paper size.")
    document = PSDImage.new("RGBA", size, color=0)
    document.image_resources[Resource.RESOLUTION_INFO] = ImageResource(
        key=Resource.RESOLUTION_INFO, data=ResoulutionInfo(
            horizontal=ppi << 16, horizontal_unit=1, width_unit=1,
            vertical=ppi << 16, vertical_unit=1, height_unit=1
        )
    )
    document.image_resources[Resource.ICC_PROFILE] = ImageResource(
        key=Resource.ICC_PROFILE, data=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    if paper:
        document.create_pixel_layer(Image.new("RGBA", size, sheet.paper.getRgb()), "Paper")
    groups = {}
    for name, marks in sheet.layers.items():
        if name == "Title and scale" and not annotations:
            continue
        bounds = QRectF()
        for mark in marks:
            padding = max(.1, mark.width * 2)
            bounds = bounds.united(mark.path.boundingRect().adjusted(-padding, -padding, padding, padding))
        if (clip := sheet.layer_clip(name)) is not None:
            bounds = bounds.intersected(clip)
        left, top = max(0, floor(bounds.left() * scale)), max(0, floor(bounds.top() * scale))
        right, bottom = min(size[0], ceil(bounds.right() * scale)), min(size[1], ceil(bounds.bottom() * scale))
        dimensions = right - left, bottom - top
        if min(dimensions) < 1:
            continue
        image = QImage(*dimensions, QImage.Format.Format_RGBA8888)
        image.fill(0)
        with QPainter(image) as painter:
            painter.translate(-left, -top)
            painter.scale(scale, scale)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            sheet.paint(painter, layers={name}, paper=False)
        pixels = Image.frombytes("RGBA", dimensions, bytes(image.constBits()))
        group_name = ("Pen weights" if name.startswith(("Pen ", "Rhino print width")) else
                      "Sections" if name.startswith(("Section", "Clipping object")) else
                      "Ground and water" if name.startswith(("Ground ", "Water ")) else
                      "Sheet annotations" if name in ("Title and scale", "Tile assembly") else "Surfaces")
        if group_name not in groups:
            groups[group_name] = Group.new(document, group_name)
        PixelLayer.frompil(pixels, groups[group_name], name, top=top, left=left)
    document.save(path)
