// A linked file is a runtime permission. Projects still contain a portable model snapshot.
const RHINO_LINK_FILE = /\.3dm$/i;
const RHINO_LINK_INTERVAL = 1000;

function desktopFileCall(method, ...args) {
  return new Promise((resolve) => window.studioFileAccess[method](...args, resolve));
}

async function readStudioFile({ url, name, lastModified }) {
  const response = await fetch(url);
  if (!response.ok) throw Error('Could not read ' + name);
  return new File([await response.blob()], name, { lastModified });
}

function desktopRhinoSource({ name, rhinoSource }) {
  return {
    name,
    inspect: () => desktopFileCall('inspectRhino', rhinoSource),
    async read({ revision }) {
      const entry = await desktopFileCall('readRhino', rhinoSource, revision);
      if (!entry.url) throw Error('The Rhino file changed while it was being read. Try again.');
      const file = await readStudioFile(entry);
      const latest = await desktopFileCall('inspectRhino', rhinoSource);
      if (latest.revision !== revision) throw Error('The Rhino file changed while it was being read. Try again.');
      return file;
    },
    release: () => window.studioFileAccess.releaseRhino(rhinoSource)
  };
}

function browserRhinoSource(handle) {
  return {
    name: handle.name,
    async inspect() {
      const file = await handle.getFile();
      return { revision: JSON.stringify([file.lastModified, file.size]), file };
    },
    async read({ file }) {
      return new File([await file.arrayBuffer()], file.name, { lastModified: file.lastModified, type: file.type });
    }
  };
}

async function chooseRhinoSource() {
  if (window.studioFileAccess) {
    const [entry] = await desktopFileCall('chooseFiles', 'rhino');
    return entry?.rhinoSource ? desktopRhinoSource(entry) : null;
  }
  const [handle] = await window.showOpenFilePicker({
    excludeAcceptAllOption: true,
    types: [{ description: 'Rhino model', accept: { 'application/octet-stream': ['.3dm'] } }]
  });
  return handle && RHINO_LINK_FILE.test(handle.name) ? browserRhinoSource(handle) : null;
}

function createRhinoLink({ isBusy, replace }) {
  const linkButton = $('linkRhinoModel'), stopButton = $('stopRhinoLink'),
    auto = $('autoRhinoLink'), autoLabel = $('autoRhinoLinkLabel'),
    banner = $('rhinoLinkStatus'), message = $('rhinoLinkMessage'), update = $('applyRhinoLink');
  let link = null, timer = null;

  function sync() {
    const busy = isBusy();
    linkButton.hidden = !window.studioFileAccess && typeof window.showOpenFilePicker !== 'function';
    linkButton.disabled = busy;
    stopButton.hidden = autoLabel.hidden = !link;
    stopButton.disabled = auto.disabled = busy;
    banner.hidden = !link?.message;
    if (link?.message && message.textContent !== link.message) message.textContent = link.message;
    update.hidden = !link?.pending;
    update.disabled = busy || !!link?.applying;
  }

  function clear() {
    clearInterval(timer);
    const previous = link;
    link = null;
    previous?.source.release?.();
    auto.checked = false;
    sync();
  }

  function set(source, revision, pending = null) {
    clear();
    link = { source, revision, observed: null, pending, failed: null, message: '' };
    if (pending) link.message = 'Rhino file linked. Update model to use ' + source.name + '.';
    timer = setInterval(observe, RHINO_LINK_INTERVAL);
    sync();
  }

  async function observe() {
    const active = link;
    if (!active || active.checking || active.applying) return;
    active.checking = true;
    try {
      const snapshot = await active.source.inspect();
      if (link !== active) return;
      if (!snapshot?.revision) throw Error('Linked file unavailable.');
      const { revision } = snapshot;
      if (revision === active.revision) {
        active.observed = active.pending = null;
        active.message = '';
      } else if (active.observed?.revision !== revision) {
        // Wait for a second observation after Rhino finishes replacing or writing the file.
        active.observed = { revision, time: Date.now() };
        if (active.pending?.revision !== revision) {
          active.pending = null;
          active.message = '';
        }
      } else if (Date.now() - active.observed.time >= RHINO_LINK_INTERVAL * 0.6) {
        active.pending = snapshot;
        active.message = active.failed === revision
          ? 'The linked Rhino file could not be updated. Try again after Rhino finishes writing it.'
          : 'Rhino file updated on disk. ' + active.source.name;
      }
      if (auto.checked && active.pending && active.failed !== active.pending.revision) await apply();
    } catch {
      if (link !== active) return;
      active.observed = active.pending = null;
      active.message = 'Waiting for access to ' + active.source.name + '.';
    } finally {
      active.checking = false;
      if (link === active) sync();
    }
  }

  async function apply() {
    const active = link;
    if (!active?.pending || active.applying || isBusy()) return;
    const snapshot = active.pending;
    active.applying = true;
    sync();
    try {
      const file = await active.source.read(snapshot);
      if (link !== active || isBusy()) return;
      if (!await replace(file)) throw Error('The Rhino revision could not be imported.');
      active.revision = snapshot.revision;
      active.pending = null;
      active.failed = null;
      active.message = '';
    } catch {
      active.failed = snapshot.revision;
      active.message = 'The linked Rhino file could not be updated. Try again after Rhino finishes writing it.';
    } finally {
      active.applying = false;
      if (link === active) sync();
    }
  }

  auto.onchange = () => { if (auto.checked) apply(); };
  stopButton.onclick = clear;
  update.onclick = apply;
  window.addEventListener('studio-file-access-ready', sync);
  window.addEventListener('focus', observe);
  sync();
  return { set, clear, sync };
}
