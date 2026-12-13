const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const renderer = ['util.js', 'project-file.js', 'contrast.js', 'drawing-raster.js', 'drawing-core.js', 'drawing-volumes.js', 'drawing-site.js', 'drawing-render.js']
  .map((file) => fs.readFileSync(path.join(__dirname, '..', 'src', 'js', file), 'utf8'))
  .join('\n');
const { drawingPens, drawingDepthBand, renderDrawing, sectionHatch, paperContrast, accessibleInk } = vm.runInNewContext(
  renderer + '\n({ drawingPens, drawingDepthBand, renderDrawing, sectionHatch, paperContrast, accessibleInk });'
);
const { modelVolumeShape, prepareClippingVolumes, clipDrawingVolumes } = vm.runInNewContext(
  renderer + '\n({ modelVolumeShape, prepareClippingVolumes, clipDrawingVolumes });');
const { readSiteSection, siteRegions, siteWaterContours } = vm.runInNewContext(
  renderer + '\n({ readSiteSection, siteRegions, siteWaterContours });');

const surfaceStrip = (a, b) => [[[a, 2, -1], [b, 4, -1], [b, 4, 1]], [[a, 2, -1], [b, 4, 1], [a, 2, 1]]];
const siteRun = { model: { siteMeshes: () => [surfaceStrip(-4, -2), surfaceStrip(2, 4)] },
  camera: { az: Math.PI / 2 }, station: 0, left: -10, rightEdge: 10, bottom: -3, right: [1, 0, 0], normal: [0, 0, 1] };
const site = readSiteSection({ ground: { mode: 'layer' }, water: { mode: 'trace', level: 1,
  trace: { az: Math.PI / 2, station: 0, points: [[-5, 0], [-4, 2], [-2, 0], [0, 2], [2, 0], [4, 2], [5, 0]] } } });
assert.equal(site.ground.weight, .5);
const terrain = siteRegions('ground', site.ground, siteRun);
assert.equal(terrain.lines.length, 4);
assert(terrain.lines.every(([a, b]) => a[0] >= 2 || b[0] <= -2), 'terrain hatch stays on either side of a gap');
const basin = siteRegions('water', site.water, siteRun);
assert.equal(JSON.stringify(basin.lines), '[[[-3,1],[-1,1]],[[1,1],[3,1]]]');
assert.equal(basin.areas.length, 2, 'water fills only fully bounded pockets');
assert.equal(siteRegions('water', site.water, { ...siteRun, station: 1 }).areas.length, 0);
const waterContour = siteWaterContours([[[0, 0], [2, 0]], [[2, 0], [2, 2]], [[2, 2], [0, 2]], [[0, 2], [0, 0]]]);
assert.equal(waterContour.closed[0].length, 4);
assert.equal(waterContour.open.length, 0);

const defaultPens = drawingPens();
assert.deepEqual(Array.from(defaultPens.widths), [0.20, 0.15, 0.10]);
assert(defaultPens.colors.every((color) => color === '#000000'));
assert(!defaultPens.silhouette && !defaultPens.componentOutlines);
assert(Object.values(defaultPens.detailPens).every(({ width, color }) => width === 0.20 && color === '#000000'));
const customPen = drawingPens({ widths: [0.52], colors: ['#3068a7'], silhouette: true });
assert.equal(customPen.widths[0], 0.52);
assert.equal(customPen.colors[0], '#3068a7');
assert(customPen.silhouette);

const clippingSheet = {
  points: [[-4, -4, 0], [4, -4, 0], [4, 4, 0], [-4, 4, 0], [-5, 0, 0], [5, 0, 0]],
  faces: [[0, 1, 2], [0, 2, 3]].map((vertices) => ({ vertices, normal: [0, 0, 1], cutGroup: 0 })),
  edges: [], lines: [{ a: 4, b: 5, component: 'Curve' }]
};
const box = { kind: 'box', center: [0, 0, 0], size: [2, 2, 2] };
const clip = (items, mode = 'inside', model = {}) => clipDrawingVolumes(clippingSheet, prepareClippingVolumes(items, model), mode);
const area = ({ points, faces }) => faces.reduce((total, { vertices }) => {
  const [[ax, ay], [bx, by], [cx, cy]] = vertices.map((index) => points[index]);
  return total + Math.abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2;
}, 0);
assert.equal(area(clip([box])), 4);
assert.equal(area(clip([box], 'outside')), 60);
assert.equal(area(clip([box, { ...box, center: [1, 0, 0] }])), 6, 'overlapping cutters form a union');
assert.equal(clip([box], 'outside').lines.length, 2, 'subtraction breaks curves into the surviving spans');
const round = clip([{ ...box, kind: 'spheroid' }]);
assert(area(round) > 3 && area(round) < Math.PI);
assert(round.volumeCuts.length >= 24, 'the curved cut has vector edges');

