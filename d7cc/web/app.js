"use strict";
const token = document.querySelector("meta[name=d7cc-token]").content;
const view = document.getElementById("view");
const messageBox = document.getElementById("message");
let data = null, state = null, dirty = false, messageTimer, viewer = null, donor = null;  // donor: the view that pieces are taken from
let soundVolume = .6, voiceLanguage = "jp", enemyId = null, manyEnemies = true, damageShown = true, damageAmount = 12345, mapLight = true;  // kept while the page is open

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value; else node.setAttribute(key, value);
  }
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}

async function api(path, body) {
  const options = { headers: { "X-D7CC-Token": token } };
  if (body) Object.assign(options, { method: "POST", body: JSON.stringify(body) });
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("The tool is not running any more. Start it again, then reload this page."); }
  if (response.headers.get("Content-Type") === "application/octet-stream") return new Uint8Array(await response.arrayBuffer());
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function say(text, bad) {
  clearTimeout(messageTimer);
  messageBox.textContent = text;
  messageBox.className = bad ? "bad" : "";
  messageBox.hidden = false;
  messageTimer = setTimeout(() => { messageBox.hidden = true; }, bad ? 12000 : 6000);
}

// Runs an action from a button: no double clicks, errors shown.
function act(work) {
  return async event => {
    const button = event && event.currentTarget;
    if (button) button.disabled = true;
    messageBox.hidden = true;
    try { await work(); } catch (error) { say(error.message, true); }
    if (button) button.disabled = false;
  };
}

const leave = () => !dirty || confirm("Discard your unsaved changes?");
window.addEventListener("beforeunload", event => { if (dirty) event.preventDefault(); });

function show(...nodes) {
  if (viewer) { viewer.close(); viewer = null; }
  if (donor) { donor.close(); donor = null; }
  view.replaceChildren(...nodes.filter(Boolean));
  window.scrollTo(0, 0);
}

async function home() {
  dirty = false;
  state = await api("/api/state");
  document.getElementById("folder").textContent = state.game || "";
  document.getElementById("change").hidden = document.getElementById("reload").hidden = !state.game;
  if (!state.game) return folderView(state.found);
  data = await api("/api/data");
  await refreshImports();
  homeView();
}

function folderView(found) {
  const input = el("input", { type: "text", value: found[0] || "", placeholder: "C:\\Program Files (x86)\\Steam\\steamapps\\common\\..." });
  const open = async folder => { await api("/api/open", { folder }); await home(); };
  show(el("h2", {}, "Where is Disgaea 7 installed?"),
    el("section", {},
      el("p", {}, "Choose the folder that has Disgaea7.exe in it. The Overlord mod must be installed, and the game started once with it."),
      found.length > 1 ? el("div", { className: "row" }, ...found.map(f => el("button", { className: "quiet", onclick: act(() => open(f)) }, f))) : null,
      el("form", { className: "row", onsubmit: e => { e.preventDefault(); act(() => open(input.value))(); } },
        el("div", { className: "grow" }, el("label", { className: "field" }, "Game folder", input)),
        el("button", {}, "Open"))));
}

function homeView() {
  const items = state.characters.map(c => el("li", {},
    el("div", { className: "grow" },
      el("strong", {}, c.spec.name), " ", el("span", { className: "soft" }, c.spec.title),
      el("div", { className: "soft" }, `Based on ${c.baseName}. Character ID ${c.id}, bill ID ${c.wish}.`),
      ...c.problems.map(p => el("div", { className: "warn" }, p))),
    el("button", { className: "quiet", onclick: act(() => edit(c)) }, "Edit"),
    el("button", { className: "quiet", onclick: act(() => remove(c)) }, "Remove")));
  show(el("div", { className: "row" }, el("h2", { className: "grow" }, "Your characters"),
      el("button", { onclick: chooseBase }, "New character")),
    el("section", {}, items.length ? el("ul", { className: "list" }, ...items)
      : el("p", { className: "soft" }, "None yet. A new character starts as a copy of one that is already in the game.")),
    items.length ? el("p", { className: "soft", style: "margin-top:12px" }, "Restart the game after a change. The recruit bill is in the Dark Assembly.") : null);
}

async function remove(c) {
  if (!confirm(`Remove ${c.spec.name}?\n\nIf a save has this character in the party, dismiss them in the game and save first. A save that still has a removed character may not load.`)) return;
  await api("/api/remove", { id: c.id });
  await home();
  say(`${c.spec.name} was removed.`);
}

// A search box with a list of matches under it.
// now: tells which item is in use. The list stays open and where it is when something is picked.
function picker(items, label, line, choose, extra, now = () => false) {
  const input = el("input", { type: "search", placeholder: label, "aria-label": label });
  const list = el("div", { className: "pick" });
  const refresh = () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    const hits = items().filter(i => words.every(w => i.text.includes(w)));
    const top = list.scrollTop, at = [...list.children].indexOf(document.activeElement);
    list.replaceChildren(...hits.slice(0, 80).map(i => el("button", { type: "button", className: now(i) ? "now" : "", "aria-pressed": String(now(i)), onclick: () => choose(i) }, ...line(i))));
    if (!hits.length) list.append(el("p", { className: "soft" }, "No matches."));
    if (hits.length > 80) list.append(el("p", { className: "soft" }, `${hits.length - 80} more. Type to narrow the list.`));
    list.scrollTop = top;
    if (at >= 0 && list.children[at]) list.children[at].focus({ preventScroll: true });
  };
  input.oninput = () => { refresh(); list.scrollTop = 0; };
  refresh();
  return { node: el("div", {}, input, extra, list), refresh, input };
}

const searchable = (item, ...texts) => Object.assign(item, { text: texts.join(" ").toLowerCase() });

function chooseBase() {
  data.bases.forEach(b => searchable(b, b.name, b.title, String(b.id)));
  const all = el("input", { type: "checkbox" });
  const box = picker(() => data.bases.filter(b => all.checked || b.tier === 0), "Search by name, title or ID",
    b => [el("strong", {}, b.name), " ", el("span", { className: "soft" }, `${b.title} · ${b.unique ? "unique" : "class"} · ID ${b.id}`)],
    b => act(async () => {
      const t = await api(`/api/template?base=${b.id}`);
      editor(null, t.spec, t.colors, b.name);
    })(),
    el("label", { className: "soft" }, all, " Show higher class tiers too"));
  all.onchange = box.refresh;
  show(el("div", { className: "row" }, el("h2", { className: "grow" }, "Choose a starting character"),
      el("button", { className: "quiet", onclick: homeView }, "Cancel")),
    el("section", {}, el("p", {}, "Your character starts as a copy of this one. You can change the body, hair, face, colors, voice, pictures, stats and skills."), box.node));
  box.input.focus();
}

async function edit(c) {
  const t = await api(`/api/template?base=${c.spec.base}`);
  editor(c.id, structuredClone(c.spec), t.colors, c.baseName);
}

const HEADINGS = { skin: "Skin", hair: "Hair and headgear", face: "Face", body: "Outfit and body" };

const JOINT_NAMES = [["", "like on the original"], ["Head_M", "head"], ["Neck_M", "neck"], ["Chest_M", "chest"], ["Spine1_M", "belly"], ["Root_M", "hips"],
  ...[["Scapula", "collarbone"], ["Shoulder", "upper arm"], ["Elbow", "forearm"], ["Wrist", "hand"], ["Hip", "thigh"], ["Knee", "shin"], ["Ankle", "foot"]]
    .flatMap(([joint, name]) => [[`${joint}_L`, `left ${name}`], [`${joint}_R`, `right ${name}`]])];
const PART_OF = { b: "body", h: "hair", f: "face" };  // the first letter of a piece's name

