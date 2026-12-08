const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { makeFixture } = require('./fixture');
const { ifc, gltf, geometry, glb } = require('./exchange-fixture.cjs');
const { openWorkspace, closeWorkspace, runWorkspaceTest } = require('./workspace-backend.cjs');
const { readPsd } = require('../src/vendor/ag-psd.min.js');
const { version } = require('../package.json');

const downloads = process.env.STUDIO_TEST_DOWNLOADS;
const fixture = (name, buffer) => ({ name, buffer: Buffer.from(buffer), mimeType: 'application/octet-stream' });
const projectContents = (bytes) => {
  assert.equal(bytes.toString('ascii', 0, 8), 'FIXBOI1\n');
  const end = 12 + bytes.readUInt32LE(8);
  return { manifest: JSON.parse(bytes.toString('utf8', 12, end)), model: bytes.subarray(end) };
};

async function download(page, extension, button) {
  if (!downloads) {
    const [item] = await Promise.all([page.waitForEvent('download'), page.click(button)]);
    return fs.readFile(await item.path());
  }
  const existing = new Set(await fs.readdir(downloads));
  await page.click(button);
  for (let count = 0; count < 180; count++) {
    const content = await fs.readdir(downloads);
    const file = content.find((name) => name.endsWith(extension) && !existing.has(name));
    if (file) return fs.readFile(path.join(downloads, file));
    await delay(200);
  }
  throw Error('Did not get a ' + extension + ' download from Drawing Studio.');
}

async function openModel(page, files, text) {
  await page.setInputFiles('#fileInput', files);
  await page.waitForFunction((expected) => !document.querySelector('#drawingsPhase').inert &&
    document.querySelector('#importStatus').textContent.includes(expected), text);
}

async function saveProject(page) {
  await page.locator('#fileMenuToggle').click();
  return download(page, '.fixboi', '#saveProject');
}

async function verifyImports(page) {
  await openModel(page, fixture('millimetre-wall.ifc', ifc), '3.0 m tall');
  assert.match(await page.locator('#importStatus').textContent(), /12 triangles/);
  await openModel(page, fixture('wall.glb', glb), '2.0 m tall');
  assert.match(await page.locator('#importStatus').textContent(), /1 triangles/);
  await openModel(page, [fixture('wall.gltf', gltf), fixture('wall.bin', geometry)], '2.0 m tall');
  const saved = await saveProject(page);
  assert.match(projectContents(saved).model.toString('utf8'), /data:.*base64,/);
  await openModel(page, fixture('glTF-sidecar.fixboi', saved), '2.0 m tall');
}

async function createProject(page) {
  const { bytes } = await makeFixture();
  await openModel(page, fixture('parity.3dm', bytes), '12 triangles');
  if (await page.locator('#modeDraw').isVisible()) await page.click('#modeDraw');
  await page.click('#paperTab');
  await page.selectOption('#drawingPaper', 'a3');
  await page.fill('#drawingNumber', 'A-101');
  await page.fill('#drawingViewTitle', 'Round-trip cut');
  await page.uncheck('#drawingShowNorthArrow');
  await page.uncheck('#drawingShowScaleBar');
  await page.click('#clipMenuToggle');
  await page.click('#addDrawingPlane');
  await page.selectOption('#drawingPlaneAxis', 'horizontal');
  await page.click('#alignDrawingPlane');
  await page.click('#newView');
  await page.fill('#savedViewName', 'Round-trip section');
  await page.click('#saveView');
}

async function exportFile(page, format, { floors = false } = {}) {
  await page.click('#openSheetExport');
  await page.locator('#exportFormats [data-format="' + format + '"]').click();
  if (format === 'psd') await page.selectOption('#psdResolution', '72');
  if (floors) await page.check('#exportPrintFloors');
  const bytes = await download(page, '.' + format, '#confirmSheetExport');
  await page.locator('#sheetExport').waitFor({ state: 'hidden' });
  return bytes;
}

