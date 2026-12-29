"use strict";
const token = document.querySelector("meta[name=d7cc-token]").content;
const view = document.getElementById("view");
const messageBox = document.getElementById("message");
let data = null, state = null, dirty = false, messageTimer;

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
function picker(items, label, line, choose, extra) {
  const input = el("input", { type: "search", placeholder: label, "aria-label": label });
  const list = el("div", { className: "pick" });
  const refresh = () => {
    const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
    const hits = items().filter(i => words.every(w => i.text.includes(w)));
    list.replaceChildren(...hits.slice(0, 80).map(i => el("button", { type: "button", onclick: () => choose(i) }, ...line(i))));
    if (!hits.length) list.append(el("p", { className: "soft" }, "No matches."));
    if (hits.length > 80) list.append(el("p", { className: "soft" }, `${hits.length - 80} more. Type to narrow the list.`));
  };
  input.oninput = refresh;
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
    el("section", {}, el("p", {}, "Your character uses this one's model, animations, portrait and voice. You can change the rest."), box.node));
  box.input.focus();
}

async function edit(c) {
  const t = await api(`/api/template?base=${c.spec.base}`);
  editor(c.id, structuredClone(c.spec), t.colors, c.baseName);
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
  const color = el("select", { onchange: e => { spec.color = Number(e.target.value); touch(); } },
    ...Array.from({ length: colors }, (_, i) => el("option", { value: i, selected: i === spec.color }, `Color ${i + 1}`)));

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
        spec[key].push({ ID: i.id, learnLv: 1 }); touch(); draw();
      });
    const draw = () => {
      list.replaceChildren(...spec[key].map((s, index) => {
        const item = byId[key].get(s.ID);
        return el("li", {},
          el("div", { className: "grow" }, ...(item ? line(item) : [`ID ${s.ID}`])),
          el("label", { className: "field level" }, "Level", numberInput(() => s.learnLv, v => { s.learnLv = v; }, "Level learned")),
          el("button", { type: "button", className: "quiet", onclick: () => { spec[key].splice(index, 1); touch(); draw(); } }, "Remove"));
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
  const mainPicker = picker(() => data.evilities.filter(e => e.id !== spec.uniqueEvility && !spec.evility.some(s => s.ID === e.id)),
    "Search evilities", evilityLine, e => { spec.uniqueEvility = e.id; touch(); drawMain(); });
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
      el("div", { className: "two" }, textField("Name", spec, "name", 32), textField("Title", spec, "title", 32), field("Color", color)),
      ...[0, 1, 2].map(i => el("div", { style: "margin-bottom:8px" }, textField(`Description line ${i + 1}`, spec.description, i, 60)))),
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
        const saved = await api("/api/save", { id, spec });
        await home();
        say(`${saved.spec.name} was saved. Start the game and look for "Recruit ${saved.spec.name}" in the Dark Assembly.`);
      }) }, id ? "Save changes" : "Create character"))));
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