// The model preview with parts, pieces, colors, textures and size.
function lookSection(id, spec, colors, touch) {
  const look = spec.look;
  const canvas = el("canvas", { className: "stage", tabIndex: 0, "aria-label": "3D preview. Arrow keys turn it, plus and minus zoom." });
  const note = el("p", { className: "stage-note" }, "Loading the model...");
  const swatches = el("div", {}), parts = el("div", {});
  let model = null, asked = 0, frame = 0;
  const nameOf = id => { if (isImport(id)) return (importOf(id) || { name: "a deleted model" }).name; const b = data.bases.find(x => x.id === id); return b ? b.name : `ID ${id}`; };

  const paint = () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => { if (viewer && model) viewer.setColors(look.colors); });
  };
  const bodyId = () => look.body === "own" ? spec.base : look.body;
  const itemOf = part => look.added.find(item => `add${item.id}` === part);
  const owner = part => itemOf(part) ? itemOf(part).from : part === "body" || look[part] === "own" ? bodyId() : look[part];
  const shown = () => ({ base: spec.base, color: spec.color, look });
  // Painted textures by where they come from, so they stay when other parts change.
  const paints = new Map(), originOf = t => `${owner(t.part)}/${t.file}/${itemOf(t.part) ? t.part : ""}`;
  let unread = Boolean(id && look.paint.length);
  const usePaints = () => {
    const now = new Map(model.textures.filter(t => paints.has(originOf(t))).map(t => [t.name, paints.get(originOf(t))]));
    look.paint = [...now.keys()].sort();
    viewer.setPaints(now);
  };
  const load = async (keepView, quiet) => {
    const turn = ++asked;
    note.hidden = false;
    note.textContent = "Loading the model...";
    try {
      const [fresh, saved] = await Promise.all([api("/api/preview", { spec: shown() }), unread ? api(`/api/paints?id=${id}`) : {}]);
      if (turn !== asked || !canvas.isConnected) return true;
      if (!viewer) viewer = new Viewer(canvas);
      if (unread) {
        const lost = look.paint.filter(name => !saved[name]);
        if (lost.length) say(`These painted textures are gone, so the originals are shown. Load your pictures again: ${lost.join(", ")}`, true);
      }
      unread = false;
      for (const t of fresh.textures) if (saved[t.name]) paints.set(originOf(t), { ...saved[t.name], data: fromBase64(saved[t.name].data) });
      const known = part => fresh.swatches.filter(s => s.part === part).map(s => s.color);
      for (const part of Object.keys(look.colors)) {
        // Colors of a part that is gone would stop the character from saving.
        const kept = Object.entries(look.colors[part]).filter(([old]) => known(part).includes(old));
        if (kept.length) look.colors[part] = Object.fromEntries(kept); else delete look.colors[part];
      }
      model = fresh;
      viewer.setModel(model, keepView);
      usePaints();
      viewer.adjust(look.added);
      viewer.onpick = picking ? pickPiece : null;
      drawMoves();
      drawColors(model.colors);
      note.hidden = true;
      drawSwatches(); drawParts(); drawPieces(); drawTextures(); paint();
      return true;
    } catch (error) {
      if (turn !== asked) return true;
      if (keepView && model) { note.hidden = true; if (!quiet) say(error.message, true); return false; }
      note.textContent = error.message;
      drawSwatches(); drawParts();
      return false;
    }
  };

  // ---- animations
  const cache = new Map();
  let wanted = null, move = null, time = 0, heard = -1, playing = false, last = 0, ticket = 0;
  const pick = el("select", { "aria-label": "Move", onchange: e => { wanted = e.target.value || null; showMove(true); } });
  const playButton = el("button", { type: "button", className: "quiet play", disabled: true, onclick: () => play(!playing) }, "Play");
  const bar = el("input", { type: "range", min: 0, max: 0, step: 1, value: 0, disabled: true, "aria-label": "Frame",
    oninput: e => { play(false); time = Number(e.target.value); viewer.showFrame(time); label(); } });
  const count = el("span", { className: "soft count" });
  const label = () => {
    bar.value = Math.floor(time);
    away.hidden = !move || Boolean(viewer.effects) || (viewer.inShot && !viewer.alone);
    away.textContent = viewer.alone ? "This scene only has effects. The character is not in it." : "The character is not in this shot.";
    const [red, green, blue, solid] = viewer.fade;
    fade.style.backgroundColor = `rgba(${red * 255}, ${green * 255}, ${blue * 255}, ${solid})`;
    count.textContent = move ? `${Math.floor(time) + 1} / ${move.frames}` : "";
  };
  const tick = now => {
    if (!playing || !canvas.isConnected || !viewer) { playing = false; sounds.stop(); return; }
    time += Math.min(now - last, 250) / 1000 * move.rate;
    if (time >= move.frames) { sounds.pass(heard, move.frames, move.rate); heard = -1; time %= move.frames; }
    last = now;
    viewer.showFrame(Math.floor(time));
    sounds.pass(heard, Math.floor(time), move.rate);
    heard = Math.floor(time);
    label();
    requestAnimationFrame(tick);
  };
  const play = on => {
    const start = on && move && !playing;
    playing = Boolean(on && move);
    playButton.textContent = playing ? "Pause" : "Play";
    if (!playing) sounds.stop();
    if (start) { last = performance.now(); heard = Math.floor(time) - 1; requestAnimationFrame(tick); }
  };
  const showMove = async start => {
    const turn = ++ticket, run = start || playing, body = `${bodyId()} ${wanted}`, keep = start ? null : time;
    play(false);
    let next = null;
    if (wanted !== null) {
      next = cache.get(body);
      try {
        if (!next) cache.set(body, next = await api("/api/move", { spec: { base: spec.base, color: spec.color, look }, move: /^\d+$/.test(wanted) ? Number(wanted) : wanted }));
      } catch (error) {
        if (turn !== ticket) return;
        say(error.message, true);
        wanted = null; next = null;
      }
      if (turn !== ticket || !canvas.isConnected) return;
      if (cache.size > 12) cache.delete(cache.keys().next().value);
    }
    move = next;
    pick.value = wanted || "";
    time = !move ? 0 : keep !== null && keep < move.frames ? keep : move.first;
    bar.max = move ? move.frames - 1 : 0;
    bar.disabled = playButton.disabled = !move;
    viewer.setMove(move);
    drawCamera();
    await Promise.all(extras.map(extra => extra.load(turn, body)));
    if (turn !== ticket || !canvas.isConnected) return;
    viewer.showFrame(Math.floor(time));
    label();
    play(run);
  };
  // Effects, the background and sounds come after the move, and only when they are wanted.
  // use(data or null) shows them and gives a note, or nothing. ask() gives more to send, changed() follows the box.
  const extra = (title, path, busy, use, { more = [], ask = () => ({}), changed = () => {} } = {}) => {
    let known = null, calls = 0;
    const load = async (turn, body) => {
      const mine = ++calls, late = () => turn !== ticket || mine !== calls || !canvas.isConnected;
      const has = Boolean(move && move.scene);
      line.hidden = !has;
      note.textContent = "";
      await use(null);
      if (!has || !box.checked) return;
      note.textContent = busy;
      try {
        const asked = JSON.stringify([body, spec.voice, ask()]);
        if (!known || known.asked !== asked) {
          const data = await api(path, { spec: { base: spec.base, color: spec.color, look, voice: spec.voice }, move: wanted, ...ask() });
          if (late()) return;
          known = { asked, data };
        }
        const text = await use(known.data);
        if (!late()) note.textContent = text || "";
      } catch (error) { if (!late()) note.textContent = error.message; }
    };
    const again = async () => {
      const turn = ticket;
      await load(turn, `${bodyId()} ${wanted}`);
      if (turn === ticket && canvas.isConnected) { viewer.draw(); label(); }
    };
    const box = el("input", { type: "checkbox", checked: true, onchange: () => { again(); changed(); } });
    const note = el("p", { className: "soft effects-note" });
    const line = el("div", { className: "soft choice", hidden: true }, el("label", {}, box, ` ${title}`), ...more, note);
    return { line, load, again, on: () => box.checked };
  };
  const pictures = count => `${count} picture${count > 1 ? "s" : ""}`;
  const effects = extra("Show effects and props (never part of your pictures)", "/api/effects", "Loading the effects...", data => {
    viewer.setEffects(data);
    const lost = data && viewer.effects.missing;
    return lost && `${pictures(lost)} of this scene could not be found, so a few effects are left out.`;
  });
  const lightBox = el("input", { type: "checkbox", checked: mapLight, onchange: () => { viewer.mapLight = mapLight = lightBox.checked; viewer.draw(); } });
  const lightLabel = el("label", {}, lightBox, " Use the light, fog and colors of the map");
  const scenery = extra("Show the ground and the sky (never part of your pictures)", "/api/scenery", "Loading the background...", data => {
    viewer.setScenery(data);
    viewer.mapLight = mapLight;
    if (!data) return "";
    if (!data.known) return "The script of this skill could not be followed, so its background is not known.";
    const lost = viewer.scenery ? viewer.scenery.missing : 0;
    const missing = data.missing.concat(lost ? [pictures(lost)] : []);
    return missing.length ? `Not found in the game files: ${missing.join(", ")}.` : data.things.length ? "" : "This skill has no background of its own.";
  }, { more: [el("div", {}, lightLabel)] });
  const enemies = new Map();
  const enemyModel = id => {
    if (!enemies.has(id)) {
      const made = api("/api/enemy", { enemy: id });
      made.catch(() => enemies.delete(id));
      enemies.set(id, made);
      if (enemies.size > 4) enemies.delete(enemies.keys().next().value);
    }
    return enemies.get(id);
  };
  if (!data.bases.some(b => b.id === enemyId)) enemyId = (data.bases.find(b => b.name === "Prinny" && b.monster) || data.bases.find(b => b.monster) || data.bases[0]).id;
  data.bases.forEach(b => searchable(b, b.name, b.title, String(b.id)));
  const enemyName = el("span", {}, nameOf(enemyId));
  const enemyChanged = () => { foes.again(); audio.again(); };
  const enemyPicker = picker(() => data.bases.filter(b => b.tier === 0 && b.monster !== null), "Search by name, title or ID",
    b => [el("strong", {}, b.name), " ", el("span", { className: "soft" }, `${b.title} · ID ${b.id}`)],
    b => { enemyId = b.id; enemyName.textContent = b.name; enemyPicker.refresh(); enemyChanged(); }, null, b => b.id === enemyId);
  const enemyBox = el("details", {}, el("summary", {}, "Choose the enemy (now ", enemyName, ")"), enemyPicker.node);
  const enemyCount = el("select", { "aria-label": "Number of enemies", onchange: () => { manyEnemies = enemyCount.value === "all"; enemyChanged(); } },
    ...[["all", "as many as fit"], ["one", "only one"]].map(([value, title]) => el("option", { value, selected: (value === "all") === manyEnemies }, title)));
  const numberNote = el("p", { className: "soft" });
  const numberBox = el("input", { type: "checkbox", checked: damageShown, onchange: () => numberChanged() });
  const numberSize = el("input", { type: "number", min: 1, max: 9e15, step: 1, value: damageAmount, "aria-label": "Damage to show", oninput: () => numberChanged() });
  const numberLine = el("div", {}, el("label", {}, numberBox, " Show damage numbers"), " ", numberSize, " (only an example, not what the skill does)");
  const showNumbers = () => {
    numberNote.hidden = !damageShown;
    if (viewer) viewer.amount = damageShown ? damageAmount : null;
  };
  const numberChanged = () => {
    const amount = Math.floor(Number(numberSize.value));
    if (amount >= 1 && amount <= 9e15) damageAmount = amount;
    damageShown = numberBox.checked;
    showNumbers();
    viewer.draw();
  };
  const foes = extra("Show enemies (never part of your pictures)", "/api/enemies", "Loading the enemies...", async data => {
    viewer.setEnemies(null);
    showNumbers();
    numberNote.textContent = "";
    if (!data) return "";
    if (!data.targets.length) return "This scene has no place for enemies.";
    const turn = ticket, id = enemyId, model = await enemyModel(id);
    if (turn !== ticket || id !== enemyId || !foes.on() || !canvas.isConnected) return "";
    viewer.setEnemies(data, model);
    viewer.draw();
    const { told, numbers } = viewer.enemies;
    numberNote.textContent = numbers.every(list => !list.length) ? "This scene has no damage to show."
      : told ? "The script of this skill shows the number itself."
        : "The game shows the number of this skill after the scene. Here it appears with the first hit.";
    return model.stand ? "" : `${nameOf(id)} has no animations, so it does not move.`;
  }, { more: [" ", enemyCount, enemyBox, numberLine, numberNote], ask: () => ({ enemy: enemyId, many: manyEnemies }), changed: () => audio.again() });
  const screen = extra("Show fades, shakes, blur, color filters and camera moves of the script", "/api/screen", "Loading the screen effects...", data => {
    viewer.setScreen(data);
    return data && !data.known ? "The script of this skill could not be followed, so its screen effects are not known." : "";
  });
  const sounds = new Sounds((kind, id, language) => api(`/api/sound?kind=${kind}&id=${id}&lang=${language}`));
  sounds.setVolume(soundVolume);
  const language = el("select", { "aria-label": "Voices", onchange: () => { voiceLanguage = language.value; audio.again(); } },
    ...[["jp", "Japanese voices"], ["en", "English voices"]].map(([value, title]) => el("option", { value, selected: value === voiceLanguage }, title)));
  const volume = el("input", { type: "range", min: 0, max: 1, step: .05, value: soundVolume, "aria-label": "Volume",
    oninput: () => { soundVolume = Number(volume.value); sounds.setVolume(soundVolume); } });
  const audio = extra("Play the sounds", "/api/sounds", "Loading the sounds...", async data => {
    if (!data) return sounds.clear();
    if (!data.known) return "The script of this skill could not be followed, so its sounds are not known.";
    const lost = await sounds.load(data.sounds, voiceLanguage) + data.missing;
    return lost && `${lost} sound${lost > 1 ? "s" : ""} of this skill could not be found or played.`;
  }, { more: [" ", volume, " ", language], ask: () => ({ enemy: foes.on() ? enemyId : null, many: manyEnemies }) });
  const extras = [effects, scenery, foes, screen, audio];
  const camera = el("input", { type: "checkbox", checked: true, onchange: () => { drawCamera(); viewer.draw(); label(); } });
  const fade = el("div", { className: "fade" });
  const away = el("p", { className: "away", hidden: true }, "The character is not in this shot.");
  const cameraLine = el("label", { className: "soft choice", hidden: true }, camera, " Use the skill's camera (untick to look around yourself)");
  const drawCamera = () => {
    const has = Boolean(move && move.camera);
    cameraLine.hidden = !has;
    viewer.sceneCamera = camera.checked;
    stage.classList.toggle("wide", has && camera.checked);
  };
  const stage = el("div", { className: "stage-box" }, canvas, fade, away, note);
  const moveNote = el("p", { className: "soft", hidden: true });
  let skills = [], listing = 0;
  // The skills of the character. Called again when they change.
  const drawSkills = async () => {
    const turn = ++listing;
    try {
      const list = await api("/api/skills", { spec: { base: spec.base, color: spec.color, look }, skills: spec.act.map(s => s.ID) });
      if (turn !== listing || !model) return;
      skills = list;
    } catch { if (turn !== listing || !model) return; skills = []; }
    drawList();
  };
  // After a new model: the same move again if this body has it.
  const drawMoves = async () => {
    await drawSkills();
    if (!canvas.isConnected) return;
    if (!model.moves.some(m => String(m.id) === wanted) && !skills.some(s => s.id === wanted)) wanted = null;
    await showMove(false);
  };
  const drawList = () => {
    const option = m => el("option", { value: m.id }, `${m.name} (${m.id})`);
    const group = (title, items) => items.length ? [el("optgroup", { label: title }, ...items.map(option))] : [];
    pick.replaceChildren(el("option", { value: "" }, "Resting pose"),
      ...(skills.length ? [el("optgroup", { label: "Skills" }, ...skills.map(s => el("option", { value: s.id || "", disabled: !s.id },
        s.name + (!s.id ? " (no scene of its own)" : s.guessed ? " (found by its name)" : ""))))] : []),
      ...group("Used in the game", model.moves.filter(m => m.used)), ...group("Others in its files", model.moves.filter(m => !m.used)));
    pick.disabled = !model.moves.length && !skills.some(s => s.id);
    pick.value = wanted || "";
    moveNote.textContent = model.movesNote; moveNote.hidden = !model.movesNote;
  };

  const change = (items, color) => {
    for (const s of items) {
      const own = look.colors[s.part] = look.colors[s.part] || {};
      if (color && color !== s.color) own[s.color] = color; else delete own[s.color];
      if (!Object.keys(own).length) delete look.colors[s.part];
    }
    touch(); paint();
  };
  const heading = part => HEADINGS[part] || `Added from ${nameOf(owner(part))}`;
  const drawSwatches = () => {
    if (!model) return swatches.replaceChildren();
    const groups = [["skin", model.swatches.filter(s => s.skin)]].concat(["hair", "face", "body", ...look.added.map(item => `add${item.id}`)].map(p => [p, model.swatches.filter(s => s.part === p && !s.skin)]));
    swatches.replaceChildren(...groups.filter(([, items]) => items.length).map(([key, items]) =>
      el("div", { className: "group" }, el("h4", {}, heading(key)), el("div", { className: "swatches" },
        ...(key === "skin" ? [items] : items.map(i => [i])).map((some, n) => {
          const first = some.find(s => s.part === "face") || some[0];
          const now = (look.colors[first.part] || {})[first.color];
          const reset = el("button", { type: "button", className: "undo", hidden: !now, "aria-label": `Undo ${heading(key)} color ${n + 1}`, title: "Undo", onclick: () => { change(some, null); drawSwatches(); } }, "×");
          return el("span", { className: "swatch" },
            el("input", { type: "color", value: now || first.color, "aria-label": `${heading(key)} color ${n + 1}`,
              oninput: e => { change(some, e.target.value); reset.hidden = e.target.value === first.color; } }), reset);
        })))),
      Object.keys(look.colors).length ? el("button", { type: "button", className: "quiet", style: "margin-top:12px", onclick: () => { look.colors = {}; touch(); paint(); drawSwatches(); } }, "Undo all colors") : "");
  };

  // Give skin on parts from other characters the color of the face.
  const matchSkin = () => {
    const skin = model.swatches.filter(s => s.skin), face = skin.find(s => s.part === "face");
    if (!face) return;
    const now = (look.colors.face || {})[face.color];
    for (const s of skin) if (s.part !== "face") change([s], owner(s.part) === owner("face") ? now : now || face.color);
    drawSwatches();
  };
  const setPart = async (part, value) => {
    const before = structuredClone(look);
    look[part] = value === bodyId() ? "own" : value;
    delete look.colors[part]; delete look.hidden[part];
    if (await load(true)) { matchSkin(); touch(); } else { Object.assign(look, before); drawParts(); }
  };
  // A new body under the head the character has now.
  const setBody = async id => {
    const before = structuredClone(look), beforeColor = spec.color, head = { hair: owner("hair"), face: owner("face") };
    const wear = (hair, face) => {
      look.body = id === spec.base ? "own" : id;
      look.hair = hair === id ? "own" : hair;
      look.face = face === id ? "own" : face;
      look.colors = structuredClone(before.colors);
      look.hidden = structuredClone(before.hidden);
      delete look.colors.body; delete look.hidden.body;
      for (const part of ["hair", "face"]) if (owner(part) !== head[part]) delete look.hidden[part];
      if (look.hair !== before.hair && look.hair === "own") delete look.colors.hair;
      if (look.face !== before.face && look.face === "own") delete look.colors.face;
      spec.color = data.bases.find(b => b.id === id).color;
    };
    for (const [hair, face, lost] of [[head.hair, head.face, ""], [head.hair, id, "face"], [id, head.face, "hair"], [id, id, "head"]]) {
      wear(hair, face);
      if (await load(true, lost !== "head")) {
        matchSkin(); touch();
        if (lost) say(`This body does not take a different ${lost}, so it comes with its own.`);
        return;
      }
    }
    Object.assign(look, before); spec.color = beforeColor; drawParts();
  };
  const partRow = part => {
    const isBody = part === "body", title = { body: "Body", hair: "Hair", face: "Face" }[part];
    const kind = (data.bases.find(b => b.id === spec.base) || {}).monster;
    const all = el("input", { type: "checkbox" });
    const fits = b => b.tier === 0 && b.monster !== null && (!isBody || all.checked || b.monster === kind);
    const box = picker(() => data.bases.filter(fits), "Search by name, title or ID",
      b => [el("strong", {}, b.name), " ", el("span", { className: "soft" }, `${b.title} · ID ${b.id}`)],
      b => act(() => isBody ? setBody(b.id) : setPart(part, b.id))(),
      isBody ? el("label", { className: "soft" }, all, kind ? " Show humanoids too (weapon moves and skills may not work)" : " Show monsters too (weapon moves and skills may not work)") : null, b => b.id === owner(part));
    all.onchange = box.refresh;
    const from = el("span", { className: "soft" });
    const undo = el("button", { type: "button", className: "quiet", onclick: act(() => isBody ? setBody(spec.base) : setPart(part, "own")) }, isBody ? "Undo" : "Use this body's");
    const node = el("div", { className: "part" },
      el("div", { className: "row" }, el("div", { className: "grow" }, el("strong", {}, title), " ", from), undo),
      el("details", {}, el("summary", {}, `Take the ${part} from someone else`), box.node));
    const draw = () => {
      const value = look[part];
      from.textContent = value === "own" ? (isBody ? "of the starting character" : "as on this body") : `from ${nameOf(value)}`;
      undo.hidden = value === "own";
      box.refresh();
    };
    return { node, draw };
  };
  let partRows = null;
  const drawParts = () => {
    if (!model) return;
    data.bases.forEach(b => searchable(b, b.name, b.title, String(b.id)));
    if (!partRows) {
      partRows = ["body", "hair", "face"].map(partRow);
      parts.replaceChildren(...partRows.map(row => row.node));
    }
    partRows.forEach(row => row.draw());
  };

  // ---- loose pieces
  let picking = false;
  const chosen = new Set(), taken = new Set();  // "part name" of pieces on the character, and names of the donor's
  const pieces = el("div", {}), addedList = el("div", {}), textureList = el("div", {});
  const plural = n => `${n} piece${n === 1 ? "" : "s"}`;
  const mark = () => {
    viewer.choose(new Set(model.bits.flatMap((b, n) => chosen.has(`${b.part} ${b.name}`) ? [n] : [])));
    drawTools();
  };
  const pickPiece = n => {
    if (n < 0) return;
    const { part, name } = model.bits[n], key = `${part} ${name}`;
    if (!chosen.delete(key)) chosen.add(key);
    mark();
  };
  // Changes the look and loads the model, or puts everything back.
  const change3d = async work => {
    const before = structuredClone(look);
    if (work() === false) { Object.assign(look, before); return false; }
    chosen.clear();
    if (!await load(true)) { Object.assign(look, before); drawPieces(); drawSwatches(); return false; }
    touch();
    return true;
  };
  const hide = (part, names) => { look.hidden[part] = [...new Set([...look.hidden[part] || [], ...names])]; };
  const byPart = () => {
    const out = new Map();
    for (const key of chosen) { const [part, name] = key.split(" "); out.set(part, [...out.get(part) || [], name]); }
    return out;
  };
  const newItem = (from, names) => {
    const free = [1, 2, 3, 4, 5, 6, 7, 8].find(n => !look.added.some(item => item.id === n));
    if (!free) { say("A character can have 8 groups of added pieces. Remove one first.", true); return null; }
    const item = { id: free, from, pieces: names, joint: "", place: [0, 0, 0], turn: [0, 0, 0], size: [100, 100, 100] };
    if (isImport(from)) {
      item.set = 0;
      // One without a skeleton is mostly a shoulder guard or a hat, not as large as a person.
      if (!look.bare && !importOf(from).joints.length) { item.joint = "Chest_M"; item.size = [30, 30, 30]; }
    }
    for (const key of paints.keys()) if (key.endsWith(`/add${free}`)) paints.delete(key);  // of an older group with this number
    delete look.colors[`add${free}`];
    look.added.push(item);
    return item;
  };
  let open = null;  // the group whose sliders are shown
  const hideChosen = () => change3d(() => {
    for (const [part, names] of byPart()) {
      const item = itemOf(part);
      if (!item) hide(part, names);
      else if (!(item.pieces = item.pieces.filter(n => !names.includes(n))).length) dropItem(item, false);
    }
  });
  const dropItem = (item, back = true) => {
    look.added = look.added.filter(i => i !== item);
    if (!look.added.length) look.bare = false;  // nobody can be invisible
    delete look.colors[`add${item.id}`];
    // Pieces that were moved on the character go back to their place.
    if (back) for (const name of item.pieces) {
      if (look.added.some(i => i.from === item.from && i.pieces.includes(name))) continue;  // a copy still has it
      const part = PART_OF[name[0]], left = (look.hidden[part] || []).filter(n => n !== name);
      if (owner(part) !== item.from) continue;
      if (left.length) look.hidden[part] = left; else delete look.hidden[part];
    }
  };
  // Takes pieces of the character off and puts them back as a group that can be moved.
  const loosen = async () => {
    const groups = [...byPart()], made = [], old = model;
    const done = await change3d(() => {
      for (const [part, names] of groups) {
        if (itemOf(part)) { open = itemOf(part).id; continue; }
        const item = newItem(owner(part), names);
        if (!item) return false;
        hide(part, names);
        made.push([part, item]);
        open = item.id;
      }
    });
    if (!done) return drawPieces();
    // They keep their colors and paint.
    for (const [part, item] of made) {
      const own = `add${item.id}`, before = old.swatches.filter(s => s.part === part), far = (a, b) => parseHex(a).reduce((sum, v, k) => sum + (v - parseHex(b)[k]) ** 2, 0);
      for (const s of model.swatches.filter(s => s.part === own)) {
        const same = before.reduce((best, b) => !best || far(b.color, s.color) < far(best.color, s.color) ? b : best, null);
        const now = same && (look.colors[part] || {})[same.color];
        if (now) change([s], now);
      }
      for (const t of model.textures.filter(t => t.part === own)) {
        const paint = paints.get(`${item.from}/${t.file}/`);
        if (paint) paints.set(originOf(t), paint);
      }
    }
    usePaints(); drawTextures(); drawSwatches(); paint();
  };
  const tools = el("div", {});
  const drawTools = () => {
    const amount = chosen.size, hidden = Object.entries(look.hidden).flatMap(([part, names]) => names.map(name => [part, name]))
      .filter(([part, name]) => !look.added.some(item => item.from === owner(part) && item.pieces.includes(name)));
    const button = (title, work, off) => el("button", { type: "button", className: "quiet", disabled: Boolean(off), onclick: act(work) }, title);
    tools.replaceChildren(
      el("label", { className: "choice" }, el("input", { type: "checkbox", checked: picking, onchange: e => {
        picking = e.target.checked;
        if (!picking) chosen.clear();
        if (model) { viewer.onpick = picking ? pickPiece : null; mark(); }
      } }), " Click the character to choose its pieces"),
      ...(picking ? [el("div", { className: "row tools" }, el("span", { className: "soft" }, amount ? `${plural(amount)} chosen` : "Nothing chosen"),
        button("Hide", hideChosen, !amount), button("Move or resize", loosen, !amount), button("Choose none", async () => { chosen.clear(); mark(); }, !amount))] : []),
      ...(look.added.length ? [el("label", { className: "choice" }, el("input", { type: "checkbox", checked: look.bare, onchange: act(() => change3d(() => { look.bare = !look.bare; })) }),
        " Hide everything of the game's character, and show only what was added")] : []),
      ...(hidden.length && !look.bare ? [el("div", { className: "row tools" }, el("span", { className: "soft" }, `${plural(hidden.length)} hidden`),
        button("Show all again", () => change3d(() => {
          for (const [part, name] of hidden) {
            look.hidden[part] = look.hidden[part].filter(n => n !== name);
            if (!look.hidden[part].length) delete look.hidden[part];
          }
        })))] : []));
  };
  let moving = 0;
  const moved = () => { touch(); cancelAnimationFrame(moving); moving = requestAnimationFrame(() => { if (viewer && model) viewer.adjust(look.added); }); };
  const sliders = (item, key, title, names, low, high, unit) => {
    const rows = names.map((name, k) => {
      const limits = { place: [-1000, 1000], turn: [-180, 180], size: [5, 1000] }[key];
      const set = value => { item[key][k] = Math.max(limits[0], Math.min(limits[1], Math.round(value) || 0)); moved(); };
      const slide = el("input", { type: "range", min: low, max: high, step: 1, value: item[key][k], "aria-label": `${title}: ${name}`,
        oninput: () => { set(Number(slide.value)); exact.value = item[key][k]; } });
      const exact = el("input", { type: "number", min: limits[0], max: limits[1], step: 1, value: item[key][k], "aria-label": `${title}: ${name}, exact`,
        oninput: () => { if (exact.value !== "") { set(Number(exact.value)); slide.value = item[key][k]; } }, onchange: () => { exact.value = item[key][k]; } });
      return { node: el("div", { className: "slider" }, el("span", { className: "soft" }, name), slide, exact), show: () => { slide.value = exact.value = item[key][k]; } };
    });
    if (key === "size") {
      const all = el("input", { type: "range", min: low, max: high, step: 1, value: Math.round((item.size[0] + item.size[1] + item.size[2]) / 3), "aria-label": "Size: all" });
      let from = null;
      all.addEventListener("pointerdown", () => { from = null; });
      all.oninput = () => {
        // All three keep their proportions.
        from = from || { size: item.size.slice(), all: Number(all.defaultValue) || 100 };
        const by = Number(all.value) / from.all;
        item.size = from.size.map(v => Math.max(5, Math.min(1000, Math.round(v * by))));
        rows.forEach(row => row.show()); moved();
      };
      all.onchange = () => { all.defaultValue = all.value; from = null; };
      all.defaultValue = all.value;
      rows.unshift({ node: el("div", { className: "slider" }, el("span", { className: "soft" }, "All"), all, el("span", {})), show: () => {} });
    }
    return el("div", { className: "sliders" }, el("strong", {}, `${title} (${unit})`), ...rows.map(row => row.node));
  };
  const itemBox = item => {
    const joint = el("select", { onchange: () => change3d(() => { item.joint = joint.value; }) },
      ...JOINT_NAMES.map(([value, name]) => el("option", { value, selected: value === item.joint }, name)));
    const made = importOf(item.from), colors = made && made.sets && made.sets.length > 1 ? el("select", { onchange: () => change3d(() => { item.set = Number(colors.value); }) },
      ...made.sets.map((name, n) => el("option", { value: n, selected: n === item.set }, name))) : null;
    const box = el("details", { open: open === item.id, ontoggle: () => { if (box.open) open = item.id; else if (open === item.id) open = null; } },
      el("summary", {}, `${plural(item.pieces.length)} from ${nameOf(item.from)}`),
      sliders(item, "place", "Move", ["Left, right", "Up, down", "Back, front"], -100, 100, "hundredths, a character is about 140 tall"),
      sliders(item, "turn", "Turn", ["Nod", "Spin", "Tilt"], -180, 180, "degrees"),
      sliders(item, "size", "Size", ["Width", "Height", "Depth"], 5, 400, "%"),
      colors ? el("label", { className: "field" }, "Colors", colors) : null,
      el("label", { className: "field" }, "Moves with", joint),
      el("div", { className: "row tools" },
        el("button", { type: "button", className: "quiet", onclick: () => { Object.assign(item, { place: [0, 0, 0], turn: [0, 0, 0], size: [100, 100, 100] }); moved(); drawPieces(); } }, "Put back"),
        el("button", { type: "button", className: "quiet", onclick: act(() => change3d(() => {
          const copy = newItem(item.from, item.pieces.slice());
          if (!copy) return false;
          Object.assign(copy, { place: item.place.slice(), turn: item.turn.slice(), size: item.size.slice(), joint: item.joint });
          if (made) copy.set = item.set;
          if (look.colors[`add${item.id}`]) look.colors[`add${copy.id}`] = { ...look.colors[`add${item.id}`] };
          for (const t of model.textures.filter(t => t.part === `add${item.id}` && paints.has(originOf(t))))
            paints.set(`${item.from}/${t.file}/add${copy.id}`, paints.get(originOf(t)));
          open = copy.id;
        })) }, "Copy"),
        el("button", { type: "button", className: "quiet", onclick: act(() => change3d(() => dropItem(item))) }, "Remove")));
    return el("div", { className: "part" }, box);
  };
  const drawPieces = () => {
    addedList.replaceChildren(...look.added.map(itemBox));
    if (model) mark(); else drawTools();
  };

  // ---- pieces of someone else
  const donorCanvas = el("canvas", { className: "stage", tabIndex: 0, "aria-label": "The character to take pieces from. Click its pieces." });
  const donorBox = el("div", { className: "stage-box donor", hidden: true }, donorCanvas);
  const donorNote = el("p", { className: "soft" });
  let donorId = null, donorModel = null, donorTurn = 0;
  const donorMark = () => {
    donor.choose(new Set(donorModel.bits.flatMap((b, n) => taken.has(b.name) ? [n] : [])));
    donorNote.textContent = taken.size ? `${plural(taken.size)} of ${nameOf(donorId)} chosen` : `Click the pieces of ${nameOf(donorId)} that you want.`;
    addButton.disabled = !taken.size;
  };
  // made: an imported model instead of a character
  const showDonor = async (b, made = null) => {
    const turn = ++donorTurn;
    donorNote.textContent = `Loading ${b.name}...`;
    let fresh;
    try { fresh = await api("/api/preview", { spec: made ? { base: spec.base, color: spec.color, look: { body: look.body, bare: true,
      added: [{ id: 1, from: made.ref, pieces: made.pieces.concat(made.clear) }] } } : { base: b.id, color: b.color, look: {} } }); }
    catch (error) { if (turn === donorTurn) donorNote.textContent = error.message; return; }
    if (turn !== donorTurn || !donorCanvas.isConnected) return;
    donorBox.hidden = addButton.hidden = false;
    if (!donor) donor = new Viewer(donorCanvas);
    donorId = made ? made.ref : b.id; donorModel = fresh; taken.clear();
    donor.setModel(fresh, false);
    donor.setColors({});
    donor.onpick = n => {
      if (n < 0) return;
      const { name } = donorModel.bits[n];
      if (!taken.delete(name)) taken.add(name);
      donorMark();
    };
    donorMark(); donorPicker.refresh();
  };
  const addButton = el("button", { type: "button", hidden: true, disabled: true, onclick: act(async () => {
    const names = [...taken], from = donorId;
    const done = await change3d(() => { const item = newItem(from, names); if (!item) return false; open = item.id; });
    if (!done) return;
    taken.clear(); donorMark(); matchSkin();
  }) }, "Add these pieces");
  const donorPicker = picker(() => data.bases.filter(b => b.tier === 0 && b.monster !== null), "Search by name, title or ID",
    b => [el("strong", {}, b.name), " ", el("span", { className: "soft" }, `${b.title} · ID ${b.id}`)], b => showDonor(b), null, b => b.id === donorId);
  const donorArea = el("details", {}, el("summary", {}, "Add pieces from someone else"), donorPicker.node, donorNote, donorBox, addButton);
  pieces.replaceChildren(tools, addedList, donorArea);

  // ---- imported models
  const models = importPanel({
    use: async made => { if (await change3d(() => {
      // Another whole model makes room.
      for (const item of look.added.filter(i => isImport(i.from) && importOf(i.from) && importOf(i.from).pieces.every(p => i.pieces.includes(p)))) dropItem(item);
      look.bare = true;
      const item = newItem(made.ref, made.pieces.slice());
      if (!item) return false;
      open = item.id;
    })) viewer.look("body"); },
    pick: async made => { donorArea.open = true; await showDonor(made, made); donorArea.scrollIntoView({ block: "nearest" }); },
    changed: async made => { drawPieces(); if (look.added.some(item => item.from === made.ref)) await load(true); },
  });

  // ---- textures
  const fileName = t => t.name.replace(/\.nltx$/i, "");
  const textureOf = async t => {
    const own = paints.get(originOf(t));
    if (own) return own;
    const made = await api("/api/texture", { spec: shown(), name: t.name });
    return { ...made, data: fromBase64(made.data) };
  };
  const loadPaint = async (t, chosenFile) => {
    let image;
    try { image = await createImageBitmap(chosenFile, { colorSpaceConversion: "none", premultiplyAlpha: "none" }); }
    catch { throw new Error("That file is not a picture this browser can open."); }
    const texture = await textureOf(t), { width, height } = texture, canvas = canvasOf(width, height), pen = canvas.getContext("2d", { willReadFrequently: true });
    pen.imageSmoothingQuality = "high";
    pen.drawImage(image, 0, 0, width, height);
    const [made, changed] = paintTexture(texture, pen.getImageData(0, 0, width, height).data);
    if (!changed) return say("This picture is the same as the texture, so nothing changed.");
    if (!model.textures.includes(t)) return;  // another model by now
    paints.set(originOf(t), made);
    usePaints(); paint(); drawTextures(); touch();
    if (image.width !== width || image.height !== height)
      say(`The picture was ${image.width} × ${image.height} and has been resized to ${width} × ${height}, so fine lines may look softer.`);
  };
  const drawTextures = () => {
    textureList.replaceChildren(...model.textures.map((t, n) => {
      if (look.bare && !itemOf(t.part)) return "";
      const file = el("input", { type: "file", accept: "image/png,image/webp,image/jpeg", hidden: true, "aria-label": `Painted picture for ${fileName(t)}`, onchange: act(async () => {
        const [picked] = file.files;
        file.value = "";
        if (picked) await loadPaint(t, picked);
      }) });
      const button = (title, work) => el("button", { type: "button", className: "quiet", onclick: act(work) }, title);
      const painted = paints.has(originOf(t));
      return el("div", { className: "part" }, el("div", {}, el("strong", {}, { body: "Body", hair: "Hair", face: "Face" }[t.part] || heading(t.part)), " ",
          el("span", { className: "soft file" }, `${t.file.replace(/\.nltx$/i, "")} · ${t.fullWidth} × ${t.fullHeight}`)),
        painted ? el("div", { className: "soft" }, "Painted. The color swatches no longer change this texture.") : null,
        el("div", { className: "row tools" },
          button("Save as picture", async () => { const made = await textureOf(t); await saveCanvas(canvasOf(made.width, made.height, readLevel(made.data, 0, made.width, made.height)), `${fileName(t)}.png`); }),
          el("button", { type: "button", className: "quiet", onclick: () => file.click() }, "Load painted picture"), file,
          button("Save layout", () => saveCanvas(drawLayout(model, n, t.fullWidth, t.fullHeight), `${fileName(t)}_layout.png`)),
          painted ? button("Undo paint", async () => { paints.delete(originOf(t)); usePaints(); paint(); drawTextures(); touch(); }) : null));
    }));
  };

  const color = el("select", { onchange: e => { spec.color = Number(e.target.value); touch(); load(true); } });
  const drawColors = count => color.replaceChildren(...Array.from({ length: count }, (_, i) =>
    el("option", { value: i, selected: i === spec.color }, `Color ${i + 1}`)));
  drawColors(colors);
  const size = el("input", { type: "number", min: 25, max: 400, step: 1, value: look.size,
    oninput: e => { look.size = e.target.value === "" ? null : Number(e.target.value); touch(); } });
  const view = kind => el("button", { type: "button", className: "quiet", onclick: () => { if (!model) return; camera.checked = false; drawCamera(); viewer.look(kind); label(); } }, kind === "face" ? "Face" : "Whole body");
  const node = el("section", {}, el("h3", {}, "Look"), el("div", { className: "look" },
    el("div", {}, stage,
      el("div", { className: "moves" }, pick, playButton, bar, count), cameraLine, ...extras.map(e => e.line), moveNote,
      el("div", { className: "row", style: "margin-top:8px" }, view("body"), view("face"), el("span", { className: "soft" }, "Drag to turn, scroll to zoom, Shift and drag to move."))),
    el("div", {},
      el("div", { className: "two" }, el("label", { className: "field" }, "Color set from the game", color), el("label", { className: "field" }, "Size (%)", size)),
      swatches,
      el("div", { className: "group" }, el("h4", {}, "Parts (experimental)"),
        el("p", { className: "soft" }, "A new body brings its own moves and size, and keeps your head, stats, skills and voice. Swapped hair moves stiffly with the head. Play a few moves to check the fit."), parts),
      el("div", { className: "group" }, el("h4", {}, "Pieces (experimental)"),
        el("p", { className: "soft" }, "Models are made of loose pieces, like shoulder guards, collars or belts. Hide the ones you do not want, move or resize them, or add some from any other character."), pieces),
      el("div", { className: "group" }, el("h4", {}, "Your own models (experimental)"),
        el("p", { className: "soft" }, "Import a model from a .dae, .glb or .gltf file, together with its pictures, or all of it in a .zip. It gets the moves of the body you chose above. Models with a skeleton and arms and legs work best."), models.node),
      el("div", { className: "group" }, el("h4", {}, "Your own textures (experimental)"),
        el("p", { className: "soft" }, "Save a texture as a picture, paint on it in any image editor and load it again. Choose your colors first. See-through places keep the original. The layout shows which place belongs to which part of the model."), textureList))));
  return { node, load, drawSkills, sounds,
    paints: () => !model ? {} : Object.fromEntries(model.textures.filter(t => look.paint.includes(t.name)).map(t => [t.name, toBase64(paints.get(originOf(t)).data)])),
    drawVoice: () => { if (viewer && model) audio.again(); } };
}

