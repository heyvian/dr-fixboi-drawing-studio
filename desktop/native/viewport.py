"""Native GPU viewport with persistent position, normal and colour buffers."""
from math import atan2, cos, pi, sin

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

from drawing import object_color

VERTEX = """
#version 330 core
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec3 colour;
uniform vec3 rightAxis, upAxis, backAxis, target;
uniform vec3 extent;
out vec3 paint;
out vec3 modelPoint;
void main() {
    vec3 point = position - target;
    gl_Position = vec4(dot(point, rightAxis) / extent.x,
                       dot(point, upAxis) / extent.y,
                      -dot(point, backAxis) / extent.z, 1.0);
    float light = length(normal) > 0.1
       ? 0.72 + 0.28 * abs(dot(normal, normalize(vec3(-0.4, 1.0, 0.62))))
       : 1.0;
    paint = light * colour;
    modelPoint = position;
}
"""

FRAGMENT = """
#version 330 core
in vec3 paint;
in vec3 modelPoint;
uniform vec4 planes[32];
uniform int planeCount;
out vec4 outputColour;
void main() {
    for (int i = 0; i < planeCount; ++i) {
        if (dot(planes[i].xyz, modelPoint) > planes[i].w) discard;
    }
    outputColour = vec4(paint, 1.0);
}
"""


def basis(camera):
    az, el = camera["az"], camera["el"]
    right = np.array([sin(az), 0, -cos(az)])
    back = np.array([cos(el) * cos(az), sin(el), cos(el) * sin(az)])
    return right, np.cross(back, right), back


def paint_cut_outline(painter, paths, is_plane):
    outline = QPainterPath()
    for path in paths:
        outline.moveTo(*path[0])
        for point in path[1:]:
            outline.lineTo(*point)
    if is_plane:
        painter.fillPath(outline, QColor(117, 63, 154, 29))
    halo = QPen(QColor(255, 255, 255, 195), 3)
    halo.setCosmetic(True)
    stroke = QPen(QColor("#754398"), 1.4, Qt.PenStyle.DashLine)
    stroke.setCosmetic(True)
    painter.strokePath(outline, halo)
    painter.strokePath(outline, stroke)


