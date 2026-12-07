// IFC and glTF readers feed the same metre-based ModelBuilder as Rhino and OBJ.
const EXCHANGE_METRES = ['Metres', 1];
const readerModule = (local, standalone) => import(location.protocol === 'file:'
  ? standalone : new URL(local, document.baseURI).href);

function exchangePoint(matrix, [x, y, z], scale) {
  // Both readers return Y-up transforms. Rotate into the builder's right-handed Z-up frame.
  return [
    (matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12]) * scale,
    -(matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14]) * scale,
    (matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13]) * scale
  ];
}

function exchangeMirrored(m) {
  return dot([m[0], m[1], m[2]], cross([m[4], m[5], m[6]], [m[8], m[9], m[10]])) < 0;
}

function exchangeTriangle(builder, object, vertices, a, b, c, mirrored) {
  if (a === b || b === c || c === a) return;
  if (!vertices[a] || !vertices[b] || !vertices[c]) throw Error('A mesh contains an out-of-range vertex index.');
  builder.tri(object, vertices[a], vertices[mirrored ? c : b], vertices[mirrored ? b : c]);
}

function finishExchangeModel(builder, units) {
  if (builder.triangleCount >= IMPORT_TRIANGLE_WARNING) builder.warn('This model has many triangles. Hide unneeded layers to speed up drawings.');
  return registerComponents(builder.finish(units));
}

const IFC_CDN = 'https://cdn.jsdelivr.net/npm/web-ifc@0.0.81/';
let ifcReaderPromise;
function loadIfc() {
  ifcReaderPromise ??= (async () => {
    const library = await readerModule('vendor/web-ifc/web-ifc-api.js', IFC_CDN + 'web-ifc-api.js');
    const api = new library.IfcAPI();
    const base = location.protocol === 'file:' ? IFC_CDN : new URL('vendor/web-ifc/', document.baseURI).href;
    await api.Init((name) => new URL(name, base).href, true);
    return { api, library };
  })().catch((error) => {
    ifcReaderPromise = null;
    throw error;
  });
  return ifcReaderPromise;
}

function importIfc({ api, library }, bytes, name, unitChoice = 'auto') {
  const units = resolveModelUnits(unitChoice, EXCHANGE_METRES),
    builder = new ModelBuilder(name),
    model = api.OpenModel(bytes, { COORDINATE_TO_ORIGIN: true, EXPORT_POLYLINES: true });
  if (model < 0) throw Error('The IFC file could not be read.');
  try {
    api.StreamAllMeshes(model, (mesh) => {
      const category = api.GetNameFromTypeCode(api.GetLineType(model, mesh.expressID)) || 'IFC';
      for (let index = 0; index < mesh.geometries.size(); index++) {
        const placed = mesh.geometries.get(index);
        if (placed.geomType === library.GEOM_POINTS) continue;
        const glazing = placed.hasColor && placed.color.w < 0.95;
        const label = category + (glazing ? ' · glazing' : '');
        const color = [placed.color.x, placed.color.y, placed.color.z];
        const layer = builder.layer(label, color);
        const object = builder.object(layer, category + ' #' + mesh.expressID, placed.hasColor ? color : undefined,
          undefined, placed.hasColor ? glazing : undefined);
        const geometry = api.GetGeometry(model, placed.geometryExpressID);
        try {
          const data = api.GetVertexArray(geometry.GetVertexData(), geometry.GetVertexDataSize());
          const indices = api.GetIndexArray(geometry.GetIndexData(), geometry.GetIndexDataSize());
          const matrix = placed.flatTransformation;
          const mirrored = exchangeMirrored(matrix);
          const vertices = [];
          for (let offset = 0; offset < data.length; offset += 6)
            vertices.push(exchangePoint(matrix, data.subarray(offset, offset + 3), units.metresPerUnit));
          if (placed.geomType === library.GEOM_LINE_STRIP) {
            const line = indices.length ? Array.from(indices, (value) => vertices[value]) : vertices;
            for (let point = 1; point < line.length; point++)
              if (line[point - 1] && line[point]) builder.seg(object, line[point - 1], line[point]);
          } else {
            for (let face = 0; face + 2 < indices.length; face += 3)
              exchangeTriangle(builder, object, vertices, indices[face], indices[face + 1], indices[face + 2], mirrored);
          }
        } finally {
          geometry.delete();
        }
      }
    }, true);
  } finally {
    api.CloseModel(model);
  }
  return finishExchangeModel(builder, units);
}

const GLTF_CDN = 'https://cdn.jsdelivr.net/npm/@gltf-transform/core@4.5.1/+esm';
const modelDataURI = (file) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result);
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(file);
});

