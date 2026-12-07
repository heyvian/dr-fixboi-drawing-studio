import policy from '../src/js/feedback-policy.js';

const HOUR = 60 * 60 * 1000;
const AUTH_LIFETIME = 30 * 60 * 1000;
const ISSUE_MARK = (account, id) => '<!-- drawing-studio-feedback:' + account + ':' + id + ' -->';
const ID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i;
const LOGIN = /^[a-z0-9][a-z0-9-]{0,38}$/i;
const SCREENSHOT = /^\/feedback\/screenshots\/([1-9][0-9]{0,18})\/([a-f0-9-]{36})\/([1-4])$/i;
const ROUTES = new Set(['/feedback/auth/start', '/feedback/auth/poll', '/feedback/reports']);
const TYPES = new Set(['image/png', 'image/jpeg', 'image/webp']);

class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const reply = (body, status = 200, headers = {}) => Response.json(body, {
  status, headers: { 'Cache-Control': 'no-store', ...headers }
});
const bytes = new TextEncoder();
const base64url = (value) => btoa(String.fromCharCode(...value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const unbase64url = (value) => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), (char) => char.charCodeAt(0));

function signingKey(env) {
  if (typeof env.FEEDBACK_SESSION_SECRET !== 'string' || env.FEEDBACK_SESSION_SECRET.length < 32)
    throw new RequestError(503, 'GitHub sign-in is unavailable.');
  return crypto.subtle.importKey('raw', bytes.encode(env.FEEDBACK_SESSION_SECRET), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
}

async function sign(env, data) {
  const payload = base64url(bytes.encode(JSON.stringify(data)));
  const signature = await crypto.subtle.sign('HMAC', await signingKey(env), bytes.encode(payload));
  return payload + '.' + base64url(new Uint8Array(signature));
}

async function verify(env, token, kind) {
  if (typeof token !== 'string' || token.length > 2048 || !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(token)) return null;
  const [payload, signature] = token.split('.');
  try {
    if (!await crypto.subtle.verify('HMAC', await signingKey(env), unbase64url(signature), bytes.encode(payload))) return null;
    const data = JSON.parse(new TextDecoder().decode(unbase64url(payload)));
    return data.kind === kind && data.expires > Date.now() ? data : null;
  } catch (error) {
    if (error instanceof RequestError) throw error;
    return null;
  }
}

async function boundedJson(request, limit) {
  if (!request.headers.get('Content-Type')?.toLowerCase().startsWith('application/json'))
    throw new RequestError(415, 'Expected JSON.');
  if (!request.body || Number(request.headers.get('Content-Length')) > limit)
    throw new RequestError(413, 'The report exceeds the upload limit.');
  let size = 0, value = '';
  const decoder = new TextDecoder();
  for await (const chunk of request.body) {
    size += chunk.byteLength;
    if (size > limit) throw new RequestError(413, 'The report exceeds the upload limit.');
    value += decoder.decode(chunk, { stream: true });
  }
  try {
    return JSON.parse(value + decoder.decode());
  } catch {
    throw new RequestError(400, 'Invalid JSON.');
  }
}

async function devicePost(path, fields) {
  const response = await fetch('https://github.com/login/' + path, {
    method: 'POST',
    headers: { Accept: 'application/json' },
    body: new URLSearchParams(fields)
  });
  if (![200, 400, 401, 403].includes(response.status)) throw new RequestError(502, 'GitHub sign-in is temporarily unavailable.');
  return response.json();
}

async function startSignIn(request, env) {
  if (!env.GITHUB_DEVICE_CLIENT_ID) throw new RequestError(503, 'GitHub sign-in is not configured.');
  await signingKey(env);
  const key = request.headers.get('CF-Connecting-IP') ?? 'unknown';
  if (!(await env.SIGN_IN_LIMIT.limit({ key })).success) throw new RequestError(429, 'Too many sign-in attempts. Try again in a minute.');
  const device = await devicePost('device/code', { client_id: env.GITHUB_DEVICE_CLIENT_ID, scope: 'read:user' });
  if (!device.device_code || !device.user_code || !Number.isFinite(device.expires_in))
    throw new RequestError(502, 'GitHub could not start sign-in.');
  const expires = Date.now() + device.expires_in * 1000;
  return reply({
    code: device.user_code,
    challenge: await sign(env, { kind: 'device', code: device.device_code, expires }),
    interval: Math.max(5, device.interval || 5),
    expires
  });
}

async function pollSignIn(request, env) {
  const payload = await boundedJson(request, 4096);
  const state = await verify(env, payload?.challenge, 'device');
  if (!state) throw new RequestError(401, 'This GitHub code expired. Start sign-in again.');
  const result = await devicePost('oauth/access_token', {
    client_id: env.GITHUB_DEVICE_CLIENT_ID, device_code: state.code,
    grant_type: 'urn:ietf:params:oauth:grant-type:device_code'
  });
  if (result.error === 'authorization_pending' || result.error === 'slow_down')
    return reply({ waiting: true, interval: Number(result.interval) || (result.error === 'slow_down' ? 10 : 5) });
  if (!result.access_token) throw new RequestError(401, 'GitHub sign-in did not complete. Start sign-in again.');
  const response = await fetch('https://api.github.com/user', { headers: githubHeaders(result.access_token), redirect: 'error' });
  if (!response.ok) throw new RequestError(502, 'GitHub could not confirm the account.');
  const { id, login } = await response.json();
  if (!Number.isSafeInteger(id) || id < 1 || typeof login !== 'string' || !LOGIN.test(login))
    throw new RequestError(502, 'GitHub returned an invalid account.');
  const expires = Date.now() + AUTH_LIFETIME;
  return reply({ login, expires, session: await sign(env, { kind: 'session', id, login, expires }) });
}

function githubHeaders(token) {
  return {
    Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'drawing-studio-feedback'
  };
}

function github(env, path, options = {}) {
  if (!env.GITHUB_ISSUES_TOKEN || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(env.GITHUB_REPOSITORY ?? ''))
    throw new RequestError(503, 'Issue submission is not configured.');
  return fetch('https://api.github.com/repos/' + env.GITHUB_REPOSITORY + path, {
    ...options, headers: { ...githubHeaders(env.GITHUB_ISSUES_TOKEN), ...options.headers }, redirect: 'error'
  });
}

function field(value, limit, label, required = false) {
  if (typeof value !== 'string' || value.length > limit || (required && !value.trim()))
    throw new RequestError(400, 'Check the ' + label + ' field.');
  return value.trim();
}

function diagnostics(value) {
  value = value && typeof value === 'object' ? value : {};
  const allowed = (key, pattern) => typeof value[key] === 'string' && pattern.test(value[key]) ? value[key] : 'Unknown';
  return {
    version: allowed('version', /^V?\d+\.\d+\.\d+(?:[-+][a-z0-9.-]{1,20})?$/i),
    platform: allowed('platform', /^(Windows|macOS|Linux|Web|Android|iOS|ChromeOS)$/),
    runtime: allowed('runtime', /^(Qt WebEngine|Chromium|Edge|Chrome|Safari|Firefox|Other)(?: \d{1,4})?$/),
    model: allowed('model', /^(None|Sample|3DM|OBJ|IFC|GLTF|GLB)$/),
    view: allowed('view', /^(Home|3D Model|Drawing Sheet)$/),
    viewport: allowed('viewport', /^\d{1,5} × \d{1,5}$/),
    errors: Array.isArray(value.errors)
      ? [...new Set(value.errors)].filter((item) => policy.operations.includes(item)).slice(0, policy.operations.length) : []
  };
}

function imageBytes(image) {
  if (!image || !TYPES.has(image.type) || typeof image.data !== 'string' ||
      !image.data.length || image.data.length > Math.ceil(policy.maxImageBytes / 3) * 4 ||
      !/^[A-Za-z0-9+/]+={0,2}$/.test(image.data))
    throw new RequestError(400, 'Screenshots must be PNG, JPEG, or WebP images up to 2 MB each.');
  let data;
  try {
    if (typeof Uint8Array.fromBase64 === 'function') data = Uint8Array.fromBase64(image.data);
    else {
      const decoded = atob(image.data);
      data = new Uint8Array(decoded.length);
      for (let i = 0; i < decoded.length; i++) data[i] = decoded.charCodeAt(i);
    }
  } catch {
    throw new RequestError(400, 'A screenshot could not be read.');
  }
  const ascii = (start, end) => String.fromCharCode(...data.subarray(start, end));
  const signature = image.type === 'image/png' ? data[0] === 137 && ascii(1, 8) === 'PNG\r\n\x1a\n'
    : image.type === 'image/jpeg' ? data[0] === 255 && data[1] === 216 && data[2] === 255
    : ascii(0, 4) === 'RIFF' && ascii(8, 12) === 'WEBP';
  if (!signature || data.length > policy.maxImageBytes) throw new RequestError(400, 'A screenshot has an invalid type or size.');
  return data;
}

function validateReport(report) {
  if (!report || typeof report.id !== 'string' || !ID.test(report.id) || !Object.hasOwn(policy.kinds, report.kind) ||
      !Object.hasOwn(policy.scopes, report.scope) || !Array.isArray(report.screenshots) ||
      report.screenshots.length > policy.maxScreenshots)
    throw new RequestError(400, 'Check the report type, scope, and attachments.');
  return {
    id: report.id.toLowerCase(), kind: report.kind, scope: report.scope,
    title: field(report.title, policy.maxTitle, 'title', true).replace(/\s+/g, ' '),
    description: field(report.description, policy.maxDescription, 'description', true),
    steps: report.kind === 'bug' ? field(report.steps ?? '', policy.maxSteps, 'steps to reproduce') : '',
    expected: report.kind === 'bug' ? field(report.expected ?? '', policy.maxSteps, 'expected result') : '',
    diagnostics: report.kind === 'bug' ? diagnostics(report.diagnostics) : null,
    screenshots: report.screenshots.map((image) => ({ type: image?.type, data: image?.data }))
  };
}

function issueBody(report, user, origin) {
  // Quote reporter text as data so mentions, headings, and HTML cannot masquerade as report metadata.
  const quote = (value) => value.replace(/\r\n?/g, '\n').split('\n').map((line) => '    ' + line).join('\n');
  const sections = [ISSUE_MARK(user.id, report.id),
    'Submitted from Drawing Studio by [' + user.login + '](https://github.com/' + user.login + ').',
    '## Description\n\n' + quote(report.description)];
  if (report.steps) sections.push('## Steps to reproduce\n\n' + quote(report.steps));
  if (report.expected) sections.push('## Expected result\n\n' + quote(report.expected));
  if (report.diagnostics) {
    const { version, platform, runtime, view, model, viewport, errors } = report.diagnostics;
    sections.push('## Diagnostics\n\n' + [
      '- Drawing Studio: ' + version, '- Platform: ' + platform, '- Runtime: ' + runtime,
      '- Workspace: ' + view, '- Model format: ' + model, '- Viewport: ' + viewport,
      '- Recent failed operations: ' + (errors.join(', ') || 'None recorded')
    ].join('\n'));
  }
  sections.push('## Rough Codex estimate\n\n**' + policy.scopes[report.scope] +
    '** based on the selected scope. Actual token use varies.');
  if (report.screenshots.length) sections.push('## Screenshots\n\n' + report.screenshots.map((_, index) =>
    '![Screenshot ' + (index + 1) + '](' + origin + '/feedback/screenshots/' + user.id + '/' + report.id + '/' + (index + 1) + ')').join('\n\n'));
  return sections.join('\n\n');
}

export class FeedbackReports {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.active = new Set();
  }

  async fetch(request) {
    const { report, user, origin } = await request.json();
    if (this.active.has(report.id)) return reply({ error: 'This report is already being sent.' }, 409);
    this.active.add(report.id);
    try {
      return await this.submit(report, user, origin);
    } catch (error) {
      return reply({ error: error instanceof RequestError ? error.message : 'Feedback could not reach GitHub. Try again.' }, error.status || 502);
    } finally {
      this.active.delete(report.id);
    }
  }

  async submit(report, user, origin) {
    const storage = this.state.storage;
    const key = 'report:' + report.id;
    const record = await storage.transaction(async (transaction) => {
      const existing = await transaction.get(key);
      if (existing) return existing;
      const recent = (await transaction.get('recent') ?? []).filter((time) => time > Date.now() - HOUR);
      if (recent.length >= 12) throw new RequestError(429, 'Too many reports from this account. Try again later.');
      const queued = { state: 'queued' };
      await transaction.put('recent', [...recent, Date.now()]);
      await transaction.put(key, queued);
      return queued;
    });
    if (record.state === 'sent') return reply({ url: record.url, number: record.number });
    if (record.state === 'posting') {
      // A dropped response does not prove the issue was never created. Check the exact receipt marker.
      const since = new Date(record.time - 60_000).toISOString();
      const lookup = await github(this.env, '/issues?state=all&sort=created&direction=desc&per_page=100&since=' + encodeURIComponent(since));
      if (lookup.ok) {
        const found = (await lookup.json()).find((issue) => !issue.pull_request && issue.body?.includes(ISSUE_MARK(user.id, report.id)));
        if (found) return this.finish(key, found);
      }
      throw new RequestError(409, 'GitHub has not confirmed this report yet. Retry to check the same submission.');
    }
    const images = report.screenshots.map(imageBytes);
    for (const [index, image] of images.entries()) {
      await this.env.SCREENSHOTS.put(user.id + '/' + report.id + '/' + (index + 1), image,
        { httpMetadata: { contentType: report.screenshots[index].type } });
    }
    await storage.put(key, { state: 'posting', time: Date.now() });
    const response = await github(this.env, '/issues', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: report.title, body: issueBody(report, user, origin), labels: [policy.kinds[report.kind]] })
    });
    if (!response.ok) {
      if (response.status < 500) await storage.put(key, { state: 'queued' });
      throw new RequestError(502, 'GitHub could not accept the report. Try again later.');
    }
    return this.finish(key, await response.json());
  }

  async finish(key, issue) {
    const number = issue.number;
    if (!Number.isSafeInteger(number) || number < 1) throw new RequestError(502, 'GitHub did not return an issue number.');
    const url = 'https://github.com/' + this.env.GITHUB_REPOSITORY + '/issues/' + number;
    await this.state.storage.put(key, { state: 'sent', url, number });
    return reply({ url, number }, 201);
  }
}

