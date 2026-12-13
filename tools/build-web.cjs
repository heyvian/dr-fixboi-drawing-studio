const { cp, mkdir, readFile, writeFile, mkdtemp, rm } = require('node:fs/promises');
const { execFileSync } = require('node:child_process');
const os = require('node:os');
const path = require('node:path');
const esbuild = require('esbuild');

const root = path.resolve(__dirname, '..');
const site = path.join(root, '_site');
const vendor = path.join(site, 'vendor');

async function copyPackageFiles(packageName, files, destination = packageName) {
  const directory = path.join(vendor, destination);
  await mkdir(directory, { recursive: true });
  await Promise.all(files.map((file) => cp(path.join(root, 'node_modules', packageName, file), path.join(directory, file))));
}

async function buildRaster() {
  const temp = await mkdtemp(path.join(os.tmpdir(), 'drawing-studio-raster-'));
  try {
    const binary = path.join(temp, 'raster.wasm');
    execFileSync(process.execPath, [
      path.join(root, 'node_modules/assemblyscript/bin/asc.js'), path.join(root, 'engine/raster.ts'),
      '--outFile', binary, '--runtime', 'stub', '--optimize', '--noAssert'
    ], { stdio: 'inherit' });
    const code = (await readFile(binary)).toString('base64');
    await writeFile(path.join(vendor, 'drawing-raster.js'), `// Built from engine/raster.ts.
const drawingRasterKernel = new WebAssembly.Instance(new WebAssembly.Module(
  Uint8Array.from(atob('${code}'), character => character.charCodeAt(0))
)).exports;
`);
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
}

function feedbackOrigin() {
  const configured = process.env.STUDIO_FEEDBACK_URL?.trim();
  if (!configured) return '';
  const url = new URL(configured);
  const local = url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname);
  if ((!local && url.protocol !== 'https:') || url.pathname !== '/' || url.username || url.password || url.search || url.hash)
    throw Error('STUDIO_FEEDBACK_URL must be an HTTPS origin or a local development origin.');
  return url.origin;
}

async function build() {
  const feedback = feedbackOrigin();
  await Promise.all([mkdir(path.join(site, 'tools'), { recursive: true }), mkdir(vendor, { recursive: true })]);
  await Promise.all([
    ...['site.webmanifest', 'src', 'wiki', 'tools/Poly-Nation-SVG-to-Layers.jsx'].map((name) =>
      cp(path.join(root, name), path.join(site, name), { recursive: true })),
    copyPackageFiles('rhino3dm', ['rhino3dm.module.min.js', 'rhino3dm.wasm', 'README.md']),
    copyPackageFiles('web-ifc', ['web-ifc-api.js', 'web-ifc.wasm', 'LICENSE.md']),
    copyPackageFiles('@gltf-transform/core', ['LICENSE.md'], 'gltf'),
    cp(path.join(root, 'node_modules/fflate/umd/index.js'), path.join(vendor, 'fflate.js')),
    cp(path.join(root, 'node_modules/fflate/LICENSE'), path.join(vendor, 'fflate.LICENSE')),
    esbuild.build({
      stdin: { contents: "export { WebIO } from '@gltf-transform/core';", resolveDir: root },
      target: 'es2022', bundle: true, platform: 'browser', format: 'esm', minify: true, external: ['node:*'],
      outfile: path.join(vendor, 'gltf', 'reader.js'), legalComments: 'linked'
    }),
    buildRaster(),
    writeFile(path.join(site, 'feedback-config.json'), JSON.stringify({ origin: feedback }))
  ]);
  const html = await readFile(path.join(root, 'index.html'), 'utf8');
  await writeFile(path.join(site, 'index.html'), html.replace(
    '    <script src="src/js/drawing-raster.js"></script>',
    '    <script src="vendor/drawing-raster.js"></script>\n    <script src="src/js/drawing-raster.js"></script>'
  ).replace('name="studio-feedback-url" content=""', 'name="studio-feedback-url" content="' + feedback + '"'));
}

build().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
