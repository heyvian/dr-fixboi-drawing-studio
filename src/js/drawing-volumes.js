// Clip triangle surfaces and linework before projection so every drawing and export shares the cut.
const VOLUME_EPSILON = 1e-7;
const volumeScale = (point, factor) => point.map((value) => value * factor);
const volumeAdd = (a, b) => a.map((value, axis) => value + b[axis]);
const volumeLength = (p) => Math.hypot(...p);

function volumeBounds(points) {
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  for (const point of points) for (let axis = 0; axis < 3; axis++) {
    low[axis] = Math.min(low[axis], point[axis]);
    high[axis] = Math.max(high[axis], point[axis]);
  }
  return { low, high };
}

function volumeBoundsOverlap(a, b) {
  return a.low.every((low, axis) => low <= b.high[axis] + VOLUME_EPSILON &&
    a.high[axis] >= b.low[axis] - VOLUME_EPSILON);
}

function volumeHasPoint(bounds, point) {
  return point.every((value, axis) => value >= bounds.low[axis] - VOLUME_EPSILON &&
    value <= bounds.high[axis] + VOLUME_EPSILON);
}

function volumeTree(triangles) {
  const { low, high } = volumeBounds(triangles.flatMap(({ bounds }) => [bounds.low, bounds.high]));
  const bounds = { low, high };
  if (triangles.length <= 12) return { bounds, triangles };
  const axis = [0, 1, 2].reduce((best, i) => high[i] - low[i] > high[best] - low[best] ? i : best, 0);
  triangles.sort((a, b) => a.bounds.low[axis] + a.bounds.high[axis] - b.bounds.low[axis] - b.bounds.high[axis]);
  const middle = Math.floor(triangles.length / 2);
  return { bounds, left: volumeTree(triangles.slice(0, middle)), right: volumeTree(triangles.slice(middle)) };
}

function visitVolumeTriangles(tree, intersects, visit) {
  if (!intersects(tree.bounds)) return;
  if (tree.triangles) {
    for (const entry of tree.triangles) if (intersects(entry.bounds)) visit(entry.points);
  } else {
    visitVolumeTriangles(tree.left, intersects, visit);
    visitVolumeTriangles(tree.right, intersects, visit);
  }
}

function boxVolumeTriangles() {
  const vertices = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
    [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]];
  return [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    .flatMap(([a, b, c, d]) => [[vertices[a], vertices[b], vertices[c]], [vertices[a], vertices[c], vertices[d]]]);
}

function spheroidVolumeTriangles() {
  const sides = 24, bands = 12, rings = [];
  for (let band = 1; band < bands; band++) {
    const latitude = Math.PI * band / bands;
    rings.push(Array.from({ length: sides }, (_, i) => {
      const longitude = 2 * Math.PI * i / sides;
      return [Math.cos(longitude) * Math.sin(latitude), Math.cos(latitude), Math.sin(longitude) * Math.sin(latitude)];
    }));
  }
  const triangles = [];
  for (let i = 0; i < sides; i++) {
    const j = (i + 1) % sides;
    triangles.push([[0, 1, 0], rings[0][i], rings[0][j]], [[0, -1, 0], rings.at(-1)[j], rings.at(-1)[i]]);
    for (let r = 1; r < rings.length; r++) {
      const a = rings[r - 1][i], b = rings[r - 1][j], c = rings[r][j], d = rings[r][i];
      triangles.push([a, d, c], [a, c, b]);
    }
  }
  return triangles;
}

const primitiveVolumeMeshes = { box: boxVolumeTriangles(), spheroid: spheroidVolumeTriangles() };
const importedVolumeMeshes = new WeakMap();

function closedVolumeMesh(triangles) {
  const vertices = new Map(), edges = new Map();
  const vertex = (point) => {
    const key = point.map((value) => Math.round(value * 10000)).join(',');
    if (!vertices.has(key)) vertices.set(key, vertices.size);
    return vertices.get(key);
  };
  for (const triangle of triangles) {
    const [a, b, c] = triangle.map(vertex);
    if (a === b || b === c || a === c) continue;
    for (const [start, end] of [[a, b], [b, c], [c, a]]) {
      const key = Math.min(start, end) + ':' + Math.max(start, end);
      edges.set(key, (edges.get(key) ?? 0) + 1);
    }
  }
  return edges.size > 0 && [...edges.values()].every((count) => count === 2);
}