async function verifyOutputs(page) {
  const svg = (await exportFile(page, 'svg')).toString('utf8');
  assert.match(svg, /<path\b[^>]*stroke-width=/);
  assert.doesNotMatch(svg, /<image\b/);
  assert.match(svg, /width="420mm"|width="16\.535/);
  assert.match(svg, /aria-label="parity · Round-trip cut"/);
  assert.match(svg, /data-scale-ratio=/);
  assert.doesNotMatch(svg, /data-north-arrow|data-scale-metres/);
  const pdf = (await exportFile(page, 'pdf')).toString('latin1');
  assert.match(pdf, /^%PDF-/);
  assert.doesNotMatch(pdf, /\/Subtype\s*\/Image/);
  const psd = await exportFile(page, 'psd');
  const layers = readPsd(psd, { skipLayerImageData: true, skipCompositeImageData: true, skipThumbnail: true });
  assert(layers.children.some(({ name }) => name === 'Pen weights'));
  if (!downloads) {
    await page.evaluate(() => { window.print = () => {
      const pages = document.querySelector('#drawingPrintPages');
      window.floorPrint = {
        count: pages.childElementCount,
        titles: [...pages.children].every((sheet) => sheet.querySelector('[aria-label^="parity · Round-trip cut · "]')),
        markers: pages.querySelectorAll('[data-north-arrow], [data-scale-metres]').length
      };
      window.dispatchEvent(new Event('afterprint'));
    }; });
  }
  await page.locator('[data-sheet-view="plan"]').click();
  await page.locator('#drawingStorey').evaluate((field) => {
    field.value = '1';
    field.dispatchEvent(new Event('change', { bubbles: true }));
  });
  const floorPdf = (await exportFile(page, 'pdf', { floors: true })).toString('latin1');
  assert.equal((floorPdf.match(/\/Type\s+\/Page\b/g) || []).length, 3);
  assert.doesNotMatch(floorPdf, /\/Subtype\s*\/Image/);
  if (downloads) {
    await page.evaluate(() => window.openStudioPrint());
    await page.locator('#sheetExport[open] #exportPrintTab[aria-selected="true"]').waitFor();
  } else {
    await page.click('#openSheetExport');
    await page.locator('#exportFormats [data-format="print"]').click();
  }
  await page.getByRole('radio', { name: 'One sheet per floor (3 pages)' }).check();
  if (downloads) {
    const print = path.join(downloads, 'floor-set-print.pdf');
    await page.waitForFunction(() => typeof window.studioPrintSheet === 'function');
    await page.click('#confirmSheetExport');
    for (let count = 0; count < 180; count++) {
      const pdf = await fs.readFile(print, 'latin1').catch(() => '');
      if (pdf.includes('%%EOF')) {
        await page.waitForFunction(() => !document.body.classList.contains('printing-drawing'));
        assert.match(pdf, /^%PDF-/);
        assert.equal((pdf.match(/\/Type\s+\/Page\b/g) || []).length, 3);
        const paper = /\/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)/.exec(pdf);
        assert(paper && Math.abs(Number(paper[1]) - 420 * 72 / 25.4) < 2 &&
          Math.abs(Number(paper[2]) - 297 * 72 / 25.4) < 2, 'native floor sheets retain their A3 print size');
        return;
      }
      await delay(200);
    }
    throw Error('The native print path did not finish writing the floor set.');
  }
  await page.click('#confirmSheetExport');
  await page.waitForFunction(() => window.floorPrint);
  assert.deepEqual(await page.evaluate(() => window.floorPrint), { count: 3, titles: true, markers: 0 });
}

