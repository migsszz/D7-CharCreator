"use strict";
// The 3D view, recoloring and pictures. toHsv, fromHsv and shiftColor are the
// same as in looks.py: change both together, or the preview stops matching.

const fromBase64 = text => {
  const raw = atob(text), out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
};
const toBase64 = bytes => {
  let raw = "";
  for (let i = 0; i < bytes.length; i += 32768) raw += String.fromCharCode(...bytes.subarray(i, i + 32768));
  return btoa(raw);
};
const modulo = (a, b) => { const left = a % b; return left < 0 ? left + b : left; };  // same as Python
const parseHex = text => [1, 3, 5].map(i => parseInt(text.slice(i, i + 2), 16));
const toHex = rgb => "#" + rgb.map(c => c.toString(16).padStart(2, "0")).join("");

function toHsv(rgb) {
  const [r, g, b] = rgb.map(c => c / 255);
  const v = Math.max(r, g, b), span = v - Math.min(r, g, b);
  if (!span) return [0, 0, v];
  const h = v === r ? modulo((g - b) / span, 6) : v === g ? (b - r) / span + 2 : (r - g) / span + 4;
  return [h, span / v, v];
}

function fromHsv(h, s, v) {
  return [5, 3, 1].map(n => {
    const k = modulo(n + h, 6);
    return Math.floor((v - v * s * Math.max(0, Math.min(k, 4 - k, 1))) * 255 + .5);
  });
}

function shiftColor(rgb, from, to) {
  const [h, s, v] = toHsv(rgb), [oh, os, ov] = toHsv(from), [nh, ns, nv] = toHsv(to);
  const scale = (x, a, b) => x <= a ? (a ? x * b / a : b) : 1 - (1 - x) * (1 - b) / (1 - a);
  let turn = 0, amount;
  if (os < .08 || s < .08 || ns < .08) amount = ns * (os >= .08 ? Math.min(1, s / os) : 1);
  else { turn = modulo(h - oh + 3, 6) - 3; amount = scale(s, os, ns); }
  return fromHsv(modulo(nh + turn, 6), amount, scale(v, ov, nv));
}

const from565 = c => {
  const r = c >> 11, g = c >> 5 & 63, b = c & 31;
  return [r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2];
};
const to565 = ([r, g, b]) => Math.floor((r * 31 + 127) / 255) << 11 | Math.floor((g * 63 + 127) / 255) << 5 | Math.floor((b * 31 + 127) / 255);

// Decode a texture to RGBA. swaps: per part number, a function RGB565 -> RGB565 or null.
function decodeTexture(texture, swaps) {
  const { width, height, bytes, labels } = texture;
  const words = new Uint16Array(bytes.buffer);
  const out = new Uint32Array(width * height), across = (width + 3) >> 2, down = (height + 3) >> 2;
  const pack = ([r, g, b]) => (255 << 24 | b << 16 | g << 8 | r) >>> 0;
  const colors = new Uint32Array(4);
  for (let by = 0; by < down; by++) for (let bx = 0; bx < across; bx++) {
    const n = by * across + bx, swap = swaps[labels[n]];
    let c0 = words[n * 4], c1 = words[n * 4 + 1];
    const four = c0 > c1;
    if (swap) { c0 = swap(c0); c1 = swap(c1); }
    const a = from565(c0), b = from565(c1);
    colors[0] = pack(a); colors[1] = pack(b);
    colors[2] = pack(a.map((x, i) => four ? Math.floor((2 * x + b[i]) / 3) : (x + b[i]) >> 1));
    colors[3] = four ? pack(a.map((x, i) => Math.floor((x + 2 * b[i]) / 3))) : 0xff000000;
    const bits = words[n * 4 + 2] | words[n * 4 + 3] << 16;
    for (let p = 0; p < 16; p++) {
      const x = bx * 4 + (p & 3), y = by * 4 + (p >> 2);
      if (x < width && y < height) out[y * width + x] = colors[bits >>> 2 * p & 3];
    }
  }
  return new Uint8Array(out.buffer);
}

const VERTEX_SHADER = `#version 300 es
in vec3 position; in vec3 normal; in vec2 uv; in vec4 weights; in uvec4 bones;
uniform mat4 camera; uniform float grow; uniform bool posed; uniform highp sampler2D joints;
out vec2 place; out vec3 facing;
mat4 joint(uint n) {
  int y = int(n);
  return mat4(texelFetch(joints, ivec2(0, y), 0), texelFetch(joints, ivec2(1, y), 0), texelFetch(joints, ivec2(2, y), 0), texelFetch(joints, ivec2(3, y), 0));
}
void main() {
  vec3 spot = position, way = normal;
  float all = weights.x + weights.y + weights.z + weights.w;
  if (posed && all > 0.0) {
    mat4 move = (joint(bones.x) * weights.x + joint(bones.y) * weights.y + joint(bones.z) * weights.z + joint(bones.w) * weights.w) / all;
    spot = (move * vec4(position, 1.0)).xyz;
    way = mat3(move) * normal;
  }
  place = uv; facing = way;
  gl_Position = camera * vec4(spot + way / max(length(way), 1e-6) * grow, 1.0);
}`;
const PIXEL_SHADER = `#version 300 es
precision mediump float;
in vec2 place; in vec3 facing;
uniform sampler2D paint; uniform vec3 light; uniform float line; uniform bool chosen;
out vec4 color;
void main() {
  vec3 base = texture(paint, place).rgb;
  float lit = smoothstep(-0.12, -0.04, dot(normalize(facing), light));
  color = vec4(line > 0.5 ? base * 0.25 : base * mix(vec3(0.80, 0.76, 0.84), vec3(1.0), lit), 1.0);
  if (chosen) color.rgb = mix(color.rgb, vec3(1.0, 0.35, 0.1), 0.6);
}`;

// Effects and props of skill scenes
const EFFECT_VERTEX = `#version 300 es
in vec3 position; in vec3 normal; in vec2 uv; in vec4 weights; in uvec4 bones; in vec4 tint;
uniform mat4 camera; uniform mat4 node; uniform float grow; uniform highp sampler2D joints; uniform vec2 offset;
out vec2 place; out vec3 facing; out vec4 shade; out vec3 spot;
mat4 joint(uint n) {
  int y = int(n);
  return mat4(texelFetch(joints, ivec2(0, y), 0), texelFetch(joints, ivec2(1, y), 0), texelFetch(joints, ivec2(2, y), 0), texelFetch(joints, ivec2(3, y), 0));
}
void main() {
  float all = weights.x + weights.y + weights.z + weights.w;
  mat4 move = node;
  if (all > 0.0) move = (joint(bones.x) * weights.x + joint(bones.y) * weights.y + joint(bones.z) * weights.z + joint(bones.w) * weights.w) / all;
  vec3 way = mat3(move) * normal;
  place = uv + offset; facing = way; shade = tint;
  spot = (move * vec4(position, 1.0)).xyz + way / max(length(way), 1e-6) * grow;
  gl_Position = camera * vec4(spot, 1.0);
}`;
const MAX_LAMPS = 16;  // same as in scenery.py
// The colors and places of the lights of a map come from the game. How bright they make the ground is made to look right here.
const EFFECT_PIXEL = `#version 300 es
precision highp float;
in vec2 place; in vec3 facing; in vec4 shade; in vec3 spot;
uniform bool mapped; uniform vec3 around; uniform float bright;
uniform vec3 sunFrom[2]; uniform vec3 sunColor[2];
uniform int lamps; uniform vec4 lampPlace[${MAX_LAMPS}]; uniform vec3 lampColor[${MAX_LAMPS}]; uniform vec4 lampAim[${MAX_LAMPS}];
uniform sampler2D paint; uniform vec3 light; uniform vec4 color; uniform float line; uniform float lit; uniform float cut;
out vec4 result;
vec3 lighting(vec3 up) {
  vec3 sum = around;
  for (int i = 0; i < 2; i++) sum += sunColor[i] * max(dot(up, sunFrom[i]), 0.0) / 3.1416;
  for (int i = 0; i < lamps; i++) {
    vec3 way = lampPlace[i].xyz - spot;
    float far = length(way), reach = lampPlace[i].w, edge = reach > 0.0 ? clamp(1.0 - pow(far / reach, 4.0), 0.0, 1.0) : 1.0;
    way /= max(far, 1e-4);
    float cone = lampAim[i].w < -1.0 ? 1.0 : smoothstep(lampAim[i].w, mix(lampAim[i].w, 1.0, 0.2), dot(-way, lampAim[i].xyz));
    sum += lampColor[i] * max(dot(up, way), 0.0) * edge * edge * cone / (39.48 * max(far * far, 0.25));
  }
  sum = max(sum * bright, 0.0);
  float top = max(max(sum.r, sum.g), sum.b), over = max(top - 1.0, 0.0);
  if (over > 0.0) sum *= (1.0 + over / (1.0 + over) * 0.8) / top;  // very bright, but still of the same color
  return pow(sum, vec3(1.0 / 2.2));
}
void main() {
  vec4 base = texture(paint, place) * shade * color;
  if (base.a <= cut) discard;
  if (mapped && dot(facing, facing) > 0.0) { result = vec4(base.rgb * lighting(normalize(facing)), cut < 0.0 ? base.a : 1.0); return; }
  float sun = lit > 0.5 && dot(facing, facing) > 0.0 ? smoothstep(-0.12, -0.04, dot(normalize(facing), light)) : 1.0;
  result = vec4(line > 0.5 ? base.rgb * 0.25 : base.rgb * mix(vec3(0.80, 0.76, 0.84), vec3(1.0), sun), cut < 0.0 ? base.a : 1.0);
}`;