function modelVolumeShape(model, objectId) {
  if (!model) return null;
  if (!importedVolumeMeshes.has(model)) importedVolumeMeshes.set(model, new Map());
  const cache = importedVolumeMeshes.get(model);
  if (cache.has(objectId)) return cache.get(objectId);
  const triangles = model.clippingObject?.(objectId);
  let shape = null;
  if (triangles && closedVolumeMesh(triangles)) {
    const { low, high } = volumeBounds(triangles.flat());
    const size = sub(high, low), center = drawingMix(low, high, 0.5);
    if (size.every((dimension) => dimension > VOLUME_EPSILON)) {
      shape = { size, center, triangles: triangles.map((triangle) => triangle.map((point) =>
        point.map((value, axis) => 2 * (value - center[axis]) / size[axis]))) };
    }
  }
  cache.set(objectId, shape);
  return shape;
}

function prepareClippingVolumes(items, model) {
  return items.flatMap((item) => {
    const mesh = item.objectId ? modelVolumeShape(model, item.objectId)?.triangles : primitiveVolumeMeshes[item.kind];
    if (!mesh) return [];
    const triangles = mesh.map((triangle) => {
      const points = triangle.map((point) => point.map((value, axis) => item.center[axis] + value * item.size[axis] / 2));
      return { points, bounds: volumeBounds(points) };
    });
    return [{ item, tree: volumeTree(triangles) }];
  });
}

function volumeRayHit(origin, delta, triangle) {
  const [a, b, c] = triangle, side = sub(b, a), across = sub(c, a), p = cross(delta, across);
  const determinant = dot(side, p);
  if (Math.abs(determinant) <= Number.EPSILON * volumeLength(side) * volumeLength(across) * volumeLength(delta)) return null;
  const from = sub(origin, a), u = dot(from, p) / determinant;
  if (u < -VOLUME_EPSILON || u > 1 + VOLUME_EPSILON) return null;
  const q = cross(from, side), v = dot(delta, q) / determinant;
  if (v < -VOLUME_EPSILON || u + v > 1 + VOLUME_EPSILON) return null;
  const amount = dot(across, q) / determinant;
  return amount >= -VOLUME_EPSILON && amount <= 1 + VOLUME_EPSILON ? clamp(amount, 0, 1) : null;
}

function volumeRayHits(tree, a, b) {
  const bounds = volumeBounds([a, b]), delta = sub(b, a), hits = [];
  visitVolumeTriangles(tree, (candidate) => volumeBoundsOverlap(bounds, candidate), (triangle) => {
    const hit = volumeRayHit(a, delta, triangle);
    if (hit !== null) hits.push(hit);
  });
  const tolerance = VOLUME_EPSILON / Math.max(VOLUME_EPSILON, volumeLength(delta));
  hits.sort((a, b) => a - b);
  return hits.filter((hit, i) => !i || hit - hits[i - 1] > tolerance);
}

function insideClippingVolume(volume, point) {
  const { item, tree } = volume;
  if (!volumeHasPoint(tree.bounds, point)) return false;
  if (item.kind === 'box') return true;
  if (item.kind === 'spheroid') {
    const distance = point.reduce((sum, value, axis) => sum + (2 * (value - item.center[axis]) / item.size[axis]) ** 2, 0);
    // The tessellated unit sphere lies between these inner and outer spheres.
    if (distance < 0.9) return true;
    if (distance > 1 + VOLUME_EPSILON) return false;
  }
  return insideVolumeMesh(tree, point);
}

function insideVolumeMesh(tree, point) {
  if (!volumeHasPoint(tree.bounds, point)) return false;
  // An oblique ray avoids lining up with the common axes of architectural models.
  const reach = tree.bounds.high[0] - point[0] + 1;
  const outside = volumeAdd(point, [reach, reach * 0.37139, reach * 0.19473]);
  const hits = volumeRayHits(tree, point, outside);
  return hits[0] === 0 || hits.length % 2 === 1;
}

function volumeFacePlanes(points, normal) {
  return points.map((point, i) => {
    const [x, y, z] = unit(cross(sub(points[(i + 1) % points.length], point), normal));
    return { x, y, z, level: dot(point, [x, y, z]) };
  });
}

function volumeCutPlane(triangle, face, normal, facePlanes) {
  const distances = triangle.map((point) => dot(sub(point, face[0]), normal));
  if (distances.every((value) => value > VOLUME_EPSILON) || distances.every((value) => value < -VOLUME_EPSILON)
    || distances.every((value) => Math.abs(value) <= VOLUME_EPSILON)) return null;
  const section = [];
  for (const [i, a] of triangle.entries()) {
    const j = (i + 1) % 3, d = distances[i], e = distances[j];
    if (Math.abs(d) <= VOLUME_EPSILON) section.push(a);
    if ((d < -VOLUME_EPSILON && e > VOLUME_EPSILON) || (d > VOLUME_EPSILON && e < -VOLUME_EPSILON))
      section.push(drawingMix(a, triangle[j], d / (d - e)));
  }
  if (section.length !== 2) return null;
  const line = clipDrawingLine(section[0], section[1], facePlanes);
  if (!line || volumeLength(sub(line[0], line[1])) <= VOLUME_EPSILON) return null;
  const [x, y, z] = unit(cross(sub(line[1], line[0]), normal));
  return { x, y, z, level: dot(line[0], [x, y, z]) };
}