const voiceText = v => searchable(v, v.name, v.title, String(v.base), ...v.users);

// Whose voice the character has.
function voiceSection(spec, look, touch) {
  const now = el("p", {}), tries = el("div", { className: "row" }), list = el("div", {});
  let voices = [], turn = 0;
  const own = data.bases.find(b => b.id === spec.base);
  const draw = async () => {
    const mine = ++turn, voice = voices.find(v => v.id === spec.voice);
    now.replaceChildren(el("strong", {}, spec.voice === "own" ? `${own ? own.name : "Starting character"}` : voice ? voice.name : `Voice ${spec.voice}`), " ",
      el("span", { className: "soft" }, spec.voice === "own" ? "as the starting character" : ""));
    back.hidden = spec.voice === "own";
    tries.replaceChildren();
    try {
      const { lines } = await api("/api/voice", { base: spec.base, voice: spec.voice });
      if (mine !== turn) return;
      tries.replaceChildren(...lines.map(({ name, ids }) => el("button", { type: "button", className: "quiet",
        onclick: act(() => look.sounds.once("voice", ids, voiceLanguage)) }, `▶ ${name}`)));
      if (!lines.length) tries.append(el("p", { className: "soft" }, spec.voice === 0 ? "The character stays silent." : "There are no lines to try in the game files."));
    } catch (error) { if (mine === turn) tries.replaceChildren(el("p", { className: "soft" }, error.message)); }
  };
  let box = null;
  const use = voice => { spec.voice = voice; touch(); if (box) box.refresh(); draw(); look.drawVoice(); };
  const back = el("button", { type: "button", className: "quiet", onclick: () => use("own") }, "Use the original");
  const chooser = el("details", {}, el("summary", {}, "Choose another voice"), list);
  chooser.ontoggle = act(async () => {
    if (!chooser.open || box) return;
    if (!voices.length) voices = (await api("/api/voices")).map(voiceText);
    if (box) return;
    box = picker(() => voices, "Search by character", v => [el("strong", {}, v.name), " ",
      el("span", { className: "soft" }, v.id ? [v.title, `ID ${v.base}`, v.users.length && `also ${v.users.join(", ")}`].filter(Boolean).join(" · ") : "")], v => use(v.id), null, v => v.id === spec.voice);
    list.replaceChildren(box.node);
  });
  if (spec.voice !== "own") api("/api/voices").then(all => { voices = voices.length ? voices : all.map(voiceText); draw(); }, () => {});
  draw();
  return el("section", {}, el("h3", {}, "Voice"),
    el("p", { className: "soft" }, "Used wherever the game picks a line for the character. Skills made for one character can have fixed lines, which stay as they are."),
    el("div", { className: "row" }, el("div", { className: "grow" }, now), back), tries, chooser);
}

