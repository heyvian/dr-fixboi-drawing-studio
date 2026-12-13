// All output formats share one dialog and start with the same rendered sheet. Drawing Studio's
// saved project format keeps the original SVG and PSD preference fields for older projects.
function createSheetExportPanel({ storageKey, getSheet, getPaperOptions, artwork, filename, prepareFloors, printSheets }) {
  const launcher = $('openSheetExport'), dialog = $('sheetExport'), form = $('sheetExportForm'),
    formats = $('exportFormats'), tabs = [...formats.querySelectorAll('[role="tab"]')],
    workspace = $('exportWorkspace'), close = $('closeSheetExport'), submit = $('confirmSheetExport'),
    feedback = $('exportError'), progress = $('exportProgress'),
    paper = $('exportPaper'), annotations = $('exportAnnotations'), paths = $('exportPaths'),
    psdPaper = $('psdPaper'), psdAnnotations = $('psdAnnotations'), resolution = $('psdResolution'),
    printScope = $('exportPrintScope'), printCurrent = $('exportPrintSheet'), printFloors = $('exportPrintFloors'),
    floorScale = $('exportFloorScale'), tileOptions = $('exportTileOptions'), tileEnabled = $('exportTiles'),
    tileControls = $('exportTileControls'), tilePaper = $('exportTilePaper'), tileLayout = $('exportTileLayout'),
    tileMargin = $('exportTileMargin'), tileOverlap = $('exportTileOverlap'), tileMarks = $('exportTileMarks'),
    tilePreview = $('exportTilePreview'), tileSummary = $('exportTileSummary');
  let selected = tabs[0], sheetReady = false, floorCount = 0, job = null;
  let tilePaperKey = 'tabloid', tileSizes = new Map(), tilePlan = null;
  let preferredPpi = Number(resolution.value);
  const canOpen = () => sheetReady || floorCount > 0;
  const floorSet = () => floorCount > 0 && printFloors.checked;
  const isPageOutput = (format) => format === 'pdf' || format === 'print';
  const psdPreferences = () => ({ paper: psdPaper.checked, annotations: psdAnnotations.checked, ppi: Number(resolution.value) });
  const preferences = () => ({
    paper: paper.checked, annotations: annotations.checked, paths: paths.value,
    psd: { ...psdPreferences(), ppi: preferredPpi }, format: selected.dataset.format,
    tile: { enabled: tileEnabled.checked, paper: tilePaperKey, layout: tileLayout.value,
      margin: tileMargin.valueAsNumber, overlap: tileOverlap.valueAsNumber, marks: tileMarks.value }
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
    const tile = saved?.tile;
    tileEnabled.checked = tile?.enabled === true;
    tilePaperKey = typeof tile?.paper === 'string' ? tile.paper : 'tabloid';
    tileLayout.value = ['portrait', 'landscape'].includes(tile?.layout) ? tile.layout : 'auto';
    tileMarks.value = ['full', 'none'].includes(tile?.marks) ? tile.marks : 'edge';
    tileMargin.value = Number.isFinite(tile?.margin) && tile.margin >= 0 && tile.margin <= 25 ? tile.margin : 6.4;
    tileOverlap.value = Number.isFinite(tile?.overlap) && tile.overlap >= 0 && tile.overlap <= 50 ? tile.overlap : 12.7;
    selected = tabs.find((tab) => tab.dataset.format === saved?.format) ?? selected;
    selectInspectorTab(selected);
  }

  function syncTiles(panel, paper, floors) {
    if (tileOptions.parentElement !== panel || panel.lastElementChild !== tileOptions) panel.append(tileOptions);
    tileControls.hidden = !tileEnabled.checked;
    for (const field of tileControls.querySelectorAll('input, select')) field.disabled = !tileEnabled.checked;
    tilePlan = null;
    if (!tileEnabled.checked) return '';
    const width = paper.width * 25.4, height = paper.height * 25.4;
    try {
      if (!tileMargin.validity.valid || !tileOverlap.validity.valid)
        throw Error('Enter a printer margin from 0 to 25 mm and an overlap from 0 to 50 mm.');
      const size = tileSizes.get(tilePaper.value);
      tilePlan = planSheetTiles(width, height, ...size, tileLayout.value, tileMargin.valueAsNumber, tileOverlap.valueAsNumber);
    } catch (error) {
      tileSummary.textContent = error.message;
      tilePreview.replaceChildren();
      return error.message;
    }
    const { tiles, pageWidth, pageHeight, mixed } = tilePlan;
    const total = tiles.length * (floors ? floorCount : 1);
    const orientation = pageWidth > pageHeight ? 'landscape' : 'portrait';
    tileSummary.textContent = `${total} ${total === 1 ? 'page' : 'pages'} · ${orientation} output${mixed ? ' · some tiles rotated' : ''}. Print at 100%.`;
    tilePreview.setAttribute('viewBox', `0 0 ${width} ${height}`);
    tilePreview.replaceChildren(...tiles.map((tile) => {
      const rect = document.createElementNS(tilePreview.namespaceURI, 'rect');
      for (const [key, value] of Object.entries({ x: tile.x, y: tile.y, width: tile.trimWidth, height: tile.trimHeight,
        fill: 'currentColor', 'fill-opacity': tile.rotated ? .3 : .13, stroke: 'currentColor', 'vector-effect': 'non-scaling-stroke' }))
        rect.setAttribute(key, value);
      return rect;
    }));
    return '';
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
    const panel = $(selected.getAttribute('aria-controls'));
    const floorPages = isPageOutput(format) && floorSet();
    const { paper: fullSize } = getSheet();
    if (isPageOutput(format) && printScope.parentElement !== panel) panel.append(printScope, floorScale);
    const tileProblem = syncTiles(panel, fullSize, floorPages);
    const actions = { svg: 'Download SVG', psd: 'Download PSD',
      pdf: floorPages ? 'Save floor set PDF' : 'Save PDF', print: floorPages ? 'Print floor set' : 'Print sheet' };
    submit.textContent = tileEnabled.checked ? { svg: 'Download SVG tiles (.zip)', psd: 'Download PSD tiles (.zip)',
      pdf: 'Save tiled PDF', print: 'Print tiles' }[format] : actions[format];
    close.textContent = job ? (format === 'print' ? 'Cancel print setup' : 'Cancel export') : 'Close';
    printScope.hidden = !isPageOutput(format) || !floorCount;
    printCurrent.disabled = !sheetReady;
    $('exportFloorCount').textContent = `One sheet per floor (${floorCount} ${floorCount === 1 ? 'page' : 'pages'})`;
    floorScale.hidden = !floorPages;
    if (floorPages) {
      const { scale } = getSheet();
      floorScale.textContent = scale === 'auto' ? 'Auto fit uses the full page to choose a shared scale for the floor set.' : `Every floor uses 1:${scale}.`;
    }
    let problem = tileProblem || (sheetReady || floorPages ? '' : 'This sheet has no visible geometry.');
    if (format === 'psd') {
      const dimensions = tilePlan ? tileDimensions(tilePlan) : fullSize;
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
  const tileDimensions = (plan) => ({ width: plan.pageWidth / 25.4, height: plan.pageHeight / 25.4 });
  tileControls.addEventListener('input', (event) => {
    if (event.target === tileMargin || event.target === tileOverlap) sync(true);
  });
  form.addEventListener('change', (event) => {
    if (event.target === resolution) preferredPpi = Number(resolution.value);
    if (event.target === tilePaper) tilePaperKey = tilePaper.value;
    if (event.target.name !== 'printScope') savePreferences();
    sync(true);
  });

  function open(preferredFormat) {
    if (launcher.disabled || dialog.open) return;
    const sheet = getSheet();
    const papers = getPaperOptions();
    tileSizes = new Map(papers.map(({ value, size }) => [value, size]));
    tilePaper.replaceChildren(...papers.map(({ value, text }) => new Option(text, value)));
    tilePaper.value = tileSizes.has(tilePaperKey) ? tilePaperKey : 'tabloid';
    tilePaperKey = tilePaper.value;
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
    const plan = tilePlan;
    const tilePaperDimensions = plan ? tileDimensions(plan) : dimensions;
    const name = format === 'print' ? null : plan
      ? filename(format, floorPages).replace(/\.[^.]+$/, format === 'pdf' ? '-tiled.pdf' : `-${format}-tiles.zip`)
      : filename(format, floorPages);
    const { signal } = (job = new AbortController());
    const report = (message) => { progress.textContent = message; };
    report(`Preparing ${format === 'print' ? 'print pages' : `${format.toUpperCase()} export`}…`);
    feedback.textContent = '';
    sync();
    close.focus();
    try {
      await yieldForDrawingOutput();
      signal.throwIfAborted();
      if (plan || isPageOutput(format) || (format === 'svg' ? annotations.checked : psdAnnotations.checked)) {
        await prepareDrawingLabelFont();
        signal.throwIfAborted();
      }
      if (isPageOutput(format)) {
        const sheets = floorPages ? await prepareFloors(signal, report) : [artwork()];
        const pages = plan ? tiledDrawingPages(sheets, plan, tileMarks.value) : sheets;
        const count = sheets.length * (plan ? plan.tiles.length : 1);
        const pdf = format === 'pdf' ? await createBluebeamPdf(pages, tilePaperDimensions, title, signal, report, count) : null;
        signal.throwIfAborted();
        dialog.close();
        if (pdf) downloadBlob(pdf, 'application/pdf', name);
        else printSheets([...pages], tilePaperDimensions);
      } else {
        let file, type;
        const options = format === 'svg'
          ? { paper: paper.checked, annotations: annotations.checked, chunkSize: paths.value === 'individual' ? 1 : 256 }
          : psdPreferences();
        const svg = artwork({ includePaper: options.paper, includeAnnotations: options.annotations, chunkSize: options.chunkSize });
        if (plan) {
          file = await createTileArchive(tiledDrawingPages([svg], plan, tileMarks.value), plan.tiles.length, format,
            name.replace(/\.zip$/, ''), tilePaperDimensions, options.ppi, signal, report);
          type = 'application/zip';
        } else if (format === 'svg') {
          file = new XMLSerializer().serializeToString(convertDrawingSvgToPoints(svg));
          type = 'image/svg+xml';
        } else {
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