function partitionVolumeFace(triangle, normal, bounds, trees) {
  const boundary = volumeFacePlanes(triangle, normal), planes = new Map();
  for (const tree of trees) visitVolumeTriangles(tree, (box) => volumeBoundsOverlap(bounds, box), (cutter) => {
    const plane = volumeCutPlane(cutter, triangle, normal, boundary);
    if (!plane) return;
    const { x, y, z, level } = plane;
    const sign = Math.sign([x, y, z].find((value) => Math.abs(value) > VOLUME_EPSILON));
    const key = [x, y, z, level].map((value) => Math.round(sign * value / VOLUME_EPSILON)).join(',');
    planes.set(key, plane);
  });
  let polygons = [triangle];
  for (const plane of planes.values()) polygons = polygons.flatMap((polygon) => {
    const distances = polygon.map((point) => drawingDistance(point, plane));
    if (!distances.some((d) => d > VOLUME_EPSILON) || !distances.some((d) => d < -VOLUME_EPSILON)) return [polygon];
    return [clipDrawingPolygon(polygon, plane), clipDrawingPolygon(polygon,
      { x: -plane.x, y: -plane.y, z: -plane.z, level: -plane.level })].filter((part) => part.length >= 3);
  });
  return { polygons, boundary, split: planes.size > 0 };
}

const polygonCentre = (polygon) => polygon[0].map((_, axis) =>
  polygon.reduce((sum, point) => sum + point[axis], 0) / polygon.length);

const drawingSolidGroups = new WeakMap();

function clippingSolidGroups(geometry) {
  if (drawingSolidGroups.has(geometry)) return drawingSolidGroups.get(geometry);
  const groups = new Map();
  for (const face of geometry.faces) {
    if (face.cutGroup == null) continue;
    if (!groups.has(face.cutGroup)) groups.set(face.cutGroup, { faces: [], glazing: true });
    const group = groups.get(face.cutGroup);
    group.faces.push(face);
    group.glazing &&= Boolean(face.glazing);
  }
  for (const group of groups.values()) {
    group.bounds = volumeBounds(group.faces.flatMap(({ vertices }) => vertices.map((index) => geometry.points[index])));
  }
  drawingSolidGroups.set(geometry, groups);
  return groups;
}

function volumeCutSurfaces(geometry, volumes, vertex, keepInside) {
  const surfaces = [];
  for (const [cutGroup, solid] of clippingSolidGroups(geometry)) {
    const cutters = volumes.filter(({ tree }) => volumeBoundsOverlap(solid.bounds, tree.bounds));
    if (!cutters.length) continue;
    if (solid.tree === undefined) {
      const triangles = solid.faces.map(({ vertices }) => vertices.map((index) => geometry.points[index]));
      solid.tree = closedVolumeMesh(triangles)
        ? volumeTree(triangles.map((points) => ({ points, bounds: volumeBounds(points) }))) : null;
    }
    if (!solid.tree) continue;
    for (const cutter of cutters) {
      visitVolumeTriangles(cutter.tree, (bounds) => volumeBoundsOverlap(solid.bounds, bounds), (triangle) => {
        const normal = unit(cross(sub(triangle[1], triangle[0]), sub(triangle[2], triangle[0])));
        const nearby = cutters.filter((other) => other !== cutter);
        const { polygons } = partitionVolumeFace(triangle, normal, volumeBounds(triangle),
          [solid.tree, ...nearby.map(({ tree }) => tree)]);
        for (const polygon of polygons) {
          const centre = polygonCentre(polygon), shift = volumeScale(normal, VOLUME_EPSILON * 32);
          const a = volumeAdd(centre, shift), b = sub(centre, shift);
          if (!insideVolumeMesh(solid.tree, a) || !insideVolumeMesh(solid.tree, b)) continue;
          const insideA = insideClippingVolume(cutter, a), insideB = insideClippingVolume(cutter, b);
          const unionA = insideA || nearby.some((other) => insideClippingVolume(other, a));
          const unionB = insideB || nearby.some((other) => insideClippingVolume(other, b));
          if (unionA === unionB) continue;
          const ids = polygon.map(vertex);
          if (unionA === keepInside) ids.reverse();
          for (let i = 1; i + 1 < ids.length; i++) {
            if (ids[0] !== ids[i] && ids[0] !== ids[i + 1] && ids[i] !== ids[i + 1]) {
              surfaces.push({ vertices: [ids[0], ids[i], ids[i + 1]], glazing: solid.glazing, cutGroup });
            }
          }
        }
      });
    }
  }
  return surfaces;
}