const outline = [[-2, -2], [2, -2], [2, -1], [-1, -1], [-1, 2], [-2, 2]];
const vertices = [-1, 1].flatMap((z) => outline.map(([x, y]) => [x, y, z]));
const triangles = [[0, 2, 1], [0, 3, 2], [0, 4, 3], [0, 5, 4], [6, 7, 8], [6, 8, 9], [6, 9, 10], [6, 10, 11]];
for (let i = 0; i < 6; i++) {
  const j = (i + 1) % 6;
  triangles.push([i, j, j + 6], [i, j + 6, i + 6]);
}
const model = { clippingObject: () => triangles.map((face) => face.map((index) => vertices[index])) };
const shape = modelVolumeShape(model, 'solid');
const solid = { ...box, kind: 'model', size: shape.size, objectId: 'solid' };
assert(Math.abs(area(clip([solid], 'inside', model)) - 7) < 1e-6, 'a concave model object cuts its actual shape');
assert(Math.abs(area(clip([solid], 'outside', model)) - 57) < 1e-6);
assert.equal(modelVolumeShape({ clippingObject: () => [vertices.slice(0, 3)] }, 'open'), null);

function drawSteepFace({ cover = false, clearance = 1, denominator = 50, segments = 1 } = {}) {
  // From this direction the depth of the face changes by much more than the tolerance in a pixel.
  const pointOnFace = (x, y) => [x, y, 25 * x];
  const points = [pointOnFace(0, 0), pointOnFace(4, 0), pointOnFace(4, 4), pointOnFace(0, 4)];
  const face = (vertices) => ({ vertices, normal: [-25, 0, 1], color: [1, 1, 1], body: 1, glazing: false });
  const faces = [face([0, 1, 2]), face([0, 2, 3])];
  const lines = [];
  for (let i = 0; i <= segments; i++) {
    const fraction = i / segments;
    points.push(pointOnFace(0.1 + 3.8 * fraction, 0.05 + 3.75 * fraction));
    if (i) lines.push({ a: 3 + i, b: 4 + i, component: 'Curve' });
  }
  if (cover) {
    const first = points.length;
    for (const [x, y] of [[1.5, 0], [2.5, 0], [2.5, 4], [1.5, 4]]) points.push([x, y, 25 * x + clearance]);
    faces.push(face([first, first + 1, first + 2]), face([first, first + 2, first + 3]));
  }
  const frame = renderDrawing(
    { points, faces, lines, edges: [] },
    { az: Math.PI / 2, el: 0 }, [], { width: 11, height: 8.5 }, denominator, false,
    { x: 0, y: 0, ground: false, center: true }, 'linework', drawingPens({ widths: [0.5] })
  );
  return frame.ink[0].split('M').filter(Boolean).map((line) => line.split('L'));
}

const uninterrupted = drawSteepFace();
assert.equal(uninterrupted.length, 1, 'a line on a steep face stays visible end to end');

const covered = drawSteepFace({ cover: true });
assert.equal(covered.length, 2, 'a face in front of the centre creates a real gap');
assert.equal(covered[0][0], uninterrupted[0][0]);
assert.equal(covered[1][1], uninterrupted[0][1]);
assert.equal(drawSteepFace({ cover: true, clearance: 0.01, denominator: 500 }).length, 2,
  'a thin facade hides geometry just behind it even at 1:500');

const fine = drawSteepFace({ segments: 1200 });
assert.equal(fine.length, 1200, 'subpixel parts of a curve survive');
assert(fine.every((stroke, i) => i === 0 || fine[i - 1][1] === stroke[0]), 'the parts still join end to end');
assert.equal(fine[0][0], uninterrupted[0][0]);
assert.equal(fine.at(-1)[1], uninterrupted[0][1]);

const points = [
  [-3, 0, -4], [3, 0, -4], [3, 3, -4], [-3, 3, -4],
  [-3, 0, 4], [3, 0, 4], [3, 3, 4], [-3, 3, 4],
  [-1, 1, -3], [1, 1, -3]
];
const faces = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
  .flatMap(([a, b, c, d]) => [[a, b, c], [a, c, d]])
  .map((vertices) => ({ vertices, body: 1, cutGroup: 0, glazing: false }));
