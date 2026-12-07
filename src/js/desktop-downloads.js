const desktopDownloads = (() => {
  const dialog = $('desktopDownloads'), status = $('desktopDownloadStatus'), files = $('desktopDownloadFiles');
  const repo = 'heyvian/dr-fixboi-drawing-studio';
  const names = new Map([
    ['DrawingStudio-Setup-Windows-x64.exe', 'Windows · x64'],
    ['DrawingStudio-Setup-macOS-arm64.zip', 'macOS · Apple Silicon'],
    ['DrawingStudio-Setup-macOS-x64.zip', 'macOS · Intel']
  ]);
  let pending = false, settled = false;

  $('closeDesktopDownloads').onclick = () => dialog.close();
  $('openDesktopDownloadsZone').onclick = () => open();
  if (location.protocol === 'studio:') {
    $('openDesktopDownloads').hidden = true;
    $('openDesktopDownloadsZone').hidden = true;
  }

  function availableAssets(release) {
    if (release.draft || !Array.isArray(release.assets) || !/^desktop-(?:preview-)?v\d+\.\d+\.\d+$/.test(release.tag_name))
      return [];
    const prefix = 'https://github.com/' + repo + '/releases/download/' + release.tag_name + '/';
    return release.assets.filter((asset) => names.has(asset.name) && asset.browser_download_url === prefix + asset.name);
  }

  async function open() {
    if (!dialog.open) dialog.showModal();
    if (pending || settled) return;
    pending = true;
    status.textContent = 'Checking GitHub releases…';
    try {
      const response = await fetch('https://api.github.com/repos/' + repo + '/releases?per_page=15', {
        credentials: 'omit', signal: AbortSignal.timeout(12_000)
      });
      if (!response.ok) throw Error('GitHub releases are temporarily unavailable.');
      const releases = await response.json();
      const release = releases.find((candidate) => {
        const assets = availableAssets(candidate);
        return assets.some((asset) => asset.name.includes('Windows')) && assets.some((asset) => asset.name.includes('macOS'));
      });
      if (!release) {
        status.textContent = 'Desktop installers will appear here after a verified build is published.';
        return;
      }
      const title = release.tag_name.replace(/^desktop-(?:preview-)?/, '');
      status.textContent = title + (release.prerelease ? ' · Preview installers' : ' · Installers');
      const rows = availableAssets(release).sort((a, b) => [...names.keys()].indexOf(a.name) - [...names.keys()].indexOf(b.name));
      files.replaceChildren(...rows.map((asset) => {
        const item = document.createElement('li');
        const link = Object.assign(document.createElement('a'), { href: asset.browser_download_url, textContent: names.get(asset.name) });
        const size = Object.assign(document.createElement('small'), { textContent: Math.round(asset.size / (1024 * 1024)) + ' MB' });
        link.append(size);
        item.append(link);
        return item;
      }));
      files.hidden = false;
      settled = true;
    } catch (error) {
      status.textContent = error.message || 'Could not check GitHub releases.';
    } finally {
      pending = false;
    }
  }
  return { open };
})();
