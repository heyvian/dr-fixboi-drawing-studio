// Section profiles use horizontal distance and elevation in model metres.
const SITE_MATERIALS = {
  ground: { fill: '#e9e0d3', hatch: '#a08b73', line: '#614f3d', spacing: 3, weight: .5 },
  water: { fill: '#deedf3', hatch: '#719bad', line: '#356679', spacing: 2, weight: .2 }
};
const siteTolerance = 1e-7;
const siteNumber = (value, fallback, min, max) => Number.isFinite(value) ? clamp(value, min, max) : fallback;

function readSiteSection(saved) {
  return Object.fromEntries(Object.entries(SITE_MATERIALS).map(([kind, defaults]) => {
    const item = saved?.[kind] ?? {};
    const modes = kind === 'ground' ? ['off', 'layer', 'level', 'trace'] : ['off', 'layer', 'trace'];
    const valid = (pair) => Array.isArray(pair) && pair.length === 2 && pair.every(Number.isFinite);
    const trace = item.trace;
    return [kind, {
      mode: modes.includes(item.mode) ? item.mode : 'off',
      layer: typeof item.layer === 'string' ? item.layer : '',
      level: siteNumber(item.level, 0, -1e7, 1e7),
      depth: siteNumber(item.depth, 1, .001, 1e7),
      treatment: ['line', 'hatch', 'solid', 'both'].includes(item.treatment) ? item.treatment : 'hatch',
      ...Object.fromEntries(['fill', 'hatch', 'line'].map((key) =>
        [key, /^#[0-9a-f]{6}$/i.test(item[key]) ? item[key] : defaults[key]])),
      spacing: siteNumber(item.spacing, defaults.spacing, .5, 30),
      weight: siteNumber(item.weight, defaults.weight, .05, 3),
      trace: Number.isFinite(trace?.az) && Number.isFinite(trace.station) &&
        Array.isArray(trace.points) && trace.points.length >= 2 && trace.points.every(valid)
        ? { az: trace.az, station: trace.station, points: trace.points.map((point) => point.slice()) } : null
    }];
  }));
}

function siteSuggestions(layers, kind) {
  const pattern = kind === 'ground' ? /\b(terrain|topo(?:graphy)?|ground|grade|landform|dtm|dem)\b/i
    : /\b(water(?:line|body)?|canal|river|lake|pond|pool|reservoir)\b/i;
  return layers.filter(({ label }) => pattern.test(label.replaceAll('_', ' ')));
}

function siteTraceMatches(trace, camera, station) {
  return trace && Math.abs(trace.station - station) < .0001 && Math.cos(trace.az - camera.az) > 1 - 1e-10;
}

function siteSectionEdges(model, key, right, normal, station) {
  return [...(model?.siteMeshes?.(key) ?? [])].map((triangles) => {
    const edges = [];
    for (const triangle of triangles) {
      const distances = triangle.map((point) => dot(point, normal) - station);
      if (distances.every((d) => d > siteTolerance) || distances.every((d) => d < -siteTolerance) ||
          distances.every((d) => Math.abs(d) <= siteTolerance)) continue;
      const hits = [];
      for (let i = 0; i < 3; i++) {
        const j = (i + 1) % 3, a = distances[i], b = distances[j];
        if (Math.abs(a) <= siteTolerance) hits.push(triangle[i]);
        else if ((a < -siteTolerance && b > siteTolerance) || (a > siteTolerance && b < -siteTolerance))
          hits.push(drawingMix(triangle[i], triangle[j], a / (a - b)));
      }
      if (hits.length === 2)
        edges.push(hits.map((point) => [dot(point, right), point[1]]));
    }
    return edges;
  });
}

const siteElevation = ([[x1, y1], [x2, y2]], x) => y1 + (y2 - y1) * (x - x1) / (x2 - x1);
const siteSegments = (points) => points.slice(1).map((p, i) => [points[i], p]);

// Keep the top terrain/water surface wherever segments overlap. The sweep never bridges a gap.
function siteUpperProfile(edges) {
  const ends = new Map();
  function change(at) {
    if (!ends.has(at)) ends.set(at, { add: [], remove: [] });
    return ends.get(at);
  }
  for (const segment of edges) {
    const ordered = segment[0][0] <= segment[1][0] ? segment : [segment[1], segment[0]];
    const [left, right] = ordered.map(([x]) => x);
    if (right - left <= siteTolerance) continue;
    change(left).add.push(ordered);
    change(right).remove.push(ordered);
  }
  const positions = [...ends.keys()].sort((a, b) => a - b), active = new Set(), profile = [];
  for (let i = 0; i + 1 < positions.length; i++) {
    const start = positions[i], stop = positions[i + 1], { add, remove } = ends.get(start);
    remove.forEach((edge) => active.delete(edge));
    add.forEach((edge) => active.add(edge));
    if (stop - start <= siteTolerance || !active.size) continue;
    const heights = [...active].map((edge) => [siteElevation(edge, start), siteElevation(edge, stop)]);
    for (const [j, [a, b]] of heights.entries()) {
      let lo = 0, hi = 1;
      for (const [k, [c, d]] of heights.entries()) {
        if (j === k) continue;
        const da = a - c, db = b - d;
        if ((da < -siteTolerance && db < -siteTolerance) ||
            (Math.abs(da) <= siteTolerance && Math.abs(db) <= siteTolerance && k < j)) {
          hi = lo;
          break;
        }
        if (da < -siteTolerance) lo = Math.max(lo, da / (da - db));
        if (db < -siteTolerance) hi = Math.min(hi, da / (da - db));
        if (hi <= lo) break;
      }
      if (hi > lo) profile.push([drawingMix([start, a], [stop, b], lo), drawingMix([start, a], [stop, b], hi)]);
    }
  }
  return profile;
}

// A watertight cross-section has degree two at every contour vertex. Leave open surfaces open.
function siteWaterContours(edges) {
  const nodes = new Map(), used = new Set();
  const key = (point) => point.map((value) => Math.round(value * 100000)).join(',');
  for (const [a, b] of edges) {
    const u = key(a), v = key(b);
    if (u === v) continue;
    if (!nodes.has(u)) nodes.set(u, { point: a, neighbours: new Set() });
    if (!nodes.has(v)) nodes.set(v, { point: b, neighbours: new Set() });
    nodes.get(u).neighbours.add(v);
    nodes.get(v).neighbours.add(u);
  }
  const closed = [], open = [];
  for (const id of nodes.keys()) {
    if (used.has(id)) continue;
    const group = [], todo = [id];
    while (todo.length) {
      const next = todo.pop();
      if (used.has(next)) continue;
      used.add(next);
      group.push(next);
      todo.push(...nodes.get(next).neighbours);
    }
    if (group.length >= 3 && group.every((vertex) => nodes.get(vertex).neighbours.size === 2)) {
      const loop = [];
      let current = id, last = null;
      do {
        const { point, neighbours } = nodes.get(current);
        loop.push(point);
        [last, current] = [current, [...neighbours].find((node) => node !== last)];
      } while (current !== id);
      closed.push(loop);
    } else {
      for (const u of group) {
        const { point, neighbours } = nodes.get(u);
        for (const v of neighbours) if (u < v) open.push([point, nodes.get(v).point]);
      }
    }
  }
  return { closed, open };
}

function siteRegions(kind, item, run) {
  if (item.mode === 'off') return null;
  const layer = item.mode === 'layer' ? siteSectionEdges(run.model, item.layer, run.right, run.normal, run.station) : [];
  const traced = siteTraceMatches(item.trace, run.camera, run.station) ? siteSegments(item.trace.points) : [];
  if (kind === 'ground') {
    const profile = item.mode === 'level' ? [[[run.left, item.level], [run.rightEdge, item.level]]]
      : item.mode === 'layer' ? siteUpperProfile(layer.flat()) : traced;
    const aboveBottom = profile.flatMap(([a, b]) => {
      const [da, db] = [a[1] - run.bottom, b[1] - run.bottom];
      if (Math.max(da, db) <= 0 || Math.abs(b[0] - a[0]) <= siteTolerance) return [];
      return [[da < 0 ? drawingMix(a, b, da / (da - db)) : a,
        db < 0 ? drawingMix(a, b, da / (da - db)) : b]];
    });
    return { lines: profile, areas: aboveBottom.map(([a, b]) => [[a, b, [b[0], run.bottom], [a[0], run.bottom]]]) };
  }
  if (item.mode === 'layer') {
    const sections = layer.map(siteWaterContours);
    const surface = siteUpperProfile(sections.flatMap(({ open }) => open));
    return { lines: siteUpperProfile(layer.flat()),
      areas: [...sections.map(({ closed }) => closed), ...surface.map(([a, b]) =>
        [[a, b, [b[0], b[1] - item.depth], [a[0], a[1] - item.depth]]])] };
  }
  const lines = [], areas = [];
  let basin = null;
  for (const [a, b] of traced) {
    const da = item.level - a[1], db = item.level - b[1];
    if (da <= 0 && db > 0) basin = [drawingMix(a, b, da / (da - db))];
    if (!basin) continue;
    if (db > 0) basin.push(b);
    else {
      const end = drawingMix(a, b, da / (da - db));
      if (Math.abs(end[0] - basin[0][0]) > siteTolerance) {
        lines.push([basin[0], end]);
        areas.push([[...basin, end]]);
      }
      basin = null;
    }
  }
  return { lines, areas };
}

function renderSiteSection(site, model, camera, basis, station, scale, originX, originY, crop, edges, pixelsPerMillimetre) {
  if (!site || Math.abs(camera.el) > 1e-7) return [];
  const run = {
    model, camera, station, right: basis.right, normal: basis.back,
    left: (crop.x - originX) / scale, rightEdge: (crop.x + crop.width - originX) / scale,
    bottom: (originY - crop.y - crop.height) / scale
  };
  const project = ([x, y]) => [originX + x * scale, originY - y * scale, 0];
  const result = [];
  for (const kind of ['ground', 'water']) {
    const style = site[kind], region = siteRegions(kind, style, run);
    if (!region) continue;
    const groups = region.areas.map((loops) => loops.map((loop) =>
      trimDrawingFace(loop.map(project), edges)).filter((loop) => loop.length >= 3)).filter((loops) => loops.length);
    const lines = region.lines.map(([a, b]) => clipDrawingLine(project(a), project(b), edges)).filter(Boolean);
    if (!lines.length && !groups.length) continue;
    result.push({ kind, style,
      line: lines.map(([a, b]) => 'M' + sectionCoordinate(a) + 'L' + sectionCoordinate(b)).join(''),
      fills: ['solid', 'both'].includes(style.treatment) ? groups.map((loops) =>
        loops.map((loop) => 'M' + loop.map(sectionCoordinate).join('L') + 'Z').join('')) : [],
      hatch: ['hatch', 'both'].includes(style.treatment) ? sectionHatch(groups,
        style.spacing * pixelsPerMillimetre, [originX, originY], kind === 'ground' ? true : null, true) : ''
    });
  }
  return result;
}
