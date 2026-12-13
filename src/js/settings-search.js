// Search the existing property controls. Choosing a result reveals and focuses the
// control without changing its value, including settings in the other workspace.
(() => {
  const dock = $('drawingControls');
  const field = $('settingsQuery');
  const list = $('settingsMatches');
  const message = $('settingsMessage');
  const fold = (text) => text.toLowerCase().replaceAll('colour', 'color').replaceAll('centre', 'center')
    .replaceAll('storey', 'story').replace(/[^a-z0-9]+/g, ' ').trim();
  // Supply domain terms and a useful destination when a setting needs a prerequisite.
  const labels = {
    drawingPaper: ['Paper size', 'sheet format letter tabloid A4 A3 A2 A1 A0 ARCH A B C D E E1 E2 E3 custom'],
    drawingPaperColor: ['Paper colour', 'background'],
    drawingTitle: ['Sheet title', 'title block'],
    drawingViewTitle: ['View title', 'drawing name label title block'],
    drawingNumber: ['Sheet number', 'drawing page number title block'],
    drawingShowNorthArrow: ['North arrow', 'compass title block annotation'],
    drawingShowScaleBar: ['Scale bar', 'scale ruler graphic title block annotation'],
    drawingRendering: ['Rendering', 'linework hybrid shading flat model colours'],
    drawingGlazing: ['See through glazing', 'glass transparency', 'drawingRendering', 'Available when visible layers contain glazing.'],
    drawingPenMode: ['Line weight assignment', 'pen stroke thickness print weights camera distance Rhino layers'],
    drawingPenCount: ['Number of pens', 'line widths line weights', 'drawingPenMode', 'Choose a custom pen assignment to set the number of pens.'],
    drawingInkColor: ['Set all pen colours', 'stroke ink black'],
    drawingVolumeKind: ['Clipping object shape', 'add cutter sphere spheroid box rectangular prism mesh model object'],
    drawingVolumeSource: ['Clipping source object', 'closed mesh cutter', 'drawingVolumeKind', 'Choose Model object to select a source.'],
    drawingVolumeMode: ['Clipping object keep mode', 'inside outside union include exclude', 'drawingVolumeKind', 'Add a clipping object to choose what to keep.'],
    addDrawingPlane: ['Add clipping plane', 'plan section horizontal vertical cut'],
    drawingPlaneAxis: ['Clipping plane orientation', 'horizontal vertical section', 'addDrawingPlane', 'Add or select a clipping plane to edit its orientation.'],
    drawingPlaneOffset: ['Clipping plane offset', 'move cut position', 'addDrawingPlane', 'Add or select a clipping plane to set its offset.'],
    drawingPlaneTilt: ['Clipping plane normal elevation', 'rotate tilt gumball', 'addDrawingPlane', 'Add or select a clipping plane to change its tilt.'],
    drawingSectionProjection: ['Section projection', 'perspective orthographic', 'alignDrawingPlane', 'Align the view to a plane to set the section projection.'],
    drawingSectionLensNumber: ['Perspective lens', 'focal length mm', 'drawingSectionProjection', 'Choose Section perspective to adjust the lens.'],
    drawingCutTreatment: ['Cut fill and hatch', 'cut solids poche treatment pattern crosshatch diagonal solid', 'drawingVolumeKind', 'Add a cut to choose how to fill or hatch exposed faces.'],
    drawingHatchSpacing: ['Hatch spacing', 'interval distance millimetres pattern', 'drawingCutTreatment', 'Choose a hatch treatment to set its spacing.'],
    siteGroundMode: ['Ground source', 'terrain earth soil grade topography elevation ground line ground hatch', 'siteSectionControls', 'Open an Elevation or a vertical section to add ground.'],
    siteWaterMode: ['Water source', 'waterline water level basin canal pond lake water hatch', 'siteSectionControls', 'Open an Elevation or a vertical section to add water.'],
    drawingStorey: ['Storey height', 'floor levels plan set'],
    drawingPlanSheet: ['Plans on sheet', 'floor set plans layout', 'drawingPaper', 'Switch the drawing to Plan to arrange floor plans.'],
  };

  function labelOf(control) {
    const label = control.labels?.[0];
    if (!label) return control.matches('summary, button') ? control.textContent.trim() : '';
    const copy = label.cloneNode(true);
    copy.querySelectorAll('input, select, output, .hint').forEach((element) => element.remove());
    return copy.textContent.trim();
  }

  function entry(control, tab, mode, category, [name, terms = '', fallback, hint] = []) {
    if (!name) name = control.getAttribute('aria-label') || labelOf(control);
    if (!name) return null;
    return { control, tab, mode, category, name, title: fold(name),
      keywords: fold([name, category, terms, control.title].join(' ')), fallback, hint };
  }

  function entries() {
    const result = [...dock.querySelectorAll('.inspector-pane')].flatMap((pane) => {
      const nav = !!pane.closest('#modelInspector');
      const tab = $(pane.getAttribute('aria-labelledby'));
      const category = (nav ? '3D Model' : 'Drawing Sheet') + ' › ' + tab.textContent.trim();
      return [...pane.querySelectorAll('input:not([type=hidden]), select, summary, button[id]')]
        .map((control) => entry(control, tab, nav ? 'modeNav' : 'modeDraw', category, labels[control.id]));
    });
    result.push(entry($('drawingScale'), null, 'modeDraw', 'Drawing Sheet › Toolbar',
      ['Drawing scale', 'ratio print match view 1:50 1:100 auto fit']));
    result.push(entry($('unitSelect'), null, null, 'File',
      ['Model units', 'scale measurement metres millimetres feet inches']));
    return result.filter(Boolean);
  }

  let results = [], selected = 0;
  function status(text) {
    message.textContent = text;
    message.hidden = !text;
  }

  function close() {
    list.hidden = true;
    field.setAttribute('aria-expanded', 'false');
    field.removeAttribute('aria-activedescendant');
  }

  function activate(index) {
    selected = index;
    for (const [i, row] of Array.from(list.children).entries())
      row.setAttribute('aria-selected', String(i === selected));
    const row = list.children[selected];
    field.setAttribute('aria-activedescendant', row.id);
    row.scrollIntoView({ block: 'nearest' });
  }

  function update() {
    const query = fold(field.value);
    if (!query) {
      close();
      status('');
      return;
    }
    const words = query.split(' ');
    const score = ({ title }) => title === query ? 0 : title.startsWith(query) ? 1 :
      words.every((word) => title.includes(word)) ? 2 : 3;
    results = entries().filter(({ keywords }) => words.every((word) => keywords.includes(word)))
      .sort((a, b) => score(a) - score(b) || a.name.localeCompare(b.name));
    if (!results.length) {
      close();
      status('No matching settings.');
      return;
    }
    status('');
    list.replaceChildren(...results.map(({ name, category }, index) => {
      const row = document.createElement('div');
      row.id = 'settingsMatch' + index;
      row.setAttribute('role', 'option');
      row.dataset.index = index;
      row.append(Object.assign(document.createElement('span'), { textContent: name }),
        Object.assign(document.createElement('small'), { textContent: category }));
      return row;
    }));
    list.hidden = false;
    field.setAttribute('aria-expanded', 'true');
    activate(0);
  }

  const canFocus = (control) => control?.getClientRects().length && !control.disabled;
  function reveal({ control, mode, tab, category, fallback, hint }) {
    field.value = '';
    close();
    if (mode) $(mode).click();
    tab?.click();
    for (let details = control.parentElement.closest('details'); details; details = details.parentElement.closest('details'))
      details.open = true;
    const target = canFocus(control) ? control : canFocus($(fallback)) ? $(fallback) : tab;
    status(target === control ? '' : hint || `This setting is unavailable in the current ${category === 'File' ? 'file' : 'view'}.`);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: 'nearest' });
  }

  field.addEventListener('input', update);
  field.addEventListener('focus', update);
  field.addEventListener('blur', close);
  field.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && (field.value || !message.hidden)) {
      event.preventDefault();
      event.stopPropagation();
      field.value = '';
      update();
    } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && !list.hidden) {
      event.preventDefault();
      activate((selected + (event.key === 'ArrowDown' ? 1 : -1) + results.length) % results.length);
    } else if (event.key === 'Enter' && !list.hidden) {
      event.preventDefault();
      reveal(results[selected]);
    }
  });
  list.addEventListener('pointerdown', (event) => {
    if (event.target.closest('[role=option]')) event.preventDefault();
  });
  list.addEventListener('click', (event) => {
    const match = event.target.closest('[role=option]');
    if (match) reveal(results[Number(match.dataset.index)]);
  });
  document.addEventListener('keydown', (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.key.toLowerCase() !== 'k' ||
        field.closest('[inert]') || !canFocus(field) || document.querySelector('dialog[open]')) return;
    event.preventDefault();
    field.focus();
    field.select();
  });
})();
