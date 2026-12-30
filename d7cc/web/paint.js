"use strict";
// Painted textures: from the game's BC1 data to a picture and back. Only blocks that
// were painted are compressed again, so everything else stays exactly as it was.

const levelSizes = (width, height, mips) => Array.from({ length: mips }, (_, n) => {
  const w = Math.max(1, width >> n), h = Math.max(1, height >> n);
  return { w, h, size: (w + 3 >> 2) * (h + 3 >> 2) * 8 };
});

// RGBA of one level.
function readLevel(data, at, w, h) {
  const bytes = data.slice(at, at + (w + 3 >> 2) * (h + 3 >> 2) * 8);
  return decodeTexture({ width: w, height: h, bytes, labels: new Uint8Array(bytes.length / 8) }, [null]);
}

// The two end colors for 16 pixels: along the direction in which they differ most.
function lineOf(px) {
  const mean = [0, 0, 0];
  for (let i = 0; i < 48; i++) mean[i % 3] += px[i] / 16;
  const spread = [0, 0, 0, 0, 0, 0];
  for (let i = 0; i < 48; i += 3) {
    const r = px[i] - mean[0], g = px[i + 1] - mean[1], b = px[i + 2] - mean[2];
    spread[0] += r * r; spread[1] += r * g; spread[2] += r * b; spread[3] += g * g; spread[4] += g * b; spread[5] += b * b;
  }
  let way = [spread[0] + .1, spread[3] + .2, spread[5] + .1];
  for (let k = 0; k < 8; k++) {
    const [r, g, b] = way;
    way = [spread[0] * r + spread[1] * g + spread[2] * b, spread[1] * r + spread[3] * g + spread[4] * b, spread[2] * r + spread[4] * g + spread[5] * b];
    const most = Math.max(...way.map(Math.abs));
    if (!most) return [mean, mean];
    way = way.map(v => v / most);
  }
  let low = Infinity, high = -Infinity;
  const all = way[0] ** 2 + way[1] ** 2 + way[2] ** 2;
  for (let i = 0; i < 48; i += 3) {
    const t = ((px[i] - mean[0]) * way[0] + (px[i + 1] - mean[1]) * way[1] + (px[i + 2] - mean[2]) * way[2]) / all;
    low = Math.min(low, t); high = Math.max(high, t);
  }
  const end = t => mean.map((m, k) => Math.max(0, Math.min(255, m + way[k] * t)));
  return [end(high), end(low)];
}

// The best choice of the four colors for every pixel: [error, bits]
function fit(px, c0, c1) {
  const a = from565(c0), b = from565(c1), four = [a, b, a.map((x, i) => (2 * x + b[i]) / 3), a.map((x, i) => (x + 2 * b[i]) / 3)];
  let error = 0, bits = 0;
  for (let i = 0; i < 16; i++) {
    let best = Infinity, pick = 0;
    for (let k = 0; k < 4; k++) {
      const d = (px[i * 3] - four[k][0]) ** 2 + (px[i * 3 + 1] - four[k][1]) ** 2 + (px[i * 3 + 2] - four[k][2]) ** 2;
      if (d < best) { best = d; pick = k; }
    }
    error += best; bits |= pick << i * 2;
  }
  return [error, bits >>> 0];
}

// 16 pixels (red, green, blue each) as [color, color, bits]
function encodeBlock(px) {
  let best = null;
  const attempt = (p, q) => {
    let c0 = to565(p.map(Math.round)), c1 = to565(q.map(Math.round));
    if (c0 < c1) [c0, c1] = [c1, c0];
    const [error, bits] = c0 === c1 ? [fit(px, c0, c1)[0], 0] : fit(px, c0, c1);
    if (!best || error < best[3]) best = [c0, c1, bits, error];
  };
  attempt(...lineOf(px));
  // Better ends for the choice that was made, twice.
  for (let round = 0; round < 2 && best[3] > 0; round++) {
    let aa = 0, ab = 0, bb = 0;
    const p = [0, 0, 0], q = [0, 0, 0];
    for (let i = 0; i < 16; i++) {
      const part = [1, 0, 2 / 3, 1 / 3][best[2] >>> i * 2 & 3];
      aa += part * part; ab += part * (1 - part); bb += (1 - part) ** 2;
      for (let k = 0; k < 3; k++) { p[k] += part * px[i * 3 + k]; q[k] += (1 - part) * px[i * 3 + k]; }
    }
    const all = aa * bb - ab * ab;
    if (Math.abs(all) < 1e-6) break;
    const clip = v => Math.max(0, Math.min(255, v));
    attempt(p.map((v, k) => clip((v * bb - q[k] * ab) / all)), q.map((v, k) => clip((v * aa - p[k] * ab) / all)));
  }
  return best;
}

// Half the size, for the next level.
function halve(from, w, h) {
  const wide = Math.max(1, w >> 1), high = Math.max(1, h >> 1), out = new Uint8Array(wide * high * 4);
  for (let y = 0; y < high; y++) for (let x = 0; x < wide; x++) for (let k = 0; k < 4; k++) {
    const x1 = Math.min(w - 1, x * 2 + 1), y1 = Math.min(h - 1, y * 2 + 1);
    out[(y * wide + x) * 4 + k] = (from[(y * 2 * w + x * 2) * 4 + k] + from[(y * 2 * w + x1) * 4 + k] + from[(y1 * w + x * 2) * 4 + k] + from[(y1 * w + x1) * 4 + k] + 2) >> 2;
  }
  return out;
}