function clipDrawingVolumes(geometry, volumes, mode, fillCuts = false) {
  if (!volumes.length) return geometry;
  const keepInside = mode === 'inside';
  const points = [], faces = [], edges = [], lines = [], volumeCuts = [];
  const indices = new Map();
  function vertex(point) {
    const key = point.map((value) => Math.round(value / VOLUME_EPSILON)).join(',');
    if (!indices.has(key)) { indices.set(key, points.length); points.push(point); }
    return indices.get(key);
  }
  const keep = (point, candidates) => candidates.some((volume) => insideClippingVolume(volume, point)) === keepInside;
  const nearby = (bounds) => volumes.filter((volume) => volumeBoundsOverlap(bounds, volume.tree.bounds));
  function lineParts(a, b) {
    const candidates = nearby(volumeBounds([a, b]));
    if (!candidates.length) return keepInside ? [] : [[a, b]];
    const events = [0, 1, ...candidates.flatMap(({ tree }) => volumeRayHits(tree, a, b))].sort((x, y) => x - y);
    const parts = [];
    for (let i = 1; i < events.length; i++) {
      const start = events[i - 1], end = events[i];
      if (end - start > 1e-10 && keep(drawingMix(a, b, (start + end) / 2), candidates))
        parts.push([drawingMix(a, b, start), drawingMix(a, b, end)]);
    }
    return parts;
  }
  for (const face of geometry.faces) {
    const triangle = face.vertices.map((i) => geometry.points[i]);
    const bounds = volumeBounds(triangle), candidates = nearby(bounds);
    if (!candidates.length && keepInside) continue;
    const normal = face.normal ?? unit(cross(sub(triangle[1], triangle[0]), sub(triangle[2], triangle[0])));
    if (volumeLength(normal) < VOLUME_EPSILON) continue;
    const { polygons, boundary, split } = partitionVolumeFace(triangle, normal, bounds, candidates.map(({ tree }) => tree));
    for (const polygon of polygons) {
      if (candidates.length && !keep(polygonCentre(polygon), candidates)) continue;
      const vertices = polygon.map(vertex);
      for (let i = 1; i + 1 < vertices.length; i++) {
        const corners = [vertices[0], vertices[i], vertices[i + 1]];
        if (new Set(corners).size === 3) faces.push({ ...face, vertices: corners });
      }
      if (!split) continue;
      for (const [i, a] of polygon.entries()) {
        const b = polygon[(i + 1) % polygon.length], along = sub(b, a), length = volumeLength(along);
        if (length <= VOLUME_EPSILON || boundary.some((plane) =>
          Math.abs(drawingDistance(a, plane)) < VOLUME_EPSILON * 4 && Math.abs(drawingDistance(b, plane)) < VOLUME_EPSILON * 4)) continue;
        const probe = volumeAdd(drawingMix(a, b, 0.5), volumeScale(unit(cross(along, normal)),
          Math.min(length * 0.1, VOLUME_EPSILON * 32)));
        if (!keep(probe, candidates)) volumeCuts.push([vertices[i], vertices[(i + 1) % vertices.length]]);
      }
    }
  }
  for (const edge of geometry.edges) for (const [a, b] of lineParts(geometry.points[edge.start], geometry.points[edge.end]))
    edges.push({ ...edge, start: vertex(a), end: vertex(b) });
  for (const line of geometry.lines) for (const [a, b] of lineParts(geometry.points[line.a], geometry.points[line.b]))
    lines.push({ ...line, a: vertex(a), b: vertex(b) });
  const { low, high } = volumeBounds(volumes.flatMap(({ tree }) => [tree.bounds.low, tree.bounds.high]));
  const volumeFrame = Array.from({ length: 8 }, (_, index) => low.map((value, axis) =>
    index & (1 << axis) ? high[axis] : value));
  const cutSurfaces = fillCuts ? volumeCutSurfaces(geometry, volumes, vertex, keepInside) : [];
  return { ...geometry, points, faces, edges, lines, volumeCuts, cutSurfaces, volumeFrame };
}
