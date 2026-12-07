import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { copyFile, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';

const repo = process.env.GITHUB_REPOSITORY;
const pages = new URL(process.env.PAGES_URL.replace(/\/$/, '') + '/');
const site = '_site';
const downloadDir = join(site, 'downloads');
const previewTag = /^desktop-preview-v\d+\.\d+\.\d+$/;
const rhinoTag = /^rhino-live-preview-v\d+\.\d+\.\d+$/;
const windowsFile = 'DrawingStudio-Setup-Windows-x64.exe';
const macFile = /^DrawingStudio-Setup-macOS-(?:arm64|x64)\.zip$/;
const rhinoFile = 'DrawingStudioRhinoLive.rhp';
const installerJobs = ['windows', 'macos', 'macos-round-trip', 'round-trip'];
const gh = (...args) => execFileSync('gh', args, { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 });
const api = (route) => JSON.parse(gh('api', `repos/${repo}/${route}`));
const versionOrder = new Intl.Collator('en', { numeric: true });
const compareVersions = (a, b) => versionOrder.compare(a.replace(/^.*-v/, ''), b.replace(/^.*-v/, ''));

async function sha256(file) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

async function artifact(run, artifactName, nameMatches, dir) {
  const staging = await mkdtemp(join(tmpdir(), 'studio-download-'));
  try {
    gh('run', 'download', String(run.id), '--repo', repo, '--name', artifactName, '--dir', staging);
    const files = (await readdir(staging)).filter(nameMatches);
    if (files.length !== 1) throw Error(`Expected one package in ${artifactName} for ${run.head_branch}.`);
    const [name] = files;
    const source = join(staging, name);
    const file = await stat(source);
    if (!file.isFile() || !file.size) throw Error(`Invalid ${name}.`);
    const checksum = await sha256(source);
    await copyFile(source, join(downloadDir, dir, name));
    return { name, size: file.size, sha256: checksum, browser_download_url: `downloads/${dir}/${name}` };
  } finally {
    await rm(staging, { recursive: true, force: true });
  }
}

async function previousDownloads() {
  const response = await fetch(new URL('downloads/manifest.json', pages), { signal: AbortSignal.timeout(20_000) });
  if (response.status === 404) return [];
  if (!response.ok) throw Error(`Could not read the currently published downloads (${response.status}).`);
  return await response.json();
}

async function carryForward(release) {
  await mkdir(join(downloadDir, release.tag_name), { recursive: true });
  for (const asset of release.assets) {
    const expected = `downloads/${release.tag_name}/${asset.name}`;
    if (asset.browser_download_url !== expected || !/^[a-f0-9]{64}$/.test(asset.sha256))
      throw Error('Invalid package metadata in the published manifest.');
    const response = await fetch(new URL(expected, pages), { signal: AbortSignal.timeout(180_000) });
    if (!response.ok) throw Error(`Could not preserve ${asset.name} (${response.status}).`);
    const file = join(site, expected);
    await pipeline(response.body, createWriteStream(file));
    if ((await stat(file)).size !== asset.size || await sha256(file) !== asset.sha256)
      throw Error(`The published ${asset.name} did not match its checksum.`);
  }
  return release;
}

function findSources() {
  const { workflow_runs: runs } = api('actions/workflows/desktop.yml/runs?per_page=30');
  const tags = new Map(api('git/matching-refs/tags/desktop-preview-v').map(({ ref, object }) => [ref, object]));
  let desktop, rhino;
  for (const run of runs.filter((item) => item.head_repository?.full_name === repo && previewTag.test(item.head_branch))
    .sort((a, b) => compareVersions(b.head_branch, a.head_branch))) {
    const object = tags.get(`refs/tags/${run.head_branch}`);
    if (!object) continue;
    const commit = object.type === 'tag' ? api(`git/tags/${object.sha}`).object : object;
    if (commit.type !== 'commit' || commit.sha !== run.head_sha) continue;
    const { jobs } = api(`actions/runs/${run.id}/jobs?per_page=50`);
    const passed = (name) => jobs.some((job) => job.name === name && job.conclusion === 'success');
    if (!passed('rhino-plugin') && !installerJobs.every(passed)) continue;
    const { artifacts } = api(`actions/runs/${run.id}/artifacts?per_page=30`);
    const available = (name) => artifacts.some((item) => item.name === name && !item.expired);
    if (!rhino && passed('rhino-plugin') && available('rhino-live-plugin')) rhino = run;
    if (!desktop && run.status === 'completed' && installerJobs.every(passed)
      && ['windows-installer-candidate', 'macos-installer-candidate'].every(available)) desktop = run;
    if (desktop && rhino) break;
  }
  return { desktop, rhino };
}

const { desktop, rhino } = findSources();
const existing = await previousDownloads();
const releases = [];
for (const [run, type, files] of [
  [desktop, previewTag, [['windows-installer-candidate', (name) => name === windowsFile], ['macos-installer-candidate', (name) => macFile.test(name)]]],
  [rhino, rhinoTag, [['rhino-live-plugin', (name) => name === rhinoFile]]]
]) {
  const previous = existing.find((release) => type.test(release.tag_name) && release.assets.length === files.length
    && files.every(([, accepts]) => release.assets.some((asset) => accepts(asset.name))));
  if (previous && (!run || compareVersions(previous.tag_name, run.head_branch) > 0)) {
    releases.push(await carryForward(previous));
    continue;
  }
  if (!run) continue;
  const tag = type === previewTag ? run.head_branch : run.head_branch.replace(/^desktop-preview-/, 'rhino-live-preview-');
  await mkdir(join(downloadDir, tag), { recursive: true });
  const assets = [];
  for (const [artifactName, accepts] of files) assets.push(await artifact(run, artifactName, accepts, tag));
  releases.push({ tag_name: tag, prerelease: true, assets });
}

await mkdir(downloadDir, { recursive: true });
const manifest = JSON.stringify(releases);
await writeFile(join(downloadDir, 'manifest.json'), manifest);
const html = join(site, 'index.html');
const markup = await readFile(html, 'utf8');
await writeFile(html, markup.replace('</body>', `  <script id="siteDownloads" type="application/json">${manifest}</script>\n</body>`));
