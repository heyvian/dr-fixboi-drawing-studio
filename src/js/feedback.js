const drawingStudioFeedback = (() => {
  const dialog = $('studioFeedback'), form = $('studioFeedbackForm');
  const files = $('feedbackScreenshots'), images = $('feedbackImages'), status = $('feedbackStatus');
  const signIn = $('feedbackSignIn'), send = $('feedbackSend'), device = $('feedbackDevice');
  const fallback = $('feedbackGitHub'), issue = $('feedbackIssue');
  const endpoint = document.querySelector('meta[name="studio-feedback-url"]').content;
  const issueForm = fallback.href;
  const operationFailures = new Set();
  let screenshots = [], identity = null, challenge = null, pollTimer = 0, sending = false, importing = false, reportId = null;

  const kind = () => form.elements.feedbackKind.value;
  const scope = () => $('feedbackScope').value;
  const version = () => $('appVersion').textContent.trim();
  const gitHubLink = (link) => {
    if (location.protocol !== 'studio:') {
      link.target = '_blank';
      link.rel = 'noopener';
    }
  };
  for (const link of [$('feedbackAuthorize'), fallback, issue]) gitHubLink(link);

  function captureDiagnostics() {
    const agent = navigator.userAgent;
    const platform = /Android/i.test(agent) ? 'Android'
      : /iPhone|iPad|iPod/i.test(agent) ? 'iOS'
      : /CrOS/i.test(agent) ? 'ChromeOS'
      : /Windows/i.test(agent) ? 'Windows'
      : /Macintosh|Mac OS/i.test(agent) ? 'macOS'
      : /Linux/i.test(agent) ? 'Linux' : 'Web';
    const versionMatch = agent.match(/(?:Edg|Firefox|Chrome|Chromium|Version)\/(\d+)/);
    const runtimeName = location.protocol === 'studio:' ? 'Qt WebEngine'
      : /Edg\//.test(agent) ? 'Edge'
      : /Firefox\//.test(agent) ? 'Firefox'
      : /Chromium\//.test(agent) ? 'Chromium'
      : /Chrome\//.test(agent) ? 'Chrome'
      : /Safari\//.test(agent) ? 'Safari' : 'Other';
    const opened = !$('fileName').hidden;
    const source = $('projectModelSource').textContent.match(/\.(3dm|obj|ifc|gltf|glb)$/i);
    return {
      version: version(), platform,
      runtime: runtimeName + (versionMatch ? ' ' + versionMatch[1] : ''),
      model: !opened ? 'None' : source ? source[1].toUpperCase() : 'Sample',
      view: !opened ? 'Home' : $('modeDraw').getAttribute('aria-pressed') === 'true' ? 'Drawing Sheet' : '3D Model',
      viewport: innerWidth + ' × ' + innerHeight,
      errors: [...operationFailures]
    };
  }

  function diagnosticsRows(value) {
    return [
      ['Drawing Studio', value.version], ['Platform', value.platform], ['Runtime', value.runtime],
      ['Workspace', value.view], ['Model format', value.model], ['Viewport', value.viewport],
      ['Recent failed operations', value.errors.join(', ') || 'None recorded']
    ];
  }

  function showDiagnostics() {
    $('feedbackDiagnosticRows').replaceChildren(...diagnosticsRows(captureDiagnostics()).flatMap(([name, value]) => [
      Object.assign(document.createElement('dt'), { textContent: name }),
      Object.assign(document.createElement('dd'), { textContent: value })
    ]));
  }

  function say(message) {
    status.textContent = message;
    status.hidden = !message;
  }

  function connected() {
    return Boolean(identity && identity.expires > Date.now());
  }

  function sync() {
    const bug = kind() === 'bug';
    $('feedbackBugFields').hidden = $('feedbackDiagnostics').hidden = !bug;
    $('feedbackEstimate').textContent = feedbackPolicy.scopes[scope()];
    device.hidden = !challenge;
    fallback.hidden = Boolean(endpoint);
    signIn.hidden = !endpoint || Boolean(challenge) || connected();
    signIn.disabled = sending;
    send.hidden = !endpoint;
    send.textContent = bug ? 'Send report' : 'Send request';
    send.disabled = sending || importing || !connected();
    files.disabled = sending || importing;
    for (const button of images.querySelectorAll('button')) button.disabled = sending || importing;
    if (!endpoint)
      $('feedbackPrivacy').textContent = 'The report will be public on GitHub. Add screenshots on the GitHub form.';
  }

  function data() {
    const type = kind();
    return {
      kind: type, scope: scope(),
      title: $('feedbackSummary').value.trim(), description: $('feedbackDescription').value.trim(),
      steps: type === 'bug' ? $('feedbackSteps').value.trim() : '',
      expected: type === 'bug' ? $('feedbackExpected').value.trim() : '',
      diagnostics: type === 'bug' ? captureDiagnostics() : null
    };
  }

  fallback.addEventListener('click', (event) => {
    if (!form.reportValidity()) {
      event.preventDefault();
      return;
    }
    const report = data();
    const quote = (text) => text.split(/\r?\n/).map((line) => '    ' + line).join('\n');
    const sections = ['## Description\n\n' + quote(report.description)];
    if (report.steps) sections.push('## Steps to reproduce\n\n' + quote(report.steps));
    if (report.expected) sections.push('## Expected result\n\n' + quote(report.expected));
    if (report.diagnostics) sections.push('## Diagnostics\n\n' + diagnosticsRows(report.diagnostics).map(([label, value]) => '- ' + label + ': ' + value).join('\n'));
    sections.push('## Rough Codex estimate\n\n' + feedbackPolicy.scopes[report.scope]);
    const link = new URL(issueForm);
    link.search = new URLSearchParams({ title: report.title, body: sections.join('\n\n'), labels: feedbackPolicy.kinds[report.kind] });
    fallback.href = link.href;
  });

  function renderImages() {
    images.hidden = !screenshots.length;
    images.replaceChildren(...screenshots.map((attachment, index) => {
      const item = document.createElement('li');
      const preview = Object.assign(document.createElement('img'), { src: attachment.url, alt: 'Screenshot ' + (index + 1) });
      const remove = Object.assign(document.createElement('button'), {
        type: 'button', textContent: 'Remove', ariaLabel: 'Remove screenshot ' + (index + 1)
      });
      remove.onclick = () => {
        URL.revokeObjectURL(attachment.url);
        screenshots = screenshots.filter((image) => image !== attachment);
        renderImages();
      };
      item.append(preview, remove);
      return item;
    }));
    sync();
  }

  async function compressImage(file) {
    if (!/^image\/(png|jpeg|webp)$/.test(file.type) || file.size > 16 * 1024 * 1024)
      throw Error('Choose PNG, JPEG, or WebP screenshots up to 16 MB each.');
    const image = await createImageBitmap(file);
    try {
      const factor = Math.min(1, 2560 / Math.max(image.width, image.height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(image.width * factor));
      canvas.height = Math.max(1, Math.round(image.height * factor));
      canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
      // Re-encoding strips source metadata and keeps the public attachments at screenshot scale.
      const encode = (quality) => new Promise((resolve) => canvas.toBlob(resolve, 'image/webp', quality));
      let blob = await encode(0.88);
      if (blob?.size > feedbackPolicy.maxImageBytes) blob = await encode(0.65);
      if (!blob || blob.size > feedbackPolicy.maxImageBytes) throw Error('The screenshot is too large. Crop it and try again.');
      return blob;
    } finally {
      image.close();
    }
  }

  files.onchange = async () => {
    const selected = [...files.files];
    files.value = '';
    if (!selected.length) return;
    importing = true;
    sync();
    const available = feedbackPolicy.maxScreenshots - screenshots.length;
    const errors = [];
    if (available < selected.length) errors.push('A report can include up to four screenshots.');
    for (const file of selected.slice(0, available)) {
      try {
        const blob = await compressImage(file);
        screenshots.push({ blob, url: URL.createObjectURL(blob) });
      } catch (error) {
        errors.push(error.message || 'A screenshot could not be opened.');
      }
    }
    importing = false;
    say([...new Set(errors)].join(' '));
    renderImages();
  };

  async function post(path, payload, session) {
    const headers = { 'Content-Type': 'application/json' };
    if (session) headers.Authorization = 'Bearer ' + session;
    const response = await fetch(new URL(path, endpoint), {
      method: 'POST', headers, body: JSON.stringify(payload), credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(30_000)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = Error(result.error || 'The feedback service could not complete the request.');
      error.status = response.status;
      throw error;
    }
    return result;
  }

  function poll(state, seconds) {
    clearTimeout(pollTimer);
    if (challenge !== state || !dialog.open) return;
    pollTimer = setTimeout(async () => {
      if (challenge !== state || !dialog.open) return;
      try {
        const result = await post('/feedback/auth/poll', { challenge: state.challenge });
        if (challenge !== state) return;
        if (result.waiting) {
          poll(state, Math.max(seconds, result.interval || 5));
          return;
        }
        identity = result;
        challenge = null;
        say('Connected as ' + result.login + '.');
      } catch (error) {
        if (challenge !== state) return;
        challenge = null;
        say(error.message);
      }
      sync();
    }, seconds * 1000);
  }

  signIn.onclick = async () => {
    signIn.disabled = true;
    try {
      challenge = await post('/feedback/auth/start', {});
      $('feedbackDeviceCode').textContent = challenge.code;
      say('');
      poll(challenge, challenge.interval);
    } catch (error) {
      say(error.message);
    }
    sync();
  };

  function screenshotPayload({ blob }) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reject;
      reader.onload = () => resolve({ type: blob.type, data: reader.result.split(',')[1] });
      reader.readAsDataURL(blob);
    });
  }

  form.onsubmit = async (event) => {
    event.preventDefault();
    if (sending || importing || !connected()) {
      if (!connected()) say('Connect GitHub to send the report.');
      sync();
      return;
    }
    const report = data();
    if (!report.title || !report.description) {
      say('Enter a title and description.');
      return;
    }
    sending = true;
    reportId ??= crypto.randomUUID();
    issue.hidden = true;
    say('Sending to GitHub…');
    sync();
    try {
      const result = await post('/feedback/reports', {
        ...report, id: reportId, screenshots: await Promise.all(screenshots.map(screenshotPayload))
      }, identity.session);
      const url = new URL(result.url);
      if (url.origin !== 'https://github.com' || !/^\/heyvian\/dr-fixboi-drawing-studio\/issues\/\d+$/.test(url.pathname))
        throw Error('The feedback service did not return a link to this repository.');
      say('GitHub issue #' + result.number + ' created.');
      issue.href = url.href;
      issue.hidden = false;
      reportId = null;
      form.reset();
      screenshots.forEach((attachment) => URL.revokeObjectURL(attachment.url));
      screenshots = [];
      renderImages();
    } catch (error) {
      if (error.status === 401) identity = null;
      say(error.message || 'Feedback could not be sent.');
    } finally {
      sending = false;
      sync();
    }
  };

  form.addEventListener('change', sync);
  $('closeFeedback').onclick = () => dialog.close();
  dialog.addEventListener('close', () => clearTimeout(pollTimer));
  return {
    open() {
      showDiagnostics();
      if (!dialog.open) dialog.showModal();
      if (challenge?.expires > Date.now()) poll(challenge, challenge.interval);
      else challenge = null;
      sync();
    },
    record(operation) {
      if (feedbackPolicy.operations.includes(operation)) operationFailures.add(operation);
    }
  };
})();
