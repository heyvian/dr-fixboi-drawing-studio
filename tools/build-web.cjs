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

async function build() {
  await mkdir(path.join(site, 'tools'), { recursive: true });
  await Promise.all([
    ...['site.webmanifest', 'src', 'tools/Poly-Nation-SVG-to-Layers.jsx'].map((name) =>
      cp(path.join(root, name), path.join(site, name), { recursive: true })),
    copyPackageFiles('rhino3dm', ['rhino3dm.module.min.js', 'rhino3dm.wasm', 'README.md']),
    copyPackageFiles('web-ifc', ['web-ifc-api.js', 'web-ifc.wasm', 'LICENSE.md']),
    copyPackageFiles('@gltf-transform/core', ['LICENSE.md'], 'gltf'),
    esbuild.build({
      stdin: { contents: "export { WebIO } from '@gltf-transform/core';", resolveDir: root },
      target: 'es2022', bundle: true, platform: 'browser', format: 'esm', minify: true, external: ['node:*'],
      outfile: path.join(vendor, 'gltf', 'reader.js'), legalComments: 'linked'
    }),
    buildRaster()
  ]);
  const html = await readFile(path.join(root, 'index.html'), 'utf8');
  await writeFile(path.join(site, 'index.html'), html.replace(
    '    <script src="src/js/drawing-raster.js"></script>',
    '    <script src="vendor/drawing-raster.js"></script>\n    <script src="src/js/drawing-raster.js"></script>'
  ));
}

build().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
