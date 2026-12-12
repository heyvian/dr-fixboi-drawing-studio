const drawingDepthTileSize = 8;

// A render pass uses temporary buffers. No view into the WebAssembly heap may outlive the pass.
function createDrawingRaster(width, height, { paint = false, outline = false, occlusion = false } = {}) {
  const pixels = width * height;
  const kernel = typeof drawingRasterKernel === 'undefined' ? null : drawingRasterKernel;
  const bytes = pixels * (4 + (paint ? 4 : 0) + (occlusion ? 4 : 0) + (outline ? 6 : 0));
  const start = 65536;
  let memory = kernel?.memory;
  if (memory) {
    const pages = Math.ceil((start + bytes - memory.buffer.byteLength) / 65536);
    if (pages > 0) {
      try {
        memory.grow(pages);
      } catch (error) {
        if (!(error instanceof RangeError)) throw error;
        memory = null;
      }
    }
  }
  let offset = start;
  function plane(Type, size = pixels, initial = 0) {
    const result = memory ? new Type(memory.buffer, offset, size) : new Type(size);
    if (memory || initial !== 0) result.fill(initial);
    offset += result.byteLength;
    return result;
  }
  const columns = Math.ceil(width / drawingDepthTileSize);
  return {
    kernel: memory ? kernel : null,
    depth: plane(Float32Array, pixels, -Infinity),
    pixels: paint ? plane(Uint8ClampedArray, pixels * 4) : null,
    occlusion: occlusion ? { owners: plane(Uint32Array), faces: [null], columns,
      tiles: new Array(columns * Math.ceil(height / drawingDepthTileSize)) } : null,
    outline: outline ? { depth: plane(Float32Array, pixels, -Infinity), owner: plane(Uint16Array) } : null
  };
}

const drawingColorBytes = new Uint8ClampedArray(3);
function packedDrawingColor(color) {
  drawingColorBytes.set(color);
  return drawingColorBytes[0] | (drawingColorBytes[1] << 8) | (drawingColorBytes[2] << 16) | (255 << 24);
}