const closedBlock = { points, faces, edges: [], lines: [] };
const solidCuts = (geometry, planes, cutTreatment = 'crosshatch') => renderDrawing(
  geometry, { az: Math.PI / 4, el: Math.PI / 6 }, planes, { width: 11, height: 8.5 }, 50, false,
  { x: 0, y: 0, ground: false, center: true }, 'linework', drawingPens({ widths: [0.5] }),
  null, null, { cutTreatment, hatchSpacing: 2 }
);
const interiorVolumes = prepareClippingVolumes([{ ...box, center: [0, 1.5, 0] }]);
const innerBlock = clipDrawingVolumes(closedBlock, interiorVolumes, 'inside', true);
assert.equal(innerBlock.cutSurfaces.length, 12, 'an inclusion box entirely inside a solid has six cut faces');
const volumeHatch = solidCuts(innerBlock, []);
assert(volumeHatch.cutFills.length > 0 && volumeHatch.cutHatch.length > 0, 'a box volume produces a vector hatch');
const closedCavity = clipDrawingVolumes(closedBlock, interiorVolumes, 'outside', true);
assert.equal(solidCuts(closedCavity, []).cutFills.length, 0, 'the solid conceals an enclosed subtraction cavity');
const oblique = solidCuts(closedBlock, [{ normal: [1, 0, 0], offset: 0 }]);
assert(oblique.cutFills.length > 0 && oblique.cutHatch.length > 0, 'an oblique plane has a visible hatched cut face');
assert.equal(solidCuts(innerBlock, [], 'none').cutFills.length, 0, 'none switches off fills on clipping volumes');
assert.equal(clipDrawingVolumes(clippingSheet, interiorVolumes, 'inside', true).cutSurfaces.length, 0,
  'an open surface has no solid cut fill');
const capture = { az: Math.PI / 2, el: 0, target: [1, 1, 0], halfWidth: 2, halfHeight: 0.75, captureFraming: true };
const withOutlier = { ...closedBlock, points: [...points, [1000, 0, 0], [1010, 0, 0]],
  lines: [{ a: points.length, b: points.length + 1, component: 'Outlier' }] };
const capturedSheet = (fit) => renderDrawing(withOutlier, capture, [], { width: 11, height: 8.5 }, 'auto', false,
  { x: 0, y: 0, ground: false, center: fit, fit }, 'linework', drawingPens({ widths: [0.5] }), null, capture);
const framed = capturedSheet(false);
assert(framed.denominator < 30 && capturedSheet(true).denominator > 3000, 'capture uses viewport zoom and Fit includes the whole model');
assert(Math.abs(framed.crop.width / framed.crop.height - 2 / 0.75) < 1e-7, 'the paper retains the captured viewport aspect');
assert.equal(framed.midY, -1, 'the chosen target sits at the centre of the sheet');
function drawSection(lens, horizontal = false, cutTreatment = 'solid', denominator = 50, origin = {}, pan = [0, 0]) {
  return renderDrawing(
    { points, faces, lines: [{ a: 8, b: 9, component: 'Curve' }], edges: [] },
    { az: Math.PI / 2, el: horizontal ? Math.PI / 2 : 0 },
    [horizontal ? { normal: [0, 1, 0], offset: 1.5 } : { normal: [0, 0, 1], offset: 0 }],
    { width: 11, height: 8.5 }, denominator, false, { x: pan[0], y: pan[1], ground: false, center: true },
    'linework', drawingPens({ widths: [0.5] }), null, null, { planeIndex: 0, lens, cutTreatment, hatchSpacing: 2, ...origin }
  );
}
const orthographic = drawSection(0);
const wideAngle = drawSection(8);
const telephoto = drawSection(200);
assert.equal(wideAngle.section, orthographic.section, 'a perspective keeps the cut at its orthographic scale');
assert.equal(telephoto.section, orthographic.section, 'changing focal length leaves the cut unchanged');
assert.notEqual(wideAngle.perspective.ink[0], telephoto.perspective.ink[0]);
assert(wideAngle.perspective.ink[0].startsWith('M'), 'the visible line behind the cut has its own strokes');
assert.equal(wideAngle.cutFills[0], orthographic.cutFills[0]);
assert.match(wideAngle.cutFills[0], /^M.*Z$/);
assert(drawSection(35, true).perspective, 'horizontal cuts support plan perspective');
assert.equal(orthographic.cutHatch, '', 'a solid fill has no hatch strokes');

const closePoint = (actual, expected) => actual.forEach((value, i) => assert(Math.abs(value - expected[i]) < 1e-5));
const convergence = (frame) => frame.optics.project([100, 100, -1e9]).slice(0, 2);
closePoint(convergence(wideAngle), [11 * 88 / 2, 8.5 * 88 / 2]);
const sheetPoint = [0.3, 0.2];
const placedEye = drawSection(35, false, 'solid', 50, { sheetPoint });
const pannedEye = drawSection(35, false, 'solid', 50, { sheetPoint }, [10, -20]);
closePoint(convergence(placedEye), [11 * 88 * sheetPoint[0], 8.5 * 88 * sheetPoint[1]]);
closePoint(convergence(pannedEye), convergence(placedEye));
assert.equal(placedEye.section, orthographic.section);
assert.equal(placedEye.cutFills[0], orthographic.cutFills[0]);