const multiply = (a, b) => Array.from({ length: 16 }, (_, i) => {
  const row = i & 3, column = i >> 2;
  return a[row] * b[column * 4] + a[row + 4] * b[column * 4 + 1] + a[row + 8] * b[column * 4 + 2] + a[row + 12] * b[column * 4 + 3];
});

const floats = text => new Float32Array(fromBase64(text).buffer);

// 16 bit floats
function halves(bytes) {
  return Float32Array.from(new Uint16Array(bytes.buffer), h => {
    const size = h >> 10 & 31, rest = h & 1023;
    return (h >> 15 ? -1 : 1) * (size ? 2 ** (size - 15) * (1 + rest / 1024) : rest / 16777216);
  });
}

// a * b for turns written as x, y, z, w
const turnBy = (a, b) => [
  a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
  a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
  a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
  a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]];
const angles = ([x, y, z]) => {  // around x, then y, then z
  const half = (a, axis) => { const q = [0, 0, 0, Math.cos(a / 2)]; q[axis] = Math.sin(a / 2); return q; };
  return turnBy(half(z, 2), turnBy(half(y, 1), half(x, 0)));
};

// The skeleton of a model. pose() gives one matrix per joint that moves the vertices.
// Size, turn and place as a matrix
const compose = ([a, b, c], [x, y, z, w], [px, py, pz]) => [
  (1 - 2 * (y * y + z * z)) * a, 2 * (x * y + z * w) * a, 2 * (x * z - y * w) * a, 0,
  2 * (x * y - z * w) * b, (1 - 2 * (x * x + z * z)) * b, 2 * (y * z + x * w) * b, 0,
  2 * (x * z + y * w) * c, 2 * (y * z - x * w) * c, (1 - 2 * (x * x + y * y)) * c, 0, px, py, pz, 1];

class Skeleton {
  constructor(data) {
    Object.assign(this, { parents: data.parents, joints: data.joints, head: data.head, root: data.root });
    this.rest = floats(data.rest);
    const binds = floats(data.binds);
    this.binds = data.joints.map(j => j < 0 ? null : binds.subarray(j * 16, j * 16 + 16));
    this.count = binds.length / 16;
    this.setMove(null);
    this.home = this.worlds(0)[this.root];
  }

  setMove(move) {
    this.move = move;
    this.showing = [];
    this.tracks = this.parents.map(() => [null, null, null]);
    if (!move) return;
    const keys = floats(move.keys);
    let at = 0;
    for (const [node, kind, count] of move.tracks) {
      this.tracks[node][kind] = keys.subarray(at, at += count * 3);
    }
    const strengths = floats(move.strengths);
    at = 0;
    const showing = fromBase64(move.showing);
    at = 0;
    this.showing = move.shown.map(([node, count]) => [node, showing.subarray(at, at += count)]);
    at = 0;
    this.faces = move.faces.map(([shape, count]) => ({ shape, keys: strengths.subarray(at, at += count) }));
  }

  // Which nodes are shown. A hidden node hides everything below it.
  // switches: [frame, node, shown] from the script, in order.
  shown(frame, switches = []) {
    const out = new Uint8Array(this.parents.length).fill(1), off = new Set();
    for (const [node, keys] of this.showing) out[node] = keys[keys.length > 1 ? frame : 0];
    for (const [start, node, on] of switches) if (start <= frame) { if (on) off.delete(node); else off.add(node); }
    for (const node of off) out[node] = 0;
    this.parents.forEach((parent, n) => { if (parent >= 0 && !out[parent]) out[n] = 0; });
    return out;
  }

  // How far the body has moved away from its resting place.
  moved(frame) {
    const spot = this.worlds(frame)[this.root], home = this.home;
    return spot ? [0, 1, 2].map(i => spot[12 + i] - home[12 + i]) : [0, 0, 0];
  }

  strengths(frame) { return this.move ? this.faces.map(f => [f.shape, f.keys[f.keys.length > 1 ? frame : 0]]) : []; }

  pose(frame, world = this.worlds(frame)) {
    const out = new Float32Array(this.count * 16);
    this.joints.forEach((joint, n) => { if (joint >= 0) out.set(multiply(world[n], this.binds[n]), joint * 16); });
    return out;
  }

  worlds(frame) {
    const world = [];
    this.parents.forEach((parent, n) => {
      const r = this.rest.subarray(n * 14, n * 14 + 14);
      const [size, turn, place] = this.tracks[n].map(k => k && (k.length > 3 ? k.subarray(frame * 3, frame * 3 + 3) : k));
      const own = compose(size || r, turnBy(r.subarray(10, 14), turn ? angles(turn) : r.subarray(3, 7)), place || r.subarray(7, 10));
      world[n] = parent < 0 ? own : multiply(world[parent], own);
    });
    return world;
  }
}

function makeProgram(gl, vertex, pixel, inputs) {
  const program = gl.createProgram();
  for (const [kind, text] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, pixel]]) {
    const shader = gl.createShader(kind);
    gl.shaderSource(shader, text);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  inputs.forEach((name, i) => gl.bindAttribLocation(program, i, name));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error("This browser cannot show 3D models.");
  const at = {};
  for (let i = gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i--;) {
    const { name } = gl.getActiveUniform(program, i);
    at[name.replace("[0]", "")] = gl.getUniformLocation(program, name);  // lists are called name[0]
  }
  return { program, at };
}

function jointTexture(gl) {
  const texture = gl.createTexture();
  gl.activeTexture(gl.TEXTURE1);
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.activeTexture(gl.TEXTURE0);
  return texture;
}

