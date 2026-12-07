// Builds a small Rhino file with rhino3dm for the tests: a mesh, a Brep without a render mesh,
// an extrusion, curves, a hidden layer and a block instance. Shared by both test scripts.
const rhino3dm = require('rhino3dm');

function boxMesh(r, [x0, y0, z0], [x1, y1, z1]) {
  const mesh = new r.Mesh();
  for (const corner of [[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
    [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]]) mesh.vertices().add(...corner);
  for (const face of [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])
    mesh.faces().addQuadFace(...face);
  mesh.normals().computeNormals();
  return mesh;
}

async function makeFixture() {
  const r = await rhino3dm();
  const doc = new r.File3dm();
  doc.settings().modelUnitSystem = r.UnitSystem.Millimeters;
  doc.settings().pageUnitSystem = r.UnitSystem.Inches;
  const layer = (name, color, visible = true, plotWeight = 0) => {
    const l = new r.Layer();
    l.name = name;
    l.color = color;
    l.visible = visible;
    l.plotWeight = plotWeight;
    doc.layers().add(l);
  };
  layer('Walls', { r: 200, g: 60, b: 60, a: 255 }, true, 0.66);
  layer('Glazing', { r: 90, g: 150, b: 200, a: 255 });
  layer('Hidden', { r: 0, g: 0, b: 0, a: 255 }, false);
  layer('Lines', { r: 0, g: 0, b: 0, a: 255 }, true, 0.16);
  layer('Construction', { r: 0, g: 0, b: 0, a: 255 }, true, -1);
  const on = (layerIndex, name = '') => {
    const a = new r.ObjectAttributes();
    a.layerIndex = layerIndex;
    a.name = name;
    return a;
  };
  const mm = (v) => v * 1000;

  // A 4 m x 4 m x 3 m mesh box (millimetres).
  const mesh = boxMesh(r, [0, 0, 0], [mm(4), mm(4), mm(3)]);
  doc.objects().add(mesh, on(0, 'Mesh box'));

  // A Brep box without render meshes: expected to come in as edges only.
  const brep = r.Brep.createFromBox(new r.Box(new r.BoundingBox([mm(6), 0, 0], [mm(8), mm(2), mm(2)])));
  doc.objects().add(brep, on(0, 'Brep box'));

  const poly = new r.Polyline(3);
  poly.add(0, 0, 0);
  poly.add(mm(2), mm(2), 0);
  poly.add(mm(4), 0, 0);
  doc.objects().add(poly.toPolylineCurve(), on(3, 'Polyline'));
  doc.objects().addLine([0, 0, 0], [mm(5), mm(5), 0], on(3, 'Line'));
  doc.objects().addLine([0, mm(4), mm(1)], [mm(1), mm(4), mm(1)], on(4, 'No print line'));
  doc.objects().addCircle(new r.Circle([0, 0, 0], mm(2)), on(3, 'Circle'));
  doc.objects().add(mesh, on(2, 'Hidden mesh'));

  const material = new r.Material();
  material.diffuseColor = { r: 12, g: 34, b: 56, a: 255 };
  doc.materials().add(material);
  const materialLine = on(3, 'Material colour');
  materialLine.colorSource = r.ObjectColorSource.ColorFromMaterial;
  materialLine.materialSource = r.ObjectMaterialSource.MaterialFromObject;
  materialLine.materialIndex = 0;
  doc.objects().addLine([0, 0, 0], [mm(1), 0, 0], materialLine);

  const member = on(1, 'Block member');
  member.colorSource = r.ObjectColorSource.ColorFromParent;
  const definitions = doc.instanceDefinitions();
  const index = definitions.add('Colour block', '', '', '', [0, 0, 0],
    [new r.LineCurve([0, 0, 0], [mm(1), 0, 0])], [member]);
  const instance = on(0, 'Block instance');
  instance.colorSource = r.ObjectColorSource.ColorFromObject;
  instance.objectColor = { r: 85, g: 102, b: 119, a: 255 };
  doc.objects().add(new r.InstanceReference(definitions.findIndex(index).id, r.Transform.translationXYZ(0, mm(2), 0)), instance);
  doc.objects().add(new r.InstanceReference(definitions.findIndex(index).id, r.Transform.translationXYZ(0, mm(3), 0)),
    on(0, 'Layer-coloured instance'));

  return { r, bytes: doc.toByteArray() };
}

// A revised, lower building with the same physical datum, different file units and a renamed layer.
function makeRhinoRevision(r, originalBytes) {
  const original = r.File3dm.fromByteArray(originalBytes);
  const doc = new r.File3dm();
  doc.settings().modelUnitSystem = r.UnitSystem.Meters;
  const oldWalls = original.layers().get(0);
  // Add the new layer that takes the old name first to exercise ID matching before path matching.
  const newLayer = doc.layers().addLayer('Walls', { r: 70, g: 120, b: 55, a: 255 });
  const envelope = new r.Layer();
  envelope.name = 'Envelope';
  envelope.id = oldWalls.id;
  envelope.color = { r: 220, g: 110, b: 22, a: 255 };
  envelope.plotWeight = 0.42;
  const envelopeIndex = doc.layers().add(envelope);
  const mesh = boxMesh(r, [0, 0, 0], [5, 6, 1.5]);
  const attributes = new r.ObjectAttributes();
  attributes.layerIndex = envelopeIndex;
  attributes.name = 'Revised mesh';
  doc.objects().add(mesh, attributes);
  attributes.layerIndex = newLayer;
  attributes.name = 'New line';
  doc.objects().addLine([-3, 0, -1], [-1, 0, -1], attributes);
  const bytes = doc.toByteArray();
  for (const item of [attributes, mesh, envelope, oldWalls, doc, original]) item.delete();
  return bytes;
}

async function makeBenchmarkFixture() {
  const r = await rhino3dm();
  const doc = new r.File3dm();
  doc.settings().modelUnitSystem = r.UnitSystem.Meters;
  const layer = doc.layers().addLayer('Structure', { r: 80, g: 110, b: 120, a: 255 });
  const attributes = new r.ObjectAttributes();
  attributes.layerIndex = layer;
  const addBox = (min, max) => {
    const mesh = boxMesh(r, min, max);
    doc.objects().add(mesh, attributes);
    mesh.delete();
  };
  for (let floor = 0; floor < 16; floor++) {
    const elevation = floor * 3.5;
    addBox([0, 0, elevation], [61, 45, elevation + 0.25]);
    for (let x = 0; x < 15; x++) for (let y = 0; y < 11; y++) {
      const left = x * 4, front = y * 4;
      addBox([left, front, elevation], [left + 0.4, front + 0.4, elevation + 3.5]);
      addBox([left, front + 2, elevation + 0.25], [left + 2, front + 2.18, elevation + 3.1]);
    }
  }
  const bytes = doc.toByteArray();
  attributes.delete();
  doc.delete();
  return bytes;
}

async function makeGlazingFixture() {
  const r = await rhino3dm();
  const doc = new r.File3dm();
  doc.settings().modelUnitSystem = r.UnitSystem.Meters;
  const material = new r.Material();
  doc.materials().add(material);
  material.transparency = 0.8;
  doc.materials().add(material);
  material.transparency = 0;
  material.toPhysicallyBased();
  const pbr = material.physicallyBased();
  pbr.opacity = 0.2;
  doc.materials().add(material);
  const layer = new r.Layer();
  layer.name = 'Envelope';
  const envelope = doc.layers().add(layer);
  layer.name = 'Secondary facade';
  layer.renderMaterialIndex = 2;
  const facade = doc.layers().add(layer);
  layer.name = 'Glazing frames';
  layer.renderMaterialIndex = -1;
  const frames = doc.layers().add(layer);
  const attributes = new r.ObjectAttributes();
  const add = (number, index, min, max) => {
    attributes.layerIndex = number;
    attributes.materialIndex = index;
    attributes.materialSource = index < 0 ? r.ObjectMaterialSource.MaterialFromLayer : r.ObjectMaterialSource.MaterialFromObject;
    const mesh = boxMesh(r, min, max);
    doc.objects().add(mesh, attributes);
    mesh.delete();
  };
  add(envelope, 1, [0, 0, 2], [6, 6, 2.1]);
  add(envelope, 0, [2, 2, 0], [4, 4, 1]);
  add(facade, -1, [7, 0, 2], [8, 2, 2.1]);
  add(frames, -1, [9, 0, 2], [10, 2, 2.1]);
  const bytes = doc.toByteArray();
  for (const item of [attributes, layer, pbr, material, doc]) item.delete();
  return bytes;
}

module.exports = { makeFixture, makeRhinoRevision, makeBenchmarkFixture, makeGlazingFixture };