const camera = { az: Math.PI / 2, el: 0, target: [1, 2, 2], halfWidth: 1.8, halfHeight: 1.4 };
const cameraEye = drawSection(35, false, 'solid', 50, { useCamera: true, camera });
const [eyeX, eyeY] = [cameraEye.originX + cameraEye.scale, cameraEye.originY - 2 * cameraEye.scale];
closePoint(convergence(cameraEye), [eyeX, eyeY]);
const projected = cameraEye.optics.project([eyeX + 100, eyeY + 50, -5.5]);
closePoint(projected, [eyeX + 50, eyeY + 25, -2.75]);
closePoint(cameraEye.optics.unproject(projected), [eyeX + 100, eyeY + 50, -5.5]);
assert.equal(cameraEye.section, orthographic.section);
assert.equal(cameraEye.perspectiveCameraFallback, false);
const backCamera = drawSection(35, false, 'solid', 50, { useCamera: true, camera: { ...camera, az: Math.PI * 1.5 }, sheetPoint });
assert.equal(backCamera.perspectiveCameraFallback, true);
closePoint(convergence(backCamera), convergence(placedEye));

function hatchStrokes(path) {
  return path.split('M').filter(Boolean).map((line) => line.split('L').map((point) => point.split(' ').map(Number)));
}

const outer = [[0, 0], [12, 0], [12, 12], [0, 12]];
const opening = [[4, 4], [4, 8], [8, 8], [8, 4]];
const throughOpening = hatchStrokes(sectionHatch([[outer, opening]], 2, [0, 0], false));
assert.equal(throughOpening.filter(([[x, y]]) => x === y).length, 2, 'the hatch passes on both sides of the opening');
for (const [[ax, ay], [bx, by]] of throughOpening) {
  const insideOpening = (x, y) => x > 4.001 && x < 7.999 && y > 4.001 && y < 7.999;
  assert(!Array.from({ length: 11 }, (_, i) => insideOpening(ax + (bx - ax) * i / 10, ay + (by - ay) * i / 10)).some(Boolean),
    'no hatch stroke crosses the open void');
}
assert.equal(sectionHatch([[outer, opening], [outer, opening]], 2, [0, 0], false), sectionHatch([[outer, opening]], 2, [0, 0], false),
  'overlapping sections do not double the hatch strokes');
for (const denominator of [50, 100, 250]) {
  const hatch = hatchStrokes(drawSection(35, false, 'crosshatch', denominator).cutHatch);
  assert(hatch.some(([[ax, ay], [bx, by]]) => (bx - ax) * (by - ay) > 0), 'crosshatch has both diagonals');
  const rising = hatch.filter(([[ax, ay], [bx, by]]) => (bx - ax) * (by - ay) < 0);
  const offsets = rising.map(([[x, y]]) => (x + y) * Math.SQRT1_2).sort((a, b) => a - b);
  const gaps = offsets.slice(1).map((offset, i) => offset - offsets[i]).filter((gap) => gap > 0.01);
  assert(gaps.length > 0 && gaps.every((gap) => Math.abs(gap - 2 * 88 / 25.4) < 0.002),
    '2 mm hatch spacing stays fixed on paper at every scale');
}

assert.equal(paperContrast('#000000', '#ffffff'), 21);
assert.equal(paperContrast('#000000', '#ffffff', 0), 1, 'fully faded ink appears the same as the paper');
assert.equal(accessibleInk('#000000', '#ffffff', 3, 0.2), null, 'deep fade can prevent any ink from passing');
assert.equal(accessibleInk('#35473c', '#ffffff', 3), '#35473c', 'keep qualifying ink unchanged');
for (const [ink, paper, opacity] of [['#c9bec4', '#f1efec', 0.82], ['#213040', '#25151c', 0.65]]) {
  const proposed = accessibleInk(ink, paper, 3, opacity);
  assert(proposed && proposed !== ink && paperContrast(proposed, paper, opacity) >= 3, 'choose a visible tint or shade');
}

const legacyPens = drawingPens({ distanceFrom: 10, distanceTo: 100 });
assert.deepEqual(Array.from(legacyPens.depthBreaks), [40, 70], 'older spacing restores its original boundaries');
const independentPens = drawingPens({ depthBreaks: [50, 80] });
assert.deepEqual(Array.from(independentPens.depthBreaks), [50, 80]);
assert.deepEqual([49, 50, 79, 80].map((value) => drawingDepthBand(independentPens.depthBreaks, value)), [0, 1, 1, 2]);

console.log('linework tests passed');
