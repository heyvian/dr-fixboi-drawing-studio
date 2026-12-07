import assert from 'node:assert/strict';
import test from 'node:test';
import { randomUUID } from 'node:crypto';
import { createFeedbackFixture, PLACEHOLDER_PNG, WEB_ORIGIN, REPOSITORY } from './feedback-fixture.mjs';

const payload = (overrides = {}) => ({
  id: randomUUID(), kind: 'bug', scope: 'focused',
  title: 'Cut hides the preview', description: 'Actual result: there is a blank preview. @someone',
  steps: 'Open a model.\nAdd a cut.', expected: 'The clipped drawing remains visible.',
  diagnostics: { version: 'V2.8.0', platform: 'Windows', runtime: 'Qt WebEngine 140', view: 'Drawing Sheet',
    model: '3DM', viewport: '1400 × 900', filename: 'my-private-model.3dm', errors: ['render drawing', 'private stack trace'] },
  screenshots: [1, 2].map(() => ({ type: 'image/png', data: PLACEHOLDER_PNG.toString('base64') })),
  ...overrides
});

test('feedback relay signs in, limits access, attaches images and recovers issue receipts', async () => {
  const app = createFeedbackFixture();
  try {
    const post = (path, body, token, origin = WEB_ORIGIN) => app.fetch(path, {
      method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json',
        ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: JSON.stringify(body)
    });
    const preflight = await app.fetch('/feedback/reports', { method: 'OPTIONS', headers: { Origin: 'studio://app' } });
    assert.equal(preflight.status, 204);
    assert.equal(preflight.headers.get('Access-Control-Allow-Origin'), 'studio://app');
    assert.equal((await post('/feedback/auth/start', {}, null, 'https://example.invalid')).status, 403);
    assert.equal((await post('/feedback/reports', payload(), null)).status, 401);
    const device = await (await post('/feedback/auth/start', {})).json();
    assert.equal(device.code, 'DEMO-CODE');
    assert.equal((await post('/feedback/auth/poll', { challenge: device.challenge + 'x' })).status, 401);
    const auth = await (await post('/feedback/auth/poll', { challenge: device.challenge })).json();
    assert.equal(auth.login, 'fixture-reporter');
    assert(auth.session);
    assert(!JSON.stringify(auth).includes('fixture-reporter-token'));

    const badImage = payload({ screenshots: [{ type: 'image/png', data: Buffer.from('<html>').toString('base64') }] });
    assert.equal((await post('/feedback/reports', badImage, auth.session)).status, 400);
    const bug = payload();
    app.dropNextIssueResponse();
    assert.equal((await post('/feedback/reports', bug, auth.session)).status, 502);
    const retry = await post('/feedback/reports', bug, auth.session);
    assert.equal(retry.status, 201);
    const issue = await retry.json();
    assert.equal(issue.url, 'https://github.com/' + REPOSITORY + '/issues/1');
    assert.equal((await (await post('/feedback/reports', bug, auth.session)).json()).number, 1);
    assert.equal(app.issues.length, 1);
    assert.deepEqual(app.issues[0].labels, ['bug']);
    assert.match(app.issues[0].body, /## Estimated scope\n\nOne specific issue/);
    assert.doesNotMatch(app.issues[0].body, /Codex estimate|tokens/);
    assert.match(app.issues[0].body, /\n    Actual result/);
    assert.match(app.issues[0].body, /Steps to reproduce/);
    assert.match(app.issues[0].body, /Recent failed operations: render drawing/);
    assert.doesNotMatch(app.issues[0].body, /private/);
    for (const index of [1, 2]) {
      const path = '/feedback/screenshots/542/' + bug.id + '/' + index;
      assert(app.issues[0].body.includes(path));
      const image = await app.fetch(path);
      assert.equal(image.headers.get('Content-Type'), 'image/png');
      assert.equal(image.headers.get('X-Content-Type-Options'), 'nosniff');
      assert.deepEqual(Buffer.from(await image.arrayBuffer()), PLACEHOLDER_PNG);
    }

    const feature = payload({ kind: 'feature', scope: 'broad', screenshots: [] });
    const created = await post('/feedback/reports', feature, auth.session);
    assert.equal(created.status, 201);
    assert.deepEqual(app.issues[1].labels, ['enhancement']);
    assert.match(app.issues[1].body, /## Estimated scope\n\nSeveral workflows/);
    assert.doesNotMatch(app.issues[1].body, /Codex estimate|tokens/);
    assert.doesNotMatch(app.issues[1].body, /## Diagnostics|## Expected result/);
  } finally {
    app.restore();
  }
});