async function main() {
  const { browser, page } = await openWorkspace();
  try {
    assert.equal(await page.locator('h1').getAttribute('aria-label'), 'Dr. FixBoi®’s Drawing Studio');
    assert.equal(await page.locator('#appVersion').textContent(), 'V' + version);
    assert.equal(await page.locator('link[rel="icon"][type="image/svg+xml"]').count(), 1);
    assert.equal(await page.evaluate(() => typeof drawingRasterKernel), 'object');
    if (downloads) await page.locator('#helpMenuToggle').waitFor();
    await page.click('#fileMenuToggle');
    if (downloads) {
      assert(await page.locator('#openFeedback').isHidden());
      assert(await page.getByRole('button', { name: 'Quit Drawing Studio' }).isVisible());
    } else {
      assert(await page.locator('#helpMenu').isHidden());
      assert(await page.locator('#openFeedback').isVisible());
    }
    await page.locator('#fileMenuToggle').press('Escape');
    if (downloads) {
      await page.locator('#helpMenuToggle').press('Enter');
      assert(await page.getByRole('button', { name: 'Check for updates…' }).isVisible());
      await page.getByRole('button', { name: 'Send feedback…' }).click();
      await page.getByRole('dialog', { name: 'Send feedback' }).waitFor();
      await page.click('#closeFeedback');
    }
    const input = process.env.STUDIO_PROJECT_IN;
    if (input) {
      if (process.env.STUDIO_TEST_NATIVE_OPEN)
        await page.waitForFunction(() => document.querySelector('#importStatus').textContent.includes('12 triangles'));
      else
        await openModel(page, fixture('round-trip.fixboi', await fs.readFile(input)), '12 triangles');
      assert.equal(await page.inputValue('#drawingPaper'), 'a3');
      assert.match(await page.locator('#savedViews').textContent(), /Round-trip section/);
    } else {
      await verifyImports(page);
      await createProject(page);
    }
    await page.click('#paperTab');
    assert.equal(await page.inputValue('#drawingViewTitle'), 'Round-trip cut');
    assert.equal(await page.locator('#drawingShowNorthArrow').isChecked(), false);
    assert.equal(await page.locator('#drawingShowScaleBar').isChecked(), false);
    if (downloads) {
      const viewport = await page.context().newCDPSession(page);
      try {
        await viewport.send('Emulation.setDeviceMetricsOverride', { width: 640, height: 700, deviceScaleFactor: 1, mobile: false });
        await page.waitForFunction(() => innerWidth <= 700);
        await page.locator('#openSheetExport').waitFor();
        assert(await page.evaluate(() => document.querySelector('#drawingStatus').getBoundingClientRect().bottom <=
          document.querySelector('#drawingControls').getBoundingClientRect().top + 1), 'the compact inspector starts below the sheet');
        await page.locator('#clipMenuToggle').scrollIntoViewIfNeeded();
        assert(await page.locator('#clipMenuToggle').isVisible());
        await page.click('#fileMenuToggle');
        assert(await page.locator('#saveProject').isVisible());
        await page.locator('#fileMenuToggle').press('Escape');
      } finally {
        await viewport.send('Emulation.clearDeviceMetricsOverride');
        await viewport.detach();
      }
    }
    const saved = await saveProject(page);
    if (input) {
      const original = projectContents(await fs.readFile(input));
      const after = projectContents(saved);
      assert.deepEqual(after.model, original.model);
      assert.deepEqual(after.manifest.drawings, original.manifest.drawings);
    }
    if (process.env.STUDIO_PROJECT_OUT) await fs.writeFile(process.env.STUDIO_PROJECT_OUT, saved);
    await page.fill('#drawingViewTitle', 'Temporary title');
    await page.check('#drawingShowNorthArrow');
    await page.check('#drawingShowScaleBar');
    await page.locator('.saved-view-row[data-name="Round-trip section"]').click();
    await page.click('#recallView');
    assert.equal(await page.inputValue('#drawingViewTitle'), 'Round-trip cut');
    assert.equal(await page.locator('#drawingShowNorthArrow').isChecked(), false);
    assert.equal(await page.locator('#drawingShowScaleBar').isChecked(), false);
    await verifyOutputs(page);
    console.log('Drawing Studio imports, project portability, and drawing exports passed.');
  } finally {
    await closeWorkspace(browser);
  }
}

runWorkspaceTest(main());
