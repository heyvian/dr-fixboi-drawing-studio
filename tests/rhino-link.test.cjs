const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { makeFixture, makeRhinoRevision } = require('./fixture.js');
const { openWorkspace } = require('./workspace-backend.cjs');

async function prepare(filePath) {
  const { bytes } = await makeFixture();
  await fs.writeFile(filePath, bytes);
}

async function showStatus(page, text) {
  await page.waitForFunction((expected) => document.querySelector('#importStatus').textContent.includes(expected) &&
    !document.querySelector('#drawingsPhase').inert, text);
}

async function desktopSnapshot(filePath, bytes) {
  const staged = filePath + '.writing';
  await fs.writeFile(staged, bytes);
  await fs.rename(staged, filePath);
}

async function browserSnapshot(page, bytes, lastModified) {
  await page.evaluate(({ data, lastModified }) => {
    window.rhinoSnapshot = new File([Uint8Array.from(atob(data), (character) => character.charCodeAt(0))],
      'Watched.3dm', { lastModified });
  }, { data: Buffer.from(bytes).toString('base64'), lastModified });
}

async function dragLine(page, guide, dx, dy) {
  const grip = await guide.locator('circle').boundingBox();
  assert(grip, 'Plane guide has a visible handle');
  const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y + dy, { steps: 5 });
  await page.mouse.up();
}

async function editClippingPlanes(page) {
  if (await page.locator('#modeDraw').isVisible()) await page.click('#modeDraw');
  await page.click('[data-sheet-view="plan"]');
  await page.locator('#clipMenuToggle').press('Enter');
  await page.click('#addDrawingPlane');
  await page.selectOption('#drawingPlaneAxis', 'vertical');
  await page.fill('#drawingPlaneAngle', '0');
  await page.locator('#drawingPlaneAngle').press('Tab');
  await page.locator('#drawingLoading').waitFor({ state: 'hidden' });
  const vertical = page.getByRole('slider', { name: 'Move vertical clipping plane 1', exact: true });
  await vertical.waitFor();
  await dragLine(page, vertical, -30, 0);
  await page.waitForFunction(() => Number(document.querySelector('#drawingPlaneOffset').value) !== 0);
  const dragged = Number(await page.inputValue('#drawingPlaneOffset'));
  assert.notEqual(dragged, 0, 'Dragging the vertical guide in plan moves its cut offset');
  await vertical.press('Home');
  assert.equal(Number(await page.inputValue('#drawingPlaneOffset')), 0);
  await page.locator('#drawingLoading').waitFor({ state: 'hidden' });
  await page.locator('#addDrawingPlane').press('Enter');
  assert.equal(await page.inputValue('#drawingPlaneAxis'), 'horizontal', 'Plan view adds a horizontal cut');
  await page.locator('#drawingLoading').waitFor({ state: 'hidden' });
  const planes = page.locator('#drawingPlanes .drawing-plane-row');
  assert.equal(await planes.count(), 2, 'The Cut tab contains both clipping planes');
  const firstPlane = planes.first().locator('button').first();
  assert.match(await firstPlane.textContent(), /^Plane 1.*Vertical$/);
  await firstPlane.click();
  await page.locator('#drawingPlanes button[aria-pressed="true"]').filter({ hasText: /^Plane 1/ }).waitFor();
  await page.click('[data-sheet-view="aligned"]');
  await page.locator('#drawingLoading').waitFor({ state: 'hidden' });
  const horizontal = page.getByRole('slider', { name: 'Move horizontal clipping plane 2', exact: true });
  await horizontal.waitFor();
  const initial = Number(await horizontal.getAttribute('aria-valuenow'));
  await dragLine(page, horizontal, 0, -18);
  await page.waitForFunction((previous) =>
    Number(document.querySelector('[data-plane-guide="2"]')?.getAttribute('aria-valuenow')) > previous, initial);
  const offset = await horizontal.getAttribute('aria-valuenow');
  assert.equal(Number(await page.inputValue('#drawingPlaneOffset')), 0, 'Dragging a secondary cut does not change the active section plane');
  await page.click('#paperTab');
  await page.selectOption('#drawingPaper', 'a3');
  await page.locator('#drawingPlaneGuides').waitFor({ state: 'hidden' });
  return offset;
}

