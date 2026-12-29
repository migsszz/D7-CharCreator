"use strict";
// The sounds of a skill scene. Decodes ADPCM, which browsers cannot play, and keeps the time of the scene.

const soundText = (view, at) => String.fromCharCode(...[0, 1, 2, 3].map(k => view.getUint8(at + k)));

// A WAV file with Microsoft ADPCM as { rate, channels: [Float32Array] }, or null for another kind of file.
function decodeAdpcm(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (bytes.length < 12 || soundText(view, 0) !== "RIFF") return null;
  let format = 0, data = null, total = Infinity;
  for (let at = 12; at + 8 <= bytes.length;) {
    const name = soundText(view, at), size = view.getUint32(at + 4, true);
    if (name === "fmt ") format = at + 8;
    if (name === "fact") total = view.getUint32(at + 8, true);
    if (name === "data") data = [at + 8, Math.min(size, bytes.length - at - 8)];
    at += 8 + size + size % 2;
  }
  if (!format || view.getUint16(format, true) !== 2) return null;
  const count = view.getUint16(format + 2, true), rate = view.getUint32(format + 4, true), block = view.getUint16(format + 12, true);
  const each = view.getUint16(format + 18, true), pairs = view.getUint16(format + 20, true);
  if (!data || count < 1 || count > 2 || block <= 7 * count || each !== (block - 7 * count) * 2 / count + 2) throw new Error("damaged sound");
  const factors = Array.from({ length: pairs }, (_, n) => [view.getInt16(format + 22 + n * 4, true), view.getInt16(format + 24 + n * 4, true)]);
  const grow = [230, 230, 230, 230, 307, 409, 512, 614, 768, 614, 512, 409, 307, 230, 230, 230];
  const [start, size] = data, blocks = Math.ceil(size / block), length = Math.min(blocks * each, total);
  const channels = Array.from({ length: count }, () => new Float32Array(length));
  for (let b = 0; b < blocks; b++) {
    const first = start + b * block, end = Math.min(first + block, start + size);
    if (end - first < 7 * count) break;
    const state = channels.map((out, c) => {
      const factor = factors[view.getUint8(first + c)];
      if (!factor) throw new Error("damaged sound");
      const s = { out, factor, step: view.getInt16(first + count + c * 2, true), one: view.getInt16(first + count * 3 + c * 2, true),
        two: view.getInt16(first + count * 5 + c * 2, true), at: b * each };
      for (const value of [s.two, s.one]) if (s.at < length) s.out[s.at++] = value / 32768;
      return s;
    });
    for (let at = first + 7 * count, turn = 0; at < end; at++) {
      const pair = view.getUint8(at);
      for (const code of [pair >> 4, pair & 15]) {
        const s = state[turn++ % count], signed = code > 7 ? code - 16 : code;
        const guess = Math.trunc((s.one * s.factor[0] + s.two * s.factor[1]) / 256);
        const value = Math.max(-32768, Math.min(32767, guess + signed * s.step));
        s.two = s.one; s.one = value;
        s.step = Math.max(16, s.step * grow[code] >> 8);
        if (s.at < length) s.out[s.at++] = value / 32768;
      }
    }
  }
  return { rate, channels };
}

class Sounds {
  constructor(fetchSound) {  // fetchSound(kind, id, language) -> bytes: f32 volume, then a file
    this.fetch = fetchSound;
    this.volume = .6;
    this.known = new Map();  // key -> promise of { buffer, volume }
    this.events = []; this.playing = new Set(); this.context = null; this.turn = 0;
  }

  open() {
    if (!this.context) {
      this.context = new AudioContext();
      this.out = this.context.createGain();
      // Many sounds at once would be too loud.
      const limit = this.context.createDynamicsCompressor();
      this.out.connect(limit); limit.connect(this.context.destination);
      this.setVolume(this.volume);
    }
    return this.context;
  }

  setVolume(volume) {
    this.volume = volume;
    if (this.out) this.out.gain.value = volume * volume * .8;
  }

  get(kind, id, language) {
    const key = `${kind} ${id} ${kind === "voice" ? language : ""}`;
    let made = this.known.get(key);
    if (made) this.known.delete(key);  // back to the end, the first ones leave first
    else {
      made = (async () => {
        const bytes = await this.fetch(kind, id, language), context = this.open();
        const volume = new DataView(bytes.buffer, bytes.byteOffset).getFloat32(0, true), file = bytes.slice(4);
        const plain = decodeAdpcm(file);
        if (!plain) return { volume, buffer: await context.decodeAudioData(file.buffer) };
        const buffer = context.createBuffer(plain.channels.length, Math.max(1, plain.channels[0].length), plain.rate);
        plain.channels.forEach((c, n) => buffer.copyToChannel(c, n));
        return { volume, buffer };
      })();
      made.catch(() => this.known.delete(key));
    }
    this.known.set(key, made);
    return made;
  }

  // Loads what a scene needs. Gives the number of sounds that cannot be played.
  async load(events, language) {
    this.clear();
    const turn = this.turn, jobs = [], ready = events.map(event => ({ ...event, buffers: [] }));
    for (const event of ready) for (const id of event.ids) jobs.push([event, id]);
    const work = async () => {
      for (let job; (job = jobs.shift());) {
        try { job[0].buffers.push(await this.get(job[0].kind, job[1], language)); } catch { /* counted below */ }
      }
    };
    await Promise.all(Array.from({ length: 6 }, work));
    while (this.known.size > 250) this.known.delete(this.known.keys().next().value);
    if (turn === this.turn) this.events = ready;  // else another scene was chosen
    return ready.filter(e => !e.buffers.length).length;
  }

  // Plays one of some lines now, on its own.
  async once(kind, ids, language) {
    const id = ids[Math.floor(Math.random() * ids.length)], sound = await this.get(kind, id, language);
    this.stop();
    this.start({ frame: 0, kind, volume: 1, pitch: 1, later: [], buffers: [sound] }, 60);
  }

  clear() { this.stop(); this.events = []; this.turn++; }

  // Starts what begins after frame "from" and not after frame "to".
  pass(from, to, rate) {
    for (const event of this.events) if (event.frame > from && event.frame <= to && event.buffers.length) this.start(event, rate);
  }

  start(event, rate) {
    const context = this.open(), { buffer, volume } = event.buffers[Math.floor(Math.random() * event.buffers.length)];
    if (context.state === "suspended") context.resume();
    const source = context.createBufferSource(), gain = context.createGain(), now = context.currentTime;
    // The game itself plays voices at 2.5 times the volume of other sounds.
    const loud = volume * (event.kind === "voice" ? 2.5 : 1);
    source.buffer = buffer;
    source.playbackRate.value = event.pitch;
    gain.gain.setValueAtTime(event.volume * loud, now);
    let last = event.volume;
    for (const [frame, value, fade] of event.later) {
      const at = now + Math.max(0, frame - event.frame) / rate;
      gain.gain.setValueAtTime(last * loud, at);
      gain.gain.linearRampToValueAtTime(value * loud, at + Math.max(.01, fade / rate));
      last = value;
    }
    source.connect(gain); gain.connect(this.out);
    source.onended = () => { this.playing.delete(source); gain.disconnect(); };
    this.playing.add(source);
    source.start();
  }

  stop() {
    for (const source of this.playing) source.stop();
    this.playing.clear();
  }
}
