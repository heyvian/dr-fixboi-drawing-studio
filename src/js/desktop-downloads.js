(() => {
  const dialog = $('desktopDownloads'), launcher = $('openDesktopDownloads');
  const status = $('desktopDownloadStatus'), primary = $('desktopDownloadPrimary');
  const files = $('desktopDownloadFiles'), plugin = $('desktopDownloadRhino');
  const repo = 'heyvian/dr-fixboi-drawing-studio';
  const github = 'https://github.com/' + repo;
  const releasesUrl = 'https://api.github.com/repos/' + repo + '/releases?per_page=15';
  const desktopTag = /^desktop-(?:preview-)?v\d+\.\d+\.\d+$/;
  const pluginTag = /^(?:desktop-(?:preview-)?|rhino-live-preview-)v\d+\.\d+\.\d+$/;
  const builds = [
    { name: 'DrawingStudio-Setup-Windows-x64.exe', label: 'Windows · x64', os: 'Windows', arch: 'x64' },
    { name: 'DrawingStudio-Setup-macOS-arm64.zip', label: 'macOS · Apple Silicon', os: 'macOS', arch: 'arm64' },
    { name: 'DrawingStudio-Setup-macOS-x64.zip', label: 'macOS · Intel', os: 'macOS', arch: 'x64' }
  ];
  let pending = false, lastCheck = 0;

  async function clientPlatform() {
    const uaData = navigator.userAgentData;
    const platform = uaData?.platform || navigator.platform || navigator.userAgent;
    if (/^win/i.test(platform)) return { os: 'Windows' };
    if (!/^mac/i.test(platform)) return {};
    if (navigator.maxTouchPoints > 1) return {}; // Some iPads identify as a Mac.
    let arch = /(?:arm64|aarch64)/i.test(navigator.userAgent) ? 'arm64' : '';
    try {
      const { architecture } = await uaData?.getHighEntropyValues(['architecture']) ?? {};
      if (architecture === 'arm') arch = 'arm64';
      if (architecture === 'x86') arch = 'x64';
    } catch {
      // Architecture exposure depends on the browser's privacy settings.
    }
    return { os: 'macOS', arch };
  }

  function assetFor(release, name, directory) {
    const url = directory + release.tag_name + '/' + name;
    return release.assets?.find((item) => item.name === name && item.browser_download_url === url);
  }

  function chooseReleases(releases, platform, directory = github + '/releases/download/') {
    let installerRelease, rhino;
    for (const release of releases) {
      if (release.draft) continue;
      if (!installerRelease && desktopTag.test(release.tag_name)) {
        const available = builds.map((build) => ({ ...build, asset: assetFor(release, build.name, directory) })).filter(({ asset }) => asset);
        if (available.some(({ os }) => os === 'Windows') && available.some(({ os }) => os === 'macOS'))
          installerRelease = { release, available };
      }
      if (!rhino && pluginTag.test(release.tag_name)) {
        const asset = assetFor(release, 'DrawingStudioRhinoLive.rhp', directory);
        if (asset) rhino = { asset, release };
      }
    }
    const current = installerRelease?.available.filter(({ os }) => os === platform.os) ?? [];
    const recommended = platform.arch ? current.find(({ arch }) => arch === platform.arch)
      : current.length === 1 ? current[0] : null;
    return { installerRelease, recommended, rhino };
  }

  function downloadLink(label, detail, url) {
    const link = Object.assign(document.createElement('a'), { href: url });
    if (url.startsWith('downloads/')) link.download = '';
    link.append(Object.assign(document.createElement('span'), { textContent: label }),
      Object.assign(document.createElement('small'), { textContent: detail }));
    return link;
  }

  function sizeOf(asset) {
    return asset.size >= 1024 * 1024 ? Math.round(asset.size / (1024 * 1024)) + ' MB'
      : Math.max(1, Math.round(asset.size / 1024)) + ' KB';
  }

  function render({ installerRelease, recommended, rhino }, unavailable = '') {
    primary.replaceChildren();
    primary.hidden = !recommended;
    if (recommended) primary.append(downloadLink('Download ' + recommended.label,
      sizeOf(recommended.asset), recommended.asset.browser_download_url));
    const { release, available } = installerRelease ?? { available: [] };
    status.textContent = release
      ? release.tag_name.replace(/^desktop-(?:preview-)?/, '') + (release.prerelease ? ' · Preview installers' : '')
      : unavailable || 'Windows and macOS installers will appear here after verification.';

    const rows = available.filter((build) => build !== recommended).map((build) => {
      const item = document.createElement('li');
      item.append(downloadLink(build.label, sizeOf(build.asset), build.asset.browser_download_url));
      return item;
    });
    for (const os of ['Windows', 'macOS']) {
      if (available.some((build) => build.os === os)) continue;
      const item = document.createElement('li');
      item.append(Object.assign(document.createElement('span'), { textContent: os }),
        Object.assign(document.createElement('small'), { textContent: 'Installer pending' }));
      rows.push(item);
    }
    files.replaceChildren(...rows);
    files.hidden = !rows.length;
    if (rhino) {
      plugin.replaceChildren(downloadLink('Rhino Live Link plugin',
        'Rhino 8.21+ · ' + (rhino.release.prerelease ? 'Preview' : sizeOf(rhino.asset)), rhino.asset.browser_download_url));
    } else {
      plugin.replaceChildren(Object.assign(document.createElement('span'), { textContent: 'Rhino Live Link plugin' }),
        Object.assign(document.createElement('small'), { textContent: 'Preview pending' }));
    }
  }

  async function open() {
    if (!dialog.open) dialog.showModal();
    if (pending || Date.now() - lastCheck < 30_000) return;
    pending = true;
    status.textContent = 'Checking published downloads…';
    let hosted = {};
    try {
      const platform = await clientPlatform();
      hosted = chooseReleases(JSON.parse($('siteDownloads')?.textContent || '[]'), platform, 'downloads/');
      if (hosted.installerRelease || hosted.rhino) render(hosted);
      if (!hosted.installerRelease || !hosted.rhino) {
        const response = await fetch(releasesUrl, { credentials: 'omit', signal: AbortSignal.timeout(12_000) });
        if (!response.ok) throw Error('Could not check downloads on GitHub.');
        const remote = chooseReleases(await response.json(), platform);
        render({
          installerRelease: hosted.installerRelease ?? remote.installerRelease,
          recommended: hosted.recommended ?? (hosted.installerRelease ? null : remote.recommended),
          rhino: hosted.rhino ?? remote.rhino
        });
      }
      lastCheck = Date.now();
    } catch {
      render(hosted, 'Could not check installers. Use the GitHub releases link to browse packages.');
    } finally {
      pending = false;
    }
  }

  $('closeDesktopDownloads').onclick = () => dialog.close();
  launcher.onclick = open;
  launcher.hidden = location.protocol === 'studio:';
  if (!launcher.hidden) {
    $('desktopDownloadToolsTitle').parentElement.insertAdjacentHTML('beforeend', `
      <details class="illustrator-steps">
        <summary>Install Rhino Live Link</summary>
        <ol>
          <li>In Rhino 8.21 or newer, run <code>PlugInManager</code>, choose <strong>Install</strong>, and select the downloaded <code>.rhp</code> file. If Rhino for Windows uses .NET Framework, switch to .NET Core and restart Rhino.</li>
          <li>Run <code>DrawingStudioLiveLink</code> in Rhino and choose a new local <code>.3dm</code> file for the snapshot.</li>
          <li>In Drawing Studio, choose <strong>File → Link Rhino file…</strong> and pick the snapshot. To refresh as you edit in Rhino, enable <strong>Update linked Rhino model automatically</strong> in the File menu.</li>
        </ol>
      </details>
      <details class="illustrator-steps">
        <summary>Use the Illustrator layer script</summary>
        <ol>
          <li>Export your drawing as an SVG in Drawing Studio.</li>
          <li>In Illustrator, choose <strong>File → Scripts → Other Script…</strong> and select the downloaded <code>.jsx</code> file.</li>
          <li>When prompted, select the exported SVG and choose where to save the layered <code>.ai</code> file.</li>
        </ol>
      </details>`);
  }
})();
