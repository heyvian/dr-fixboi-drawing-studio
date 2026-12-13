// Plan in millimetres so the page units and the drawing scale are independent.
function planSheetTiles(width, height, short, long, orientation, margin, overlap) {
  const sizes = [[long, short], [short, long]];
  const usable = sizes.map((size) => size.map((side) => side - 2 * margin));
  if (![width, height, short, long, margin, overlap].every(Number.isFinite) ||
      Math.min(width, height, short - 2 * margin - overlap) <= 0 || margin < 0 || overlap < 0)
    throw Error('The margin and overlap must leave room for artwork on each tile.');
  const count = (span, capacity) => Math.max(1, Math.ceil((span - overlap) / (capacity - overlap) - 1e-9));
  let best;
  function consider(bands, vertical, capacities, across) {
    const tiles = bands.reduce((sum, n, i) => sum + n * count(across, capacities[i][0]), 0);
    const mixed = bands.every(Boolean);
    if (!best || tiles < best.tiles || (tiles === best.tiles && best.mixed && !mixed))
      best = { bands, vertical, capacities, across, tiles, mixed };
  }
  for (const vertical of [false, true]) {
    if (vertical && orientation !== 'auto') break;
    const [across, down] = vertical ? [height, width] : [width, height];
    const capacities = vertical ? usable.map(([w, h]) => [h, w]) : usable;
    const limits = capacities.map(([, h]) => count(down, h));
    if (orientation !== 'portrait') consider([limits[0], 0], vertical, capacities, across);
    if (orientation !== 'landscape') consider([0, limits[1]], vertical, capacities, across);
    if (orientation === 'auto') {
      for (let rows = 1; rows < limits[0]; rows++) {
        const remaining = down - rows * (capacities[0][1] - overlap);
        consider([rows, count(remaining, capacities[1][1])], vertical, capacities, across);
      }
    }
  }
  const { bands, vertical, capacities, across } = best;
  const down = vertical ? width : height;
  const physical = bands[0] * count(across, capacities[0][0]) >= best.tiles / 2 ? 0 : 1;
  const tiles = [];
  let s = 0;
  for (const [kind, rows] of bands.entries()) {
    const [w, h] = capacities[kind], columns = count(across, w);
    for (let row = 0; row < rows; row++, s += h - overlap) {
      for (let column = 0; column < columns; column++) {
        const t = column * (w - overlap);
        const cw = Math.min(w, across - t), ch = Math.min(h, down - s);
        const tw = column + 1 < columns ? w - overlap : cw;
        const th = kind === (bands[1] ? 1 : 0) && row + 1 === rows ? ch : h - overlap;
        tiles.push(vertical
          ? { x: s, y: t, width: ch, height: cw, trimWidth: th, trimHeight: tw, rotated: kind !== physical }
          : { x: t, y: s, width: cw, height: ch, trimWidth: tw, trimHeight: th, rotated: kind !== physical });
      }
    }
  }
  tiles.sort((a, b) => a.y - b.y || a.x - b.x);
  const [pageWidth, pageHeight] = sizes[physical];
  return { pageWidth, pageHeight, margin, tiles, mixed: best.mixed };
}

function tileTrimLines(tile, width, height, margin, marks) {
  if (marks === 'none') return [];
  const spans = (length, extent) => marks === 'full' ? [[-margin, extent + margin]]
    : [[-margin, Math.min(3, length / 2)], [Math.max(length - 3, length / 2), length + margin]];
  return [
    ...[0, tile.trimWidth].flatMap((x) => spans(tile.trimHeight, height).map(([a, b]) => [x, a, x, b])),
    ...[0, tile.trimHeight].flatMap((y) => spans(tile.trimWidth, width).map(([a, b]) => [a, y, b, y]))
  ];
}

const tileFileSuffix = (index, total) => String(index + 1).padStart(Math.max(2, String(total).length), '0');