// Embed separately selected buffers so the original model can travel inside one .fixboi file.
async function portableGltf(file, selectedFiles) {
  const json = JSON.parse(await file.text());
  if (!Array.isArray(json.buffers)) return file;
  const resources = Array.from(selectedFiles).filter((entry) => entry !== file);
  let changed = false;
  for (const buffer of json.buffers) {
    if (typeof buffer.uri !== 'string' || /^data:/i.test(buffer.uri)) continue;
    const name = decodeURIComponent(buffer.uri).split(/[\\/]/).at(-1);
    const matches = resources.filter((entry) => entry.name === name);
    if (matches.length !== 1)
      throw Error('Select ' + file.name + ' and its buffer ' + name + ' together, or export a self-contained .glb.');
    if (matches[0].size !== buffer.byteLength) throw Error('The glTF buffer ' + name + ' has the wrong size.');
    buffer.uri = await modelDataURI(matches[0]);
    changed = true;
  }
  return changed ? new File([JSON.stringify(json)], file.name, { lastModified: file.lastModified, type: file.type }) : file;
}

async function importGltf(file, name, unitChoice = 'auto') {
  const { WebIO } = await readerModule('vendor/gltf/reader.js', GLTF_CDN);
  const io = new WebIO();
  const units = resolveModelUnits(unitChoice, EXCHANGE_METRES);
  const builder = new ModelBuilder(name);
  let source;
  if (/\.glb$/i.test(file.name)) {
    source = await io.binaryToJSON(new Uint8Array(await file.arrayBuffer()));
  } else {
    const json = JSON.parse(await file.text());
    source = { json, resources: {} };
  }
  const json = source.json;
  if (!json.asset) throw Error('The file does not contain a glTF 2.0 asset.');
  // Textures do not enter architectural drawings. Never resolve paths or fetch URLs from a model.
  if (json.textures?.length) {
    builder.warn('glTF textures are omitted. The drawing uses material base colours.');
    for (const material of json.materials ?? []) {
      delete material.pbrMetallicRoughness?.baseColorTexture;
      delete material.pbrMetallicRoughness?.metallicRoughnessTexture;
      delete material.normalTexture;
      delete material.occlusionTexture;
      delete material.emissiveTexture;
    }
  }
  delete json.images;
  delete json.textures;
  const doc = await io.readJSON(source);
  const root = doc.getRoot();
  const scenes = root.getDefaultScene() ? [root.getDefaultScene()] : root.listScenes();
  const seen = new Set();
  for (const scene of scenes) scene.traverse((node) => {
    const mesh = node.getMesh();
    if (!mesh || seen.has(node)) return;
    seen.add(node);
    if (node.getSkin()) builder.warn('Skinned glTF meshes are drawn in their undeformed pose.');
    const matrix = node.getWorldMatrix(), mirrored = exchangeMirrored(matrix);
    const label = node.getName() || mesh.getName() || 'glTF mesh';
    const name = label + ' #' + seen.size;
    for (const primitive of mesh.listPrimitives()) {
      const position = primitive.getAttribute('POSITION');
      if (!position) continue;
      if (primitive.listTargets().length) builder.warn('glTF morph targets are omitted.');
      const vertices = Array.from({ length: position.getCount() }, (_, i) =>
        exchangePoint(matrix, position.getElement(i, []), units.metresPerUnit));
      if (vertices.some((point) => !point.every(Number.isFinite))) throw Error('A glTF mesh contains invalid coordinates.');
      const indices = primitive.getIndices();
      const length = indices?.getCount() ?? vertices.length;
      const at = (i) => indices ? indices.getScalar(i) : i;
      const material = primitive.getMaterial();
      const factor = material?.getBaseColorFactor() ?? [0.55, 0.6, 0.57, 1];
      const color = factor.slice(0, 3).map((channel) => channel <= 0.0031308 ? channel * 12.92 : 1.055 * channel ** (1 / 2.4) - 0.055);
      const glazing = material?.getAlphaMode() === 'BLEND' && factor[3] < 0.95;
      const layer = builder.layer(label + (glazing ? ' · glazing' : ''), color);
      const object = builder.object(layer, name, color, undefined, material ? glazing : undefined);
      const triangle = (a, b, c) => exchangeTriangle(builder, object, vertices, at(a), at(b), at(c), mirrored);
      const line = (a, b) => {
        const start = vertices[at(a)], end = vertices[at(b)];
        if (!start || !end) throw Error('A glTF line contains an out-of-range vertex index.');
        builder.seg(object, start, end);
      };
      switch (primitive.getMode()) {
        case 1: for (let i = 1; i < length; i += 2) line(i - 1, i); break;
        case 2:
        case 3:
          for (let i = 1; i < length; i++) line(i - 1, i);
          if (primitive.getMode() === 2 && length > 2) line(length - 1, 0);
          break;
        case 4: for (let i = 2; i < length; i += 3) triangle(i - 2, i - 1, i); break;
        case 5: for (let i = 2; i < length; i++) triangle(i - 2 + (i % 2), i - 1 - (i % 2), i); break;
        case 6: for (let i = 2; i < length; i++) triangle(0, i - 1, i); break;
        default: builder.warn('glTF point primitives are omitted.');
      }
    }
  });
  return finishExchangeModel(builder, units);
}
