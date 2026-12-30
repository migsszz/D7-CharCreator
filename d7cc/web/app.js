"use strict";
const token = document.querySelector("meta[name=d7cc-token]").content;
const view = document.getElementById("view");
const messageBox = document.getElementById("message");
let data = null, state = null, dirty = false, messageTimer, viewer = null;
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

// The model preview with parts, colors and size.
function lookSection(spec, colors, touch) {
  const look = spec.look;
  const canvas = el("canvas", { className: "stage", tabIndex: 0, "aria-label": "3D preview. Arrow keys turn it, plus and minus zoom." });
  const note = el("p", { className: "stage-note" }, "Loading the model...");
  const swatches = el("div", {}), parts = el("div", {});
  let model = null, asked = 0, frame = 0;
  const nameOf = id => { const b = data.bases.find(x => x.id === id); return b ? b.name : `ID ${id}`; };

  const paint = () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => { if (viewer && model) viewer.setColors(look.colors); });
  };
  const bodyId = () => look.body === "own" ? spec.base : look.body;
  const owner = part => part === "body" || look[part] === "own" ? bodyId() : look[part];
  const load = async (keepView, quiet) => {
    const turn = ++asked;
    note.hidden = false;
    note.textContent = "Loading the model...";
    try {
      const fresh = await api("/api/preview", { spec: { base: spec.base, color: spec.color, look } });
      if (turn !== asked || !canvas.isConnected) return true;
      if (!viewer) viewer = new Viewer(canvas);
      const known = part => fresh.swatches.filter(s => s.part === part).map(s => s.color);
      for (const part of Object.keys(look.colors)) {
        // Colors of a part that is gone would stop the character from saving.
        const kept = Object.entries(look.colors[part]).filter(([old]) => known(part).includes(old));
        if (kept.length) look.colors[part] = Object.fromEntries(kept); else delete look.colors[part];
      }
      model = fresh;
      viewer.setModel(model, keepView);
      drawMoves();
      drawColors(model.colors);
      note.hidden = true;
      drawSwatches(); drawParts(); paint();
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
  const drawSwatches = () => {
    if (!model) return swatches.replaceChildren();
    const groups = [["skin", model.swatches.filter(s => s.skin)]].concat(["hair", "face", "body"].map(p => [p, model.swatches.filter(s => s.part === p && !s.skin)]));
    swatches.replaceChildren(...groups.filter(([, items]) => items.length).map(([key, items]) =>
      el("div", { className: "group" }, el("h4", {}, HEADINGS[key]), el("div", { className: "swatches" },
        ...(key === "skin" ? [items] : items.map(i => [i])).map((some, n) => {
          const first = some.find(s => s.part === "face") || some[0];
          const now = (look.colors[first.part] || {})[first.color];
          const reset = el("button", { type: "button", className: "undo", hidden: !now, "aria-label": `Undo ${HEADINGS[key]} color ${n + 1}`, title: "Undo", onclick: () => { change(some, null); drawSwatches(); } }, "×");
          return el("span", { className: "swatch" },
            el("input", { type: "color", value: now || first.color, "aria-label": `${HEADINGS[key]} color ${n + 1}`,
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
    delete look.colors[part];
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
      delete look.colors.body;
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
        el("p", { className: "soft" }, "A new body brings its own moves and size, and keeps your head, stats, skills and voice. Swapped hair moves stiffly with the head. Play a few moves to check the fit."), parts))));
  return { node, load, drawSkills, sounds, drawVoice: () => { if (viewer && model) audio.again(); } };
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
  const look = lookSection(spec, colors, touch);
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
        const saved = await api("/api/save", { id, spec, images: { ...portrait.images(), ...cutin.images() } });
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
