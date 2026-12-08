// App bootstrap for file and project operations, the model layer list, and the handoff between
// the 3D viewer and the drawing workspace.

(() => {
  const desktop = location.protocol === 'studio:';
  if (desktop) document.body.classList.add('studio-desktop');
  const status = $('importActivity'),
    fileDetails = $('openFileDetails'),
    fileMenu = $('fileMenu'),
    helpMenu = $('helpMenu'),
    feedbackButton = $('openFeedback'),
    dropZone = $('dropZone'),
    fileInput = $('fileInput'),
    replaceRhinoInput = $('replaceRhinoInput'),
    controls = $('drawingControls'),
    workspace = $('drawingsPhase'),
    fileName = $('fileName'),
    layerList = $('layerList'),
    unitSelect = $('unitSelect'),
    saveProject = $('saveProject'),
    replaceRhinoModel = $('replaceRhinoModel'),
    projectModelSource = $('projectModelSource');
  let current = null, // the model currently drawn
    lastFile = null, // remembered so changing the unit setting can re-read it
    projectId = null,
    projectName = '',
    busy = false,
    viewerLayersChanged = false,
    mode = 'draw'; // 'nav' (3D navigation) or 'draw' (the drawing sheet)

  // Seed a new sheet from the camera. Later camera changes reach the sheet on explicit capture.
  function setMode(next, capture = false) {
    const snapshot = viewer.ok && next === 'draw' ? viewer.snapshot() : null;
    if (next === 'nav') openDrawingWorkspace.cancelOrbit();
    mode = next;
    workspace.dataset.mode = next;
    $('navStage').hidden = next !== 'nav';
    $('drawingStage').hidden = next !== 'draw';
    $('skipViewport').href = next === 'nav' ? '#navCanvas' : '#drawingSheet';
    $('modeNav').setAttribute('aria-pressed', String(next === 'nav'));
    $('modeDraw').setAttribute('aria-pressed', String(next === 'draw'));
    if (next === 'nav') {
      if (viewerLayersChanged) {
        viewerLayersChanged = false;
        viewer.setModel(current, false);
      }
      viewer.redraw();
    }
    else if (snapshot) openDrawingWorkspace.setBase(snapshot, capture);
    else if (current) openDrawingWorkspace.refresh();
  }

  function showMessage(target, text, lines) {
    target.replaceChildren(document.createTextNode(text));
    if (!lines.length) return;
    const list = document.createElement('ul');
    for (const line of lines) list.append(Object.assign(document.createElement('li'), { textContent: line }));
    target.append(list);
  }

  // Show progress and errors under the header. Imported file details live in their own dialog.
  function say(text, kind = '', lines = []) {
    status.hidden = !text;
    status.className = 'import-status ' + kind;
    showMessage(status, text, lines);
  }
  const canReplaceRhino = () => Boolean(current && /\.3dm$/i.test(lastFile?.name ?? ''));
  function setImportBusy(value) {
    busy = value;
    workspace.setAttribute('aria-busy', String(value));
    workspace.inert = value;
    for (const control of [$('openFile'), $('openFileZone'), $('openProject'), $('loadSample'), $('loadSampleZone')])
      control.disabled = value;
    unitSelect.disabled = value || !lastFile;
    saveProject.disabled = value || !current;
    replaceRhinoModel.disabled = value || !canReplaceRhino();
    projectModelSource.hidden = !lastFile;
    projectModelSource.textContent = lastFile ? 'Source model · ' + lastFile.name : '';
    rhinoLink.sync();
  }
  function loadingModel(message, done, total) {
    say(message, 'loading');
    const progress = document.createElement('progress');
    progress.className = 'studio-progress';
    progress.setAttribute('aria-label', 'Model import progress');
    if (total > 0) {
      progress.max = total;
      progress.value = done;
    }
    status.append(progress);
  }
  const yieldForImport = () => new Promise((resolve) => setTimeout(resolve, 20));

  // Hand a finished model to the workspace and rebuild the layer list.
  function show(model, label, { identity, reinterpret = false, project = null, replacement = null } = {}) {
    const unitRatio = reinterpret ? model.units.metresPerUnit / current.units.metresPerUnit : 1;
    const reuse = Boolean(reinterpret || replacement);
    current = model;
    viewerLayersChanged = false;
    controls.inert = false;
    dropZone.hidden = true;
    $('skipViewport').hidden = false;
    fileName.hidden = false;
    fileName.textContent = label;
    fileName.title = label;
    openDrawingWorkspace(model, { fresh: !reuse, identity, project: project?.drawings, replace: Boolean(replacement) });
    buildLayerList(model);
    if (reuse) {
      if (viewer.ok) viewer.setModel(model, false, unitRatio);
    } else if (viewer.ok) {
      for (const id of ['modeNav', 'modeDraw']) $(id).disabled = false;
      setMode('nav');
      viewer.setModel(model, true);
      if (Number.isInteger(model.initialAxonometric)) viewer.axo(model.initialAxonometric);
      if (project?.navigation) {
        viewer.restoreProject(project.navigation);
        const lines = viewer.lines;
        for (const box of document.querySelectorAll('#navLines [data-line]')) box.checked = lines[box.dataset.line];
        $('navCreaseAngle').value = lines.creaseAngle;
        $('navCreaseOut').textContent = `${lines.creaseAngle}°`;
      }
      if (project?.mode === 'draw') setMode('draw');
    } else setMode('draw');
    const { units } = model;
    unitSelect.value = units.choice;
    const unitSource = { file: 'from file', override: 'override', assumed: 'assumed', sample: 'sample' }[units.source];
    const unitNote = `${units.label} (${unitSource})`;
    const fileNote = units.source !== 'file' && units.fileLabel ? ` File specifies ${units.fileLabel.toLowerCase()}.` : '';
    const unitsUsed = $('modelUnitsUsed');
    unitsUsed.textContent = `Using ${unitNote.toLowerCase()}.${fileNote}`;
    unitsUsed.hidden = false;
    const height = model.height > 0 && model.height < 1
      ? `${(model.height * 1000).toLocaleString(undefined, { maximumSignificantDigits: 4 })} mm`
      : `${model.height.toFixed(1)} m`;
    const source = replacement ? `Model updated from ${replacement}` : label;
    const summary = `${source}: ${model.layers.length} layer${model.layers.length === 1 ? '' : 's'}, ${model.triangleCount.toLocaleString()} triangles, ${height} tall · ${unitNote}.`;
    showMessage($('importStatus'), summary, model.warnings);
    fileDetails.hidden = false;
    say('');
  }

  openDrawingWorkspace.onApplyLayers = () => {
    buildLayerList(current);
    viewerLayersChanged = viewer.ok;
  };
  openDrawingWorkspace.onOpenSavedView = () => {
    if (mode === 'nav') setMode('draw');
  };

  function refreshLayerGeometry(model) {
    openDrawingWorkspace(model, { fresh: false });
    if (viewer.ok && mode === 'nav') viewer.setModel(model, false);
    else viewerLayersChanged = viewer.ok;
  }

  function buildLayerList(model) {
    $('layerCount').textContent = model.layers.length;
    layerList.replaceChildren(
      ...model.layers.map((layer) => {
        const row = document.createElement('div'),
          visibility = document.createElement('label'),
          box = document.createElement('input'),
          swatch = document.createElement('span'),
          color = document.createElement('input'),
          reset = document.createElement('button');
        const original = '#' + layer.color.map((channel) => Math.round(channel * 255).toString(16).padStart(2, '0')).join('');
        row.className = 'layer-row';
        box.type = 'checkbox';
        box.checked = layer.visible;
        box.onchange = () => {
          layer.visible = box.checked;
          refreshLayerGeometry(model);
        };
        const count = layer.triangles ? `${layer.triangles.toLocaleString()} triangles` : `${layer.segments} lines`;
        visibility.title = `${layer.label} · ${count}`;
        visibility.append(box, layer.label);
        swatch.className = 'swatch';
        swatch.style.backgroundColor = original;
        swatch.title = `Original colour · ${original}`;
        swatch.setAttribute('role', 'img');
        swatch.setAttribute('aria-label', `Original colour for ${layer.label}, ${original}`);
        color.type = 'color';
        color.setAttribute('aria-label', `Colour for ${layer.label}`);
        reset.type = 'button';
        reset.className = 'layer-colour-reset';
        reset.textContent = 'Reset colour';
        reset.setAttribute('aria-label', `Reset colour for ${layer.label}`);
        function syncColor() {
          color.value = layer.overrideColor || original;
          color.title = `Current colour · ${color.value}`;
          reset.hidden = !layer.overrideColor;
        }
        color.onchange = () => {
          layer.overrideColor = color.value === original ? '' : color.value;
          syncColor();
          refreshLayerGeometry(model);
        };
        reset.onclick = () => {
          color.focus();
          layer.overrideColor = '';
          syncColor();
          refreshLayerGeometry(model);
        };
        syncColor();
        row.append(visibility, swatch, color, reset);
        return row;
      })
    );
  }

  // Read a user-chosen model or a model embedded in a project.
  async function readModel(file, unitChoice, options) {
    if (!file) {
      loadingModel('Building the sample model…');
      await yieldForImport();
      return sampleModel();
    }
    const base = file.name.replace(PROJECT_MODEL_EXTENSION, '');
    if (/\.obj$/i.test(file.name)) {
      loadingModel('Reading ' + file.name + '…');
      const contents = await file.text();
      loadingModel('Building geometry…');
      await yieldForImport();
      return importObj(contents, base, unitChoice);
    }
    if (/\.ifc$/i.test(file.name)) {
      loadingModel('Loading the IFC reader…');
      const reader = await loadIfc();
      loadingModel('Building IFC geometry…');
      await yieldForImport();
      return importIfc(reader, new Uint8Array(await file.arrayBuffer()), base, unitChoice);
    }
    if (/\.(gltf|glb)$/i.test(file.name)) {
      loadingModel('Reading glTF geometry…');
      await yieldForImport();
      return importGltf(file, base, unitChoice);
    }
    if (!/\.3dm$/i.test(file.name)) throw Error('Choose a .3dm, .obj, .ifc, .gltf, .glb, or .fixboi file.');
    loadingModel('Loading the Rhino reader…');
    const rhino = await timed(loadRhino(), 45000);
    loadingModel('Reading ' + file.name + '…');
    const bytes = new Uint8Array(await file.arrayBuffer());
    return importRhino(rhino, bytes, base, unitChoice, (done, total) =>
      loadingModel(`Building geometry… ${done} of ${total} objects`, done, total), options);
  }

  async function openFile(file, { unitChoice = 'auto', reinterpret = false, files = [file] } = {}) {
    if (busy || !file) return;
    setImportBusy(true);
    unitSelect.value = unitChoice;
    try {
      let project = null;
      if (PROJECT_EXTENSION.test(file.name)) {
        loadingModel('Reading project…');
        project = await readDrawingProject(file);
      }
      const modelFile = project ? project.modelFile : /\.gltf$/i.test(file.name) ? await portableGltf(file, files) : file;
      const reference = reinterpret ? current.sourceReference : project?.sourceReference;
      const model = await readModel(modelFile, project?.units ?? unitChoice, { reference, reinterpret });
      loadingModel('Preparing the model view…');
      await yieldForImport();
      const identity = project ? `project:${project.id}` : JSON.stringify([file.name, file.size, file.lastModified]);
      const label = reinterpret ? fileName.textContent : file.name;
      show(model, label, { identity, reinterpret, project });
      lastFile = modelFile;
      if (!reinterpret) {
        rhinoLink.clear();
        projectId = project?.id ?? null;
        projectName = project ? file.name.replace(PROJECT_EXTENSION, '') : '';
      }
      return true;
    } catch (error) {
      unitSelect.value = current?.units.choice ?? 'auto';
      console.error('Import failed', error);
      drawingStudioFeedback.record('import');
      say(
        'Could not open ' + file.name + ': ' + (error && error.message ? error.message : error),
        'error',
        /\.3dm$/i.test(file.name) && /download|fetch|import|network/i.test(String(error && error.message))
          ? ['The Rhino reader loads from a CDN, so an internet connection is needed the first time. An .obj file or the sample works offline.']
          : []
      );
    } finally {
      setImportBusy(false);
    }
  }

  async function openSample() {
    if (busy) return;
    setImportBusy(true);
    try {
      const model = await readModel(null);
      loadingModel('Preparing the model view…');
      await yieldForImport();
      show(model, model.name, { identity: 'sample:valentine' });
      lastFile = null;
      projectId = null;
      projectName = '';
      rhinoLink.clear();
    } catch (error) {
      console.error('Sample failed', error);
      say('Could not build the sample: ' + error.message, 'error');
    } finally {
      setImportBusy(false);
    }
  }

  async function replaceRhinoFile(file, unitChoice = 'auto') {
    if (busy || !file || !canReplaceRhino()) return;
    if (!/\.3dm$/i.test(file.name)) {
      say('Choose a Rhino .3dm file to replace the model.', 'error');
      return;
    }
    setImportBusy(true);
    try {
      // Parse the revision first so an unreadable file leaves the working model and project intact.
      const model = await readModel(file, unitChoice, { reference: current.sourceReference });
      const name = projectName || current.name;
      show(model, fileName.textContent, { replacement: file.name });
      projectName = name;
      lastFile = file;
      return true;
    } catch (error) {
      console.error('Rhino replacement failed', error);
      drawingStudioFeedback.record('replace Rhino model');
      say('Could not replace the Rhino model: ' + error.message, 'error');
    } finally {
      setImportBusy(false);
    }
  }

  const rhinoLink = createRhinoLink({
    isBusy: () => busy,
    replace: (file) => replaceRhinoFile(file, current?.units.choice)
  });

  saveProject.onclick = () => {
    if (!current || busy) return;
    try {
      projectId ??= projectIdentifier();
      const project = makeDrawingProject(projectId, {
        drawings: openDrawingWorkspace.projectState(),
        mode,
        units: current.units.choice,
        sourceReference: current.sourceReference,
        navigation: viewer.ok ? viewer.projectState() : null
      }, lastFile);
      const name = (projectName || current.name).replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').trim() || 'Drawing Studio';
      downloadBlob(project, PROJECT_FILE_TYPE, `${name}.fixboi`);
      closeFileMenu(true);
    } catch (error) {
      console.error('Project save failed', error);
      drawingStudioFeedback.record('save project');
      say('Could not save the project: ' + error.message, 'error');
    }
  };

  function closeHeaderMenu(menu, restoreFocus = false) {
    if (!menu.open) return;
    menu.open = false;
    if (restoreFocus) menu.querySelector('summary').focus();
  }
  function closeFileMenu(restoreFocus = false) {
    closeHeaderMenu(fileMenu, restoreFocus);
  }
  document.addEventListener('pointerdown', (event) => {
    for (const menu of [fileMenu, helpMenu]) {
      if (!menu.contains(event.target)) closeHeaderMenu(menu);
    }
  });
  for (const menu of [fileMenu, helpMenu]) {
    menu.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && menu.open) {
        event.preventDefault();
        closeHeaderMenu(menu, true);
      }
    });
    menu.addEventListener('focusout', (event) => {
      if (event.relatedTarget && !menu.contains(event.relatedTarget)) closeHeaderMenu(menu);
    });
  }
  fileDetails.onclick = () => {
    closeFileMenu(true);
    $('fileDetailsDialog').showModal();
  };
  $('openCredits').onclick = () => {
    closeFileMenu(true);
    $('studioCredits').showModal();
  };
  feedbackButton.onclick = () => {
    closeHeaderMenu(feedbackButton.closest('details'), true);
    drawingStudioFeedback.open();
  };
  function syncDesktopMenus() {
    if (!window.studioWindow) return;
    helpMenu.hidden = $('desktopFileActions').hidden = false;
    $('desktopCheckUpdates').before(feedbackButton);
  }
  window.addEventListener('studio-file-access-ready', syncDesktopMenus);
  syncDesktopMenus();
  $('desktopCheckUpdates').onclick = () => {
    closeHeaderMenu(helpMenu, true);
    window.studioWindow?.checkForUpdates();
  };
  $('desktopQuit').onclick = () => window.studioWindow?.quit();
  // Controls
  $('modeNav').onclick = () => mode !== 'nav' && setMode('nav');
  $('modeDraw').onclick = () => mode !== 'draw' && setMode('draw');
  $('navToDrawing').onclick = () => {
    setMode('draw', true);
    $('drawingSheet').focus({ preventScroll: true });
  };
  $('navExtents').onclick = () => viewer.zoomExtents();
  // "Set orbit centre" arms the next click on the 3D view; it disarms itself once a point is picked.
  if (viewer.ok) {
    for (const box of document.querySelectorAll('#navLines [data-line]'))
      box.onchange = () => viewer.setLines({ [box.dataset.line]: box.checked });
    $('navCreaseAngle').oninput = (event) => {
      $('navCreaseOut').textContent = `${event.target.value}°`;
      viewer.setLines({ creaseAngle: Number(event.target.value) });
    };
    const orientationStatus = $('navOrientationStatus');
    $('syncNavOrientations').onclick = () => {
      viewer.syncOrientations();
      orientationStatus.textContent = 'Direction copied to the 3D projections.';
      orientationStatus.hidden = false;
    };
    const showHeading = createViewCompass($('navAxoCompass'), (heading) => {
      const el = viewer.snapshot().el;
      if (el > Math.PI / 2 - 0.001) viewer.plan(heading);
      else if (el === 0 && viewer.activeAxo === null) viewer.elevation(heading);
      else viewer.axo(heading / 45);
    });
    const syncNavCompass = () => {
      orientationStatus.hidden = true;
      const { az, el } = viewer.snapshot();
      const axo = viewer.activeAxo !== null;
      const elevation = el === 0 && !axo;
      const plan = el > Math.PI / 2 - 0.001 && !axo;
      $('navViewContext').textContent = axo ? 'Axonometric' : elevation ? 'Elevation' : plan ? 'Plan' : 'Orbit';
      $('navAxoCompass').setAttribute('aria-label', plan ? '3D plan orientation compass' : '3D view direction compass');
      showHeading(axo || elevation || plan ? compassHeading(az + (plan ? Math.PI : 0)) : null, plan);
      document.querySelector('#navStage [data-view="iso"]').setAttribute('aria-pressed', String(axo));
      document.querySelector('#navStage [data-view="elevation"]').setAttribute('aria-pressed', String(elevation));
      document.querySelector('#navStage [data-view="top"]').setAttribute('aria-pressed', String(plan));
    };
    viewer.onMove = syncNavCompass;
    syncNavCompass();
    const setFocus = $('navSetFocus');
    viewer.onPick = () => setFocus.setAttribute('aria-pressed', 'false');
    setFocus.onclick = () => {
      const on = setFocus.getAttribute('aria-pressed') !== 'true';
      setFocus.setAttribute('aria-pressed', String(on));
      viewer.setPicking(on);
    };
  }
  for (const button of document.querySelectorAll('[data-view]'))
    button.onclick = () => viewer.preset(button.dataset.view);
  $('navStatus').textContent = 'Drag to orbit · Shift-drag to pan · Scroll to zoom';
  if (!viewer.ok) $('modeNav').hidden = $('modeDraw').hidden = true;
  setMode(viewer.ok ? 'nav' : 'draw');
  async function pickFile(accept, mode) {
    closeFileMenu(true);
    if (window.studioFileAccess) {
      await openStudioFiles(await desktopFileCall('chooseFiles', mode), mode === 'replace');
      return;
    }
    if (mode === 'replace') {
      replaceRhinoInput.click();
      return;
    }
    fileInput.accept = accept;
    fileInput.click();
  }
  function openSelection(selection) {
    const files = Array.from(selection);
    const model = files.find((file) => PROJECT_MODEL_EXTENSION.test(file.name) || PROJECT_EXTENSION.test(file.name));
    if (files.length) openFile(model ?? files[0], { files });
  }
  async function openStudioFiles(entries, replace = false) {
    resetDropZone();
    if (!entries.length) return;
    let retained = null;
    try {
      const entry = entries.find(({ name }) => PROJECT_MODEL_EXTENSION.test(name) || PROJECT_EXTENSION.test(name)) ?? entries[0];
      const file = await readStudioFile(entry);
      // A glTF can refer to other selected files. Other formats and projects carry their own data.
      const files = /\.gltf$/i.test(entry.name)
        ? await Promise.all(entries.map((candidate) => candidate === entry ? file : readStudioFile(candidate)))
        : [file];
      const opened = replace ? await replaceRhinoFile(file) : await openFile(file, { files });
      if (!opened) return;
      if (replace) rhinoLink.clear();
      if (entry.rhinoSource && RHINO_LINK_FILE.test(file.name)) {
        rhinoLink.set(desktopRhinoSource(entry), entry.revision);
        retained = entry;
      }
    } catch (error) {
      say(error.message, 'error');
    } finally {
      for (const entry of entries)
        if (entry !== retained && entry.rhinoSource) window.studioFileAccess?.releaseRhino(entry.rhinoSource);
    }
  }
  if (desktop) {
    window.openStudioFiles = openStudioFiles;
    window.openStudioPrint = () => {
      if (mode === 'draw' && !busy) openDrawingWorkspace.openPrint();
    };
  }
  $('openFile').onclick = () => pickFile(MODEL_FILE_ACCEPT + ',.bin', 'model');
  $('openProject').onclick = () => pickFile('.fixboi', 'project');
  replaceRhinoModel.onclick = () => pickFile('.3dm', 'replace');
  $('linkRhinoModel').onclick = async () => {
    closeFileMenu(true);
    let source, retained = false;
    try {
      source = await chooseRhinoSource();
      if (!source || busy) return;
      const snapshot = await source.inspect();
      if (!snapshot?.revision) throw Error('The selected Rhino file is unavailable.');
      if (canReplaceRhino()) {
        rhinoLink.set(source, null, snapshot);
      } else {
        if (!await openFile(await source.read(snapshot))) return;
        rhinoLink.set(source, snapshot.revision);
      }
      retained = true;
    } catch (error) {
      if (error.name !== 'AbortError') say('Could not link the Rhino file: ' + error.message, 'error');
    } finally {
      if (!retained) source?.release?.();
    }
  };
  replaceRhinoInput.onchange = async () => {
    const file = replaceRhinoInput.files[0];
    replaceRhinoInput.value = '';
    if (await replaceRhinoFile(file)) rhinoLink.clear();
  };
  $('openFileZone').onclick = () => pickFile(MODEL_FILE_ACCEPT + ',.bin,.fixboi', 'all');
  $('loadSample').onclick = () => {
    closeFileMenu(true);
    openSample();
  };
  $('loadSampleZone').onclick = openSample;
  fileInput.onchange = () => {
    openSelection(fileInput.files);
    fileInput.value = '';
  };
  // Changing the unit re-reads the last file so the new scale applies.
  unitSelect.onchange = () => {
    if (lastFile) openFile(lastFile, { unitChoice: unitSelect.value, reinterpret: true });
  };

  // Drag and drop anywhere on the page.
  let depth = 0;
  function resetDropZone() {
    depth = 0;
    dropZone.classList.remove('dragging');
    dropZone.hidden = Boolean(current);
  }
  window.addEventListener('dragenter', (event) => {
    if (!event.dataTransfer?.types.includes('Files')) return;
    event.preventDefault();
    depth++;
    dropZone.hidden = false;
    dropZone.classList.add('dragging');
  });
  window.addEventListener('dragover', (event) => event.preventDefault());
  window.addEventListener('dragleave', () => {
    if (--depth > 0) return;
    resetDropZone();
  });
  window.addEventListener('drop', (event) => {
    event.preventDefault();
    resetDropZone();
    openSelection(event.dataTransfer.files);
  });
})();
