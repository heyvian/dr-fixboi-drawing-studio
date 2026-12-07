const { chromium } = require('playwright-core');
const { setTimeout: delay } = require('node:timers/promises');

async function openWorkspace() {
  const desktop = process.env.STUDIO_CDP;
  if (desktop) {
    let browser, failure;
    for (let count = 0; count < 60 && !browser; count++) {
      browser = await chromium.connectOverCDP(desktop, { noDefaults: true, timeout: 2000 }).catch((error) => {
        failure = error;
        return null;
      });
      if (!browser) await delay(500);
    }
    if (!browser) throw Error('The Qt workspace did not open its test endpoint.', { cause: failure });
    const context = browser.contexts()[0];
    const page = context.pages()[0] ?? await context.waitForEvent('page');
    await page.locator('#appVersion').waitFor();
    return { browser, page };
  }
  const browser = await chromium.launch(process.env.BROWSER_EXECUTABLE ? { executablePath: process.env.BROWSER_EXECUTABLE } : {});
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
  await page.goto(process.env.APP_URL ?? 'http://localhost:8080/');
  return { browser, page };
}

module.exports = { openWorkspace };