// The effects and props of one skill scene.
class Effects {
  constructor(gl, data, program) {
    this.gl = gl;
    this.switches = data.switches;
    this.draws = data.draws;
    this.skeleton = new Skeleton(data.skeleton);
    this.skeleton.setMove(data.move);
    this.frames = data.move.frames;
    this.materials = data.materials.map(m => ({ ...m, changes: Object.fromEntries(Object.entries(m.changes).map(([k, v]) => [k, floats(v)])) }));
    Object.assign(this, program);
    this.array = gl.createVertexArray();
    gl.bindVertexArray(this.array);
    this.buffers = [];
    const upload = (kind, text) => { const b = gl.createBuffer(); this.buffers.push(b); gl.bindBuffer(kind, b); gl.bufferData(kind, fromBase64(text), gl.STATIC_DRAW); };
    const input = (n, text, size, kind, even) => { upload(gl.ARRAY_BUFFER, text); gl.enableVertexAttribArray(n); gl.vertexAttribPointer(n, size, kind, even, 0, 0); };
    input(0, data.positions, 3, gl.FLOAT, false);
    input(1, data.normals, 3, gl.FLOAT, false);
    input(2, data.uvs, 2, gl.HALF_FLOAT, false);
    input(5, data.colors, 4, gl.UNSIGNED_BYTE, true);
    this.skinned = Boolean(data.weights);
    if (this.skinned) {
      input(3, data.weights, 4, gl.HALF_FLOAT, false);
      upload(gl.ARRAY_BUFFER, data.bones);
      gl.enableVertexAttribArray(4); gl.vertexAttribIPointer(4, 4, gl.UNSIGNED_BYTE, 0, 0);
      this.pose = jointTexture(gl);
    }
    upload(gl.ELEMENT_ARRAY_BUFFER, data.indices);
    gl.bindVertexArray(null);
    const s3tc = gl.getExtension("WEBGL_compressed_texture_s3tc"), bptc = gl.getExtension("EXT_texture_compression_bptc");
    const formats = { bc1: s3tc && s3tc.COMPRESSED_RGBA_S3TC_DXT1_EXT, bc3: s3tc && s3tc.COMPRESSED_RGBA_S3TC_DXT5_EXT, bc7: bptc && bptc.COMPRESSED_RGBA_BPTC_UNORM_EXT };
    this.textures = data.textures.map(({ kind, levels }) => {
      if (!formats[kind]) return null;
      const texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      levels.forEach(([w, h, text], n) => gl.compressedTexImage2D(gl.TEXTURE_2D, n, formats[kind], w, h, 0, fromBase64(text)));
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAX_LEVEL, levels.length - 1);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, levels.length > 1 ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
      return texture;
    });
    this.missing = data.missing + this.textures.filter(t => !t).length;
  }

  free() {
    const gl = this.gl;
    this.textures.forEach(t => gl.deleteTexture(t));
    this.buffers.forEach(b => gl.deleteBuffer(b));
    gl.deleteTexture(this.pose || null);
    gl.deleteVertexArray(this.array);
  }

  // What to draw in a frame: solid things and see-through ones, those from back to front.
  // at: where the whole model is, as a matrix. tint: a color for all of it.
  list(frame, eye, at = null, tint = [1, 1, 1]) {
    const shown = this.skeleton.shown(frame, this.switches), solid = [], clear = [];
    let world = this.skeleton.worlds(frame);
    if (at) world = world.map(m => multiply(at, m));
    for (const draw of this.draws) {
      const material = this.materials[draw.material], texture = this.textures[material.texture];
      if (!texture || !shown[draw.node]) continue;
      const now = (name, rest) => { const k = material.changes[name]; return k ? k[k.length > 1 ? frame : 0] : rest; };
      const alpha = Math.max(0, Math.min(1, 1 - now("clear", material.clear)));
      if (alpha < .004) continue;
      const m = world[draw.node], [x, y, z] = draw.middle;
      const away = Math.hypot(...[0, 1, 2].map(k => m[k] * x + m[k + 4] * y + m[k + 8] * z + m[k + 12] - eye[k]));
      const size = draw.size * Math.max(...[0, 4, 8].map(k => Math.hypot(m[k], m[k + 1], m[k + 2])));
      const item = { draw, material, texture, matrix: m, color: [0, 1, 2].map(k => now(`color${k}`, material.color[k]) * tint[k]).concat(alpha),
        offset: [0, 1].map(k => now(`offset${k}`, material.offset[k])),
        // Domes around the viewer are the background.
        away: away < size && draw.count > 12 ? away + size : away };
      (material.kind === "opaque" || material.kind === "test" ? solid : clear).push(item);
    }
    return { model: this, solid, clear: clear.sort((a, b) => b.away - a.away), pose: this.skinned ? this.skeleton.pose(frame, world) : null };
  }

  // Draws the solid things or the see-through ones of a list.
  draw({ solid, clear, pose }, see, camera, light, width, map) {
    const gl = this.gl, at = this.at;
    gl.useProgram(this.program);
    gl.bindVertexArray(this.array);
    if (!pose) { gl.vertexAttrib4f(3, 0, 0, 0, 0); gl.vertexAttribI4ui(4, 0, 0, 0, 0); }  // no joints
    gl.uniformMatrix4fv(at.camera, false, camera);
    gl.uniform3f(at.light, ...light);
    gl.uniform1i(at.joints, 1);
    if (map) {
      gl.uniform3f(at.around, ...map.ambient); gl.uniform1f(at.bright, map.bright); gl.uniform1i(at.lamps, map.lamps);
      gl.uniform3fv(at.sunFrom, map.sunFrom); gl.uniform3fv(at.sunColor, map.sunColor);
      gl.uniform4fv(at.lampPlace, map.lampPlace); gl.uniform3fv(at.lampColor, map.lampColor); gl.uniform4fv(at.lampAim, map.lampAim);
    }
    if (pose) {
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.pose);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, 4, this.skeleton.count, 0, gl.RGBA, gl.FLOAT, pose);
      gl.activeTexture(gl.TEXTURE0);
    }
    const paint = (item, line) => {
      const { draw, material } = item, mirrored = flips(item.matrix);
      if (material.bothSides && !line) gl.disable(gl.CULL_FACE); else gl.enable(gl.CULL_FACE);
      gl.cullFace(Boolean(line) === mirrored ? gl.BACK : gl.FRONT);
      gl.uniform1f(at.line, line ? 1 : 0);
      gl.uniform1f(at.grow, line);
      gl.uniform1f(at.cut, material.kind === "test" ? .5 : material.kind === "opaque" ? 0 : -1);
      gl.uniform1i(at.mapped, map && material.glow < .5 && material.kind !== "add" && material.kind !== "sub" ? 1 : 0);
      gl.uniform1f(at.lit, material.kind === "opaque" && material.glow < .5 ? 1 : 0);
      gl.uniformMatrix4fv(at.node, false, item.matrix);
      gl.uniform4f(at.color, ...item.color);
      gl.uniform2f(at.offset, ...item.offset);
      gl.bindTexture(gl.TEXTURE_2D, item.texture);
      gl.drawElements(gl.TRIANGLES, draw.count, gl.UNSIGNED_INT, draw.start * 4);
    };
    if (!see) for (const item of solid) { if (item.material.outline) paint(item, width); paint(item, 0); }
    gl.enable(gl.BLEND);
    gl.depthMask(false);
    if (see) for (const item of clear) {
      const { kind } = item.material;
      gl.blendEquation(kind === "sub" ? gl.FUNC_REVERSE_SUBTRACT : gl.FUNC_ADD);
      // The picture itself stays solid.
      gl.blendFuncSeparate(gl.SRC_ALPHA, kind === "blend" ? gl.ONE_MINUS_SRC_ALPHA : gl.ONE, gl.ZERO, gl.ONE);
      paint(item, 0);
    }
    gl.blendEquation(gl.FUNC_ADD);
    gl.depthMask(true);
    gl.disable(gl.BLEND);
    gl.enable(gl.CULL_FACE);
    gl.bindVertexArray(null);
  }
}

// The ground and the sky, which the script puts into the scene and moves.
class Scenery {
  constructor(gl, data, program) {
    this.models = data.models.map(model => new Effects(gl, model, program));
    this.things = data.things.map(({ steps, pieces, light, filters }) => ({ steps, light, filters, pieces: pieces.map(([model, spots]) =>
      [this.models[model], spots.map(s => s && { at: compose(s.size, angles(s.turn), s.place), tint: s.tint })]) }));
    this.missing = this.models.reduce((sum, m) => sum + m.missing, 0);
  }

  free() { this.models.forEach(m => m.free()); }

  // The map that gives its light and filters in a frame, and where it is, or nothing.
  map(frame) {
    for (const { steps, light, filters } of this.things) {
      const { place, turn, size, shown } = stateAt(steps, frame);
      if (shown && (light || filters.length)) return { light, filters, whole: compose(size, angles(turn), place) };
    }
    return null;
  }

  // The light of a map as the shader wants it, or null.
  lighting(map) {
    if (!map || !map.light) return null;
    const { ambient, suns, lamps } = map.light, m = map.whole;
    const turned = v => {
      const out = [0, 1, 2].map(k => m[k] * v[0] + m[k + 4] * v[1] + m[k + 8] * v[2]), long = Math.hypot(...out) || 1;
      return out.map(c => c / long);
    };
    const size = Math.cbrt(Math.abs(m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8]) + m[2] * (m[4] * m[9] - m[5] * m[8])));
    const out = { ambient, lamps: lamps.length, suns: suns.map(s => turned(s.from)), sunFrom: new Float32Array(6), sunColor: new Float32Array(6),
      lampPlace: new Float32Array(4 * MAX_LAMPS), lampColor: new Float32Array(3 * MAX_LAMPS), lampAim: new Float32Array(4 * MAX_LAMPS) };
    suns.forEach((s, n) => { out.sunFrom.set(out.suns[n], n * 3); out.sunColor.set(s.color, n * 3); });
    lamps.forEach(({ place, color, reach, aim, wide }, n) => {
      out.lampPlace.set([...[0, 1, 2].map(k => m[k] * place[0] + m[k + 4] * place[1] + m[k + 8] * place[2] + m[k + 12]), reach * size], n * 4);
      out.lampColor.set(color.map(c => c * size * size), n * 3); out.lampAim.set([...turned(aim), wide], n * 4);
    });
    // Flat ground without lamps never gets brighter than its picture.
    out.bright = 1 / Math.max(1, ...[0, 1, 2].map(k => ambient[k] + suns.reduce((sum, s, n) => sum + s.color[k] * Math.max(0, out.suns[n][1]) / Math.PI, 0)));
    return out;
  }

  // light: from lighting(), for the pieces of the map
  lists(frame, eye, light) {
    const out = [];
    for (const { steps, pieces, light: own } of this.things) {
      const { place, turn, size, shown } = stateAt(steps, frame);
      if (!shown) continue;
      const whole = compose(size, angles(turn), place);
      for (const [model, spots] of pieces) for (const spot of spots)
        out.push(Object.assign(model.list(frame % model.frames, eye, spot ? multiply(whole, spot.at) : whole, spot ? spot.tint : undefined), { map: own && light }));
    }
    return out;
  }
}

// How something is in a frame. steps: [frame, name, value, frames that the change takes].
function stateAt(steps, frame) {
  const now = {};
  for (const [start, name, value, fade] of steps) {
    if (start > frame) continue;
    const part = fade > 0 && now[name] ? Math.min(1, (frame - start) / fade) : 1;
    now[name] = part < 1 ? value.map((v, k) => now[name][k] + (v - now[name][k]) * part) : value;
  }
  return now;
}

// A character model: its shape, face, textures and joints.
class Figure {
  constructor(gl, program) {
    this.gl = gl;
    this.at = program.at;
    this.array = gl.createVertexArray();
    this.buffers = Array.from({ length: 7 }, () => gl.createBuffer());
    this.pose = jointTexture(gl);
    this.textures = [];
    this.matrices = null;
    this.chosen = 0;
  }

  free() {
    const gl = this.gl;
    this.textures.forEach(t => gl.deleteTexture(t));
    this.buffers.forEach(b => gl.deleteBuffer(b));
    gl.deleteTexture(this.pose);
    gl.deleteVertexArray(this.array);
  }

