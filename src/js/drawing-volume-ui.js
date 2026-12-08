function clippingGuideArrow() {
  const svg = (name, attributes = {}) => {
    const element = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    return element;
  };
  const group = svg('g', { class: 'clipping-guide-arrow' });
  group.append(svg('title'),
    svg('polyline', { class: 'clipping-arrow-halo' }),
    svg('polyline', { class: 'clipping-arrow-shape' }),
    svg('rect', { class: 'clipping-arrow-hit', x: -16, y: -10, width: 24, height: 20 }));
  return group;
}

function paintClippingArrow(arrow, [x, y], [dx, dy], magnification, length = 44) {
  const visible = Math.hypot(dx, dy) > 0.1 && magnification > 0;
  arrow.setAttribute('display', visible ? 'inline' : 'none');
  if (!visible) return;
  const degrees = Math.atan2(dy, dx) * 180 / Math.PI;
  const points = `${10 - length},0 0,0 -8,-5 0,0 -8,5`;
  for (const line of arrow.querySelectorAll('polyline')) line.setAttribute('points', points);
  arrow.setAttribute('transform', `translate(${x} ${y}) rotate(${degrees}) scale(${1 / magnification}) translate(${length} 0)`);
}

function readClippingVolumes(saved = {}) {
  const ids = new Set();
  const vector = (value) => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);
  const volumes = (Array.isArray(saved.volumes) ? saved.volumes : []).filter((item) => {
    if (!item || !Number.isSafeInteger(item.id) || item.id < 1 || ids.has(item.id)
      || !['box', 'spheroid', 'model'].includes(item.kind) || !vector(item.center) || !vector(item.size)
      || item.size.some((dimension) => dimension < 0.001)
      || (item.kind === 'model' && (typeof item.objectId !== 'string' || !item.objectId))) return false;
    ids.add(item.id);
    return true;
  }).map(({ id, kind, center, size, objectId }) => ({ id, kind, center: [...center], size: [...size],
    ...(kind === 'model' ? { objectId } : {}) }));
  const volumeMode = saved.volumeMode === 'inside' || (saved.volumeMode !== 'outside' && volumes.length)
    ? 'inside' : 'outside';
  return { volumes, volumeMode,
    selectedVolume: ids.has(saved.selectedVolume) ? saved.selectedVolume : volumes[0]?.id ?? null };
}

function projectCutGuide(drawing, point) {
  const { scale, originX, originY, basis: { right, up, back }, optics } = drawing;
  const view = [originX + scale * dot(point, right), originY - scale * dot(point, up), dot(point, back)];
  return (optics ? optics.project(view) : view).slice(0, 2);
}