async function verify(filePath) {
  const { r, bytes } = await makeFixture();
  const revised = makeRhinoRevision(r, bytes);
  const { browser, page } = await openWorkspace();
  await page.evaluate(() => {
    window.studioRhinoTrace = [];
    for (const event of ['resize', 'keydown', 'pointerdown', 'click', 'focusin']) document.addEventListener(event, (event) => {
      window.studioRhinoTrace.push([event.type, event.key, event.target.id, event.target.getAttribute?.('class'), innerWidth,
        document.querySelector('#drawingsPhase').dataset.mode, document.querySelector('#clipMenu').hidden]);
      if (window.studioRhinoTrace.length > 50) window.studioRhinoTrace.shift();
    }, true);
  });
  const write = filePath
    ? (model) => desktopSnapshot(filePath, model)
    : (model) => browserSnapshot(page, model, Date.now());
  try {
    if (!filePath) {
      await browserSnapshot(page, bytes, Date.now());
      await page.evaluate(() => {
        window.showOpenFilePicker = async () => [{ name: 'Watched.3dm', getFile: async () => window.rhinoSnapshot }];
        window.dispatchEvent(new Event('studio-file-access-ready'));
      });
      await page.click('#fileMenuToggle');
      await page.click('#linkRhinoModel');
    }
    await showStatus(page, '3.0 m tall');
    const offset = await editClippingPlanes(page);
    await write(revised);
    await page.getByRole('button', { name: 'Update model', exact: true }).waitFor();
    assert.match(await page.locator('#rhinoLinkStatus').textContent(), /Rhino file updated on disk/);
    assert.match(await page.locator('#importStatus').textContent(), /3\.0 m tall/, 'A new revision waits for user acceptance');
    await page.click('#applyRhinoLink');
    await showStatus(page, 'Model updated from Watched.3dm');
    assert.match(await page.locator('#importStatus').textContent(), /2\.5 m tall/);
    assert.equal(await page.inputValue('#drawingPaper'), 'a3');
    await page.locator('#clipMenuToggle').press('Enter');
    const horizontal = page.getByRole('slider', { name: 'Move horizontal clipping plane 2', exact: true });
    await horizontal.waitFor();
    assert.equal(await horizontal.getAttribute('aria-valuenow'), offset, 'Clipping offsets survive a linked model revision');
    await page.click('#fileMenuToggle');
    await page.check('#autoRhinoLink');
    await page.keyboard.press('Escape');
    await write(bytes);
    await showStatus(page, '3.0 m tall');
    await page.locator('#rhinoLinkStatus').waitFor({ state: 'hidden' });
    await page.click('#fileMenuToggle');
    await page.click('#stopRhinoLink');
    await write(revised);
    await page.waitForTimeout(2300);
    assert.match(await page.locator('#importStatus').textContent(), /3\.0 m tall/);
    assert(await page.locator('#rhinoLinkStatus').isHidden());
    console.log('Rhino save alerts, automatic refresh, and clipping-plane dragging passed.');
  } catch (error) {
    console.error(JSON.stringify(await page.evaluate(() => ({
      viewport: [innerWidth, innerHeight, devicePixelRatio],
      active: document.activeElement.outerHTML.slice(0, 200),
      trace: window.studioRhinoTrace,
      selectors: ['#drawingsPhase', '#drawingControls', '#sheetInspector', '#clipMenu', '#drawingPlanes',
        '#drawingPlanes .drawing-plane-row', '#drawingPlanes .drawing-plane-row button', '#addDrawingPlane', '#drawingStage']
        .map((selector) => {
          const element = document.querySelector(selector), style = getComputedStyle(element);
          const { x, y, width, height } = element.getBoundingClientRect();
          return [selector, element.hidden, element.inert, style.display, style.visibility, x, y, width, height];
        })
    })), null, 2));
    throw error;
  } finally {
    await browser.close();
  }
}

const task = process.argv[2] === '--prepare'
  ? prepare(process.argv[3])
  : verify(process.env.STUDIO_RHINO_WATCH_PATH);
task.catch((error) => { console.error(error); process.exitCode = 1; });