  setModel(model) {
    const gl = this.gl;
    gl.bindVertexArray(this.array);
    const spots = new Float32Array(fromBase64(model.positions).buffer);
    const upload = (n, kind, data) => { gl.bindBuffer(kind, this.buffers[n]); gl.bufferData(kind, data, gl.STATIC_DRAW); };
    const attribute = (n, size, kind) => { gl.enableVertexAttribArray(n); gl.vertexAttribPointer(n, size, kind, false, 0, 0); };
    upload(0, gl.ARRAY_BUFFER, spots); attribute(0, 3, gl.FLOAT);
    this.ways = floats(model.normals);
    upload(1, gl.ARRAY_BUFFER, this.ways); attribute(1, 3, gl.FLOAT);
    upload(2, gl.ARRAY_BUFFER, fromBase64(model.uvs)); attribute(2, 2, gl.HALF_FLOAT);
    upload(3, gl.ELEMENT_ARRAY_BUFFER, fromBase64(model.indices));
    upload(4, gl.ARRAY_BUFFER, fromBase64(model.weights)); attribute(3, 4, gl.HALF_FLOAT);
    upload(5, gl.ARRAY_BUFFER, fromBase64(model.bones));
    gl.enableVertexAttribArray(4); gl.vertexAttribIPointer(4, 4, gl.UNSIGNED_BYTE, 0, 0);
    gl.bindVertexArray(null);
    this.spots = spots;
    this.still = { spots, ways: this.ways };  // before added pieces were moved
    this.corners = new Uint32Array(fromBase64(model.indices).buffer);
    this.owners = new Uint16Array(fromBase64(model.owners).buffer);
    this.chosen = 0; this.weights = null; this.shown = 0;
    this.shapes = model.shapes.map(s => ({ spots: new Uint32Array(fromBase64(s.spots).buffer), moves: floats(s.moves) }));
    this.skeleton = new Skeleton(model.skeleton);
    this.matrices = null;
    this.shaped = "[]";
    this.textures.forEach(t => gl.deleteTexture(t));
    this.textures = model.textures.map(() => gl.createTexture());
    this.model = model;
    model.textures.forEach(t => { t.bytes = fromBase64(t.data); t.labels = fromBase64(t.labels); delete t.data; });
    this.paints = new Map();
    model.tables = Object.fromEntries(Object.entries(model.groups).map(([part, text]) => [part, fromBase64(text)]));
    this.painted = model.textures.map(() => null);
  }

  // Moves, turns and resizes added pieces around their middle, as looks.py does when saving.
  adjust(items) {
    const { gl, model } = this, spots = this.still.spots.slice(), ways = this.still.ways.slice();
    for (const { id, first, count, middle } of model.added) {
      const item = items.find(i => i.id === id);
      if (!item) continue;
      const size = item.size.map(v => v / 100), m = compose([1, 1, 1], angles(item.turn.map(v => v * Math.PI / 180)), item.place.map((v, k) => middle[k] + v / 100));
      const turned = (x, y, z, move) => [0, 1, 2].map(k => m[k] * x + m[k + 4] * y + m[k + 8] * z + move * m[k + 12]);
      for (let v = first * 3; v < (first + count) * 3; v += 3) {
        spots.set(turned(...[0, 1, 2].map(k => (spots[v + k] - middle[k]) * size[k]), 1), v);
        const way = turned(...[0, 1, 2].map(k => ways[v + k] / size[k]), 0), long = Math.hypot(...way) || 1;
        ways.set(way.map(c => c / long), v);
      }
    }
    this.spots = spots; this.ways = ways; this.shaped = "";
    for (const [n, list] of [[0, spots], [1, ways]]) { gl.bindBuffer(gl.ARRAY_BUFFER, this.buffers[n]); gl.bufferSubData(gl.ARRAY_BUFFER, 0, list); }
    this.showFrame(this.shown || 0);
  }

  // Marks loose pieces. numbers: a Set of places in model.bits.
  choose(numbers) {
    const { gl, corners } = this, list = [], groups = [];
    this.model.draws.forEach(({ texture, start, count }) => {
      const begin = list.length;
      for (let k = start; k < start + count; k += 3) if (numbers.has(this.owners[k / 3])) list.push(corners[k], corners[k + 1], corners[k + 2]);
      if (list.length > begin && texture >= 0) groups.push({ texture, start: begin, count: list.length - begin });
    });
    gl.bindVertexArray(null);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[6]);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(list), gl.DYNAMIC_DRAW);
    this.groups = groups;
    this.chosen = list.length;
  }

  // The loose piece at a place of the picture (-1 to 1), or -1. whole: the camera.
  bitAt(whole, x, y) {
    const { spots, corners, owners, matrices } = this, all = spots.length / 3, out = new Float32Array(all * 4);
    if (matrices && !this.weights) { this.weights = halves(fromBase64(this.model.weights)); this.bones = fromBase64(this.model.bones); }
    for (let v = 0; v < all; v++) {
      let p = [spots[v * 3], spots[v * 3 + 1], spots[v * 3 + 2]];
      if (matrices) {
        const sum = [0, 0, 0];
        let total = 0;
        for (let k = 0; k < 4; k++) {
          const weight = this.weights[v * 4 + k], m = this.bones[v * 4 + k] * 16;
          if (!weight) continue;
          total += weight;
          for (let i = 0; i < 3; i++) sum[i] += weight * (matrices[m + i] * p[0] + matrices[m + 4 + i] * p[1] + matrices[m + 8 + i] * p[2] + matrices[m + 12 + i]);
        }
        if (total > 0) p = sum.map(c => c / total);
      }
      const w = whole[3] * p[0] + whole[7] * p[1] + whole[11] * p[2] + whole[15];
      for (let i = 0; i < 3; i++) out[v * 4 + i] = (whole[i] * p[0] + whole[i + 4] * p[1] + whole[i + 8] * p[2] + whole[i + 12]) / w;
      out[v * 4 + 3] = w;
    }
    let best = Infinity, found = -1;
    for (let k = 0; k < corners.length; k += 3) {
      const [a, b, c] = [corners[k] * 4, corners[k + 1] * 4, corners[k + 2] * 4];
      if (out[a + 3] <= 0 || out[b + 3] <= 0 || out[c + 3] <= 0) continue;
      const side = (p, q) => (out[q] - out[p]) * (y - out[p + 1]) - (out[q + 1] - out[p + 1]) * (x - out[p]);
      const one = side(b, c), two = side(c, a), three = side(a, b), sum = one + two + three;
      if (one < 0 || two < 0 || three < 0 || !(sum > 0)) continue;  // beside it, or seen from behind
      const depth = (one * out[a + 2] + two * out[b + 2] + three * out[c + 2]) / sum;
      if (depth < best && owners[k / 3] !== 0xFFFF) { best = depth; found = owners[k / 3]; }
    }
    return found;
  }

  // The pose and the face of a frame. place: where the whole model is, as a matrix.
  showFrame(frame, place = null) {
    this.shown = frame;
    const gl = this.gl, skeleton = this.skeleton;
    const faces = skeleton.strengths(frame).filter(([, strength]) => strength), state = JSON.stringify(faces);
    if (state !== this.shaped) {
      this.shaped = state;
      const spots = this.spots.slice();
      for (const [n, strength] of faces) {
        const shape = this.shapes[n];
        shape.spots.forEach((v, i) => { for (let k = 0; k < 3; k++) spots[v * 3 + k] += shape.moves[i * 3 + k] * strength; });
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, this.buffers[0]);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, spots);
    }
    this.matrices = skeleton.count && (skeleton.move || place)
      ? skeleton.pose(frame, place ? skeleton.worlds(frame).map(m => multiply(place, m)) : undefined) : null;
    if (this.matrices) {
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, this.pose);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, 4, skeleton.count, 0, gl.RGBA, gl.FLOAT, this.matrices);
      gl.activeTexture(gl.TEXTURE0);
    }
  }

  // colors: part -> { old color: new color }
  setColors(colors) {
    const gl = this.gl, model = this.model;
    const swaps = model.partNames.map(part => {
      const own = model.swatches.filter(s => s.part === part), table = model.tables[part], changes = colors[part] || {};
      const targets = own.map(s => changes[s.color] ? [parseHex(s.color), parseHex(changes[s.color])] : null);
      if (!table || !targets.some(Boolean)) return null;
      const known = new Map();
      return color => {
        let made = known.get(color);
        if (made === undefined) {
          const target = targets[table[color]];
          made = target ? to565(shiftColor(from565(color), ...target)) : color;
          known.set(color, made);
        }
        return made;
      };
    });
    model.textures.forEach((texture, n) => {
      const paint = this.paints.get(texture.name);  // a painted texture is final
      const state = paint ? paint : JSON.stringify(texture.parts.map(p => colors[model.partNames[p]] || {}));
      if (this.painted[n] === state) return;
      this.painted[n] = state;
      const pixels = paint ? readLevel(paint.data, 0, paint.width, paint.height) : decodeTexture(texture, swaps.map((s, p) => texture.parts.includes(p) ? s : null));
      gl.bindTexture(gl.TEXTURE_2D, this.textures[n]);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, (paint || texture).width, (paint || texture).height, 0, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    });
  }

  // The outline has a width. marked: whether chosen pieces stand out.
  draw(width, marked = false) {
    const gl = this.gl, at = this.at;
    gl.bindVertexArray(this.array);
    if (this.matrices) { gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, this.pose); gl.activeTexture(gl.TEXTURE0); }
    gl.uniform1i(at.posed, this.matrices ? 1 : 0);
    for (const outline of [true, false]) {
      gl.cullFace(outline ? gl.FRONT : gl.BACK);
      gl.uniform1f(at.line, outline ? 1 : 0);
      gl.uniform1f(at.grow, outline ? width : 0);
      for (const part of this.model.draws) {
        if (part.texture < 0) continue;
        gl.bindTexture(gl.TEXTURE_2D, this.textures[part.texture]);
        gl.drawElements(gl.TRIANGLES, part.count, gl.UNSIGNED_INT, part.start * 4);
      }
    }
    if (this.chosen && marked) {
      gl.uniform1i(at.chosen, 1);
      gl.depthFunc(gl.LEQUAL);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[6]);
      for (const part of this.groups) {
        gl.bindTexture(gl.TEXTURE_2D, this.textures[part.texture]);
        gl.drawElements(gl.TRIANGLES, part.count, gl.UNSIGNED_INT, part.start * 4);
      }
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.buffers[3]);
      gl.depthFunc(gl.LESS);
      gl.uniform1i(at.chosen, 0);
    }
    gl.bindVertexArray(null);
  }
}

