"""Native Cut inspector for site materials and section tracing."""
from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QWidget,
)

from site_section import layer_suggested, read_site_section, trace_matches
from workspace_style import ColourSwatch


class SiteControls(QWidget):
    changed = Signal(str, str, object)
    start_trace = Signal(str)
    trace_action = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        main = QFormLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        self.availability = QLabel("Open an Elevation or align the sheet to a vertical cut.")
        self.availability.setWordWrap(True)
        self.availability.setProperty("panelHint", True)
        main.addRow(self.availability)
        self.groups = {}
        self.listed_model = None
        self.settings = read_site_section(None)
        for kind in ("ground", "water"):
            self.groups[kind] = self.make_material(main, kind)

    def make_material(self, main, kind):
        name = kind.capitalize()
        box = QGroupBox(name)
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        main.addRow(box)
        modes = {"off": "Off", "layer": "Terrain layer" if kind == "ground" else "Water layer"}
        if kind == "ground":
            modes.update(level="Flat elevation", trace="Traced ground line")
        else:
            modes["trace"] = "Water level and traced basin"
        mode = self.choice(form, name + " source", kind, "mode", modes)
        layer = self.choice(form, name + " layer", kind, "layer", {})
        level = self.number(form, name + " elevation (m)", kind, "level", -1e7, 1e7, 2)
        fields = {"mode": mode, "layer": layer, "level": level}
        if kind == "water":
            fields["depth"] = self.number(form, "Surface hatch depth (m)", kind, "depth", .001, 1e7, 3)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        actions = QWidget()
        actions.setLayout(row)
        trace = QPushButton("Trace ground on sheet" if kind == "ground" else "Trace basin on sheet")
        trace.clicked.connect(lambda: self.start_trace.emit(kind))
        row.addWidget(trace)
        buttons = {}
        for key, label in (("finish", "Finish trace"), ("undo", "Undo point"), ("cancel", "Cancel")):
            buttons[key] = QPushButton(label)
            buttons[key].clicked.connect(lambda _checked=False, action=key: self.trace_action.emit(action))
            row.addWidget(buttons[key])
        form.addRow(actions)
        note = QLabel()
        note.setWordWrap(True)
        note.setProperty("panelHint", True)
        form.addRow(note)

        fields["treatment"] = self.choice(form, name + " treatment", kind, "treatment",
                                          {"line": "Line only", "hatch": "Hatch", "solid": "Solid fill", "both": "Fill and hatch"})
        for key, label in (("line", "Boundary colour"), ("fill", "Fill colour"), ("hatch", "Hatch colour")):
            control = ColourSwatch(name + " " + label.lower())
            control.clicked.connect(lambda _checked=False, k=key: self.change_colour(kind, k))
            form.addRow(label, control)
            fields[key] = control
        fields["weight"] = self.number(form, "Boundary weight (mm)", kind, "weight", .05, 3, 2)
        fields["spacing"] = self.number(form, "Hatch spacing (mm)", kind, "spacing", .5, 30, 1)
        return form, fields, actions, trace, buttons, note

    def choice(self, form, label, kind, key, options):
        control = QComboBox()
        control.setAccessibleName(label)
        control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        control.setMinimumContentsLength(14)
        for value, title in options.items():
            control.addItem(title, value)
        control.currentIndexChanged.connect(lambda _index: self.changed.emit(kind, key, control.currentData()))
        form.addRow(label, control)
        return control

    def number(self, form, label, kind, key, low, high, precision):
        control = QDoubleSpinBox()
        control.setAccessibleName(label)
        control.setRange(low, high)
        control.setDecimals(precision)
        control.setSingleStep(.1)
        control.setKeyboardTracking(False)
        control.valueChanged.connect(lambda value: self.changed.emit(kind, key, value))
        form.addRow(label, control)
        return control

    def change_colour(self, kind, key):
        colour = QColorDialog.getColor(QColor(self.settings[kind][key]), self, "Ground and water colour")
        if colour.isValid():
            self.changed.emit(kind, key, colour.name())

    def sync(self, model, frame, settings, ready, editing, can_commit, point_count, can_start):
        self.settings = read_site_section(settings)
        self.availability.setVisible(not ready)
        for kind, (form, fields, actions, trace, buttons, note) in self.groups.items():
            item = self.settings[kind]
            layers = fields["layer"]
            if self.listed_model is not model or (item["layer"] and layers.findData(item["layer"]) < 0):
                with QSignalBlocker(layers):
                    layers.clear()
                    layers.addItem("Choose a layer…", "")
                    available = {obj.layer for obj in model.objects if len(obj.triangles)} if model else set()
                    for layer in sorted(available, key=lambda layer: (not layer_suggested(layer.label, kind), layer.label.casefold())):
                        label = layer.label + (" · Suggested" if layer_suggested(layer.label, kind) else "")
                        layers.addItem(label, layer.key)
                    if item["layer"] and layers.findData(item["layer"]) < 0:
                        layers.addItem("Source layer unavailable", item["layer"])
            for key, control in fields.items():
                with QSignalBlocker(control):
                    if isinstance(control, QComboBox):
                        control.setCurrentIndex(control.findData(item[key]))
                    elif isinstance(control, QDoubleSpinBox):
                        control.setValue(item[key])
                    else:
                        control.set_colour(item[key])
                control.setEnabled(ready)
            mode, treatment = item["mode"], item["treatment"]
            form.setRowVisible(layers, mode == "layer")
            form.setRowVisible(fields["level"], mode == ("level" if kind == "ground" else "trace"))
            if kind == "water":
                form.setRowVisible(fields["depth"], mode == "layer")
            for key in ("treatment", "line", "weight", "fill", "hatch", "spacing"):
                visible = mode != "off"
                if key == "fill":
                    visible &= treatment in ("solid", "both")
                elif key in ("hatch", "spacing"):
                    visible &= treatment in ("hatch", "both")
                form.setRowVisible(fields[key], visible)
            active = editing == kind
            form.setRowVisible(actions, mode == "trace")
            trace.setVisible(not active)
            trace.setEnabled(can_start)
            for control in buttons.values():
                control.setVisible(active)
            buttons["finish"].setEnabled(can_commit)
            buttons["undo"].setEnabled(point_count > 0)
            message = ""
            if active:
                message = ("Click along the ground from one side to the other." if kind == "ground" else
                           "Click down one bank, along the bed, and up the other bank.")
                message += " Enter finishes. Escape cancels."
            elif ready and mode == "trace" and not trace_matches(item["trace"], frame["camera"], frame["siteStation"]):
                message = ("This trace belongs to a different view or cut position." if item["trace"] else
                           "Trace a profile on the sheet to get started.")
            elif ready and mode == "trace" and kind == "water" and not any(data[0] == kind for data in frame["site"]):
                message = "For a visible water fill, trace both banks at or above the water level and the basin below it."
            elif ready and mode == "layer" and item["layer"] and not any(data[0] == kind for data in frame.get("site", [])):
                message = "The selected layer has no visible intersection in this sheet."
            note.setText(message)
            form.setRowVisible(note, bool(message))
        self.listed_model = model