// The Infernal Treasure, the weapon that lets a character use Hell Mode.
function treasureSection(spec, touch) {
  const now = el("div", { className: "grow" }), note = el("p", { className: "soft" }), list = el("div", {});
  let all = [], box = null;
  const own = data.bases.find(b => b.id === spec.base);
  const line = t => [el("strong", {}, t.name), " ", el("span", { className: "soft" }, t.users.slice(0, 3).join(", ")),
    el("div", { className: "soft" }, [t.effect, t.charge].filter(Boolean).join(" · "))];
  const draw = () => {
    const id = spec.treasure === "own" ? own ? own.treasure : 0 : spec.treasure, item = all.find(t => t.id === id);
    now.replaceChildren(...(id ? item ? line(item) : [el("strong", {}, `Treasure ${id}`)] : [el("strong", {}, "No Hell Mode")]));
    if (spec.treasure === "own") now.append(el("div", { className: "soft" }, "as the starting character"));
    back.hidden = spec.treasure === "own";
    note.hidden = !id;
    note.textContent = "Hell Mode is locked at first. Talk to the character once in the base to unlock it. What they say there is replaced by a line about it."
      + (item && item.skill ? ` The special attack of this treasure is the skill ${item.skill}, which you can add below if you want it.` : "");
    if (box) box.refresh();
  };
  const use = id => { spec.treasure = id; touch(); draw(); };
  const back = el("button", { type: "button", className: "quiet", onclick: () => use("own") }, "Use the original");
  api("/api/treasures").then(found => {
    all = found.map(t => searchable(t, t.name, t.effect, t.charge, t.users.join(" ")));
    const none = searchable({ id: 0, name: "No Hell Mode", effect: "", charge: "", users: [] }, "No Hell Mode");
    box = picker(() => [none, ...all], "Search by treasure, effect or character", line, t => use(t.id), null,
      t => t.id === (spec.treasure === "own" ? own ? own.treasure : 0 : spec.treasure));
    list.replaceChildren(all.length ? box.node : el("p", { className: "soft" }, "The game's list of treasures could not be read."));
    draw();
  }, error => list.replaceChildren(el("p", { className: "soft" }, error.message)));
  draw();
  return el("section", {}, el("h3", {}, "Hell Mode"),
    el("p", { className: "soft" }, "Comes from an Infernal Treasure. A character who already joined you keeps the treasure they have, so set this before recruiting."),
    el("div", { className: "row" }, now, back), note, el("details", {}, el("summary", {}, "Choose a treasure"), list));
}