const QUAD_VERTEX = `#version 300 es
in vec2 position;
uniform mat4 matrix;
uniform bool upright;
out vec2 at;
void main() {
  at = vec2(position.x, upright ? position.y : 1. - position.y);
  gl_Position = matrix * vec4(position, 0, 1);
}`;
const QUAD_PIXEL = `#version 300 es
precision highp float;
uniform sampler2D picture;
uniform vec4 tint;
uniform vec2 along;
uniform bool upright;
in vec2 at;
out vec4 color;
void main() {
  if (along != vec2(0)) {
    vec3 sum = vec3(0);
    float all = 0.;
    for (int i = -8; i <= 8; i++) {
      float part = exp(-float(i * i) / 32.);
      sum += texture(picture, at + along * float(i)).rgb * part;
      all += part;
    }
    color = vec4(sum / all, 1);
  } else {
    vec4 found = texture(picture, at);
    color = vec4(found.rgb * tint.rgb, tint.a * (upright ? found.a : 1.));
  }
}`;
// Color filters. The formulas of fog and color correction are the ones of the game.
const FILTER_PIXEL = `#version 300 es
precision highp float;
uniform sampler2D picture; uniform highp sampler2D depth;
uniform int kind;
uniform vec3 gamma; uniform vec3 offset; uniform vec3 factor;
uniform vec4 high; uniform vec4 deep; uniform vec4 ranges;  // fog colors, then start and length by height and by distance
uniform vec4 sight; uniform vec2 edges;  // the height of the camera, and how it changes to the right, up and ahead; near and far
in vec2 at;
out vec4 color;
float part(float gone, float all) { return all == 0. ? step(0., gone) : clamp(gone / all, 0., 1.); }
void main() {
  vec3 c = texture(picture, at).rgb;
  if (kind == 0) c = vec3(1) - c;
  else if (kind == 1) c = vec3(dot(c, vec3(.299, .587, .114))) * vec3(1.07, .92, .7);
  else if (kind == 2) {
    vec3 y = vec3(dot(c, vec3(.299, .587, .114)), dot(c, vec3(.5, -.419, -.081)) + .5, dot(c, vec3(-.169, -.332, .5)) + .5);
    y = (pow(abs(y), gamma) - vec3(0, .5, .5)) * factor + offset;
    c = vec3(y.x + 1.402 * y.y, y.x - .714 * y.y - .344 * y.z, y.x + 1.772 * y.z);
  } else {
    float z = texture(depth, at).r * 2. - 1., ahead = 2. * edges.x * edges.y / (edges.x + edges.y - z * (edges.y - edges.x));
    vec2 to = at * 2. - 1.;
    float height = sight.x + ahead * (to.x * sight.y + to.y * sight.z + sight.w);
    c = mix(c, high.rgb, part(ranges.x - height, ranges.y) * high.a);
    c = mix(c, deep.rgb, part(ahead - ranges.z, ranges.w) * deep.a);
  }
  color = vec4(clamp(c, 0., 1.), 1);
}`;
const FILTERS = { negative: 0, sepia: 1, correct: 2, fog: 3 };
// The picture as the game's scripts see it, with 0, 0 at the upper left
const WIDE = 1920, HIGH = 1080, PAGE = [2 / WIDE, 0, 0, 0, 0, -2 / HIGH, 0, 0, 0, 0, 0, 0, -1, 1, 0, 1];
const FULL = [2, 0, 0, 0, 0, -2, 0, 0, 0, 0, 1, 0, -1, 1, 0, 1];
const NOTHING = new Float32Array(2);

// Flat pictures over the scene: damage numbers, blur and color filters.
class Overlay {
  constructor(gl) {
    this.gl = gl;
    Object.assign(this, makeProgram(gl, QUAD_VERTEX, QUAD_PIXEL, ["position"]));
    this.filters = makeProgram(gl, QUAD_VERTEX, FILTER_PIXEL, ["position"]);
    this.array = gl.createVertexArray();
    gl.bindVertexArray(this.array);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 0, 1, 1, 0, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);
    this.texts = new Map();
    this.size = ""; this.trails = new Map(); this.last = null;
  }

  quad(texture, matrix, { tint = [1, 1, 1, 1], along = NOTHING, upright = false, mix = false }) {
    const { gl, at } = this;
    gl.useProgram(this.program);
    gl.disable(gl.DEPTH_TEST); gl.disable(gl.CULL_FACE);
    if (mix) { gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ZERO, gl.ONE); }
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.uniform1i(at.picture, 0);
    gl.uniformMatrix4fv(at.matrix, false, matrix);
    gl.uniform4f(at.tint, ...tint);
    gl.uniform2f(at.along, ...along);
    gl.uniform1i(at.upright, upright ? 1 : 0);
    gl.bindVertexArray(this.array);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.bindVertexArray(null);
    gl.bindTexture(gl.TEXTURE_2D, null);
    gl.disable(gl.BLEND); gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);
  }

  texture(width, height, kind = this.gl.RGBA8) {
    const { gl } = this, texture = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    if (width) gl.texStorage2D(gl.TEXTURE_2D, 1, kind, width, height);
    for (const key of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, key, kind === gl.RGBA8 ? gl.LINEAR : gl.NEAREST);
    for (const key of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, key, gl.CLAMP_TO_EDGE);
    return texture;
  }

  // White digits with a dark edge. The tint gives them their color.
  text(text) {
    if (!this.texts.has(text)) {
      const { gl } = this, canvas = document.createElement("canvas"), font = "italic 900 96px Arial, 'Liberation Sans', sans-serif";
      let pen = canvas.getContext("2d");
      pen.font = font;
      canvas.width = Math.ceil(pen.measureText(text).width) + 40; canvas.height = 124;
      pen = canvas.getContext("2d");
      Object.assign(pen, { font, textAlign: "center", textBaseline: "middle", lineJoin: "round", lineWidth: 18, strokeStyle: "#1a0f14", fillStyle: "#fff" });
      pen.strokeText(text, canvas.width / 2, 66);
      pen.fillText(text, canvas.width / 2, 66);
      const texture = this.texture();
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, canvas);
      if (this.texts.size > 40) { for (const old of this.texts.values()) gl.deleteTexture(old.texture); this.texts.clear(); }
      this.texts.set(text, { texture, wide: canvas.width / canvas.height });
    }
    return this.texts.get(text);
  }

  // ---- blur
  target(width, height) {
    const { gl } = this, texture = this.texture(width, height), frame = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    return { texture, frame };
  }

  forget() {
    const { gl } = this;
    if (!this.size) return;
    for (const { texture, frame } of [this.now, this.spare, ...this.trails.values()]) { gl.deleteTexture(texture); gl.deleteFramebuffer(frame); }
    gl.deleteFramebuffer(this.raw); gl.deleteFramebuffer(this.deep.frame); gl.deleteTexture(this.deep.texture);
    this.buffers.forEach(b => gl.deleteRenderbuffer(b));
    this.trails.clear();
    this.size = ""; this.last = null;
  }

  prepare(width, height) {
    const { gl } = this, size = `${width} ${height}`;
    if (this.size === size) return;
    this.forget();
    this.size = size; this.width = width; this.height = height;
    this.now = this.target(width, height); this.spare = this.target(width, height);
    this.deep = { texture: this.texture(width, height, gl.DEPTH_COMPONENT24), frame: gl.createFramebuffer() };
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.deep.frame);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.TEXTURE_2D, this.deep.texture, 0);
    this.raw = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.raw);
    this.buffers = [[gl.RGBA8, gl.COLOR_ATTACHMENT0], [gl.DEPTH_COMPONENT24, gl.DEPTH_ATTACHMENT]].map(([kind, place]) => {
      const buffer = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, buffer);
      gl.renderbufferStorageMultisample(gl.RENDERBUFFER, Math.min(4, gl.getParameter(gl.MAX_SAMPLES)), kind, width, height);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, place, gl.RENDERBUFFER, buffer);
      return buffer;
    });
  }

  copy(from, to, kind = this.gl.COLOR_BUFFER_BIT) {
    const { gl, width, height } = this;
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, from);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, to);
    gl.blitFramebuffer(0, 0, width, height, 0, 0, width, height, kind, gl.NEAREST);
  }

  // Changes the colors of the picture. sight: from the viewer, for fog.
  filter(change, sight) {
    const { gl } = this, { program, at } = this.filters;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.spare.frame);
    gl.useProgram(program);
    gl.disable(gl.DEPTH_TEST); gl.disable(gl.CULL_FACE);
    gl.uniformMatrix4fv(at.matrix, false, FULL);
    gl.uniform1i(at.upright, 0); gl.uniform1i(at.kind, FILTERS[change.kind]);
    gl.uniform1i(at.picture, 0); gl.uniform1i(at.depth, 1);
    if (change.kind === "correct") for (const name of ["gamma", "offset", "factor"]) gl.uniform3f(at[name], ...change[name]);
    if (change.kind === "fog") {
      const { height, distance } = change;
      gl.uniform4f(at.high, ...height.color); gl.uniform4f(at.deep, ...distance.color);
      gl.uniform4f(at.ranges, height.start, height.long, distance.start, distance.long);
      gl.uniform4f(at.sight, ...sight.heights); gl.uniform2f(at.edges, sight.near, sight.far);
    }
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, this.deep.texture);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, this.now.texture);
    gl.bindVertexArray(this.array);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.bindVertexArray(null);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, null);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, null);
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);
    [this.now, this.spare] = [this.spare, this.now];
  }

  // Lays the last picture of a blur over the new one, and keeps the result for the next frame.
  mix(blur, frame) {
    const { gl } = this, old = this.trails.get(blur);
    if (old) {
      const { place, turn, size, color, center } = stateAt(blur.steps, frame - blur.start);
      const back = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, ...center.map(v => -v), 1], whole = [WIDE, 0, 0, 0, 0, HIGH, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.now.frame);
      this.quad(old.texture, multiply(PAGE, multiply(compose(size, angles(turn.map(v => v * Math.PI / 180)), place), multiply(back, whole))), { tint: color, mix: true });
    } else this.trails.set(blur, this.target(this.width, this.height));
    this.copy(this.now.frame, this.trails.get(blur).frame);
  }

  soften() {
    const { gl } = this, step = this.height / HIGH * 1.5;
    for (const [from, to, along] of [[this.now, this.spare, [step / this.width, 0]], [this.spare, this.now, [0, step / this.height]]]) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, to.frame);
      this.quad(from.texture, FULL, { along });
    }
  }
}

