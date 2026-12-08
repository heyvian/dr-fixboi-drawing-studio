const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { makeBenchmarkFixture } = require('./fixture');
const { openWorkspace } = require('./workspace-backend.cjs');

const root = path.resolve(__dirname, '..');
const comparison = process.env.STUDIO_BENCH_REFERENCE;
const baseline = comparison || 'ab42797724b41103f0aefb8f56b73c3e201d3963';
const fallbackFiles = ['util.js', 'project-file.js', 'contrast.js', 'drawing-raster.js', 'drawing-core.js', 'drawing-render.js'];
const baselineFiles = comparison ? fallbackFiles : ['util.js', 'contrast.js', 'drawing-core.js', 'drawing-render.js'];
const baselineSources = baselineFiles.map((file) =>
  execFileSync('git', ['show', baseline + ':src/js/' + file], { cwd: root, encoding: 'utf8' })).join('\n');

async function main() {
  const sample = process.env.STUDIO_BENCH_MODEL;
  const bytes = sample ? await fs.readFile(sample) : await makeBenchmarkFixture();
  const repetitions = Number(process.env.STUDIO_BENCH_REPETITIONS || 3);
  assert(Number.isInteger(repetitions) && repetitions >= 1);
  const fallbackSources = (await Promise.all(fallbackFiles.map((file) => fs.readFile(path.join(root, 'src', 'js', file), 'utf8')))).join('\n');
  const { browser, page } = await openWorkspace();
  try {
    const report = await page.evaluate(async ({ data, repetitions, baselineSources, fallbackSources, comparison }) => {
      const library = await loadRhino();
      const model = await importRhino(library, Uint8Array.from(atob(data), (char) => char.charCodeAt(0)), 'Benchmark');
      const reference = new Function('drawingRasterKernel', baselineSources + '\nreturn {drawingGeometry, drawingPens, renderDrawing}')(
        comparison ? drawingRasterKernel : null);
      const fallback = new Function('const drawingRasterKernel = null;\n' + fallbackSources + '\nreturn renderDrawing')();
      const engines = [
        { geometry: reference.drawingGeometry, pens: reference.drawingPens, draw: reference.renderDrawing },
        { geometry: drawingGeometry, pens: drawingPens, draw: renderDrawing }
      ];
      if (typeof drawingRasterKernel !== 'object') throw Error('The compiled drawing engine is unavailable.');
      const mesh = model.assemble();
      const paper = { width: 17, height: 11 }, placement = { x: 0, y: 0, ground: false, center: true };
      const axo = { az: Math.PI / 4, el: Math.PI / 5 };
      const section = { az: Math.PI / 2, el: 0 };
      const plan = { az: Math.PI / 2, el: Math.PI / 2 };
      const tasks = [
        { name: 'Hidden-line removal', frames: [[axo, [], null]] },
        { name: 'Section cut', frames: [[section, [{ normal: [0, 0, 1], offset: 0 }], { planeIndex: 0, lens: 0, cutTreatment: 'crosshatch', hatchSpacing: 2 }]] },
        { name: 'Multi-floor drawings', frames: Array.from({ length: 4 }, (_, index) =>
          [plan, [{ normal: [0, 1, 0], offset: model.height * (index + 1) / 5 }],
            { planeIndex: 0, lens: 0, cutTreatment: 'solid' }]) }
      ];
      const versions = engines.map(({ geometry, pens, draw }) => ({
        geometry: geometry(mesh, model), pens: pens({ widths: [0.5, 0.25], silhouette: true }), draw
      }));
      const results = [];
      for (const { name, frames } of tasks) {
        const timings = versions.map(() => []);
        const signature = (sheets) => JSON.stringify(sheets.map(({ ink, texture, silhouetteInk, componentInk, section, cutFills, cutHatch, denominator }) =>
          ({ ink, texture, silhouetteInk, componentInk, section, cutFills, cutHatch, denominator })));
        let previousSignature;
        for (let trial = 0; trial <= repetitions; trial++) {
          for (const index of trial % 2 ? [1, 0] : [0, 1]) {
            const engine = versions[index];
            const start = performance.now();
            const sheets = frames.map(([camera, clips, cut]) => engine.draw(engine.geometry, camera, clips, paper,
              'auto', false, placement, 'linework', engine.pens, null, null, cut));
            const elapsed = performance.now() - start;
            if (trial) timings[index].push(elapsed);
            else {
              if (!sheets.every((sheet) => sheet.populated)) throw Error('Benchmark produced a blank sheet.');
              if (index === 0 && comparison) previousSignature = signature(sheets);
              if (index === 1) {
                const expected = frames.map(([camera, clips, cut]) => fallback(engine.geometry, camera, clips, paper,
                  'auto', false, placement, 'linework', engine.pens, null, null, cut));
                const current = signature(sheets);
                if (signature(expected) !== current) throw Error(name + ' differs from the current JavaScript fallback.');
                if (comparison && previousSignature !== current) throw Error(name + ' differs from the reference revision.');
              }
            }
          }
        }
        const median = (times) => {
          const values = times.toSorted((a, b) => a - b);
          const middle = Math.floor(values.length / 2);
          return values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
        };
        const [before, after] = timings.map(median);
        results.push({ operation: name, sheets: frames.length, baselineMs: before, compiledMs: after, speedup: before / after, timings });
      }
      return { triangles: model.triangleCount, results };
    }, { data: Buffer.from(bytes).toString('base64'), repetitions, baselineSources, fallbackSources, comparison });
    const output = {
      model: sample ? path.basename(sample) : 'Generated 16-floor structural Rhino model',
      operatingSystem: process.platform, architecture: process.arch, cpu: os.cpus()[0]?.model,
      workspace: process.env.STUDIO_CDP ? 'Qt desktop' : 'web browser', baseline, repetitions,
      ...report
    };
    if (process.env.STUDIO_BENCH_OUT) await fs.writeFile(process.env.STUDIO_BENCH_OUT, JSON.stringify(output, null, 2) + '\n');
    console.log(JSON.stringify(output, null, 2));
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