function createClippingObjectEditor({ sheet, guides, settings, model, frame, showGuides, redraw, setOutputAvailable }) {
  const kind = $('drawingVolumeKind'), source = $('drawingVolumeSource'), selected = $('drawingVolumeSelection'),
    status = $('drawingVolumeStatus'), fields = $('drawingVolumeFields'), help = $('drawingVolumeGuideHelp');
  const centerInputs = [...$('drawingVolumeCenter').querySelectorAll('input')];
  const sizeInputs = [...$('drawingVolumeSize').querySelectorAll('input')];
  const active = () => settings().volumes.find((item) => item.id === settings().selectedVolume);
  const tags = { box: 'Box', spheroid: 'Spheroid', model: 'Model object' };
  let listedModel, listedObjects = new Map(), gesture = null;

  function message(text = '') {
    status.textContent = text;
    status.hidden = !text;
  }

  function format(item) {
    return item.kind === 'model' ? listedObjects.get(item.objectId)?.name ?? 'Source object unavailable' : tags[item.kind];
  }

  function sync() {
    if (listedModel !== model()) {
      listedModel = model();
      listedObjects = new Map((listedModel?.clippingObjects?.() ?? []).map((object) => [object.id, object]));
      source.replaceChildren(...[...listedObjects.values()].map(({ id, name, layer }, index) =>
        new Option(`${name === layer ? name : name + ' · ' + layer} (${index + 1})`, id)));
    }
    const state = settings(), item = active();
    selected.replaceChildren(...state.volumes.map((entry, index) => new Option(`${index + 1}. ${format(entry)}`, entry.id)));
    if (item) {
      selected.value = item.id;
      $('drawingVolumeMode').value = state.volumeMode;
      const [x, z, y] = item.center, [width, height, depth] = item.size;
      [-x, y, z, width, depth, height].forEach((value, index) => {
        [...centerInputs, ...sizeInputs][index].value = Number(value.toFixed(3));
      });
    }
    fields.hidden = !item;
    $('drawingVolumeSourceField').hidden = kind.value !== 'model';
    $('addDrawingVolume').disabled = !listedModel || (kind.value === 'model' && !listedObjects.size);
    if (item?.kind === 'model' && !modelVolumeShape(listedModel, item.objectId))
      message('The source object is missing or no longer forms a closed volume.');
  }

  function setKind() { message(); sync(); }
  kind.onchange = setKind;
  source.onchange = setKind;
  $('addDrawingVolume').onclick = () => {
    const state = settings(), current = model(), type = kind.value;
    const id = 1 + Math.max(0, ...state.volumes.map(({ id }) => id));
    const [bottom, top] = current.elevations, height = Math.max(0.1, top - bottom);
    const span = Math.max(0.1, Math.min(current.reach * 0.9, height * 0.65));
    let center = [0, (bottom + top) / 2, 0], size = [span, Math.min(span, height), span];
    const objectId = type === 'model' ? source.value : undefined;
    if (objectId) {
      const shape = modelVolumeShape(current, objectId);
      if (!shape) {
        message('Choose a closed solid with saved mesh geometry.');
        return;
      }
      ({ center, size } = shape);
    }
    state.volumes.push({ id, kind: type, center: [...center], size: [...size], ...(objectId ? { objectId } : {}) });
    state.selectedVolume = id;
    message();
    sync();
    redraw();
  };
  selected.onchange = () => {
    settings().selectedVolume = Number(selected.value);
    message(); sync(); paint();
  };
  $('removeDrawingVolume').onclick = () => {
    const state = settings();
    state.volumes = state.volumes.filter(({ id }) => id !== state.selectedVolume);
    state.selectedVolume = state.volumes[0]?.id ?? null;
    message(); sync(); redraw();
    (state.selectedVolume ? selected : $('addDrawingVolume')).focus();
  };
  $('drawingVolumeMode').onchange = (event) => { settings().volumeMode = event.target.value; redraw(); };
  for (const [index, axis] of [0, 2, 1].entries()) {
    centerInputs[index].onchange = (event) => {
      const value = event.target.valueAsNumber;
      if (Number.isFinite(value)) active().center[axis] = axis === 0 ? -value : value;
      sync(); redraw();
    };
    sizeInputs[index].onchange = (event) => {
      const value = event.target.valueAsNumber;
      if (Number.isFinite(value)) active().size[axis] = Math.max(0.001, value);
      sync(); redraw();
    };
  }

  const svg = (tag) => document.createElementNS('http://www.w3.org/2000/svg', tag);
  const wire = svg('path'), move = svg('circle'), resize = svg('circle');
  wire.classList.add('clipping-volume-wire');
  wire.setAttribute('clip-path', 'url(#drawingSheetClip)');
  wire.setAttribute('vector-effect', 'non-scaling-stroke');
  for (const [handle, name, action] of [[move, 'Move clipping object', 'move'], [resize, 'Resize clipping object', 'scale']]) {
    handle.setAttribute('tabindex', '0');
    handle.setAttribute('role', 'group');
    handle.setAttribute('aria-label', name);
    handle.setAttribute('data-volume-handle', action);
    handle.setAttribute('r', '7');
    handle.setAttribute('vector-effect', 'non-scaling-stroke');
  }
  const axes = [
    { key: 'x', index: 0, sign: -1 },
    { key: 'y', index: 2, sign: 1 },
    { key: 'z', index: 1, sign: 1 }
  ].map((axis) => {
    const arrow = clippingGuideArrow();
    const label = `Move clipping object along ${axis.key.toUpperCase()}`;
    arrow.dataset.volumeHandle = axis.key;
    arrow.setAttribute('role', 'group');
    arrow.setAttribute('tabindex', '0');
    arrow.setAttribute('aria-label', label);
    arrow.querySelector('title').textContent = label;
    return { ...axis, arrow };
  });
  guides.append(wire, move, resize, ...axes.map(({ arrow }) => arrow));

  function paint() {
    const item = gesture?.preview ?? active(), drawing = gesture?.drawing ?? frame();
    const available = item && drawing && showGuides();
    guides.setAttribute('display', available ? 'inline' : 'none');
    help.hidden = !available || Boolean(drawing.optics);
    if (!available) return;
    const { basis: { right, up }, optics } = drawing;
    const project = (point) => projectCutGuide(drawing, point);
    const paths = [];
    if (item.kind === 'spheroid') {
      for (let axis = 0; axis < 3; axis++) paths.push(Array.from({ length: 48 }, (_, i) => {
        const angle = i * Math.PI / 24, point = [...item.center];
        point[(axis + 1) % 3] += Math.cos(angle) * item.size[(axis + 1) % 3] / 2;
        point[(axis + 2) % 3] += Math.sin(angle) * item.size[(axis + 2) % 3] / 2;
        return project(point);
      }));
    } else if (item.kind === 'model') {
      const triangles = modelVolumeShape(listedModel, item.objectId)?.triangles ?? [];
      const stride = Math.max(1, Math.ceil(triangles.length / 700));
      for (let i = 0; i < triangles.length; i += stride) {
        const path = triangles[i].map((corner) => project(corner.map((value, axis) =>
          item.center[axis] + value * item.size[axis] / 2)));
        paths.push([...path, path[0]]);
      }
    } else {
      const vertices = Array.from({ length: 8 }, (_, i) => project(item.center.map((value, axis) =>
        value + (i & (1 << axis) ? 1 : -1) * item.size[axis] / 2)));
      for (const i of [0, 1, 2, 3, 4, 5, 6, 7]) for (const axis of [1, 2, 4])
        if (!(i & axis)) paths.push([vertices[i], vertices[i | axis]]);
    }
    wire.setAttribute('d', paths.map((path) => 'M' + path.join('L') + (item.kind === 'spheroid' ? 'Z' : '')).join(''));
    const handles = !optics && paths.length > 0;
    for (const handle of [move, resize, ...axes.map(({ arrow }) => arrow)])
      handle.setAttribute('display', handles ? 'inline' : 'none');
    if (!handles) return;
    const center = project(item.center);
    const outer = paths.flat().reduce((best, p) => p[0] - p[1] > best[0] - best[1] ? p : best);
    for (const [handle, point] of [[move, center], [resize, outer]]) {
      handle.setAttribute('cx', point[0]);
      handle.setAttribute('cy', point[1]);
    }
    const matrix = sheet.getScreenCTM();
    const magnification = matrix ? Math.hypot(matrix.a, matrix.b) : 0;
    const drawn = [];
    for (const { index, sign, arrow } of axes) {
      const direction = [sign * right[index], -sign * up[index]];
      const length = Math.hypot(...direction);
      const unit = direction.map((value) => value / length);
      const collinear = drawn.filter(([x, y]) => unit[0] * x + unit[1] * y > 0.96).length;
      paintClippingArrow(arrow, center, direction, magnification, 44 + collinear * 24);
      if (length > 0.1) drawn.push(unit);
    }
  }

  const onSheet = (event) => new DOMPoint(event.clientX, event.clientY).matrixTransform(sheet.getScreenCTM().inverse());
  guides.addEventListener('pointerdown', (event) => {
    const handle = event.target.closest('[data-volume-handle]'), action = handle?.dataset.volumeHandle;
    const item = active(), drawing = frame();
    if (!action || !item || !drawing || event.button !== 0 || gesture) return;
    event.preventDefault();
    event.stopPropagation();
    handle.focus({ preventScroll: true });
    handle.setPointerCapture(event.pointerId);
    gesture = { id: event.pointerId, action, axis: axes.find(({ key }) => key === action)?.index,
      item, drawing, start: onSheet(event), preview: item,
      center: [Number(move.getAttribute('cx')), Number(move.getAttribute('cy'))] };
    setOutputAvailable(false);
  });
  guides.addEventListener('pointermove', (event) => {
    if (gesture?.id !== event.pointerId) return;
    const { drawing: { scale, basis: { right, up } }, item, start, action, center, axis } = gesture;
    const at = onSheet(event), dx = at.x - start.x, dy = at.y - start.y;
    if (action === 'scale') {
      const factor = Math.hypot(at.x - center[0], at.y - center[1]) / Math.max(1, Math.hypot(start.x - center[0], start.y - center[1]));
      gesture.preview = { ...item, size: item.size.map((value) => Math.max(0.001, value * factor)) };
    } else if (axis !== undefined) {
      const moved = [...item.center];
      moved[axis] += (dx * right[axis] - dy * up[axis]) / (scale * (right[axis] ** 2 + up[axis] ** 2));
      gesture.preview = { ...item, center: moved };
    } else {
      gesture.preview = { ...item, center: item.center.map((value, i) => value + (dx * right[i] - dy * up[i]) / scale) };
    }
    paint();
  });
  guides.addEventListener('pointercancel', (event) => {
    if (gesture?.id === event.pointerId) gesture.preview = gesture.item;
  });
  guides.addEventListener('lostpointercapture', (event) => {
    if (gesture?.id !== event.pointerId) return;
    const { item, preview } = gesture;
    gesture = null;
    if (settings().volumes.includes(item)) Object.assign(item, preview);
    sync(); redraw();
  });
  guides.addEventListener('keydown', (event) => {
    const axis = axes.find(({ arrow }) => arrow === event.target), item = active();
    const direction = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
    if (!axis || !item || !direction || gesture) return;
    event.preventDefault();
    event.stopPropagation();
    item.center[axis.index] += axis.sign * direction * (event.shiftKey ? 1 : 0.1);
    sync(); redraw();
  });
  return { sync, paint };
}
