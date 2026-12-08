import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { copyFile, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, relative } from 'node:path';
import { pipeline } from 'node:stream/promises';

const repo = process.env.GITHUB_REPOSITORY;
const pages = new URL(process.env.PAGES_URL.replace(/\/$/, '') + '/');
const site = '_site';
const downloadDir = join(site, 'downloads');
const previewTag = /^desktop-preview-v\d+\.\d+\.\d+$/;
const desktopTag = /^desktop-(?:preview-)?v\d+\.\d+\.\d+$/;
const rhinoTag = /^rhino-live-preview-v\d+\.\d+\.\d+$/;
const windowsFile = 'DrawingStudio-Setup-Windows-x64.exe';
const macFile = /^DrawingStudio-Setup-macOS-(?:arm64|x64)\.zip$/;
const rhinoFile = 'DrawingStudioRhinoLive.rhp';
const installerJobs = ['windows', 'macos', 'macos-round-trip', 'round-trip'];
const installerArtifacts = ['windows-installer-candidate', 'macos-installer-candidate'];
const updateArtifacts = ['windows-update-repository', 'macos-update-repository'];
// These builds passed installation and the initial app checks before those checks
// had their own workflow step.
const firstRelease = { id: 47903127175, commit: 'aad39f42ba352b0365f607fe80d4ff2ba7f4fcfe' };
const gh = (...args) => execFileSync('gh', args, { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 });
const api = (route) => JSON.parse(gh('api', `repos/${repo}/${route}`));
const versionOrder = new Intl.Collator('en', { numeric: true });
const compareVersions = (a, b) => versionOrder.compare(a.replace(/^.*-v/, ''), b.replace(/^.*-v/, ''));

async function sha256(file) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

async function downloadArtifact(run, name, stage) {
  const staging = await mkdtemp(join(tmpdir(), 'studio-download-'));
  try {
    gh('run', 'download', String(run.id), '--repo', repo, '--name', name, '--dir', staging);
    return await stage(staging);
  } finally {
    await rm(staging, { recursive: true, force: true });
  }
}

async function copyPublicFile(source, publicPath) {
  const file = await stat(source);
  if (!file.isFile() || !file.size) throw Error(`Invalid ${publicPath}.`);
  const target = join(site, publicPath);
  await mkdir(dirname(target), { recursive: true });
  await copyFile(source, target);
  return { size: file.size, sha256: await sha256(target) };
}

function installerAsset(run, artifactName, nameMatches, dir) {
  return downloadArtifact(run, artifactName, async (staging) => {
    const files = (await readdir(staging)).filter(nameMatches);
    if (files.length !== 1) throw Error(`Expected one package in ${artifactName} for ${run.head_branch}.`);
    const [name] = files;
    const url = `downloads/${dir}/${name}`;
    return { name, ...await copyPublicFile(join(staging, name), url), browser_download_url: url };
  });
}

function validUpdatePath(path) {
  return /^updates\/(?:windows-x64|macos-(?:arm64|x64))\//.test(path)
    && path.split('/').every((part) => /^[A-Za-z0-9._ -]+$/.test(part) && part !== '.' && part !== '..');
}

function updateRepository(run, artifactName, platform) {
  return downloadArtifact(run, artifactName, async (staging) => {
    const entries = await readdir(staging, { recursive: true, withFileTypes: true });
    const files = [];
    for (const entry of entries) {
      if (entry.isDirectory()) continue;
      const source = join(entry.parentPath, entry.name);
      const path = `updates/${platform}/${relative(staging, source)}`;
      if (!entry.isFile() || !validUpdatePath(path)) throw Error(`Invalid update repository file ${path}.`);
      files.push({ path, ...await copyPublicFile(source, path) });
    }
    if (!files.some(({ path }) => path === `updates/${platform}/Updates.xml`)
      || !files.some(({ path }) => path.endsWith('.7z')))
      throw Error(`The ${platform} update repository is incomplete.`);
    return files;
  });
}

async function previousDownloads() {
  const response = await fetch(new URL('downloads/manifest.json', pages), { signal: AbortSignal.timeout(20_000) });
  if (response.status === 404) return [];
  if (!response.ok) throw Error(`Could not read the currently published downloads (${response.status}).`);
  return await response.json();
}

async function preserveFile(path, { size, sha256: checksum }) {
  if (!/^[a-f0-9]{64}$/.test(checksum)) throw Error(`Invalid checksum for ${path}.`);
  const response = await fetch(new URL(path, pages), { signal: AbortSignal.timeout(180_000) });
  if (!response.ok) throw Error(`Could not preserve ${path} (${response.status}).`);
  const file = join(site, path);
  await mkdir(dirname(file), { recursive: true });
  await pipeline(response.body, createWriteStream(file));
  if ((await stat(file)).size !== size || await sha256(file) !== checksum)
    throw Error(`The published ${path} did not match its checksum.`);
}

async function carryForward(release) {
  for (const asset of release.assets) {
    const expected = `downloads/${release.tag_name}/${asset.name}`;
    if (asset.browser_download_url !== expected) throw Error('Invalid package path in the published manifest.');
    await preserveFile(expected, asset);
  }
  for (const file of release.update_files ?? []) {
    if (!validUpdatePath(file.path)) throw Error('Invalid update path in the published manifest.');
    await preserveFile(file.path, file);
  }
  return release;
}

