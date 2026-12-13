# Large Rhino files in Drawing Studio

## Why file size alone is a poor predictor

Rhino stores a block definition once and places instances with transforms. It also stores display meshes on B-reps and extrusions when meshes are available. A compact archive can therefore expand into millions of faces when the drawing needs every instance in world coordinates. A shaded viewport can use those meshes directly. A vector sheet also has to determine which edges are visible, intersect clipping planes and solids, and assemble paths for export. Open CASCADE’s exact hidden-line routine compares edges against faces and is especially sensitive to the number of overlapping shapes. [Rhino block definitions](https://developer.rhino3d.com/guides/opennurbs/traverse-instance-definitions/) · [Rhino render meshes](https://developer.rhino3d.com/guides/opennurbs/reading-render-meshes/) · [Open CASCADE hidden-line algorithm](https://github.com/Open-Cascade-SAS/OCCT/blob/master/src/ModelingAlgorithms/TKHLR/HLRBRep/HLRBRep_Algo.hxx)

## Changes by stage

| Stage | What cost time or memory | Change |
| --- | --- | --- |
| Native 3DM import | One curve, decorated mesh, or B-rep could send an entire archive through Python’s per-vertex mesh reader. | Read ordinary indexed meshes in compiled code even in mixed files. Keep the existing readers for Rhino attributes, curves, blocks, and B-reps. Release the archive reader before building topology and transform owned mesh buffers in place. |
| Repeated Rhino blocks | Drawing Studio decoded and tessellated the same member at every placement. | Reuse the definition’s local geometry and CAD surface conversion. Keep each instance’s own transform, identity, appearance, and layer. |
| Native topology and 3D | The engine and GPU upload took additional full-model copies. | Feed the engine per-object arrays, build vertex and edge tables in separate phases, use compact edge indexes, and upload through a bounded staging buffer. Reuse the GPU buffer when returning from the sheet with the same model and layer settings. |
| Native drawing | Large faces were inserted into thousands of fine visibility tiles. Mixed CAD and mesh scenes duplicated the visibility index. | Put broad faces in coarser candidate bins and share the projected faces between the two depth tests. Both tests retain exact triangle coverage at each stroke. Group exact CAD hidden-line work only when projected bounds prove that two groups cannot obscure one another. |
| Native export | Floor sets held several depth rasters and every finished drawing at the same time. | Stream pages in order at the same scale, release drawing buffers after painting, and write the PDF atomically so a failed page preserves the previous file. Keep export work off the interface thread after the print or save dialog closes. |
| Web import and drawing | Rhino vertices were repeatedly read through the WebAssembly boundary. Ordinary arrays grew as geometry was appended and were copied again for WebGL. | Read and transform each mesh vertex once. Allocate drawing and viewport buffers at their exact size. Keep double precision for drawing coordinates and use the existing single-precision format for the GPU. |

The OpenGL upload uses byte-range updates to a persistent allocation. PDF and print jobs each paint their own device, and the export thread uses independent Qt value objects for the sheet. [Khronos buffer updates](https://github.com/KhronosGroup/OpenGL-Refpages/blob/main/gl4/glBufferSubData.xml) · [Qt painting and threads](https://github.com/qt/qtdoc/blob/dev/doc/src/frameworks-technologies/threads.qdoc)

## Verification

The comparison uses Drawing Studio 3.4.0 as the baseline. The fixtures include a 766,920-triangle structural model, a four-part campus totaling 3,067,680 triangles, a mixed version with a Rhino curve and an unmeshed B-rep, and 192 instances of a trimmed solid. The native tests use the compiled engine on Linux x64. The 3D stress check used an actual OpenGL context with Mesa software rendering. The web comparison used Chromium. [Native benchmark](../tests/native-performance.py) · [Web benchmark](../tests/benchmark.cjs)

| Workload | 3.4.0 | 3.4.1 |
| --- | ---: | ---: |
| Open the 3.075-million-triangle mixed Rhino file | 28.6 s | about 3 s |
| Generate an exact axonometric drawing of 192 repeated solids | 37.6 s | 3.1 s |
| Peak native memory across opening and drawing the 3.07-million-triangle mesh file | 1,364 MiB | about 1,100 MiB |
| Peak native memory across opening and drawing the mixed Rhino file | 2,363 MiB | 1,747 MiB |
| Stream twelve campus sheets to a vector PDF | 28.8 s and 1,607 MiB peak | 28.4 s and 814 MiB peak |
| Assemble the web drawing buffers for the 766,920-triangle file | 2.06 s | 0.97 s |

Native import, drawing, and memory results use three baseline runs and the final build comparison. The repeated-solid vertical section took 0.85 seconds on the final run, compared with 0.71 seconds in the baseline. The floor PDF figures are from a paired run of the streaming change. Browser timings are medians of three comparisons. All twelve exported PDF pages were pixel-identical when rasterized at 54 DPI for comparison.

With a 2,400 MiB Linux process address-space limit, V3.4.0 ran out of memory generating the mixed campus’s axonometric drawing. V3.4.1 opened the same file and finished the axonometric, section, and colour elevation at their original drawing settings. An address-space limit includes mapped memory and differs from installed RAM.

We compared vector stroke, cut, fill, and analytic curve fingerprints at the same drawing scales. The regression suite also checks close and overlapping geometry, original B-rep sections, clipping volumes and hatches, ground and water, tiled sheets, vector exports, Rhino save alerts, and project portability. The mixed-archive fixture checks native mesh face order and verifies that repeated CAD members keep individual transforms and inherited colour. [Native verification](../desktop/native/verification.py) · [Browser smoke tests](../tests/smoke.test.js) · [Desktop release verification](../.github/workflows/desktop.yml)

The fixtures exercise several common large-model workloads. A different file can still be limited by available memory, GPU capacity, expensive exact intersections, or invalid geometry. Dense overlapping surfaces remain more expensive to draw than disjoint ones. Native performance numbers measure the Linux test machine. Windows and macOS use their own installed-app regression and upgrade runs.
