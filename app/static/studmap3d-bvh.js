// BVH over the triangles of one mesh: a ray tests only the triangles near it instead of all of them.
// The 3D map casts a ray to every stud to know whether metal hides it (and on every tap); without this a
// full pass over ~95 studs took 100–250 ms on a phone, with it — a few ms.
// No three.js here (plain math), so it can be tested on its own (tests/test_stud_map3d.py, Node).
//
// buildBVH(P)      — P: Float32Array of non-indexed triangle corners (x,y,z × 3 per triangle), world space.
// bvhHit(B, o, d, tmin, tmax) — nearest hit along the ray o + t·d (d normalised), tmin < t < tmax:
//                    {t, tri} or null. Two-sided, like the map's DoubleSide metal.

const LEAF = 12;

export function buildBVH(P) {
  const n = (P.length / 9) | 0;
  // per triangle once: its box (6) and centre (3) — nodes are then built from these, not from the corners
  const tb = new Float32Array(n * 6), cen = new Float32Array(n * 3), idx = new Uint32Array(n);
  for (let t = 0; t < n; t++) {
    const o = t * 9, ax = P[o], ay = P[o + 1], az = P[o + 2], bx = P[o + 3], by = P[o + 4], bz = P[o + 5],
      cx = P[o + 6], cy = P[o + 7], cz = P[o + 8], b = t * 6;
    tb[b] = Math.min(ax, bx, cx); tb[b + 1] = Math.min(ay, by, cy); tb[b + 2] = Math.min(az, bz, cz);
    tb[b + 3] = Math.max(ax, bx, cx); tb[b + 4] = Math.max(ay, by, cy); tb[b + 5] = Math.max(az, bz, cz);
    cen[t * 3] = (tb[b] + tb[b + 3]) * 0.5; cen[t * 3 + 1] = (tb[b + 1] + tb[b + 4]) * 0.5; cen[t * 3 + 2] = (tb[b + 2] + tb[b + 5]) * 0.5;
    idx[t] = t;
  }
  let cap = Math.max(16, ((4 * n) / LEAF) | 0);
  let box = new Float32Array(cap * 6), node = new Int32Array(cap * 2);   // node: [first, count] leaf · [left, -1] inner
  let nn = 1, sp = 0;
  const stack = new Int32Array(3 * 256);
  stack[sp++] = 0; stack[sp++] = 0; stack[sp++] = n;
  while (sp) {
    const e = stack[--sp], s = stack[--sp], i = stack[--sp];
    let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, y1 = -Infinity, z1 = -Infinity;
    let cx0 = Infinity, cy0 = Infinity, cz0 = Infinity, cx1 = -Infinity, cy1 = -Infinity, cz1 = -Infinity;
    for (let k = s; k < e; k++) {
      const t = idx[k], b = t * 6, c = t * 3;
      if (tb[b] < x0) x0 = tb[b]; if (tb[b + 1] < y0) y0 = tb[b + 1]; if (tb[b + 2] < z0) z0 = tb[b + 2];
      if (tb[b + 3] > x1) x1 = tb[b + 3]; if (tb[b + 4] > y1) y1 = tb[b + 4]; if (tb[b + 5] > z1) z1 = tb[b + 5];
      const cx = cen[c], cy = cen[c + 1], cz = cen[c + 2];
      if (cx < cx0) cx0 = cx; if (cx > cx1) cx1 = cx;
      if (cy < cy0) cy0 = cy; if (cy > cy1) cy1 = cy;
      if (cz < cz0) cz0 = cz; if (cz > cz1) cz1 = cz;
    }
    box[i * 6] = x0; box[i * 6 + 1] = y0; box[i * 6 + 2] = z0; box[i * 6 + 3] = x1; box[i * 6 + 4] = y1; box[i * 6 + 5] = z1;
    const count = e - s;
    if (count <= LEAF) { node[i * 2] = s; node[i * 2 + 1] = count; continue; }
    // split at the middle of the longest side of the centroids' box; all on one side — split the list in half
    const dx = cx1 - cx0, dy = cy1 - cy0, dz = cz1 - cz0;
    const ax = dx >= dy && dx >= dz ? 0 : dy >= dz ? 1 : 2;
    const mid = ax === 0 ? (cx0 + cx1) / 2 : ax === 1 ? (cy0 + cy1) / 2 : (cz0 + cz1) / 2;
    let a = s, b = e - 1;
    while (a <= b) {
      if (cen[idx[a] * 3 + ax] < mid) a++;
      else { const tmp = idx[a]; idx[a] = idx[b]; idx[b] = tmp; b--; }
    }
    if (a === s || a === e) a = (s + e) >> 1;
    if (nn + 2 > cap) {
      cap *= 2;
      const nb = new Float32Array(cap * 6); nb.set(box); box = nb;
      const nd = new Int32Array(cap * 2); nd.set(node); node = nd;
    }
    const l = nn; nn += 2;
    node[i * 2] = l; node[i * 2 + 1] = -1;
    stack[sp++] = l; stack[sp++] = s; stack[sp++] = a;
    stack[sp++] = l + 1; stack[sp++] = a; stack[sp++] = e;
  }
  return { P, idx, box: box.subarray(0, nn * 6), node: node.subarray(0, nn * 2), nodes: nn };
}