function releaseVersion(run) {
  if (run.head_branch !== 'main') return run.head_branch.slice('desktop-preview-v'.length);
  const source = api(`contents/package.json?ref=${run.head_sha}`);
  const { version } = JSON.parse(Buffer.from(source.content, 'base64').toString('utf8'));
  if (!/^\d+\.\d+\.\d+$/.test(version)) throw Error('Invalid Drawing Studio release version.');
  return version;
}

function findSources() {
  const { workflow_runs: runs } = api('actions/workflows/desktop.yml/runs?per_page=30');
  const tags = new Map(api('git/matching-refs/tags/desktop-preview-v').map(({ ref, object }) => [ref, object]));
  let desktop, rhino;
  for (const run of runs) {
    if (run.head_repository?.full_name !== repo) continue;
    const main = run.head_branch === 'main' && ['push', 'workflow_dispatch'].includes(run.event);
    if (!main) {
      if (!previewTag.test(run.head_branch)) continue;
      const object = tags.get(`refs/tags/${run.head_branch}`);
      if (!object) continue;
      const commit = object.type === 'tag' ? api(`git/tags/${object.sha}`).object : object;
      if (commit.type !== 'commit' || commit.sha !== run.head_sha) continue;
    }
    const { jobs } = api(`actions/runs/${run.id}/jobs?per_page=50`);
    const passed = (name) => jobs.some((job) => job.name === name && job.conclusion === 'success');
    const passedInstall = (job, platform) => jobs.find(({ name }) => name === job)?.steps?.some((step) =>
      step.name === `Install and smoke-test on ${platform}` && step.conclusion === 'success');
    const approvedFirstRelease = main && run.id === firstRelease.id && run.head_sha === firstRelease.commit;
    const passedBothInstalls = main && passedInstall('windows', 'Windows') && passedInstall('macos', 'macOS');
    const verifiesPublicUpgrade = jobs.some(({ steps }) => steps?.some(({ name }) => name === 'Verify upgrade from the public release'));
    const releaseChecksPassed = verifiesPublicUpgrade ? run.conclusion === 'success' && installerJobs.every(passed)
      : approvedFirstRelease || passedBothInstalls || installerJobs.every(passed);
    if (!passed('rhino-plugin') && !releaseChecksPassed) continue;
    const { artifacts } = api(`actions/runs/${run.id}/artifacts?per_page=30`);
    const available = (name) => artifacts.some((item) => item.name === name && !item.expired);
    const hasRhino = !rhino && passed('rhino-plugin') && available('rhino-live-plugin');
    const hasUpdates = updateArtifacts.every(available);
    const hasInstallers = !desktop && run.status === 'completed' && releaseChecksPassed
      && installerArtifacts.every(available) && (!main || hasUpdates);
    if (hasRhino || hasInstallers) {
      const version = releaseVersion(run);
      if (hasRhino) rhino = { ...run, version };
      if (hasInstallers) desktop = { ...run, version, hasUpdates };
    }
    if (desktop && rhino) break;
  }
  return { desktop, rhino };
}

const { desktop, rhino } = findSources();
const existing = await previousDownloads();
const releases = [];
for (const [run, type, files] of [
  [desktop, desktopTag, [[installerArtifacts[0], (name) => name === windowsFile], [installerArtifacts[1], (name) => macFile.test(name)]]],
  [rhino, rhinoTag, [['rhino-live-plugin', (name) => name === rhinoFile]]]
]) {
  const previous = existing.find((release) => type.test(release.tag_name) && release.assets.length === files.length
    && files.every(([, accepts]) => release.assets.some((asset) => accepts(asset.name))));
  if (previous && (!run || compareVersions(previous.tag_name, run.version) > 0
    || (previous.update_files?.length && !run.hasUpdates))) {
    releases.push(await carryForward(previous));
    continue;
  }
  if (!run) continue;
  const prerelease = type === rhinoTag || run.head_branch !== 'main';
  const tag = (type === rhinoTag ? 'rhino-live-preview-v' : prerelease ? 'desktop-preview-v' : 'desktop-v') + run.version;
  const assets = [];
  for (const [artifactName, accepts] of files) assets.push(await installerAsset(run, artifactName, accepts, tag));
  const release = { tag_name: tag, prerelease, assets };
  if (run.hasUpdates) {
    const macPlatform = assets[1].name.match(/macOS-(arm64|x64)/)[1];
    release.update_files = [
      ...await updateRepository(run, updateArtifacts[0], 'windows-x64'),
      ...await updateRepository(run, updateArtifacts[1], `macos-${macPlatform}`)
    ];
  }
  releases.push(release);
}

await mkdir(downloadDir, { recursive: true });
const manifest = JSON.stringify(releases);
await writeFile(join(downloadDir, 'manifest.json'), manifest);
const html = join(site, 'index.html');
const markup = await readFile(html, 'utf8');
await writeFile(html, markup.replace('</body>', `  <script id="siteDownloads" type="application/json">${manifest}</script>\n</body>`));
