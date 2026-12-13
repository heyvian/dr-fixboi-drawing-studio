function createSiteSectionEditor({ sheet, svg, controls, getSite, model, frame, camera, readable, onChange, stopPlacement }) {
  const guide = svg('path', { id: 'drawingSiteGuide', fill: 'none', stroke: '#53326f', 'stroke-width': 2,
    'stroke-linecap': 'round', 'vector-effect': 'non-scaling-stroke', 'pointer-events': 'none', 'aria-hidden': 'true', display: 'none' });
  sheet.append(guide);
  const fields = {};
  let tracing = null, listedModel, cursor;
  const available = $('siteSectionAvailability');

  function field(parent, label, name, control) {
    const row = document.createElement('label');
    row.textContent = label;
    row.className = 'drawing-view-field';
    control.id = name;
    row.append(control);
    parent.append(row);
    return control;
  }
  function select(options) {
    const node = document.createElement('select');
    node.append(...options.map(([value, label]) => new Option(label, value)));
    return node;
  }
  function input(type, min, max, step) {
    const node = document.createElement('input');
    node.type = type;
    if (type === 'number') Object.assign(node, { min, max, step, required: true });
    return node;
  }
  function button(text, callback) {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = text;
    node.onclick = callback;
    return node;
  }
  for (const kind of ['ground', 'water']) {
    const name = kind === 'ground' ? 'Ground' : 'Water', prefix = 'site' + name;
    const group = document.createElement('fieldset'), legend = document.createElement('legend');
    group.className = 'site-material';
    legend.textContent = name;
    group.append(legend);
    const mode = field(group, name + ' source', prefix + 'Mode', select([
      ['off', 'Off'], ['layer', kind === 'ground' ? 'Terrain layer' : 'Water layer'],
      ...(kind === 'ground' ? [['level', 'Flat elevation']] : []),
      ['trace', kind === 'ground' ? 'Traced ground line' : 'Water level and traced basin']
    ]));
    const layer = field(group, name + ' layer', prefix + 'Layer', select([]));
    const level = field(group, name + ' elevation (m)', prefix + 'Level', input('number', -1e7, 1e7, '.01'));
    const depth = kind === 'water'
      ? field(group, 'Surface hatch depth (m)', prefix + 'Depth', input('number', '.001', 1e7, '.001')) : null;
    const trace = button(kind === 'ground' ? 'Trace ground on sheet' : 'Trace basin on sheet', () => begin(kind));
    trace.id = prefix + 'Trace';
    const finish = button('Finish trace', commit);
    const undo = button('Undo point', () => { tracing?.points.pop(); paintTrace(); sync(); });
    const cancel = button('Cancel trace', () => cancelTrace());
    const actions = document.createElement('div');
    actions.className = 'drawing-plane-actions';
    actions.append(trace, finish, undo, cancel);
    group.append(actions);
    const status = document.createElement('p');
    status.className = 'hint';
    status.setAttribute('role', 'status');
    group.append(status);
    const style = document.createElement('details'), heading = document.createElement('summary');
    heading.textContent = name + ' line, fill and hatch';
    style.append(heading);
    const treatment = field(style, name + ' treatment', prefix + 'Treatment', select([
      ['hatch', 'Hatch'], ['solid', 'Solid fill'], ['both', 'Fill and hatch'], ['line', 'Line only']
    ]));
    const line = field(style, 'Boundary colour', prefix + 'Line', input('color'));
    const weight = field(style, 'Boundary weight (mm)', prefix + 'Weight', input('number', '.05', 3, '.01'));
    const fill = field(style, 'Fill colour', prefix + 'Fill', input('color'));
    const hatch = field(style, 'Hatch colour', prefix + 'Hatch', input('color'));
    const spacing = field(style, 'Hatch spacing (mm)', prefix + 'Spacing', input('number', '.5', 30, '.1'));
    group.append(style);
    controls.append(group);
    const entries = { mode, layer, level, ...(depth ? { depth } : {}), treatment, line, weight, fill, hatch, spacing };
    fields[kind] = { entries, actions, trace, finish, undo, cancel, status, style };
    for (const [key, control] of Object.entries(entries)) control.onchange = () => {
      if (!control.checkValidity()) { sync(); return; }
      getSite()[kind][key] = control.type === 'number' ? control.valueAsNumber : control.value;
      if (tracing) cancelTrace(false);
      sync();
      onChange();
    };
  }

  function sync() {
    const current = model(), picture = frame(), heading = camera();
    const ready = readable() && picture?.siteView === true;
    available.hidden = ready;
    for (const [kind, setup] of Object.entries(fields)) {
      const { entries, actions, trace, finish, undo, cancel, status, style } = setup;
      const item = getSite()[kind], { mode, treatment } = item;
      const hasHatch = treatment === 'hatch' || treatment === 'both';
      const hasFill = treatment === 'solid' || treatment === 'both';
      const editing = tracing?.kind === kind;
      if (listedModel !== current || (item.layer && ![...entries.layer.options].some(({ value }) => value === item.layer))) {
        const layers = (current?.layers ?? []).filter(({ triangles }) => triangles);
        const suggested = new Set(siteSuggestions(layers, kind).map(({ key }) => key));
        entries.layer.replaceChildren(new Option('Choose a layer…', ''),
          ...[...layers].sort((a, b) => Number(suggested.has(b.key)) - Number(suggested.has(a.key))).map(({ key, label }) =>
            new Option(label + (suggested.has(key) ? ' · Suggested' : ''), key)));
        if (item.layer && !layers.some(({ key }) => key === item.layer))
          entries.layer.append(new Option('Source layer unavailable', item.layer));
      }
      for (const [key, control] of Object.entries(entries)) {
        if (control.value !== String(item[key])) control.value = item[key];
        control.disabled = !ready;
      }
      entries.layer.parentElement.hidden = mode !== 'layer';
      entries.level.parentElement.hidden = mode !== (kind === 'ground' ? 'level' : 'trace');
      if (entries.depth) entries.depth.parentElement.hidden = mode !== 'layer';
      entries.hatch.parentElement.hidden = entries.spacing.parentElement.hidden = !hasHatch;
      entries.fill.parentElement.hidden = !hasFill;
      style.hidden = mode === 'off';
      actions.hidden = mode !== 'trace';
      trace.hidden = editing;
      finish.hidden = undo.hidden = cancel.hidden = !editing;
      trace.disabled = !ready;
      finish.disabled = !canCommit();
      undo.disabled = !tracing?.points.length;

      const attached = item.trace && siteTraceMatches(item.trace, heading, picture?.siteStation);
      let note = '';
      if (editing) note = kind === 'ground' ? 'Click along the ground from one side to the other. Enter finishes. Escape cancels.'
        : 'Click down one bank, along the bed, and up the other bank. Enter finishes. Escape cancels.';
      else if (ready && mode === 'trace' && !attached) note = item.trace
        ? 'This trace belongs to a different view or cut position.' : 'Trace a profile on the sheet to get started.';
      else if (ready && mode === 'trace' && kind === 'water' && attached && !picture.site.some((region) => region.kind === kind))
        note = 'For a visible water fill, trace both banks at or above the water level and the basin below it.';
      else if (ready && mode === 'layer' && item.layer && !picture.site.some((region) => region.kind === kind))
        note = 'The selected layer has no visible intersection in this sheet.';
      status.textContent = note;
      status.hidden = !note;
    }
    listedModel = current;
  }

  const point = (event) => new DOMPoint(event.clientX, event.clientY).matrixTransform(sheet.getScreenCTM().inverse());
  function canCommit() {
    const points = tracing?.points ?? [];
    return points.length >= 2 && Math.abs(points.at(-1)[0] - points[0][0]) > siteTolerance;
  }
  function begin(kind) {
    if (!readable() || !frame()?.siteView) return;
    stopPlacement();
    tracing = { kind, points: [], az: camera().az, station: frame().siteStation };
    cursor = null;
    sheet.dataset.siteTracing = 'true';
    sheet.focus({ preventScroll: true });
    paintTrace();
    sync();
  }
  function cancelTrace(refresh = true) {
    if (!tracing) return;
    tracing = cursor = null;
    delete sheet.dataset.siteTracing;
    guide.setAttribute('display', 'none');
    if (refresh) sync();
  }
  function commit() {
    if (!canCommit()) return;
    const { kind, ...trace } = tracing;
    getSite()[kind].trace = trace;
    cancelTrace();
    onChange();
    fields[kind].trace.focus({ preventScroll: true });
  }
  function paintTrace() {
    if (!tracing || !frame()) return;
    const { scale, originX, originY } = frame();
    const points = tracing.points.map(([x, y]) => [originX + x * scale, originY - y * scale]);
    const markers = points.map((p) => `M${p.join(' ')}h0`).join('');
    if (cursor && points.length) points.push(cursor);
    guide.setAttribute('d', (points.length ? 'M' + points.map((p) => p.join(' ')).join('L') : '') + markers);
    guide.setAttribute('display', 'inline');
  }
  function add(event) {
    const { x, y } = point(event), { crop, originX, originY, scale } = frame();
    if (x < crop.x || y < crop.y || x > crop.x + crop.width || y > crop.y + crop.height) return;
    const next = [(x - originX) / scale, (originY - y) / scale];
    const points = tracing.points, end = points.at(-1);
    const direction = points.length > 1 ? Math.sign(end[0] - points[0][0]) : 0;
    if (end && direction * (next[0] - end[0]) < -siteTolerance) return;
    points.push(next);
    paintTrace();
    sync();
  }
  for (const name of ['pointerdown', 'click', 'dblclick', 'keydown']) sheet.addEventListener(name, (event) => {
    if (!tracing) return;
    if (name === 'keydown' && !['Enter', 'Escape', 'Backspace'].includes(event.key)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (name === 'click' && event.detail === 1) add(event);
    if (name === 'dblclick' || event.key === 'Enter') commit();
    if (event.key === 'Escape') cancelTrace();
    if (event.key === 'Backspace') { tracing.points.pop(); paintTrace(); sync(); }
  }, true);
  sheet.addEventListener('pointermove', (event) => {
    if (!tracing) return;
    const { x, y } = point(event);
    cursor = [x, y];
    paintTrace();
  });
  sheet.addEventListener('pointerleave', () => {
    cursor = null;
    paintTrace();
  });
  return { sync, cancel: cancelTrace };
}