const STACK = new Int32Array(256);

export function bvhHit(B, ox, oy, oz, dx, dy, dz, tmin, tmax) {
  const { P, idx, box, node } = B;
  const ix = 1 / dx, iy = 1 / dy, iz = 1 / dz;
  let best = tmax, bestTri = -1, sp = 0;
  STACK[sp++] = 0;
  while (sp) {
    const i = STACK[--sp], b = i * 6;
    // slab test against the node's box
    let t0 = (box[b] - ox) * ix, t1 = (box[b + 3] - ox) * ix;
    if (t0 > t1) { const t = t0; t0 = t1; t1 = t; }
    let u0 = (box[b + 1] - oy) * iy, u1 = (box[b + 4] - oy) * iy;
    if (u0 > u1) { const t = u0; u0 = u1; u1 = t; }
    if (u0 > t0) t0 = u0; if (u1 < t1) t1 = u1;
    let w0 = (box[b + 2] - oz) * iz, w1 = (box[b + 5] - oz) * iz;
    if (w0 > w1) { const t = w0; w0 = w1; w1 = t; }
    if (w0 > t0) t0 = w0; if (w1 < t1) t1 = w1;
    if (!(t0 <= t1) || t1 < tmin || t0 > best) continue;
    const c = node[i * 2 + 1];
    if (c < 0) { const l = node[i * 2]; STACK[sp++] = l; STACK[sp++] = l + 1; continue; }
    for (let k = node[i * 2], end = k + c; k < end; k++) {
      const tri = idx[k], o = tri * 9;
      // Möller–Trumbore, both sides
      const e1x = P[o + 3] - P[o], e1y = P[o + 4] - P[o + 1], e1z = P[o + 5] - P[o + 2];
      const e2x = P[o + 6] - P[o], e2y = P[o + 7] - P[o + 1], e2z = P[o + 8] - P[o + 2];
      const px = dy * e2z - dz * e2y, py = dz * e2x - dx * e2z, pz = dx * e2y - dy * e2x;
      const det = e1x * px + e1y * py + e1z * pz;
      if (det > -1e-12 && det < 1e-12) continue;
      const inv = 1 / det, sx = ox - P[o], sy = oy - P[o + 1], sz = oz - P[o + 2];
      const u = (sx * px + sy * py + sz * pz) * inv;
      if (u < 0 || u > 1) continue;
      const qx = sy * e1z - sz * e1y, qy = sz * e1x - sx * e1z, qz = sx * e1y - sy * e1x;
      const v = (dx * qx + dy * qy + dz * qz) * inv;
      if (v < 0 || u + v > 1) continue;
      const t = (e2x * qx + e2y * qy + e2z * qz) * inv;
      if (t > tmin && t < best) { best = t; bestTri = tri; }
    }
  }
  return bestTri < 0 ? null : { t: best, tri: bestTri };
}
