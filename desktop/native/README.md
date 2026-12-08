# Browser-free desktop workspace

The native workspace uses Qt Widgets, a persistent OpenGL viewport, and a C++ drawing engine. The desktop bundle contains no WebEngine, Chromium, HTML workspace, or WebAssembly. The web app has its own runtime and uses the same `.fixboi` format.

## Build and verify

Use Python 3.12, Node 24, Git, and the platform C++ compiler. Install Qt Installer Framework 4.7 for setup installers.

```sh
python -m pip install -r desktop/native/requirements.txt
python desktop/build.py --native
python desktop/build.py --native --ifw-bin /path/to/qtifw/bin
```

The code compiles openNURBS for original Rhino trim and surface extraction and uses Open CASCADE for tessellation, sections, CAD silhouettes, and solid clipping. Node generates the model asset for the existing Optics Building sample during the build. The installed app reads the resulting geometry buffers directly.

The installer and application go to `desktop/dist/native`. The [verification workflow](../../.github/workflows/native-rewrite.yml) checks Windows x64 and Apple Silicon macOS packages. The app's `--self-test REPORT.json` mode exercises native widgets, original-surface sections, curved clipping, exports, project serialization, and Rhino snapshot updates. The hosted offscreen test does not measure graphics hardware.

Use `--benchmark MODEL.3dm` with the source entry point or a console-enabled build to time hidden-line removal, a cut, and four floors. These timings cover drawing calculations and vary with the model and quality. Compare imports, memory, and orbit responsiveness on the target hardware separately.

### Initial rendering measurements

Five runs after warm-up on the same Linux machine used a 766,920-triangle Rhino mesh fixture, tabloid paper, and equivalent views. The medians cover drawing calculation with a model already loaded. Output strokes differ between the engines. Detail mode on CAD assemblies, GPU interaction, and target hardware need their own measurements.

| Operation | Web V2.12.0 | Native Fast | Native Medium |
| --- | ---: | ---: | ---: |
| Hidden-line removal | 1.40 s | 0.33 s | 0.46 s |
| Section cut | 1.11 s | 0.18 s | 0.25 s |
| Four floor drawings | 4.84 s | 0.28 s | 0.41 s |

## Drawing quality

- **Fast** uses cached or coarse triangle geometry and lower-resolution visibility sampling. SVG and PDF strokes remain vector paths.
- **Medium** can tessellate original CAD faces more finely and uses finer visibility sampling. It draws mesh edges as straight segments.
- **Detail** uses original CAD surfaces for available sections and B-rep silhouettes and approximates their curves with cubic Bézier spans at drawing tolerance. A mesh-only file remains a mesh.

The clipping spheroid is a CAD sphere or scaled ellipsoid. The CAD kernel computes Boolean boundaries. In Detail views it preserves original curved outlines when the scene supports CAD hidden-line removal.

The branch supplies development installers for verification. Full parity work includes captured-camera section optics, treatment of fill on curved clipping surfaces, and complex mixed CAD and mesh views. The existing public update channel is separate while those behaviours are being verified.