// texture: { width, height, mips, data }. pixels: RGBA of the painted picture in the same size.
// See-through pixels keep what was there. Returns [new texture, how many blocks changed].
function paintTexture(texture, pixels) {
  const { width, height, mips } = texture, data = texture.data.slice(), old = readLevel(data, 0, width, height);
  const words = new DataView(data.buffer);
  let now = new Uint8Array(old), at = 0, changed = 0, marks = null, across = 0;
  for (let i = 0; i < now.length; i += 4) {
    const solid = pixels[i + 3] / 255;
    for (let k = 0; k < 3; k++) now[i + k] = Math.round(old[i + k] + (pixels[i + k] - old[i + k]) * solid);
  }
  levelSizes(width, height, mips).forEach(({ w, h, size }, level) => {
    if (level) now = halve(now, Math.max(1, width >> level - 1), Math.max(1, height >> level - 1));
    const wide = w + 3 >> 2, high = h + 3 >> 2, next = new Uint8Array(wide * high), px = new Float32Array(48);
    for (let by = 0; by < high; by++) for (let bx = 0; bx < wide; bx++) {
      let mark = false;
      if (level) for (const y of [by * 2, by * 2 + 1]) for (const x of [bx * 2, bx * 2 + 1])
        mark = mark || (x < across && y * across + x < marks.length && marks[y * across + x] === 1);
      for (let p = 0; p < 16; p++) {
        const i = (Math.min(h - 1, by * 4 + (p >> 2)) * w + Math.min(w - 1, bx * 4 + (p & 3))) * 4;
        for (let k = 0; k < 3; k++) {
          px[p * 3 + k] = now[i + k];
          if (!level && now[i + k] !== old[i + k]) mark = true;
        }
      }
      if (!mark) continue;
      next[by * wide + bx] = 1;
      if (!level) changed++;
      const [c0, c1, bits] = encodeBlock(px), spot = at + (by * wide + bx) * 8;
      words.setUint16(spot, c0, true); words.setUint16(spot + 2, c1, true); words.setUint32(spot + 4, bits, true);
    }
    marks = next; across = wide; at += size;
  });
  return [{ width, height, mips, data }, changed];
}

const canvasOf = (width, height, pixels) => {
  const canvas = el("canvas", { width, height });
  if (pixels) canvas.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(pixels.buffer, pixels.byteOffset, pixels.length), width, height), 0, 0);
  return canvas;
};

function saveCanvas(canvas, name) {
  return new Promise((done, fail) => canvas.toBlob(blob => {
    if (!blob) return fail(new Error("The picture could not be made."));
    const link = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    done();
  }, "image/png"));
}

// Which place of the picture belongs to which triangle, as lines on a clear background.
function drawLayout(model, number, width, height) {
  const canvas = canvasOf(width, height), pen = canvas.getContext("2d");
  const uvs = halves(fromBase64(model.uvs)), corners = new Uint32Array(fromBase64(model.indices).buffer);
  pen.lineWidth = Math.max(1, width / 1024); pen.strokeStyle = "#00d0ff";
  for (const draw of model.draws) if (draw.texture === number) for (let k = draw.start; k < draw.start + draw.count; k += 3) {
    const spots = [0, 1, 2].map(n => [uvs[corners[k + n] * 2], uvs[corners[k + n] * 2 + 1]]);
    const back = [0, 1].map(axis => Math.floor(Math.min(...spots.map(s => s[axis])) + 1e-4));  // textures repeat
    pen.beginPath();
    spots.forEach(([u, v], n) => pen[n ? "lineTo" : "moveTo"]((u - back[0]) * width, (v - back[1]) * height));
    pen.closePath();
    pen.stroke();
  }
  return canvas;
}

// A new texture from RGBA pixels, with all its smaller sizes.
function makeTexture(width, height, pixels) {
  const mips = Math.log2(Math.max(width, height)) + 1, sizes = levelSizes(width, height, mips);
  const data = new Uint8Array(sizes.reduce((sum, s) => sum + s.size, 0)), words = new DataView(data.buffer), px = new Float32Array(48);
  let now = pixels, at = 0;
  sizes.forEach(({ w, h, size }, level) => {
    if (level) now = halve(now, sizes[level - 1].w, sizes[level - 1].h);
    let spot = at;
    for (let y = 0; y < h; y += 4) for (let x = 0; x < w; x += 4, spot += 8) {
      for (let p = 0; p < 16; p++) {
        const i = (Math.min(h - 1, y + (p >> 2)) * w + Math.min(w - 1, x + (p & 3))) * 4;
        px[p * 3] = now[i]; px[p * 3 + 1] = now[i + 1]; px[p * 3 + 2] = now[i + 2];
      }
      const [c0, c1, bits] = encodeBlock(px);
      words.setUint16(spot, c0, true); words.setUint16(spot + 2, c1, true); words.setUint32(spot + 4, bits, true);
    }
    at += size;
  });
  return { width, height, mips, data };
}