// The portrait or cut-in: from the 3D view, a file, or what was saved before.
function pictureBox(id, spec, key, title, note, size, touch) {
  let fresh = false, saved = spec[key];
  const picture = new Picture(...size, () => { fresh = true; touch(); });
  const zoom = el("input", { type: "range", min: 50, max: 400, value: 100, "aria-label": `${title} zoom`, oninput: e => { if (picture.source) picture.setZoom(e.target.value / 100); } });
  const tools = el("label", { className: "field", hidden: true }, "Zoom (drag the picture to move it)", zoom);
  const body = el("div", {});
  const use = source => { zoom.value = 100; tools.hidden = false; spec[key] = true; picture.set(source); draw(); };
  const file = el("input", { type: "file", accept: "image/png,image/jpeg,image/webp", hidden: true, onchange: act(async () => {
    const chosen = file.files[0];
    file.value = "";
    if (!chosen) return;
    let image;
    try { image = await createImageBitmap(chosen); } catch { throw new Error("That file is not a picture this browser can open."); }
    use(image);
  }) });
  const draw = () => {
    body.replaceChildren(...[spec[key] ? picture.canvas : null, spec[key] ? tools : null].filter(Boolean));
    off.hidden = !spec[key];
  };
  const off = el("button", { type: "button", className: "quiet", onclick: () => { spec[key] = false; fresh = false; saved = false; picture.source = null; tools.hidden = true; touch(); draw(); } }, "Use the original");
  if (saved && id) api(`/api/image?id=${id}&kind=${key}`).then(r => { if (!picture.source) picture.show(fromBase64(r.data)); }).catch(error => say(error.message, true));
  draw();
  return {
    node: el("div", { className: "group" }, el("h4", {}, title), el("p", { className: "soft" }, note), body,
      el("div", { className: "row", style: "margin-top:8px" },
        el("button", { type: "button", className: "quiet", onclick: () => {
          if (!viewer || !viewer.model) return say("The model is not loaded.", true);
          use(viewer.snapshot(size[0] * 2, size[1] * 2));
        } }, "Use the 3D view"),
        el("button", { type: "button", className: "quiet", onclick: () => file.click() }, "Choose a picture"), file, off)),
    images: () => !spec[key] || !fresh ? {} : key === "portrait" ? { portrait: picture.rgba(), small: picture.small(25, 72) } : { [key]: picture.rgba() },
  };
}

