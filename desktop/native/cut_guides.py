"""Model-space wire guides for the cutters shown in the workspace."""
import numpy as np

from drawing import camera_axes


CORNERS = np.array([[1 if i & axis else -1 for axis in (1, 2, 4)] for i in range(8)])
BOX_EDGES = [(i, i | axis) for i in range(8) for axis in (1, 2, 4) if not i & axis]
ANGLES = np.linspace(0, 2 * np.pi, 65)


def volume_wire(volume, model_wire):
    centre, size = np.asarray(volume["center"]), np.asarray(volume["size"])
    if volume["kind"] == "model":
        return model_wire * size + centre if model_wire is not None else ()
    if volume["kind"] == "box":
        vertices = centre + CORNERS * (size / 2)
        return vertices[BOX_EDGES, :]
    rings = []
    for axis in range(3):
        ring = np.zeros((len(ANGLES), 3))
        ring[:, (axis + 1) % 3] = np.cos(ANGLES)
        ring[:, (axis + 2) % 3] = np.sin(ANGLES)
        rings.append(centre + ring * (size / 2))
    return rings


def plane_wire(normal, level, model, pivot=None):
    midpoint = (model.low + model.high) / 2
    centre = midpoint + normal * (level - normal @ midpoint) if pivot is None else pivot
    right = np.array([normal[2], 0, -normal[0]])
    length = np.linalg.norm(right)
    right = right / length if length > 1e-7 else np.array([1, 0, 0])
    up = np.cross(normal, right)
    radii = np.maximum((model.high - model.low) * .55, .025)
    side = right * (np.abs(right) @ radii)
    vertical = up * (np.abs(up) @ radii)
    outline = np.array([centre - side - vertical, centre + side - vertical, centre + side + vertical,
                        centre - side + vertical, centre - side - vertical])
    return centre, [outline]


def sheet_projector(frame, model):
    right, up, back = camera_axes(frame["camera"])
    basis = np.stack((right, -up, back), axis=1)
    x, y, scale = frame["mapping"]
    focal, depth, pivot_x, pivot_y = frame["perspectiveMapping"]
    if scale <= 0:
        # An empty cut still needs a guide so the cutter can be moved back onto the model.
        width, height = frame["paper"]
        extent = (model.high - model.low) @ np.abs(basis[:, :2])
        scale = min((width - 16) / max(extent[0], 1e-6), (height - 24) / max(extent[1], 1e-6))
        x, y = np.array([width / 2, (height - 8) / 2]) - (model.low + model.high) @ basis[:, :2] * scale / 2

    def project(points):
        view = np.asarray(points) @ basis
        if focal > 0:
            pivot = np.array([pivot_x, pivot_y])
            distance = np.maximum(focal * .01, focal + depth - view[..., 2])
            view[..., :2] = pivot + (view[..., :2] - pivot) * (focal / distance)[..., None]
        return np.array([x, y]) + scale * view[..., :2]

    return project
