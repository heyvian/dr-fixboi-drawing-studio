import { createServer } from 'node:http';
import { Readable } from 'node:stream';
import { pathToFileURL } from 'node:url';
import worker, { FeedbackReports } from '../feedback/worker.mjs';

export const REPOSITORY = 'heyvian/dr-fixboi-drawing-studio';
export const WEB_ORIGIN = 'http://127.0.0.1:3419';
export const PLACEHOLDER_PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/6XfmG8AAAAASUVORK5CYII=', 'base64');

export function createFeedbackFixture(origin = 'http://127.0.0.1:3418') {
  const objects = new Map(), sessions = new Map(), issues = [];
  let nextIssue = 1, failIssueResponse = false;
  const env = {
    GITHUB_REPOSITORY: REPOSITORY,
    ALLOWED_ORIGINS: WEB_ORIGIN + ',studio://app',
    FEEDBACK_PUBLIC_ORIGIN: origin,
    GITHUB_DEVICE_CLIENT_ID: 'fixture-client',
    GITHUB_ISSUES_TOKEN: 'fixture-write-token',
    FEEDBACK_SESSION_SECRET: 'fixture-key-used-only-in-feedback-tests',
    SIGN_IN_LIMIT: { limit: async () => ({ success: true }) },
    SCREENSHOTS: {
      async put(key, body, { httpMetadata }) { objects.set(key, { body, httpMetadata }); },
      async get(key) { return objects.get(key) ?? null; }
    },
    REPORTS: {
      idFromName(name) { return name; },
      get(id) {
        if (!sessions.has(id)) {
          const data = new Map();
          const storage = {
            async get(key) { return data.get(key); },
            async put(key, value) { data.set(key, value); },
            async transaction(callback) { return callback(storage); }
          };
          sessions.set(id, new FeedbackReports({ storage }, env));
        }
        return { fetch: (url, init) => sessions.get(id).fetch(new Request(url, init)) };
      }
    }
  };
  const upstream = globalThis.fetch;
  globalThis.fetch = async (input, options) => {
    const url = new URL(typeof input === 'string' ? input : input.url);
    if (url.href === 'https://github.com/login/device/code') {
      return Response.json({ device_code: 'fixture-authorization', user_code: 'DEMO-CODE', expires_in: 90, interval: 5 });
    }
    if (url.href === 'https://github.com/login/oauth/access_token') {
      return Response.json({ access_token: 'fixture-reporter-token' });
    }
    if (url.href === 'https://api.github.com/user') {
      return Response.json({ id: 542, login: 'fixture-reporter' });
    }
    if (url.origin === 'https://api.github.com' && url.pathname === '/repos/' + REPOSITORY + '/issues') {
      if (options?.method !== 'POST') return Response.json(issues);
      if (options.headers.Authorization !== 'Bearer fixture-write-token') return new Response(null, { status: 403 });
      const issue = { ...JSON.parse(options.body), number: nextIssue++ };
      issues.push(issue);
      if (failIssueResponse) {
        failIssueResponse = false;
        throw Error('Connection dropped after GitHub accepted the issue.');
      }
      return Response.json(issue, { status: 201 });
    }
    throw Error('Unexpected request to ' + url.origin + url.pathname);
  };
  return {
    issues, objects,
    dropNextIssueResponse() { failIssueResponse = true; },
    async fetch(path, options = {}) { return worker.fetch(new Request(origin + path, options), env); },
    restore() { globalThis.fetch = upstream; }
  };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const port = Number(process.env.FEEDBACK_TEST_PORT || 3418);
  const origin = 'http://127.0.0.1:' + port;
  const fixture = createFeedbackFixture(origin);
  createServer(async (request, response) => {
    try {
      const init = { method: request.method, headers: request.headers };
      if (request.method === 'POST') Object.assign(init, { body: Readable.toWeb(request), duplex: 'half' });
      const result = await fixture.fetch(request.url, init);
      response.writeHead(result.status, Object.fromEntries(result.headers));
      if (result.body) Readable.fromWeb(result.body).pipe(response);
      else response.end();
    } catch {
      response.writeHead(500).end();
    }
  }).listen(port, '127.0.0.1', () => console.log(origin));
}