function editor(id, spec, colors, baseName) {
  const byId = { evility: new Map(data.evilities.map(e => [e.id, e])), act: new Map(data.acts.map(a => [a.id, a])) };
  const touch = () => { dirty = true; };
  const numberInput = (get, set, label) => el("input", {
    type: "number", step: 1, value: get(), "aria-label": label,
    oninput: e => { set(e.target.value === "" ? null : Number(e.target.value)); touch(); } });
  const field = (label, input) => el("label", { className: "field" }, label, input);
  const textField = (label, holder, key, max) => field(label, el("input", {
    type: "text", value: holder[key], maxLength: max, oninput: e => { holder[key] = e.target.value; touch(); } }));

  const title = el("h2", { className: "grow" }, id ? `Edit ${spec.name}` : "New character");
  const look = lookSection(id, spec, colors, touch);
  const portrait = pictureBox(id, spec, "portrait", "Portrait", "Shown in dialogue, battle and lists. 338 × 338 pixels, a clear background looks best.", [338, 338], touch);
  const cutin = pictureBox(id, spec, "cutin", "Cut-in", "The tall picture shown for special moves. 336 × 1080 pixels.", [336, 1080], touch);

  const statGroup = key => el("div", { className: "group" }, el("h4", {}, { baseParam: "Base stats", equipRateParam: "Aptitudes (%)",
      attributeRate: "Element resistances (%)", weaponResist: "Weapon resistances (%)", weaponMastarly: "Masteries (%)" }[key]),
    el("div", { className: "grid" }, ...data.lists[key].names.map((name, i) =>
      field(name, numberInput(() => spec[key][i], v => { spec[key][i] = v; }, `${data.lists[key].label} ${name}`)))));
  const numberGrid = keys => el("div", { className: "grid" }, ...keys.map(k =>
    field(data.numbers[k], numberInput(() => spec[k], v => { spec[k] = v; }, data.numbers[k]))));

  function learnList(key, limit, heading, note, line) {
    const list = el("ul", { className: "list" });
    const items = key === "evility" ? data.evilities : data.acts;
    items.forEach(i => searchable(i, i.name, i.help, (i.users || []).join(" ")));
    const box = picker(() => items.filter(i => !spec[key].some(s => s.ID === i.id) && !(key === "evility" && i.id === spec.uniqueEvility)),
      `Search to add (${items.length} available)`, line, i => {
        if (spec[key].length >= limit) return say(`There is room for ${limit}. Remove one first.`, true);
        spec[key].push({ ID: i.id, learnLv: 1 }); touch(); draw(); if (key === "act") look.drawSkills();
      });
    const draw = () => {
      list.replaceChildren(...spec[key].map((s, index) => {
        const item = byId[key].get(s.ID);
        return el("li", {},
          el("div", { className: "grow" }, ...(item ? line(item) : [`ID ${s.ID}`])),
          el("label", { className: "field level" }, "Level", numberInput(() => s.learnLv, v => { s.learnLv = v; }, "Level learned")),
          el("button", { type: "button", className: "quiet", onclick: () => { spec[key].splice(index, 1); touch(); draw(); if (key === "act") look.drawSkills(); } }, "Remove"));
      }));
      box.refresh();
    };
    draw();
    return { node: el("section", {}, el("h3", {}, heading), el("p", { className: "soft" }, note), list,
      el("details", {}, el("summary", {}, "Add"), box.node)), draw };
  }
  const evilityLine = e => [el("strong", {}, e.name), " ", el("span", { className: "soft" }, `cost ${e.cost}${e.unique ? " · unique" : ""}`), el("div", { className: "soft" }, e.help)];
  const actLine = a => [el("strong", {}, a.name), " ", el("span", { className: "soft" }, a.users.slice(0, 3).join(", ") + (a.users.length > 3 ? ` and ${a.users.length - 3} more` : "")), el("div", { className: "soft" }, a.help)];

  const main = el("div", {});
  const mainPicker = picker(() => data.evilities.filter(e => !spec.evility.some(s => s.ID === e.id)),
    "Search evilities", evilityLine, e => { spec.uniqueEvility = e.id; touch(); drawMain(); }, null, e => e.id === spec.uniqueEvility);
  const drawMain = () => {
    const item = byId.evility.get(spec.uniqueEvility);
    main.replaceChildren(...(item ? evilityLine(item) : [spec.uniqueEvility ? `ID ${spec.uniqueEvility}` : "None"]));
    mainPicker.refresh();
    if (evilities) evilities.draw();
  };
  let evilities = null;
  evilities = learnList("evility", data.maxEvilities, "Learned evilities", `Up to ${data.maxEvilities}.`, evilityLine);
  const skills = learnList("act", data.maxActs, "Skills",
    `Up to ${data.maxActs}. A skill made for one character may animate badly on another model.`, actLine);
  drawMain();

  const level = el("input", { type: "number", min: 1, max: 10000, step: 1, value: spec.level === "max" ? 1 : spec.level, disabled: spec.level === "max",
    oninput: e => { spec.level = e.target.value === "" ? null : Number(e.target.value); touch(); } });
  const maxLevel = el("input", { type: "checkbox", checked: spec.level === "max", onchange: e => {
    level.disabled = e.target.checked; spec.level = e.target.checked ? "max" : Number(level.value); touch(); } });

  dirty = false;
  const cancel = () => { if (leave()) act(home)(); };
  show(el("div", { className: "row" }, title, el("span", { className: "soft" }, `Based on ${baseName}`)),
    el("section", {}, el("h3", {}, "Identity"),
      el("div", { className: "two" }, textField("Name", spec, "name", 32), textField("Title", spec, "title", 32)),
      ...[0, 1, 2].map(i => el("div", { style: "margin-bottom:8px" }, textField(`Description line ${i + 1}`, spec.description, i, 60)))),
    look.node,
    voiceSection(spec, look, touch),
    treasureSection(spec, touch),
    el("section", {}, el("h3", {}, "Pictures"), el("div", { className: "pictures" }, portrait.node, cutin.node)),
    el("section", {}, el("h3", {}, "Stats"),
      el("div", { className: "group" }, el("h4", {}, "HP and SP"), numberGrid(["baseHP", "baseSP"])),
      statGroup("baseParam"), statGroup("equipRateParam"),
      el("div", { className: "group" }, el("h4", {}, "Movement and combat"), numberGrid(["moveRange", "jump", "attackRange", "counter", "throwRange", "critical"])),
      statGroup("weaponMastarly"), statGroup("attributeRate"), statGroup("weaponResist")),
    el("section", {}, el("h3", {}, "Main evility"), el("p", { className: "soft" }, "The character always has this one."), main,
      el("details", {}, el("summary", {}, "Change"), mainPicker.node)),
    evilities.node, skills.node,
    el("section", {}, el("h3", {}, "Recruiting"),
      el("p", { className: "soft" }, "The character joins through a Dark Assembly bill, once per save."),
      el("div", { className: "two" }, field("Mana cost", numberInput(() => spec.cost, v => { spec.cost = v; }, "Mana cost")), field("Starting level", level)),
      el("label", {}, maxLevel, " Start at the highest level")),
    el("div", { className: "bar" }, el("div", { className: "row" }, el("span", { className: "soft grow" }, "Close the game before saving."),
      el("button", { className: "quiet", onclick: cancel }, "Cancel"),
      el("button", { onclick: act(async () => {
        const saved = await api("/api/save", { id, spec, images: { ...portrait.images(), ...cutin.images() }, paints: look.paints() });
        await home();
        say(`${saved.spec.name} was saved. Start the game and look for "Recruit ${saved.spec.name}" in the Dark Assembly.`);
      }) }, id ? "Save changes" : "Create character"))));
  look.load(false);
}

document.getElementById("change").onclick = act(async () => {
  if (!leave()) return;
  dirty = false;
  folderView([state.game]);
});
document.getElementById("reload").onclick = act(async () => {
  if (!leave()) return;
  await api("/api/reload", {});
  await home();
  say("Read the game's tables again.");
});
act(home)();