async function reportRoute(request, env, url) {
  const authorization = request.headers.get('Authorization') ?? '';
  const user = await verify(env, authorization.slice(7), 'session');
  if (!authorization.startsWith('Bearer ') || !user) throw new RequestError(401, 'Sign in with GitHub to send feedback.');
  const max = policy.maxScreenshots * Math.ceil(policy.maxImageBytes / 3) * 4 + 60_000;
  const report = validateReport(await boundedJson(request, max));
  return env.REPORTS.get(env.REPORTS.idFromName(String(user.id))).fetch('https://reports.internal/submit', {
    method: 'POST', body: JSON.stringify({ report, user, origin: new URL(env.FEEDBACK_PUBLIC_ORIGIN || url.origin).origin })
  });
}

async function screenshotRoute(match, env) {
  if (!ID.test(match[2])) return reply({ error: 'Not found.' }, 404);
  const screenshot = await env.SCREENSHOTS.get(match[1] + '/' + match[2] + '/' + match[3]);
  const type = screenshot?.httpMetadata?.contentType;
  if (!screenshot || !TYPES.has(type)) return reply({ error: 'Not found.' }, 404);
  return new Response(screenshot.body, { headers: {
    'Content-Type': type, 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'public, max-age=86400'
  } });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const picture = SCREENSHOT.exec(url.pathname);
    if (picture && request.method === 'GET') return screenshotRoute(picture, env);
    if (!ROUTES.has(url.pathname)) return reply({ error: 'Not found.' }, 404);
    const origin = request.headers.get('Origin');
    if (!origin || !(env.ALLOWED_ORIGINS ?? '').split(',').map((item) => item.trim()).includes(origin))
      return reply({ error: 'This origin is not configured.' }, 403);
    const cors = {
      'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Methods': 'POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Authorization, Content-Type', Vary: 'Origin'
    };
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
    if (request.method !== 'POST') return reply({ error: 'Method not allowed.' }, 405, cors);
    try {
      const response = await (
        url.pathname === '/feedback/auth/start' ? startSignIn(request, env)
          : url.pathname === '/feedback/auth/poll' ? pollSignIn(request, env)
          : reportRoute(request, env, url)
      );
      const output = new Response(response.body, response);
      for (const [header, value] of Object.entries(cors)) output.headers.set(header, value);
      return output;
    } catch (error) {
      return reply({ error: error instanceof RequestError ? error.message : 'Feedback is temporarily unavailable.' }, error.status || 502, cors);
    }
  }
};
