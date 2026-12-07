const assert = require('node:assert/strict');
const path = require('node:path');
const { openWorkspace } = require('./workspace-backend.cjs');

(async () => {
  const { browser, page } = await openWorkspace();
  try {
    if (process.env.STUDIO_CDP) await page.click('#helpMenuToggle');
    else await page.click('#fileMenuToggle');
    await page.click('#openFeedback');
    const dialog = page.getByRole('dialog', { name: 'Send feedback' });
    assert(await dialog.getByText('Like the app? I like oat milk lattes.').isVisible());
    await dialog.getByText('Diagnostics included with this report').click();
    assert.match(await page.locator('#feedbackDiagnosticRows').textContent(), /Drawing StudioV2/);
    const icon = path.join(__dirname, '..', 'src/assets/share/icon-192.png');
    await page.setInputFiles('#feedbackScreenshots', [icon, icon]);
    await page.locator('#feedbackImages img').nth(1).waitFor();
    await page.getByRole('button', { name: 'Remove screenshot 2' }).click();
    await page.setInputFiles('#feedbackScreenshots', icon);
    await page.locator('#feedbackImages img').nth(1).waitFor();
    await page.fill('#feedbackSummary', 'Feedback end-to-end check');
    await page.fill('#feedbackDescription', 'The installed workspace opens this report form.');
    await page.fill('#feedbackSteps', 'Open the feedback dialog.');
    await page.fill('#feedbackExpected', 'A GitHub issue is linked after sending.');
    await page.getByRole('radio', { name: 'Feature request' }).check();
    assert(await page.locator('#feedbackDiagnostics').isHidden());
    await page.getByRole('radio', { name: 'Bug report' }).check();
    await page.selectOption('#feedbackScope', 'broad');
    assert.doesNotMatch(await dialog.innerText(), /Codex estimate|tokens/);
    await page.getByRole('button', { name: 'Connect GitHub' }).click();
    await page.getByText('DEMO-CODE').waitFor();
    await page.waitForFunction(() => !document.querySelector('#feedbackSend').disabled);
    await page.getByRole('button', { name: 'Send report' }).click();
    const submitted = page.getByRole('link', { name: 'View submitted issue' });
    await submitted.waitFor();
    assert.match(await submitted.getAttribute('href'), /^https:\/\/github\.com\/heyvian\/dr-fixboi-drawing-studio\/issues\/\d+$/);
    assert(await page.locator('#feedbackImages').isHidden());
    assert.equal(await page.inputValue('#feedbackSummary'), '');
    console.log('Connected GitHub, attached screenshots, and submitted feedback to the test relay.');
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