class Viewport(QOpenGLWidget):
    camera_changed = Signal()
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setAccessibleName("3D model viewport")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(280, 190)
        self.model = None
        self.camera = {"az": 0.0, "el": .57, "target": [0, 0, 0], "halfHeight": 1.0}
        self.working = {}
        self.dirty = True
        self.display_style = None
        self.program = 0
        self.draw_lengths = (0, 0)
        self.mouse = None
        self.press = None
        self.focus = None
        self.planes = []
        self.scene = None
        self.placing_focus = False
        self.cut_outline = None

    def change_model(self, model, working):
        style = (frozenset(working.get("hiddenLayers", ())), dict(working.get("layerColours", {})))
        self.dirty |= model is not self.model or style != self.display_style
        self.display_style = style
        self.model = model
        self.working = working
        self.update()

    def camera_state(self):
        height = float(self.camera["halfHeight"])
        return {**self.camera, "target": list(self.camera["target"]), "halfHeight": height,
                "halfWidth": height * self.width() / max(1, self.height())}

    def fit(self):
        if self.model:
            self.camera["target"] = ((self.model.low + self.model.high) * .5).tolist()
            extent = np.linalg.norm(self.model.high - self.model.low) * .58
            self.camera["halfHeight"] = max(.0001, extent * max(1, self.height() / max(1, self.width())))
            self.focus = None
            self.camera_changed.emit()
            self.update()

    def initializeGL(self):
        from OpenGL import GL
        from OpenGL.GL.shaders import compileProgram, compileShader
        try:
            self.program = compileProgram(compileShader(VERTEX, GL.GL_VERTEX_SHADER),
                                          compileShader(FRAGMENT, GL.GL_FRAGMENT_SHADER))
            self.vao = GL.glGenVertexArrays(1)
            self.vbo = GL.glGenBuffers(1)
            self.uniforms = {name: GL.glGetUniformLocation(self.program, name)
                             for name in ("rightAxis", "upAxis", "backAxis", "target", "extent", "planes[0]", "planeCount")}
            GL.glEnable(GL.GL_DEPTH_TEST)
            self.context().aboutToBeDestroyed.connect(self.cleanup)
        except Exception as error:
            self.failed.emit(f"Could not start the GPU viewport. {error}")

    def cleanup(self):
        if self.program:
            from OpenGL import GL
            self.makeCurrent()
            GL.glDeleteBuffers(1, [self.vbo])
            GL.glDeleteVertexArrays(1, [self.vao])
            GL.glDeleteProgram(self.program)
            self.program = 0
            self.dirty = True
            self.doneCurrent()

    def upload(self):
        from ctypes import c_void_p
        from OpenGL import GL
        hidden = self.display_style[0]
        objects = [obj for obj in self.model.objects if obj.layer.key not in hidden]
        triangles = sum(len(obj.triangles) for obj in objects) * 3
        lines = sum(len(obj.lines) for obj in objects) * 2
        stride = 36
        GL.glBindVertexArray(self.vao)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, (triangles + lines) * stride, None, GL.GL_STATIC_DRAW)
        offset = used = 0
        data = np.empty((98_304, 9), dtype=np.float32)
        colors = {}
        for key, corners in (("triangles", 3), ("lines", 2)):
            for obj in objects:
                positions = getattr(obj, key)
                if not len(positions):
                    continue
                signature = (obj.color, obj.layer)
                if signature not in colors:
                    colors[signature] = object_color(obj, self.working).getRgbF()[:3]
                start = 0
                while start < len(positions):
                    count = min((len(data) - used) // corners, len(positions) - start)
                    end = used + count * corners
                    source = positions[start:start + count]
                    chunk = data[used:end].reshape(-1, corners, 9)
                    chunk[..., :3] = source
                    chunk[..., 6:] = colors[signature]
                    if corners == 3:
                        normals = np.cross(source[:, 1] - source[:, 0], source[:, 2] - source[:, 0])
                        normals /= np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-15)
                        chunk[..., 3:6] = normals[:, None, :]
                    else:
                        chunk[..., 3:6] = 0
                    start += count
                    used = end
                    if len(data) - used < corners:
                        GL.glBufferSubData(GL.GL_ARRAY_BUFFER, offset * stride, used * stride, data[:used])
                        offset += used
                        used = 0
        if used:
            GL.glBufferSubData(GL.GL_ARRAY_BUFFER, offset * stride, used * stride, data[:used])
        for i in range(3):
            GL.glEnableVertexAttribArray(i)
            GL.glVertexAttribPointer(i, 3, GL.GL_FLOAT, GL.GL_FALSE, stride, c_void_p(12 * i))
        self.draw_lengths = triangles, lines
        self.dirty = False

    def paintGL(self):
        from OpenGL import GL
        from OpenGL.error import GLError
        GL.glClearColor(.95, .96, .93, 1)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        if not self.model or not self.program:
            return
        if self.dirty:
            try:
                self.upload()
            except (GLError, MemoryError, OverflowError) as error:
                self.dirty = False
                self.draw_lengths = (0, 0)
                self.failed.emit(f"Could not upload the model to the GPU. {error}")
                return
        camera = self.camera_state()
        basis_vectors = basis(camera)
        depth = max(np.linalg.norm(self.model.high - self.model.low), 1)
        depth += np.linalg.norm(np.asarray(camera["target"]) - (self.model.low + self.model.high) / 2)
        GL.glUseProgram(self.program)
        for name, value in zip(("rightAxis", "upAxis", "backAxis", "target", "extent"),
                               (*basis_vectors, camera["target"], (camera["halfWidth"], camera["halfHeight"], depth))):
            GL.glUniform3f(self.uniforms[name], *value)
        planes = np.asarray(self.planes[:32], dtype=np.float32).reshape(-1, 4)
        GL.glUniform1i(self.uniforms["planeCount"], len(planes))
        if len(planes):
            GL.glUniform4fv(self.uniforms["planes[0]"], len(planes), planes)
        GL.glBindVertexArray(self.vao)
        triangles, lines = self.draw_lengths
        GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glPolygonOffset(0, 1)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, triangles)
        GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glDrawArrays(GL.GL_LINES, triangles, lines)
        GL.glDepthFunc(GL.GL_LESS)
        if (self.focus is not None or self.cut_outline is not None) and self.isVisible():
            GL.glBindVertexArray(0)
            GL.glUseProgram(0)
            right, up, _ = basis_vectors
            project = np.stack((right / camera["halfWidth"], -up / camera["halfHeight"]), axis=1)
            half_view = np.array([self.width() / 2, self.height() / 2])
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                if self.cut_outline is not None:
                    paths, is_plane = self.cut_outline
                    paint_cut_outline(painter, [((path - camera["target"]) @ project + 1) * half_view
                                                for path in paths], is_plane)
                if self.focus is not None:
                    x, y = ((np.asarray(self.focus) - camera["target"]) @ project + 1) * half_view
                    painter.setPen(QPen(QColor("#bc423e"), 1.4))
                    painter.drawEllipse(QPointF(x, y), 7, 7)
                    painter.drawLine(QPointF(x - 10, y), QPointF(x + 10, y))
                    painter.drawLine(QPointF(x, y - 10), QPointF(x, y + 10))

    def mousePressEvent(self, event):
        if self.placing_focus and event.button() == Qt.MouseButton.LeftButton:
            self.placing_focus = False
            self.unsetCursor()
            self.set_orbit_focus(event.position())
            event.accept()
            return
        self.mouse = event.position()
        self.press = event.button()
        event.accept()

    def mouseReleaseEvent(self, event):
        self.mouse = None
        self.press = None
        self.camera_changed.emit()

    def mouseMoveEvent(self, event):
        if self.mouse is None or self.model is None:
            return
        delta = event.position() - self.mouse
        self.mouse = event.position()
        if self.press in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            right, up, _ = basis(self.camera)
            rate = 2 * self.camera["halfHeight"] / max(1, self.height())
            self.camera["target"] = (self.camera["target"] + rate * (-right * delta.x() + up * delta.y())).tolist()
        else:
            self.camera["az"] -= .008 * delta.x()
            self.camera["el"] = max(-pi / 2, min(pi / 2, self.camera["el"] + .008 * delta.y()))
        self.update()
        event.accept()

    def wheelEvent(self, event):
        if self.model is not None:
            old = self.camera["halfHeight"]
            new = max(.00001, min(1e12, old * 1.18 ** (-event.angleDelta().y() / 120)))
            right, up, _ = basis(self.camera)
            position = event.position()
            shift = (2 * (old - new) / max(1, self.height())) * (
                right * (position.x() - self.width() / 2) - up * (position.y() - self.height() / 2))
            self.camera["target"] = (self.camera["target"] + shift).tolist()
            self.camera["halfHeight"] = new
            self.camera_changed.emit()
            self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.set_orbit_focus(event.position())

    def set_orbit_focus(self, position):
        if not self.model:
            return
        right, up, back = basis(self.camera)
        scale = 2 * self.camera["halfHeight"] / max(1, self.height())
        target = self.camera["target"] + right * (position.x() - self.width() / 2) * scale
        target -= up * (position.y() - self.height() / 2) * scale
        if self.scene:
            hidden = set(self.working.get("hiddenLayers", ()))
            styles = [int(obj.layer.key not in hidden) for obj in self.model.objects]
            hit = self.scene.pick(target, back, styles, self.planes)
            if hit is not None:
                target = np.asarray(hit)
        self.camera["target"] = target.tolist()
        self.focus = target.tolist()
        self.camera_changed.emit()
        self.update()


