# Drawing Studio UI and performance review

## Interface and platform tools

Windows and macOS use Qt for the window, operating-system shortcuts, file pickers, save dialogs, printer selection, and the installed update tool. The web app uses browser file selection, downloads, and printing. The branded toolbar, model and sheet viewports, property panels, and export options share one workspace across all three. macOS also exposes the standard commands in the system menu bar.

| Workflow | Review and changes |
| --- | --- |
| Launch, File, and Help | The desktop and web use the same landing artwork and File commands. Desktop Help contains updates and feedback, with the startup update check handled by the native app. The web header contains Downloads and a feedback command in File. |
| Open, replace, link, and save | Desktop toolbar and OS Open commands use the same Qt picker and remember the last Open directory. Model, project, Rhino, and screenshot pickers use task-specific filters. Export and project Save dialogs identify the file type and supply its extension. Drag-and-drop and OS file associations use the same import path. |
| 3D Model and Drawing Sheet | Orbit, pan, zoom, layer visibility, capture, and per-sheet orbit use the shared controls. **Match 3D view** restores the captured framing after using a fixed scale. **Fit** frames the model on the sheet. |
| Projects, layers, and properties | Saved views carry layer overrides, cameras and sheet settings. Paper, Pens, and Cuts group controls by the task they affect. A narrow desktop window stacks the inspector and project browser below the canvas and keeps the editing, export, and save commands available. The web phone layout provides model and sheet viewing. |
| Sheet setup and cuts | Titles update on the sheet as they are typed. The clipping plane list uses explicit visibility when planes are added or removed, which keeps it available in Windows Qt. Plane and object controls retain their guides, numeric inputs, and cut treatments. |
| Export and print | SVG, PSD, vector PDF, and Print share the sheet setup and export dialog. The desktop Print shortcut opens the Print tab for a ready sheet. Physical printing uses the system printer dialog and the requested sheet size. PDF files use the vector exporter. |
| Keyboard and dialogs | Tested menu dismissal and focus, inspector tabs, scale selection, saved-view commands, viewports, and export dialogs. Native Open, Save, Print, and Quit use Qt standard shortcuts. |

## Performance

- Reuse projected vertices for the same geometry and camera direction. Section and floor rendering skips clipping work for triangles wholly on one side of a plane. Raster buffers are initialized once per pass.
- Weld vertices and build edge adjacency with fewer transient allocations. Layer edits made on the sheet update the 3D buffers together when the 3D viewport opens again.
- Update the title block directly when editing identification fields, without rerendering the drawing or interrupting export availability.
- Load the outline font and parser on the first annotated output. Their two scripts account for 300,189 bytes of uncompressed startup resources. Unannotated SVG and PSD exports skip both scripts.
- Read the selected primary model when opening native files. A glTF import still reads the additional selected files it may reference. Format readers and PDF and PSD libraries load on demand.

### Rendering measurements

Five paired repetitions in Chromium on Linux x64 compared V2.11.5 with the renderer introduced in V2.11.6, using the same compiled raster kernel. The values are median elapsed times for the rendering operation. Linework, fills, hatch, and print scales matched the reference revision and the current JavaScript fallback in all benchmark cases.

| Rhino fixture | Operation | V2.11.5 | V2.11.6 | Less time |
| --- | --- | ---: | ---: | ---: |
| 766,920 triangles | Hidden-line removal | 1,537 ms | 1,329 ms | 14% |
| 766,920 triangles | Section cut | 1,917 ms | 1,110 ms | 42% |
| 766,920 triangles | Four floor drawings | 5,923 ms | 5,190 ms | 12% |
| 63,552 triangles | Hidden-line removal | 251 ms | 239 ms | 5% |
| 63,552 triangles | Section cut | 164 ms | 136 ms | 17% |
| 63,552 triangles | Four floor drawings | 1,050 ms | 967 ms | 8% |

To reproduce the comparison, run `npm run benchmark` with `STUDIO_BENCH_REFERENCE=a1bd29e` and `STUDIO_BENCH_REPETITIONS=5`. Set `STUDIO_BENCH_MODEL` to a Rhino file to use different geometry. These timings depend on the model and machine. [Benchmark](../tests/benchmark.cjs)

### Embedded Qt renderer

The same 766,920-triangle fixture took 5.29 → 4.31 seconds for the section cut and 25.32 → 18.30 seconds for four floors in the offscreen Linux Qt workspace. The paired hidden-line test varied widely and measured 5.39 → 6.24 seconds. Retesting one revision per process gave 4.19 → 3.92 seconds with V2.11.5 first and 3.47 → 3.27 seconds with V2.11.6 first. Each isolated retest measured five runs after warm-up. The paired Qt test also confirmed matching vector output. These measurements describe the test machine and model.

## Regression coverage

The browser suite covers responsive layout, drawing selection, title edits, orbit, layers, cuts and hatch, model formats, editable SVG, layered PSD, PDF and print setup, feedback, and project reuse. The desktop checks cover native startup, compact window controls, `.fixboi` portability, Rhino save alerts, and physical page dimensions through Qt's floor-set PDF test. The installed-app workflow also exercises Windows and macOS installation and update relaunch. A physical printer is outside the automated test environment. [Browser suite](../tests/smoke.test.js) · [Desktop parity checks](../tests/desktop-parity.cjs) · [Release verification](../.github/workflows/desktop.yml)

Screenshot review and axe WCAG A and AA checks covered ten web states, including the landing screen, downloads, model view, the four sheet inspector tabs, Print, feedback, and the phone layout. The automated scans reported zero violations in those states.
