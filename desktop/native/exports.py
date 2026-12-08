"""Write editable SVG, vector PDF, and Photoshop layers from the same native sheet."""
from pathlib import Path
import xml.etree.ElementTree as ET

from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QDialog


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
    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": f"{sheet.width:g}mm",
        "height": f"{sheet.height:g}mm", "viewBox": f"0 0 {sheet.width:g} {sheet.height:g}"
    })
    ET.SubElement(root, "title").text = f"{sheet.title} · 1:{sheet.denominator}"
    if paper:
        layer = ET.SubElement(root, "g", {"id": "PN_01_Paper", layer_ns + "groupmode": "layer",
                                         layer_ns + "label": "Paper"})
        ET.SubElement(layer, "rect", width=str(sheet.width), height=str(sheet.height), fill=sheet.paper.name())
    defs = ET.SubElement(root, "defs")
    clip = ET.SubElement(defs, "clipPath", id="drawing-area")
    ET.SubElement(clip, "rect", x="8", y="8", width=str(sheet.width - 16), height=str(sheet.height - 24))
    for index, (name, marks) in enumerate(sheet.layers.items(), 2):
        if name == "Title and scale" and not annotations:
            continue
        slug = "".join(c if c.isascii() and c.isalnum() else "_" for c in name)
        attributes = {"id": f"PN_{index:02d}_{slug}", "data-layer": name,
                      layer_ns + "groupmode": "layer", layer_ns + "label": name}
        if name != "Title and scale":
            attributes["clip-path"] = "url(#drawing-area)"
        layer = ET.SubElement(root, "g", attributes)
        for mark in marks:
            style = {"d": path_data(mark.path)}
            if mark.width:
                style.update({"fill": "none", "stroke": mark.color.name(), "stroke-width": str(mark.width),
                              "stroke-linejoin": "round"})
            else:
                style.update({"fill": mark.color.name(), "fill-rule": "evenodd"})
            ET.SubElement(layer, "path", style)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def psd(path, sheet, ppi=300, *, paper=True, annotations=True):
    from PIL import Image
    from psd_tools import PSDImage
    from psd_tools.constants import Resource
    from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo

    scale = ppi / 25.4
    size = round(sheet.width * scale), round(sheet.height * scale)
    document = PSDImage.new("RGBA", size, color=0)
    document.image_resources[Resource.RESOLUTION_INFO] = ImageResource(
        key=Resource.RESOLUTION_INFO, data=ResoulutionInfo(
            horizontal=ppi << 16, horizontal_unit=1, width_unit=1,
            vertical=ppi << 16, vertical_unit=1, height_unit=1
        )
    )
    if paper:
        document.create_pixel_layer(Image.new("RGBA", size, sheet.paper.getRgb()), "Paper")
    for name in sheet.layers:
        if name == "Title and scale" and not annotations:
            continue
        image = QImage(*size, QImage.Format.Format_RGBA8888)
        image.fill(0)
        with QPainter(image) as painter:
            painter.scale(scale, scale)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            sheet.paint(painter, layers={name}, paper=False)
        pixels = Image.frombytes("RGBA", size, bytes(image.constBits()))
        document.create_pixel_layer(pixels, name)
    document.save(path)