class SheetViewport(QWidget):
    orbit = Signal()
    moved = Signal(float, float)
    handle_moved = Signal(object, float)
    handle_preview = Signal(object, float)
    handle_cancelled = Signal()
    trace_changed = Signal()
    trace_finished = Signal(list)
    trace_cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Drawing sheet viewport")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.sheet = None
        self.mouse = None
        self.factor = 1
        self.drag_delta = QPointF()
        self.pending_pan = QPointF()
        self.guide = None
        self.plane_rotation = None
        self.cut_outline = None
        self.handle_hits = []
        self.drag_handle = None
        self.trace_points = None
        self.trace_cursor = None
        self.setMouseTracking(True)
        self.setMinimumSize(270, 190)

    def set_sheet(self, sheet):
        self.sheet = sheet
        self.pending_pan = QPointF()
        if sheet is None:
            self.mouse = self.drag_handle = None
            self.drag_delta = QPointF()
            self.handle_hits.clear()
        self.update()

    def preview_pan(self, dx, dy):
        self.pending_pan += QPointF(dx, dy)
        self.update()

    def paper_origin(self):
        return QPointF((self.width() - self.sheet.width * self.factor) / 2,
                       (self.height() - self.sheet.height * self.factor) / 2)

    def begin_trace(self):
        self.trace_points = []
        self.trace_cursor = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocus()
        self.update()
        self.trace_changed.emit()

    def stop_trace(self):
        if self.trace_points is None:
            return
        self.trace_points = self.trace_cursor = None
        self.unsetCursor()
        self.update()
        self.trace_changed.emit()

    def can_finish_trace(self):
        return (self.trace_points is not None and len(self.trace_points) >= 2 and
                abs(self.trace_points[-1].x() - self.trace_points[0].x()) > .001)

    def finish_trace(self):
        if self.can_finish_trace():
            self.trace_finished.emit([[point.x(), point.y()] for point in self.trace_points])

    def undo_trace_point(self):
        if self.trace_points:
            self.trace_points.pop()
            self.update()
            self.trace_changed.emit()

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#ded7e2"))
            if not self.sheet:
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Preparing drawing…")
                return
            sheet = self.sheet
            self.factor = max(.01, min((self.width() - 46) / sheet.width, (self.height() - 40) / sheet.height))
            origin = self.paper_origin()
            movement = self.pending_pan + self.drag_delta / self.factor
            painter.fillRect(QRectF(origin.x() + 5, origin.y() + 6, sheet.width * self.factor, sheet.height * self.factor),
                             QColor(53, 39, 63, 35))
            painter.translate(origin)
            painter.scale(self.factor, self.factor)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            sheet.paint(painter, artwork_offset=movement)
            if self.cut_outline is not None:
                painter.save()
                painter.setClipRect(sheet.drawing_rect)
                painter.translate(movement)
                paint_cut_outline(painter, *self.cut_outline)
                painter.restore()
            self.handle_hits = []
            if self.trace_points:
                painter.save()
                painter.setClipRect(sheet.drawing_rect)
                pen = QPen(QColor("#53326f"), 2)
                pen.setCosmetic(True)
                painter.setPen(pen)
                path = QPainterPath(self.trace_points[0])
                for point in self.trace_points[1:]:
                    path.lineTo(point)
                if self.trace_cursor is not None:
                    path.lineTo(self.trace_cursor)
                painter.drawPath(path)
                painter.setBrush(QColor("#efe6f4"))
                for point in self.trace_points:
                    painter.drawEllipse(point, 2.4 / self.factor, 2.4 / self.factor)
                painter.restore()
            if self.guide and self.trace_points is None:
                painter.resetTransform()
                center, axes = self.guide
                centre = origin + (QPointF(*center) + movement) * self.factor
                for command, vector, color in axes:
                    rate = np.linalg.norm(vector) * self.factor
                    if rate < .01:
                        continue
                    direction = np.asarray(vector) / np.linalg.norm(vector)
                    tip = centre + QPointF(*(direction * 37))
                    painter.setPen(QPen(QColor(color), 2))
                    painter.setBrush(QColor(color))
                    painter.drawLine(centre, tip)
                    painter.drawEllipse(tip, 4, 4)
                    self.handle_hits.append((tip, command, direction, rate))
                if self.plane_rotation is not None:
                    painter.setPen(QPen(QColor("#754398"), 2))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(centre, 26, 26)
                    grip = centre + QPointF(18.4, -18.4)
                    painter.setBrush(QColor("#e6fb57"))
                    painter.drawEllipse(grip, 5, 5)
                    self.handle_hits.append((grip, self.plane_rotation, centre, None))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.sheet:
            point = event.position()
            if self.trace_points is not None:
                position = (point - self.paper_origin()) / self.factor
                if self.sheet.drawing_rect.contains(position):
                    points = self.trace_points
                    direction = points[-1].x() - points[0].x() if points else 0
                    if not points or direction * (position.x() - points[-1].x()) >= 0:
                        points.append(position)
                        self.update()
                        self.trace_changed.emit()
                return
            self.drag_handle = next((item for item in self.handle_hits if (item[0] - point).manhattanLength() < 11), None)
            if self.drag_handle is not None or self.sheet.drawing_rect.contains((point - self.paper_origin()) / self.factor):
                self.mouse = point

    def mouseMoveEvent(self, event):
        if self.trace_points is not None and self.sheet:
            self.trace_cursor = (event.position() - self.paper_origin()) / self.factor
            self.update()
            return
        if self.mouse is not None:
            if self.drag_handle is None:
                self.drag_delta = event.position() - self.mouse
                self.update()
            elif self.drag_handle[1][0].startswith("plane:"):
                self.handle_preview.emit(self.drag_handle[1], self.handle_delta(event))

    def handle_delta(self, event):
        _, _, direction, rate = self.drag_handle
        if rate is not None:
            shift = event.position() - self.mouse
            return float(np.dot(direction, [shift.x(), shift.y()]) / rate)
        start, point = self.mouse - direction, event.position() - direction
        amount = atan2(point.y(), point.x()) - atan2(start.y(), start.x())
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            amount = round(amount / (pi / 12)) * pi / 12
        return amount

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.mouse is not None:
            movement = event.position() - self.mouse
            amount = self.handle_delta(event) if self.drag_handle is not None else 0
            self.mouse = None
            self.drag_delta = QPointF()
            if self.drag_handle is not None:
                _, command, _, _ = self.drag_handle
                self.drag_handle = None
                if amount:
                    self.handle_moved.emit(command, amount)
                else:
                    self.handle_cancelled.emit()
            elif not movement.isNull():
                self.moved.emit(movement.x() / self.factor, movement.y() / self.factor)
            self.update()

    def mouseDoubleClickEvent(self, event):
        if self.trace_points is not None:
            self.finish_trace()
            return
        self.mouse = None
        self.drag_handle = None
        self.drag_delta = QPointF()
        if self.sheet:
            self.orbit.emit()

    def keyPressEvent(self, event):
        if self.trace_points is not None:
            if event.key() == Qt.Key.Key_Escape:
                self.trace_cancelled.emit()
            elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish_trace()
            elif event.key() == Qt.Key.Key_Backspace:
                self.undo_trace_point()
            return
        if event.key() == Qt.Key.Key_Escape and self.drag_handle is not None:
            self.mouse = self.drag_handle = None
            self.handle_cancelled.emit()
            return
        delta = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                 Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(event.key())
        if delta and self.sheet:
            self.moved.emit(*delta)
        else:
            super().keyPressEvent(event)
