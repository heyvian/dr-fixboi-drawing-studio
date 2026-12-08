// All output formats share one dialog and start with the same rendered sheet. Drawing Studio's
// saved project format keeps the original SVG and PSD preference fields for older projects.
function createSheetExportPanel({ storageKey, getSheet, artwork, filename, prepareFloors, printSheets }) {
  const launcher = $('openSheetExport'), dialog = $('sheetExport'), form = $('sheetExportForm'),
    formats = $('exportFormats'), tabs = [...formats.querySelectorAll('[role="tab"]')],
    workspace = $('exportWorkspace'), close = $('closeSheetExport'), submit = $('confirmSheetExport'),
    feedback = $('exportError'), progress = $('exportProgress'),
    paper = $('exportPaper'), annotations = $('exportAnnotations'), paths = $('exportPaths'),
    psdPaper = $('psdPaper'), psdAnnotations = $('psdAnnotations'), resolution = $('psdResolution'),
    printScope = $('exportPrintScope'), printCurrent = $('exportPrintSheet'), printFloors = $('exportPrintFloors'),
    floorScale = $('exportFloorScale');
  let selected = tabs[0], sheetReady = false, floorCount = 0, job = null;
  let preferredPpi = Number(resolution.value);
  const canOpen = () => sheetReady || floorCount > 0;
  const floorSet = () => floorCount > 0 && printFloors.checked;
  const isPageOutput = (format) => format === 'pdf' || format === 'print';
  const psdPreferences = () => ({ paper: psdPaper.checked, annotations: psdAnnotations.checked, ppi: Number(resolution.value) });
  const preferences = () => ({
    paper: paper.checked, annotations: annotations.checked, paths: paths.value,
    psd: { ...psdPreferences(), ppi: preferredPpi }, format: selected.dataset.format
  });

  function savePreferences() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(preferences()));
    } catch {
      // A blocked local store still allows exporting with the current options.
    }
  }
  function applyPreferences(saved) {
    paper.checked = saved?.paper !== false;
    annotations.checked = saved?.annotations !== false;
    paths.value = saved?.paths === 'individual' ? 'individual' : 'batch';
    if (saved?.psd) {
      psdPaper.checked = saved.psd.paper !== false;
      psdAnnotations.checked = saved.psd.annotations !== false;
      preferredPpi = [72, 150, 300, 600].includes(saved.psd.ppi) ? saved.psd.ppi : 300;
      resolution.value = String(preferredPpi);
    }
    selected = tabs.find((tab) => tab.dataset.format === saved?.format) ?? selected;
    selectInspectorTab(selected);
  }
  try {
    applyPreferences(JSON.parse(localStorage.getItem(storageKey)));
  } catch {
    // The HTML supplies defaults when no export settings can be read.
  }

  function sync(checkOptions = false) {
    launcher.disabled = !canOpen() || Boolean(job);
    workspace.inert = Boolean(job);
    if (!dialog.open) return;
    const format = selected.dataset.format;
    const floorPages = isPageOutput(format) && floorSet();
    const actions = { svg: 'Download SVG', psd: 'Download PSD',
      pdf: floorPages ? 'Save floor set PDF' : 'Save PDF', print: floorPages ? 'Print floor set' : 'Print sheet' };
    submit.textContent = actions[format];
    close.textContent = job ? (format === 'print' ? 'Cancel print setup' : 'Cancel export') : 'Close';
    if (isPageOutput(format)) {
      const panel = $(selected.getAttribute('aria-controls'));
      if (printScope.parentElement !== panel) panel.append(printScope, floorScale);
    }
    printScope.hidden = !isPageOutput(format) || !floorCount;
    printCurrent.disabled = !sheetReady;
    $('exportFloorCount').textContent = `One sheet per floor (${floorCount} ${floorCount === 1 ? 'page' : 'pages'})`;
    floorScale.hidden = !floorPages;
    if (floorPages) {
      const { scale } = getSheet();
      floorScale.textContent = scale === 'auto' ? 'Auto fit uses the full page to choose a shared scale for the floor set.' : `Every floor uses 1:${scale}.`;
    }
    let problem = sheetReady || floorPages ? '' : 'This sheet has no visible geometry.';
    if (format === 'psd') {
      const dimensions = getSheet().paper;
      for (const option of resolution.options)
        option.disabled = !drawingPsdCanFit(...drawingPsdSize(dimensions, Number(option.value)));
      const supported = [...resolution.options].filter((option) => !option.disabled && Number(option.value) <= preferredPpi);
      resolution.value = supported.at(-1)?.value ?? String(preferredPpi);
      const [width, height] = drawingPsdSize(dimensions, psdPreferences().ppi);
      $('psdDimensions').value = `${width.toLocaleString()} × ${height.toLocaleString()} px`;
      if (!problem && !drawingPsdCanFit(width, height)) problem = drawingPsdTooLarge;
    }
    submit.disabled = Boolean(job) || Boolean(problem);
    if (checkOptions) feedback.textContent = problem;
  }

  bindWorkspaceTabs(formats, (tab, focus) => {
    selected = tab;
    selectInspectorTab(tab, focus);
    savePreferences();
    sync(true);
  });
  const compact = matchMedia('(max-width: 620px)');
  function syncTabOrientation() {
    formats.setAttribute('aria-orientation', compact.matches ? 'horizontal' : 'vertical');
  }
  compact.addEventListener('change', syncTabOrientation);
  syncTabOrientation();
  form.addEventListener('change', (event) => {
    if (event.target === resolution) preferredPpi = Number(resolution.value);
    if (event.target.name !== 'printScope') savePreferences();
    sync(true);
  });

  function open(preferredFormat) {
    if (launcher.disabled || dialog.open) return;
    const sheet = getSheet();
    $('exportSheetTitle').textContent = sheet.title;
    $('exportSheetContext').textContent = `${sheet.view} · ${sheet.paperLabel}`;
    printFloors.checked = !sheetReady;
    printCurrent.checked = sheetReady;
    const format = preferredFormat ?? (!sheetReady && floorCount ? 'pdf' : null);
    if (format) {
      selected = tabs.find((tab) => tab.dataset.format === format);
      selectInspectorTab(selected);
    }
    dialog.showModal();
    sync(true);
    selected.focus();
  }
  launcher.onclick = () => open();
  dialog.addEventListener('cancel', () => job?.abort());
  close.onclick = () => {
    job?.abort();
    dialog.close();
  };

  form.onsubmit = async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const format = selected.dataset.format, floorPages = isPageOutput(format) && floorSet();
    const { paper: dimensions, title } = getSheet();
    const name = format === 'print' ? null : filename(format, floorPages);
    const { signal } = (job = new AbortController());
    const report = (message) => { progress.textContent = message; };
    report(`Preparing ${format === 'print' ? 'print pages' : `${format.toUpperCase()} export`}…`);
    feedback.textContent = '';
    sync();
    close.focus();
    try {
      await yieldForDrawingOutput();
      signal.throwIfAborted();
      if (isPageOutput(format) || (format === 'svg' ? annotations.checked : psdAnnotations.checked)) {
        await prepareDrawingLabelFont();
        signal.throwIfAborted();
      }
      if (isPageOutput(format)) {
        const pages = floorPages ? await prepareFloors(signal, report) : [artwork()];
        const pdf = format === 'pdf' ? await createBluebeamPdf(pages, dimensions, title, signal, report) : null;
        signal.throwIfAborted();
        dialog.close();
        if (pdf) downloadBlob(pdf, 'application/pdf', name);
        else printSheets(pages, dimensions);
      } else {
        let file, type;
        if (format === 'svg') {
          const svg = artwork({ includePaper: paper.checked, includeAnnotations: annotations.checked, chunkSize: paths.value === 'individual' ? 1 : 256 });
          file = new XMLSerializer().serializeToString(convertDrawingSvgToPoints(svg));
          type = 'image/svg+xml';
        } else if (format === 'psd') {
          const options = psdPreferences();
          const svg = artwork({ includePaper: options.paper, includeAnnotations: options.annotations });
          file = await createDrawingPsd(svg, dimensions, options.ppi, signal, report);
          type = 'image/vnd.adobe.photoshop';
        }
        signal.throwIfAborted();
        dialog.close();
        downloadBlob(file, type, name);
      }
    } catch (error) {
      if (error?.name !== 'AbortError') drawingStudioFeedback.record('export');
      if (!signal.aborted) {
        if (!dialog.open) dialog.showModal();
        feedback.textContent = format === 'psd' && error instanceof RangeError ? drawingPsdTooLarge
          : error.message || 'The output could not be prepared.';
      }
    } finally {
      job = null;
      report('');
      sync();
      if (dialog.open && !submit.disabled) submit.focus();
      else if (!dialog.open && !launcher.disabled) launcher.focus();
    }
  };

  return {
    open,
    preferences,
    restore(saved) {
      applyPreferences(saved);
      savePreferences();
    },
    setAvailable(hasSheet, floors) {
      sheetReady = hasSheet;
      floorCount = floors;
      sync();
    }
  };
}