// How high a number is above its place: it falls and bounces like in the game.
const bounce = x => {
  for (const [end, middle, low] of [[1 / 2.75, 0, 0], [2 / 2.75, 1.5 / 2.75, .75], [2.5 / 2.75, 2.25 / 2.75, .9375], [2, 2.625 / 2.75, .984375]])
    if (x < end) return 1 - 7.5625 * (x - middle) ** 2 - low;
  return 0;
};
const NUMBER_TIME = 60, NUMBER_FADE = 5, HEALING = 1;
const ELEMENT_COLORS = [[255, 160, 120], [200, 255, 120], [120, 200, 255], [200, 140, 255]], HEALING_COLOR = [128, 255, 128];

// The enemies of a skill scene. They all look the same, and stand until the scene says that they are hit.
class Enemies {
  constructor(gl, program, places, { model, stand, damage, scale }) {
    this.skeleton = new Skeleton(places.skeleton);
    this.skeleton.setMove(places.move);
    this.frames = places.move.frames;
    this.switches = places.switches;
    this.scale = scale;
    this.moves = { stand, damage: damage || stand };
    this.figure = new Figure(gl, program);
    this.figure.setModel(structuredClone(model));
    this.figure.setColors({});
    this.targets = places.targets.map(([place, sign], n) => {
      // The frame in which the current move started, for every frame. Hit ones are negative.
      const keys = sign < 0 ? null : this.skeleton.tracks[sign][2], since = new Int32Array(this.frames);
      const hit = frame => Boolean(keys && keys[(keys.length > 3 ? frame * 3 : 0) + 1]);
      for (let frame = 0, start = 0; frame < this.frames; frame++) {
        if (frame && hit(frame) !== hit(frame - 1)) start = frame;
        since[frame] = hit(frame) ? -start - 1 : start;
      }
      return { place, since, steps: places.steps[n] };
    });
    const { element, kind, numbers } = places.damage;
    this.healing = kind === HEALING;
    this.color = (this.healing ? HEALING_COLOR : ELEMENT_COLORS[element] || [255, 255, 255]).map(v => v / 255);
    this.told = numbers.some(list => list.length);
    // Most scripts leave the numbers to the time after the scene. Then the first hit has to do.
    this.numbers = this.told ? numbers : this.targets.map(({ since }) => {
      const first = kind <= 0 ? since.findIndex(start => start < 0) : -1;
      return first < 0 ? [] : [[first, 100, [0, 0, 0]]];
    });
  }

  // The numbers that can be seen now: [text, place, how solid]
  popups(frame, rate, amount) {
    const out = [];
    this.numbers.forEach((list, n) => {
      let percent = 0;
      for (const [start, more, offset] of list) {
        const before = Math.floor(amount * percent / 100), gone = (frame - start) / rate * 60;
        percent = Math.min(100, percent + more);
        const text = String(Math.floor(amount * percent / 100) - before);
        if (gone < 0 || gone >= NUMBER_TIME || start >= this.frames || text === "0") continue;
        const world = this.skeleton.worlds(start)[this.targets[n].place], moved = stateAt(this.targets[n].steps, start).offset || [0, 0, 0];
        const up = this.healing ? gone / NUMBER_TIME : bounce(gone / NUMBER_TIME);
        out.push([text, [0, 1, 2].map(k => world[12 + k] + moved[k] + offset[k] + (k === 1 ? up : 0)),
          Math.min(1, gone / NUMBER_FADE, (NUMBER_TIME - gone) / NUMBER_FADE)]);
      }
    });
    return out;
  }

  free() { this.figure.free(); }

  draw(frame, rate, width) {
    const worlds = this.skeleton.worlds(frame), shown = this.skeleton.shown(frame, this.switches);
    for (const { place, since, steps } of this.targets) {
      const { offset = [0, 0, 0], shown: on = true } = stateAt(steps, frame), start = since[frame];
      const at = worlds[place].slice();
      // Scenes make things tiny to hide them.
      if (!shown[place] || !on || Math.hypot(at[0], at[1], at[2]) < .001) continue;
      offset.forEach((v, k) => { at[12 + k] += v; });
      const move = start < 0 ? this.moves.damage : this.moves.stand;
      if (this.figure.skeleton.move !== move) this.figure.skeleton.setMove(move);
      const gone = (frame - (start < 0 ? -start - 1 : start)) / rate;
      this.figure.showFrame(move ? Math.floor(gone * move.rate) % move.frames : 0, multiply(at, compose([1, 1, 1].map(() => this.scale), [0, 0, 0, 1], [0, 0, 0])));
      this.figure.draw(width);
    }
  }
}

// Whether a matrix mirrors, which turns front into back.
const flips = m => m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8]) + m[2] * (m[4] * m[9] - m[5] * m[8]) < 0;

