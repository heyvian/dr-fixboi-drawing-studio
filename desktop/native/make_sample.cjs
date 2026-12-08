// Generate the same model used by the web app as native, compressed point buffers.
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const root = path.resolve(__dirname, '../..');
const source = (name) => fs.readFileSync(path.join(root, 'src/js', name), 'utf8');
const sample = new Function(
  'DRAWING_COMPONENTS', 'drawingBodyMode',
  source('util.js') + '\n' + source('model-import.js') + '\nreturn sampleModel()'
)({}, 'layer');
const { solid, glass, lines, groups } = sample.assemble();
const { name, layers, datum, defaultStoreyHeight, warnings } = sample;
const cutters = sample.clippingObjects();
const manifest = Buffer.from(JSON.stringify({ name, layers, datum, defaultStoreyHeight, warnings, groups, cutters }));
const header = Buffer.alloc(16);
[manifest.length, solid.length / 10, glass.length / 10, lines.length / 10].forEach(
  (length, index) => header.writeUInt32LE(length, index * 4)
);

function positions(buffer) {
  const result = Buffer.alloc(buffer.length / 10 * 12);
  for (let vertex = 0; vertex < buffer.length / 10; vertex++) {
    for (let axis = 0; axis < 3; axis++) result.writeFloatLE(buffer[vertex * 10 + axis], vertex * 12 + axis * 4);
  }
  return result;
}

const destination = path.resolve(process.argv[2]);
fs.mkdirSync(path.dirname(destination), { recursive: true });
fs.writeFileSync(destination, zlib.gzipSync(Buffer.concat([header, manifest, positions(solid), positions(glass), positions(lines)])));
