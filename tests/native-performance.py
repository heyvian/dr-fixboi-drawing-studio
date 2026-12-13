"""Benchmark a .3dm with the native engine and fingerprint the resulting drawing geometry."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

from drawing import floor_requests, make_scene, request, sheet_for
from model import open_model

try:
    import resource
except ImportError:
    resource = None


def measure(action):
    start = perf_counter()
    result = action()
    stats = {"seconds": round(perf_counter() - start, 3)}
    if resource is not None:
        units = 2 ** 20 if sys.platform == "darwin" else 2 ** 10
        stats["peak_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / units, 1)
    return result, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--floor-pdf", type=Path, help="measure a twelve-floor PDF instead of single views")
    args = parser.parse_args()
    (project, model), opening = measure(lambda: open_model(args.model, None))
    scene, building = measure(lambda: make_scene(model))
    print(json.dumps({"phase": "open", "triangles": model.triangle_count, "objects": len(model.objects), **opening}))
    print(json.dumps({"phase": "scene", **building}))
    if args.floor_pdf:
        import exports
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication([])
        work = {**project.working, "settings": dict(project.settings, view="plan",
                storey=(model.high[1] - model.low[1]) / 11.99)}
        pages = [0]

        def export():
            frames = floor_requests(model, scene, project.manifest, work)

            def render_sheets():
                for i, frame in enumerate(frames):
                    pages[0] += 1
                    yield sheet_for(model, work, frame, f"Level {i + 1}")

            sheets = render_sheets()
            exports.pdf(args.floor_pdf, list(sheets) if isinstance(frames, list) else sheets)

        _, stats = measure(export)
        print(json.dumps({"phase": "floor PDF", "pages": pages[0], **stats}))
        app.quit()
        return
    for name, changes in (
        ("axonometric", {"view": "axo"}),
        ("vertical section", {"view": "aligned", "planes": [{"axis": "vertical", "id": 1, "angle": 90, "offset": 0}]}),
        ("colour elevation", {"view": "elevation", "mode": "color"}),
    ):
        settings = dict(project.settings, **changes)
        if name == "vertical section":
            settings["selected"] = 1
        frame, stats = measure(lambda: request(model, scene, project.manifest, {**project.working, "settings": settings}))
        digest = sha256()
        for key in ("ink", "cuts", "fills", "cutSurfaces", "depthCurves"):
            if frame[key].size:
                digest.update(memoryview(frame[key]).cast("B"))
        analytic = sha256()
        for key in ("outlines", "curves"):
            for index, paths in sorted(frame[key].items()):
                analytic.update(str(index).encode("ascii"))
                analytic.update(paths.tobytes())
        print(json.dumps({"phase": name, "denominator": frame["denominator"], "signature": digest.hexdigest(),
                          "analytic_signature": analytic.hexdigest(), **stats}))
        del frame


if __name__ == "__main__":
    main()