class Viewer {
  constructor(canvas) {
    this.canvas = canvas;
    const gl = this.gl = canvas.getContext("webgl2", { antialias: true, alpha: true });
    if (!gl) throw new Error("This browser cannot show 3D models (WebGL 2 is off).");
    Object.assign(this, makeProgram(gl, VERTEX_SHADER, PIXEL_SHADER, ["position", "normal", "uv", "weights", "bones"]));
    gl.useProgram(this.program);
    this.effects = this.scenery = this.enemies = this.screen = this.amount = null; this.alone = false; this.mapLight = true;
    this.figure = new Figure(gl, this);
    gl.uniform1i(this.at.joints, 1);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.CULL_FACE);
    this.model = null;
    this.camera = null; this.sceneCamera = true; this.along = [0, 0, 0]; this.frame = 0; this.rate = 60;
    this.turn = 0.35; this.tilt = 0.05; this.zoom = 1; this.center = [0, 0, 0]; this.reach = 1;
    this.listen();
    new ResizeObserver(() => this.draw()).observe(canvas);
  }

  listen() {
    const canvas = this.canvas, held = new Map();
    let gap = 0, still = null;
    canvas.addEventListener("contextmenu", e => e.preventDefault());
    canvas.addEventListener("pointerdown", e => { canvas.setPointerCapture(e.pointerId); held.set(e.pointerId, e); gap = 0; still = held.size === 1 ? e : null; });
    const drop = e => {
      if (still && e.type === "pointerup" && this.onpick && this.model && !this.alone) {
        const box = canvas.getBoundingClientRect(), found = this.figure.bitAt(this.whole, (e.clientX - box.left) / box.width * 2 - 1, 1 - (e.clientY - box.top) / box.height * 2);
        this.onpick(found);
      }
      held.delete(e.pointerId); gap = 0; still = null;
    };
    canvas.addEventListener("pointerup", drop);
    canvas.addEventListener("pointercancel", drop);
    canvas.addEventListener("pointermove", e => {
      const before = held.get(e.pointerId);
      if (!before || !this.model) return;
      if (still && Math.hypot(e.clientX - still.clientX, e.clientY - still.clientY) > 4) still = null;  // a drag, not a click
      const dx = e.clientX - before.clientX, dy = e.clientY - before.clientY;
      held.set(e.pointerId, e);
      if (held.size === 2) {
        const [a, b] = [...held.values()], now = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
        if (gap) this.zoomBy(now / gap);
        gap = now;
        this.pan(dx / 2, dy / 2);
      } else if (e.shiftKey || e.buttons & 6) this.pan(dx, dy);
      else { this.turn += dx * .01; this.tilt = Math.max(-1.4, Math.min(1.4, this.tilt + dy * .01)); }
      this.draw();
    });
    canvas.addEventListener("wheel", e => { e.preventDefault(); this.zoomBy(Math.exp(-e.deltaY * .001)); this.draw(); }, { passive: false });
    canvas.addEventListener("keydown", e => {
      const step = { ArrowLeft: [-.15, 0], ArrowRight: [.15, 0], ArrowUp: [0, -.1], ArrowDown: [0, .1] }[e.key];
      if (step) { this.turn += step[0]; this.tilt = Math.max(-1.4, Math.min(1.4, this.tilt + step[1])); }
      else if (e.key === "+" || e.key === "=") this.zoomBy(1.1);
      else if (e.key === "-") this.zoomBy(1 / 1.1);
      else return;
      e.preventDefault();
      this.draw();
    });
  }

  zoomBy(factor) { this.zoom = Math.max(.4, Math.min(14, this.zoom * factor)); }

  pan(dx, dy) {
    const unit = this.reach * 2 / this.zoom / this.canvas.clientHeight;
    this.center[0] -= dx * unit * Math.cos(this.turn);
    this.center[2] -= dx * unit * -Math.sin(this.turn);
    this.center[1] += dy * unit;
  }

  setModel(model, keepView) {
    this.figure.setModel(model);
    const { spots } = this.figure;
    this.camera = null; this.along = [0, 0, 0]; this.alone = false;
    this.setEffects(null);
    this.setScenery(null);
    this.setEnemies(null);
    this.setScreen(null);
    const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < spots.length; i++) { const k = i % 3; low[k] = Math.min(low[k], spots[i]); high[k] = Math.max(high[k], spots[i]); }
    this.box = { low, high };
    this.head = model.head;
    this.model = model;
    if (!keepView) this.look("body");
  }

  // A move from the server, or null for the resting pose.
  setMove(move) {
    this.figure.skeleton.setMove(move);
    this.rate = move ? move.rate : 60;
    this.alone = Boolean(move && move.alone);
    const camera = move && move.camera;
    this.camera = camera ? { turns: floats(camera.turns), places: floats(camera.places), heights: floats(camera.heights) } : null;
    this.showFrame(move ? move.first : 0);
  }

  // The effects of the scene from the server, or null.
  setEffects(data) {
    if (this.effects) this.effects.free();
    this.effects = null;
    if (data) this.effects = new Effects(this.gl, data, this.paint());
  }

  // The ground and the sky from the server, or null.
  setScenery(data) {
    if (this.scenery) this.scenery.free();
    this.scenery = null;
    if (data && data.things.length) this.scenery = new Scenery(this.gl, data, this.paint());
  }

  // The places from the server with a model, or null.
  setEnemies(places, enemy) {
    if (this.enemies) this.enemies.free();
    this.enemies = null;
    if (places && places.targets.length) this.enemies = new Enemies(this.gl, this, places, enemy);
  }

  // Fades and changes of the camera, or null.
  setScreen(data) { this.screen = data; }

  // The color over the picture: red, green, blue and how solid it is.
  get fade() { return this.screen ? stateAt(this.screen.fades, this.frame).color || [0, 0, 0, 0] : [0, 0, 0, 0]; }

  // How far a shake moves the camera.
  shake(frame) {
    const now = this.screen.shakes.filter(s => s[0] <= frame).pop();
    if (!now || !now[2].length) return [0, 0, 0];
    const [start, again, keys] = now, long = Math.max(...keys.map(k => k[0] + k[3]));
    const at = again && long ? (frame - start) % long : frame - start;
    return stateAt([[0, "offset", [0, 0, 0], 0], ...keys], at).offset;
  }

  paint() { return this.painter = this.painter || makeProgram(this.gl, EFFECT_VERTEX, EFFECT_PIXEL, ["position", "normal", "uv", "weights", "bones", "tint"]); }

  showFrame(frame) { this.pose(frame); this.draw(); }

  pose(frame) {
    const { skeleton } = this.figure;
    this.figure.showFrame(frame);
    this.frame = frame;
    // Skill scenes go far away from the start, so the view goes along.
    this.along = skeleton.move && skeleton.move.scene ? skeleton.moved(frame) : [0, 0, 0];
  }

  get overlay() { return this.flat = this.flat || new Overlay(this.gl); }

  blursAt(frame) { return this.screen ? this.screen.blurs.filter(b => b.start <= frame && (b.end === null || b.end > frame)) : []; }

  // The map whose light and filters are on in a frame, or null.
  mapAt(frame) { return this.scenery && this.mapLight ? this.scenery.map(frame) : null; }

  // A scene with blur or color filters. Every picture needs the ones before it, so a jump has to draw a few of them first.
  smear(width, height) {
    const { gl, overlay, frame } = this, blurs = this.blursAt(frame), mixes = blurs.filter(b => b.kind === "mix");
    overlay.prepare(width, height);
    const view = [this.turn, this.tilt, this.zoom, ...this.center, this.reach, this.sceneCamera, this.alone,
      this.model, this.effects, this.scenery, this.enemies, this.screen, this.mapLight], { last } = overlay;
    let first = frame;
    if (last && last.frame < frame && last.frame >= frame - 8 && last.view.every((v, n) => v === view[n])) first = last.frame + 1;
    else {
      overlay.trails.forEach(({ texture, frame: buffer }) => { gl.deleteTexture(texture); gl.deleteFramebuffer(buffer); });
      overlay.trails.clear();
      for (const blur of mixes) {
        const solid = Math.min(.999, stateAt(blur.steps, frame - blur.start).color[3]);
        const needed = solid > 0 ? Math.min(30, Math.ceil(Math.log(.01) / Math.log(solid))) : 0;
        first = Math.min(first, Math.max(0, blur.start, frame - needed));
      }
    }
    for (let k = first; k <= frame; k++) {
      if (this.frame !== k) this.pose(k);
      gl.bindFramebuffer(gl.FRAMEBUFFER, overlay.raw);
      this.drawScene(width, height, false, true);
      overlay.copy(overlay.raw, overlay.now.frame);
      const on = this.blursAt(k), map = this.mapAt(k);
      if (map && map.filters.some(f => f.kind === "fog")) overlay.copy(overlay.raw, overlay.deep.frame, gl.DEPTH_BUFFER_BIT);
      if (map) for (const change of map.filters) overlay.filter(change, this.sight);
      for (const [blur, { texture, frame: buffer }] of overlay.trails) if (!on.includes(blur)) {
        gl.deleteTexture(texture); gl.deleteFramebuffer(buffer);
        overlay.trails.delete(blur);
      }
      for (const blur of on) if (blur.kind === "mix") overlay.mix(blur, k); else if (blur.kind in FILTERS) overlay.filter(blur);
    }
    overlay.last = { frame, view };
    if (blurs.some(b => b.kind === "soft")) overlay.soften();
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    overlay.quad(overlay.now.texture, FULL, {});
    this.drawNumbers(width, height);
  }

  adjust(items) { this.figure.adjust(items); this.draw(); }

  choose(numbers) { this.figure.choose(numbers); this.draw(); }

  // paints: texture name -> { width, height, mips, data }
  setPaints(paints) { this.figure.paints = paints; }

  setColors(colors) {
    if (!this.model) return;
    this.figure.setColors(colors);
    this.draw();
  }

  look(kind) {
    const { low, high } = this.box, tall = high[1] - low[1];
    this.turn = .35; this.tilt = .05; this.zoom = 1;
    this.reach = Math.max(tall, (high[0] - low[0]) * .8) * .56;
    this.center = [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, 0];
    if (kind === "face" && this.head) {
      const up = [this.head[0], this.head[1] + (high[1] - this.head[1]) * .3, this.head[2]];
      const { matrices, skeleton } = this.figure, m = matrices && matrices.subarray(skeleton.head * 16);
      this.center = m ? [0, 1, 2].map(k => m[k] * up[0] + m[k + 4] * up[1] + m[k + 8] * up[2] + m[k + 12] - this.along[k]) : up;
      this.zoom = this.reach / (Math.max(high[1] - this.head[1], tall * .12) * .75);
    }
    this.draw();
  }

  // With a size: a picture of the character alone, on a clear background.
  draw(width, height) {
    const gl = this.gl, canvas = this.canvas;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const w = width || Math.round(canvas.clientWidth * ratio), h = height || Math.round(canvas.clientHeight * ratio);
    if (!w || !h) return;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    if (!width && this.model) {
      const map = this.mapAt(this.frame);
      if (this.blursAt(this.frame).length || (map && map.filters.length)) return this.smear(w, h);
    }
    if (this.flat && !width) this.flat.forget();
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    this.drawScene(w, h, Boolean(width), false);
    if (!width) this.drawNumbers(w, h);
  }

  drawScene(w, h, alone, blurred) {
    const gl = this.gl;
    gl.viewport(0, 0, w, h);
    const effects = !alone && this.effects && this.frame < this.effects.frames ? this.effects : null;
    const scenery = !alone && this.scenery, enemies = !alone && this.enemies && this.frame < this.enemies.frames ? this.enemies : null;
    // Light can only be added to something dark.
    gl.clearColor(...(effects || scenery || enemies || blurred ? [.11, .11, .15, 1] : [0, 0, 0, 0]));
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!this.model) return;
    let lens = 4, half = this.reach / this.zoom, rotate, view;
    const away = half * lens;
    let near = away * .02 + .001, far = away + (scenery || enemies ? 1000 : this.reach * 8);
    const cy = Math.cos(this.turn), sy = Math.sin(this.turn), cx = Math.cos(this.tilt), sx = Math.sin(this.tilt);
    // Turn around the up axis, tilt, then step back.
    rotate = [cy, sx * sy, -cx * sy, 0, 0, cx, sx, 0, sy, -sx * cy, cx * cy, 0, 0, 0, 0, 1];
    const move = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, ...this.center.map((c, i) => -c - this.along[i]), 1];
    view = multiply([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, -away, 1], multiply(rotate, move));
    if (this.camera && this.sceneCamera) {
      const { turns, places, heights } = this.camera, at = (keys, size) => keys.length > size ? this.frame * size : 0;
      let p = [...places.subarray(at(places, 3)).subarray(0, 3)];
      const s = at(turns, 3);
      const [x, y, z, r] = angles(turns.subarray(s, s + 3));
      // The camera looks along its own -z. Its axes become the rows of the view.
      let axes = [[1 - 2 * (y * y + z * z), 2 * (x * y + z * r), 2 * (x * z - y * r)],
        [2 * (x * y - z * r), 1 - 2 * (x * x + z * z), 2 * (y * z + x * r)],
        [2 * (x * z + y * r), 2 * (y * z - x * r), 1 - 2 * (x * x + y * y)]];
      let height = heights[at(heights, 1)];
      if (this.screen) {
        const { place = [0, 0, 0], turn = [0, 0, 0], angle = [0], zoom = [0] } = stateAt(this.screen.camera, this.frame), shake = this.shake(this.frame);
        const m = compose([1, 1, 1], angles(turn.map(v => v * Math.PI / 180)), [0, 0, 0]);
        axes = axes.map(a => [0, 1, 2].map(k => m[k] * a[0] + m[k + 4] * a[1] + m[k + 8] * a[2]));
        p = p.map((v, k) => v + place[k] + shake[k] - axes[2][k] * zoom[0]);
        height = Math.max(1, Math.min(179, height + angle[0]));
      }
      const back = axes.map(a => -(a[0] * p[0] + a[1] * p[1] + a[2] * p[2]));
      rotate = [axes[0][0], axes[1][0], axes[2][0], 0, axes[0][1], axes[1][1], axes[2][1], 0, axes[0][2], axes[1][2], axes[2][2], 0, 0, 0, 0, 1];
      view = [...rotate.slice(0, 12), ...back, 1];
      lens = 1 / Math.tan(height * Math.PI / 360);
      const { home } = this.figure.skeleton, body = [0, 1, 2].map(i => (home ? home[12 + i] : 0) + this.along[i] - p[i]);
      half = Math.hypot(...body) / lens;
      near = .05; far = 1000;
    }
    const lensing = [lens * h / w, 0, 0, 0, 0, lens, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0];
    const whole = multiply(lensing, view);
    this.inShot = this.camera && this.sceneCamera && !this.alone ? this.sees(whole) : true;
    gl.useProgram(this.program);
    gl.uniformMatrix4fv(this.at.camera, false, whole);
    // The light stays at the viewer's upper left, or comes from the sun of the map.
    const light = [-.4, .5, .77], map = alone ? null : this.mapAt(this.frame), lit = map && scenery.lighting(map);
    const sun = lit && lit.suns.length ? lit.suns[0] : [0, 1, 2].map(i => rotate[i * 4] * light[0] + rotate[i * 4 + 1] * light[1] + rotate[i * 4 + 2] * light[2]);
    gl.uniform3f(this.at.light, ...sun);
    const line = Math.min(half, this.reach * .5) * .006;
    if (!this.alone) this.figure.draw(line, !alone);
    if (enemies) enemies.draw(this.frame, this.rate, line);
    gl.cullFace(gl.BACK);
    if (effects || scenery) {
      const eye = [0, 1, 2].map(k => -(view[k * 4] * view[12] + view[k * 4 + 1] * view[13] + view[k * 4 + 2] * view[14]));
      const lists = scenery ? scenery.lists(this.frame, eye, lit) : [];
      if (effects) lists.push(effects.list(this.frame, eye));
      for (const see of [false, true]) for (const list of lists)
        if ((see ? list.clear : list.solid).length) list.model.draw(list, see, whole, sun, line, list.map);
      gl.cullFace(gl.BACK);
    }
    this.whole = whole; this.near = near;
    const eyeHeight = -(view[4] * view[12] + view[5] * view[13] + view[6] * view[14]);
    this.sight = { near, far, heights: [eyeHeight, rotate[4] * w / (lens * h), rotate[5] / lens, -rotate[6]] };
  }

  drawNumbers(w, h) {
    const { enemies, whole } = this;
    if (!enemies || !this.amount || !this.model || this.frame >= enemies.frames) return;
    for (const [text, at, solid] of enemies.popups(this.frame, this.rate, this.amount)) {
      const [x, y, depth] = [0, 1, 3].map(k => whole[k] * at[0] + whole[k + 4] * at[1] + whole[k + 8] * at[2] + whole[k + 12]);
      if (depth < this.near) continue;
      // Longer numbers are larger, as in the game.
      const { texture, wide } = this.overlay.text(text), tall = text.length < 6 ? .11 : text.length < 9 ? .165 : .22, long = tall * wide * h / w;
      this.overlay.quad(texture, [long, 0, 0, 0, 0, -tall, 0, 0, 0, 0, 1, 0, x / depth - long / 2, y / depth + tall / 2, 0, 1],
        { tint: [...enemies.color, solid], upright: true, mix: true });
    }
  }

  // Whether any joint of the character is inside the picture.
  sees(m) {
    const { skeleton } = this.figure;
    return skeleton.worlds(this.frame).some((w, n) => {
      if (skeleton.joints[n] < 0) return false;
      const [x, y, depth] = [0, 1, 3].map(k => m[k] * w[12] + m[k + 4] * w[13] + m[k + 8] * w[14] + m[k + 12]);
      return depth > .05 && Math.abs(x) < depth && Math.abs(y) < depth;
    });
  }

  // The current view as a canvas with a clear background.
  snapshot(width, height) {
    const copy = document.createElement("canvas");
    copy.width = width; copy.height = height;
    this.draw(width, height);
    copy.getContext("2d").drawImage(this.canvas, 0, 0);
    this.draw();
    return copy;
  }

  close() { const lose = this.gl.getExtension("WEBGL_lose_context"); if (lose) lose.loseContext(); }
}

