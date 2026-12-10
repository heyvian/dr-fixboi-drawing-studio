# Dr. FixBoi®’s Drawing Studio

Drawing Studio turns Rhino `.3dm`, OBJ, IFC, and glTF models into architectural linework for plans, sections, elevations and axonometrics. Set printed line weights, clip the model, and export editable SVG or vector PDF sheets.

The Optics Building uses the supplied `val.obj` shell as a starting point, with 28 illustrative levels and populated design studios. Furniture, students, desktop clutter and recycling can be shown or hidden independently when drawing plans and sections.

## Use

[Drawing Studio Wiki](https://heyvian.github.io/dr-fixboi-drawing-studio/wiki/) has illustrated guides for the web app, Windows and macOS, and the drawing and export workflows.

Run `npm ci && npm run serve` and visit http://127.0.0.1:8080. The command builds the static site, including the compiled visibility pass and model readers. Opening `index.html` directly also works in browsers that allow local files. The Windows x64 and Apple Silicon apps use Qt Widgets and a C++ drawing engine. `.fixboi` projects travel between the web and desktop apps. [Desktop build and signing instructions](desktop/README.md)

Use **Downloads** in the web header to find the Windows and macOS installers. To send a bug report or feature request with screenshots, choose **Help → Send feedback…** on desktop or **File → Send feedback…** on the web. [Feedback service and approval setup](feedback/README.md)

1. Choose **Open model…** or **Load sample** in the **File** menu. You can also drag a `.3dm`, `.obj`, `.ifc`, `.gltf`, or `.glb` file onto the workspace.
2. The model opens in **3D navigate**: drag to orbit, right-drag or Shift-drag to pan, wheel to zoom to the cursor, **Zoom extents** (or Home) to fit everything, and the Axo, Elevation and Plan buttons with their direction compass for standard views. Double-click a point (or use **Set orbit centre** and click) to make it the orbit centre, marked by a red crosshair: orbiting turns around it and the standard-view buttons centre on it, keeping your zoom. **Zoom extents** resets the centre to the middle of the model. The 3D view is orthographic, so it matches the drawing projection.
3. Switch between **3D Model** and **Drawing Sheet** to work in each space. **Capture to sheet** carries over the 3D direction and zoom. If you picked an orbit centre, it becomes the sheet centre. Choose **Fit** to frame the full model again. The sheet toolbar switches between Axonometric, Plan, Elevation, Cut and Captured. Drag the sheet or use the arrow keys to pan. **View** in the properties panel contains the compass and perspective settings.
4. Open **Cuts** to add or adjust a clipping plane. Choose **Align view to plane** to look straight onto it. **Fit** centres the remaining geometry and picks a scale. Open **Pens** for print weights, pen colours, depth bands, and layer-based weights.
5. Set the paper size, orientation, titles, sheet number and revision in **Paper**. Leave **View title** blank to use the automatic projection name. Toggle the north arrow and scale bar in **Title block**. Open **Check sheet contrast** to check visible ink against the paper and apply suggested colour or perspective fade adjustments. Review any shading against the ink visually.
6. In the **Project browser**, choose **Save as…** to create a named sheet view with its framing, visible layers, clipping planes, pens and sheet setup. Select a view and choose **Open view**, double-click it or press Enter on the row. **Update** replaces its saved settings, and **Rename** changes its name. **Delete** asks for confirmation.
7. Choose **Export…** to open the output panel. **PDF → Save PDF** writes a vector PDF at the selected paper size without opening a printer dialog. **Print** sends the sheet to a printer. In Plan, choose **One sheet per floor** on either tab to output the floor set at a shared scale. For physical printing, choose **Actual size** or **100%** to keep that scale. The panel also offers **SVG** for Illustrator and **PSD** for Photoshop.

Choose **Expand sheet** to inspect the current sheet in a full-window viewer. Zoom and scroll independently of the sheet’s print scale and placement. With the preview area focused, use **+** and **−** to zoom, **0** to fit, and **Escape** to close.

Double-click a drawing sheet or choose **Orbit view** to navigate the model within that sheet. Drag to orbit, Shift-drag to pan, scroll to zoom, or double-click a point in the orbit view to set the orbit centre. **Apply view** redraws the sheet with that framing. **Cancel** or **Escape** returns to the previous sheet.

In the drawing sheet properties, **View → See through glazing** lets model geometry show through glass. The option appears when visible layers contain glazing. Drawing Studio reads transparency from Rhino object and layer materials, IFC styles, and glTF blended materials. It can also recognise clearly named glazing layers in models without material information.

**File → Save project…** downloads a `.fixboi` file with the source model, current sheet, saved views, referenced custom paper sizes, camera, model units, and export options. **File → Open project…** opens that saved copy, including in another browser. You can also drop a project onto the studio. Projects made with the sample use the built-in building. Each save downloads a new copy.

To update a Rhino-backed project, open it and choose **File → Replace Rhino model…**. Pick the revised `.3dm`, then use **Save project…** to download a copy with the new source embedded. The working sheet, saved views, cameras, cuts, and matching layers’ visibility, colours, and pen assignments carry forward. Layers match by Rhino ID first and full layer path second. The revision opens with **From file** units. Keep revisions in the same Rhino coordinate system so existing cuts stay aligned. Auto fit recalculates for the revised geometry.

The desktop app watches an open local Rhino file and shows **Update model** when a newer save is available. Use **File → Link Rhino file…** to attach a source to an existing project or to link in a web browser that supports file handles. Turn on **Update linked Rhino model automatically** in the **File** menu for hands-free updates. The file permission lasts for the session, and `.fixboi` projects keep the latest imported snapshot. [Rhino 8 live-link prototype](rhino-live/README.md)

With **Cuts** open, drag the selected plane's arrow to move it along its normal, or drag a highlighted cut line when the plane is edge-on. The drawing updates when you release the handle and the offset snaps near zero. Use the offset slider or number field to set it directly. Press the arrow keys on a focused guide to nudge it, or **Home** to return to zero.

Under **Cuts → Clipping objects**, choose **Box**, **Spheroid**, or **Model object**, then click **Add object**. A source object needs a closed mesh and is hidden from the drawing while it serves as a cutter. Drag an axis arrow to move along X, Y, or Z. Use the centre dot to move freely in the view and the outer dot to resize. **Keep geometry** applies to the combined volume of all clipping objects. The sheet and exports include the resulting cut edges, while saved views and `.fixboi` projects retain the clipping objects and their settings.

Use **Cuts → Cut solids** to choose a solid fill, diagonal hatch, crosshatch, or no treatment for exposed cut faces from planes and clipping objects. Hatch spacing is measured on the printed sheet. SVG and PDF retain vector fills and hatch strokes.

Open **File → File details…** to see the model summary, units, and import warnings.

On phones, open models or projects, switch projections, and browse saved sheet views. Use a larger screen with a mouse and keyboard for drawing setup and export. The inspector tabs support arrow keys, Home and End. **Skip to viewport** appears at the start of the keyboard tab order after loading a model.

Choose **Auto fit** or a fixed drawing scale from 1:1 to 1:5000. Changing the scale keeps whatever is at the centre of the sheet in place. The working sheet, named views and export preferences are stored in the current browser. Reopen the same model to continue. Your model file stays on your device.

Use **Paper size → Custom size…** to save a named sheet in millimetres or inches. Custom sizes are available across models in the same browser and can be recalled with a saved view.

To draw a perspective cut, add a vertical or horizontal clipping plane under **Cuts** and choose **Align view to plane**. In the projection control below **Align view to plane**, choose **Section perspective** for a vertical cut or **Plan perspective** for a horizontal one. The cut keeps its printed scale and line weights. The 8–200 mm lens and **Lighten beyond cut** control the geometry that recedes behind it.

**Perspective origin** defaults to the exact sheet centre. Choose **Pick on sheet** and click where you want the vanishing point. You can also move the crosshair with the arrow keys and press Enter. **Sheet centre** resets the point. The point stays in place when you pan the drawing on the paper. Choose **3D camera** and **Use current 3D camera** to take the perspective eye from the current model framing and lens. If that eye is behind the cut, the drawing uses the sheet point and shows a message. Both origin modes are saved with views and projects.

**Cuts → Cut solids** starts with **Solid fill** for the cut faces of a plan or section viewed straight on, including a perspective cut. You can switch to **Diagonal hatch**, **Crosshatch**, or **None**. The colour applies to the fill or hatch. Hatch spacing is measured in printed millimetres and holds across drawing scales. Openings stay clear. The hatch strokes and their paper-coloured backing export as separate layers, so you can edit either in Illustrator. Cut and lens settings are saved with the view and carried through SVG, PDF, and print.

In **Pens**, choose **Camera distance** to assign pen widths from nearest to farthest. Each boundary marks where one pen gives way to the next. Drag its slider or enter a percentage. **Space evenly** resets the boundaries. The three default pens are black at 0.20, 0.15, and 0.10 mm. Overall silhouette and Key outlines start off and default to black at 0.20 mm when enabled. Pen widths are measured on paper and stay fixed as the drawing scale changes. For `.3dm` files, **Rhino Print Width by layer** reads the Print Width column from the Layers panel, uses 0.25 mm for layers set to Default, and omits layers set to No print from the sheet. The ground line has its own width and colour and appears in elevations and vertical sections.

### Illustrator

The exported SVG contains editable vector artwork, organized by pen weight and treatment with a separate section-cut layer when present. It uses the chosen paper dimensions and physical point coordinates, so strokes retain their on-sheet weight when opened at the exported size. Artwork is trimmed to the sheet or floor bounds before export. Titles, floor captions and scale labels are vector outlines, so Illustrator needs no matching installed font. The bundled outline font covers Latin, Greek, Cyrillic and common drawing symbols.

Open **Export… → SVG** to choose whether to include the paper and annotations and whether strokes should be grouped or individually selectable. Grouped strokes produce a lighter document for complex models. Choose **Download SVG** to save the drawing. **Create named layers in Illustrator** expands to show the layer script and five steps for building a named-layer AI file.

### Photoshop

Choose **Export… → PSD** on the drawing sheet. The default is 300 ppi at the selected paper size, so a landscape 11 × 17 in sheet exports at 5100 × 3300 pixels. The PSD records that resolution and the sRGB colour profile. Pen weights, outlines, colour fills, section treatments, title, scale and floor labels are organized into named groups and editable pixel layers. Paper is a separate layer. Turn it off for a transparent sheet background. Cut hatch backing stays on its own layer, where you can hide it separately.

The panel remembers your last format, with separate SVG and PSD options. Those settings travel with saved `.fixboi` projects. For very large or complex sheets, choose a lower resolution if the browser reaches its export size limit.

## Rhino import

Desktop reads original Rhino B-rep surfaces and trims where supported. The table below describes the web importer, which uses [rhino3dm.js](https://github.com/mcneel/rhino3dm). The standalone HTML falls back to a CDN, which needs internet on the first `.3dm` import. [Native drawing quality](desktop/native/README.md#drawing-quality)

| Content | Result |
| --- | --- |
| Meshes, extrusions | Imported as solids |
| Breps | Imported through their saved render mesh; if none is saved they appear as edges only, with a warning |
| Curves, lines, polylines | Imported as linework |
| Blocks (instances) | Expanded with member layers and colour inheritance (up to 32 levels) |
| Hidden layers or objects | Skipped |

For web import, run `Mesh` or `Render` on B-reps in Rhino and save to include render meshes in the file.

- **Flat rendering** uses the Rhino display colours directly for the visible surface fills. Hybrid uses the same colours with a lighter shaded treatment. The importer uses layer colours, explicit object colours, material diffuse colours and parent block colours where available.
- **Model layers** shows each imported colour beside an editable current swatch. Colour changes affect geometry set to inherit its layer’s colour in the 3D preview, Hybrid and Flat sheets, and their exports. **Reset colour** returns a layer to its imported colour. Working sheets and named views remember the overrides. Untick a layer to leave it out, or use **Outlines follow** under Pens to switch between layer and object outlines.
- **Units** start at **From file** each time you open a model. The File menu shows the units in use and can override them for the current file. Rhino imports read model-space units. OBJ files and Rhino files without recognised units default to metres.
- **Orientation**: Rhino Z is up, and Rhino +Y is drawn as north. The model is centred and its lowest point is the ground.
- **OBJ** files are treated as Z-up like Rhino.
- **Storey height** (default 3.5 m) sets floor plan levels.

### IFC and glTF

Use an IFC export from Revit for architectural geometry. Drawing Studio uses the IFC file's physical scale and groups elements by IFC class. For Maya and SketchUp, export a self-contained glTF 2.0 `.glb` when possible. For a `.gltf` with separate binary buffers, select the model and its `.bin` files together. Drawing Studio embeds those buffers when you save a `.fixboi` project. The importer draws static meshes and lines with material base colours. Textures, animations, skinning, and morph targets are outside its scope.

## Layout

```
index.html
src/css/    base, layout, drawing, print
src/js/     util, drawing-core, drawing-render, model-import, navigate, drawing-ui, app
tests/      importer (node) and smoke (Edge via playwright-core) tests
tools/      Illustrator script to turn exported SVG into layers
```

- `app.js` handles the File menu and imports a revision before swapping it into the open project.
- `model-import.js` converts Rhino geometry to metres relative to the project datum and tracks a stable key for each layer.
- `drawing-ui.js` stores sheet and saved-view settings, including the styles of absent layers so they can be recovered if those layers return.
- `drawing-psd.js` turns the vector artwork into cropped pixel layers with sheet offsets and print resolution metadata.
- `sheet-export-ui.js` owns format selection, export preferences, and preparation feedback for the SVG, PSD, PDF, and print paths.
- `project-file.js` packs the project settings and original source bytes into a portable `.fixboi` file.

## Tests

```
npm ci
npm test
```

The default browser smoke test uses Microsoft Edge. With Chromium and the development server running, use `APP_URL=http://127.0.0.1:8080 BROWSER_EXECUTABLE=/usr/bin/chromium npm test` to also exercise browser-based Rhino import. [UI and performance review](docs/ui-performance-review.md)

## Open-source credits

- [rhino3dm](https://github.com/mcneel/rhino3dm) and [openNURBS](https://github.com/mcneel/opennurbs) provide the browser and Node readers for Rhino geometry, layers, colours, and block data.
- [OpenType.js](https://opentype.js.org/) converts SVG labels into outlines from the bundled [DejaVu Sans](https://dejavu-fonts.github.io/) subset. See the [OpenType.js licence](src/vendor/opentype-LICENSE.txt) and [DejaVu licence](src/vendor/DejaVu-LICENSE.txt). [FontTools](https://fonttools.readthedocs.io/) generated the subset.
- [jsPDF](https://github.com/parallax/jsPDF) and [svg2pdf.js](https://github.com/yWorks/svg2pdf.js) produce the vector PDF. See the [jsPDF licence](src/vendor/jspdf-LICENSE.txt) and [svg2pdf.js licence](src/vendor/svg2pdf-LICENSE.txt).
- [ag-psd](https://github.com/Agamnentzar/ag-psd) writes the Photoshop document and embeds an sRGB profile from [Compact ICC Profiles](https://github.com/saucecontrol/Compact-ICC-Profiles). See the [PSD exporter licences](src/vendor/ag-psd-LICENSE.txt).
- [Playwright](https://playwright.dev/) runs the end-to-end tests in [Chromium](https://www.chromium.org/). [Node.js](https://nodejs.org/) runs the development server and importer tests.
- The exchange readers use web-ifc and glTF Transform. AssemblyScript compiles the visibility pass to WebAssembly. Qt for Python provides the desktop toolkit. [web-ifc](https://github.com/ThatOpen/engine_web-ifc) · [glTF Transform](https://gltf-transform.dev/) · [AssemblyScript](https://www.assemblyscript.org/) · [Qt for Python](https://doc.qt.io/qtforpython-6/)
