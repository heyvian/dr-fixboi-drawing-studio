"""Write editable SVG, vector PDF, and Photoshop layers from the same native sheet."""
from pathlib import Path
from math import ceil, floor
import re
import xml.etree.ElementTree as ET

from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter, QTransform
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QDialog

PSD_MAX_PIXELS = 48_000_000


def draw_pages(device, sheets, *, paper=True, annotations=True):
    size = sheets[0]
    page = QPageSize(QSizeF(size.width, size.height), QPageSize.Unit.Millimeter, "Drawing Studio",
                     QPageSize.SizeMatchPolicy.ExactMatch)
    device.setPageLayout(QPageLayout(page, QPageLayout.Orientation.Portrait, QMarginsF(),
                                     QPageLayout.Unit.Millimeter))
    painter = QPainter()
    if not painter.begin(device):
        raise OSError("Could not start printing the drawing.")
    try:
        for index, sheet in enumerate(sheets):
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
    device = QPdfWriter(str(path))
    device.setResolution(720)
    device.setTitle(sheets[0].title)
    device.setCreator("Dr. FixBoi’s Drawing Studio")
    draw_pages(device, sheets, paper=paper, annotations=annotations)
    if Path(path).stat().st_size < 500:
        raise OSError("The drawing PDF could not be written.")


def printer(parent, sheets):
    device = QPrinter(QPrinter.PrinterMode.HighResolution)
    page = QPageSize(QSizeF(sheets[0].width, sheets[0].height), QPageSize.Unit.Millimeter,
                     "Drawing Studio", QPageSize.SizeMatchPolicy.ExactMatch)
    device.setPageSize(page)
    dialog = QPrintDialog(device, parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        draw_pages(device, sheets)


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
    clip = ET.SubElement(defs, "clipPath", id="drawing-area")
    ET.SubElement(clip, "rect", x=str(8 * points_per_mm), y=str(8 * points_per_mm),
                  width=str((sheet.width - 16) * points_per_mm), height=str((sheet.height - 24) * points_per_mm))
    for name, marks in sheet.layers.items():
        if name == "Title and scale" and not annotations:
            continue
        order += 1
        slug = re.sub(r"[^A-Za-z0-9]+", "_", name.replace(".", "p")).strip("_")
        attributes = {"id": f"PN_{order:02d}_{slug}", "data-layer": name,
                      layer_ns + "groupmode": "layer", layer_ns + "label": name}
        layer = ET.SubElement(root, "g", attributes)
        strokes = layer if name == "Title and scale" else ET.SubElement(layer, "g", {"clip-path": "url(#drawing-area)"})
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
                      "Sheet annotations" if name == "Title and scale" else "Surfaces")
        if group_name not in groups:
            groups[group_name] = Group.new(document, group_name)
        PixelLayer.frompil(pixels, groups[group_name], name, top=top, left=left)
    document.save(path)