// A picture of a fixed size that can be moved and zoomed inside its frame.
class Picture {
  constructor(width, height, changed) {
    this.width = width; this.height = height; this.changed = changed;
    this.canvas = document.createElement("canvas");
    this.canvas.width = width; this.canvas.height = height;
    this.canvas.className = "picture";
    this.source = null;
    let from = null;
    this.canvas.addEventListener("pointerdown", e => { if (this.source) { from = e; this.canvas.setPointerCapture(e.pointerId); } });
    this.canvas.addEventListener("pointerup", () => { from = null; });
    this.canvas.addEventListener("pointermove", e => {
      if (!from) return;
      const unit = width / this.canvas.clientWidth;
      this.x += (e.clientX - from.clientX) * unit; this.y += (e.clientY - from.clientY) * unit;
      from = e;
      this.draw(); this.changed();
    });
  }

  set(source) {
    this.source = source;
    this.fit = Math.max(this.width / source.width, this.height / source.height);
    this.zoom = 1; this.x = this.width / 2; this.y = this.height / 2;
    this.draw(); this.changed();
  }

  setZoom(zoom) {
    const by = zoom / this.zoom;
    this.x = this.width / 2 + (this.x - this.width / 2) * by;
    this.y = this.height / 2 + (this.y - this.height / 2) * by;
    this.zoom = zoom;
    this.draw(); this.changed();
  }

  draw() {
    const pen = this.canvas.getContext("2d"), scale = this.fit * this.zoom;
    pen.clearRect(0, 0, this.width, this.height);
    pen.imageSmoothingQuality = "high";
    const w = this.source.width * scale, h = this.source.height * scale;
    pen.drawImage(this.source, this.x - w / 2, this.y - h / 2, w, h);
  }

  show(rgba) {  // a picture saved earlier
    this.source = null;
    this.canvas.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(rgba), this.width, this.height), 0, 0);
  }

  rgba() { return toBase64(this.canvas.getContext("2d").getImageData(0, 0, this.width, this.height).data); }

  // The list portrait shows the middle of the big one.
  small(edge, size) {
    const copy = document.createElement("canvas");
    copy.width = copy.height = size;
    const pen = copy.getContext("2d");
    pen.imageSmoothingQuality = "high";
    pen.drawImage(this.canvas, edge, edge, this.width - 2 * edge, this.height - 2 * edge, 0, 0, size, size);
    return toBase64(pen.getImageData(0, 0, size, size).data);
  }
}
