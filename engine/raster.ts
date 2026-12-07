// Resolve triangle depth, colour and ownership at pixel centres. Strokes stay vector paths.
export function rasterTriangle(
  width: i32, left: i32, right: i32, top: i32, bottom: i32,
  ax: f64, ay: f64, az: f64, bx: f64, by: f64, cx: f64, cy: f64,
  denominator: f64, dzB: f64, dzC: f64,
  depth: usize, paint: usize, colour: u32,
  outlineDepth: usize, outlineOwner: usize, body: u32,
  owners: usize, faceId: u32,
): bool {
  let visible = false;
  for (let y = top; y <= bottom; y++) {
    const dy = <f64>y + 0.5 - ay;
    for (let x = left; x <= right; x++) {
      const dx = <f64>x + 0.5 - ax;
      const u = (dx * cy - dy * cx) / denominator;
      const v = (bx * dy - by * dx) / denominator;
      if (u < 0 || v < 0 || u + v > 1) continue;
      const z = az + u * dzB + v * dzC;
      const pixel = <usize>(y * width + x);
      const slot = pixel << 2;
      if (outlineDepth && z > <f64>load<f32>(outlineDepth + slot)) {
        store<f32>(outlineDepth + slot, <f32>z);
        store<u16>(outlineOwner + (pixel << 1), <u16>body);
      }
      if (z <= <f64>load<f32>(depth + slot)) continue;
      visible = true;
      store<f32>(depth + slot, <f32>z);
      if (owners) store<u32>(owners + slot, faceId);
      if (paint) store<u32>(paint + slot, colour);
    }
  }
  return visible;
}
