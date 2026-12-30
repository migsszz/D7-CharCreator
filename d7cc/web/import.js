"use strict";
// Models made elsewhere: reading them, their pictures, and the list of those that are there.

const isImport = ref => typeof ref === "string" && ref.startsWith("import");
const importOf = ref => (data.imports || []).find(i => i.ref === ref);
const readFile = file => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(new Uint8Array(reader.result));
  reader.onerror = () => fail(new Error(`${file.name} could not be read.`));
  reader.readAsArrayBuffer(file);
});

async function refreshImports() {
  const known = await api("/api/imports");
  data.imports = known.imports;
}

// The texture for one slot of a model. picture: bytes or null.
async function slotTexture(slot, picture) {
  let image = null;
  if (picture) {
    try { image = await createImageBitmap(new Blob([picture]), { colorSpaceConversion: "none", premultiplyAlpha: "none" }); }
    catch { throw new Error(`The picture ${slot.picture} has a format this browser cannot open. Save it as PNG and import again.`); }
  }
  const even = v => 2 ** Math.max(3, Math.min(11, Math.round(Math.log2(v))));  // the game wants 8, 16, 32 ... 2048
  let width = image ? even(image.width) : 8, height = image ? even(image.height) : 8;
  const small = image && Math.max(width, height) <= 256;
  if (small) { width *= 4; height *= 4; }  // old, small textures keep their sharp pixels
  const [across, down] = slot.mirror.map(m => m && image ? 2 : 1);
  const canvas = canvasOf(width * across, height * down), pen = canvas.getContext("2d", { willReadFrequently: true });
  pen.imageSmoothingEnabled = !small; pen.imageSmoothingQuality = "high";
  if (image) for (let x = 0; x < across; x++) for (let y = 0; y < down; y++) {
    pen.setTransform(x ? -1 : 1, 0, 0, y ? -1 : 1, x ? width * 2 : 0, y ? height * 2 : 0);
    pen.drawImage(image, 0, 0, width, height);
  }
  const pixels = new Uint8Array(pen.getImageData(0, 0, canvas.width, canvas.height).data.buffer);
  let clear = 0;
  if (image) for (const [u, v] of slot.samples)
    if (pixels[(Math.min(canvas.height - 1, Math.floor(v * canvas.height)) * canvas.width + Math.min(canvas.width - 1, Math.floor(u * canvas.width))) * 4 + 3] < 200) clear++;
  // The game shows characters without see-through places. They get the usual color of the picture.
  const usual = [0, 0, 0], tint = slot.color;
  let count = 0;
  for (let i = 0; i < pixels.length; i += 4) if (pixels[i + 3] > 200) { count++; for (let k = 0; k < 3; k++) usual[k] += pixels[i + k]; }
  for (let i = 0; i < pixels.length; i += 4) {
    const solid = pixels[i + 3] / 255;
    for (let k = 0; k < 3; k++) pixels[i + k] = image ? ((pixels[i + k] * solid + (count ? usual[k] / count : 128) * (1 - solid)) * tint[k]) : 255 * tint[k];
    pixels[i + 3] = 255;
  }
  return { ...makeTexture(canvas.width, canvas.height, pixels), clear: Boolean(slot.samples.length && clear > .25 * slot.samples.length) };
}

// Reads files and keeps the model. ask: chooses one of several models. tell: shows the progress. Returns its number.
async function importFiles(chosen, ask, tell) {
  if (chosen.reduce((sum, f) => sum + f.size, 0) > 130 * 2 ** 20) throw new Error("These files are too large. Together they can have 130 MB.");
  tell("Reading the model...");
  const files = [];
  for (const file of chosen) files.push({ name: file.name, data: toBase64(await readFile(file)) });
  let found = await api("/api/import_read", { files });
  if (found.choose) {
    const model = await ask(found.choose);
    if (!model) return null;
    tell("Reading the model...");
    found = await api("/api/import_read", { files, model });
  }
  const sets = [{ name: "Original", pictures: {} }, ...found.sets], made = [], same = new Map();
  for (const [n, set] of sets.entries()) {
    const textures = [];
    for (const [k, slot] of found.slots.entries()) {
      tell(`Preparing the pictures: ${n * found.slots.length + k + 1} of ${sets.length * found.slots.length}...`);
      await new Promise(done => setTimeout(done));  // so that the page can show it
      const text = slot.picture && (set.pictures[slot.picture] || found.pictures[slot.picture]), key = `${k} ${text}`;
      if (!same.has(key)) same.set(key, await slotTexture(slot, text ? fromBase64(text) : null).then(t => ({ ...t, data: toBase64(t.data) })));
      textures.push(same.get(key));
    }
    made.push({ name: set.name, textures });
  }
  tell("Saving...");
  const { id } = await api("/api/import_save", { key: found.key, name: found.name, sets: made });
  await refreshImports();
  return id;
}

// The list of imported models. use(model): as the whole character. pick(model): choose pieces. changed(model): after new joints.
function importPanel({ use, pick, changed }) {
  const note = el("p", { className: "soft", hidden: true }), chooser = el("div", {}), list = el("div", {});
  let matching = null;  // the model whose joints are shown
  const tell = text => { note.textContent = text; note.hidden = !text; };
  const ask = names => new Promise(done => {
    tell("");
    const which = el("select", {}, ...names.map(name => el("option", { value: name }, name)));
    const end = value => { chooser.replaceChildren(); done(value); };
    chooser.replaceChildren(el("label", { className: "field" }, "Which model?", which), el("div", { className: "row tools" },
      el("button", { type: "button", onclick: () => end(which.value) }, "Import this one"),
      el("button", { type: "button", className: "quiet", onclick: () => end(null) }, "Cancel")));
  });
  const input = el("input", { type: "file", multiple: true, hidden: true, "aria-label": "Files of the model",
    accept: ".zip,.dae,.glb,.gltf,.bin,.png,.jpg,.jpeg,.webp,.bmp,.gif", onchange: act(async () => {
      const chosen = [...input.files];
      input.value = "";
      if (!chosen.length) return;
      button.disabled = true;
      try {
        const id = await importFiles(chosen, ask, tell);
        if (id !== null && list.isConnected) { draw(); say("The model was imported. Use it as the whole character, or choose some of its pieces."); }
      } finally { button.disabled = false; tell(""); }
    }) });
  const button = el("button", { type: "button", onclick: () => input.click() }, "Import a model");
  const matchBox = model => {
    const joints = JOINT_NAMES.slice(1).concat([["Toes_L", "left toes"], ["Toes_R", "right toes"]]);
    const name = el("input", { type: "text", maxLength: 60, value: model.name });
    const facing = el("select", {}, ...[[0, "to the front"], [180, "to the back"], [90, "to its left"], [270, "to its right"]].map(([value, title]) =>
      el("option", { value, selected: value === model.facing }, title)));
    const rows = joints.map(([joint, title]) => {
      const own = el("select", {}, el("option", { value: "" }, "none"), ...model.joints.map((j, n) => el("option", { value: n, selected: model.map[joint] === n }, `${j} (${n + 1})`)));
      return { joint, own, node: el("label", { className: "field" }, title[0].toUpperCase() + title.slice(1), own) };
    });
    return el("div", { className: "match" },
      el("label", { className: "field" }, "Name", name), el("label", { className: "field" }, "In its file the model looks", facing),
      model.joints.length ? el("p", { className: "soft" }, "Which joint of the model is which? The tool guessed. Correct what looks wrong; joints without a match go with the one above them.")
        : el("p", { className: "soft" }, "This model has no skeleton, so it is moved as one stiff piece. Choose what it moves with in its sliders."),
      model.joints.length ? el("div", { className: "two" }, ...rows.map(r => r.node)) : null,
      el("div", { className: "row tools" },
        el("button", { type: "button", onclick: act(async () => {
          const map = Object.fromEntries(Object.entries(model.map).filter(([joint]) => /Finger/.test(joint)));
          for (const r of rows) if (r.own.value !== "") map[r.joint] = Number(r.own.value);
          await api("/api/import_change", { id: model.id, name: name.value, map, facing: Number(facing.value) });
          await refreshImports();
          draw();
          await changed(importOf(model.ref));
        }) }, "Apply"),
        el("button", { type: "button", className: "quiet", onclick: () => { matching = null; draw(); } }, "Close")));
  };
  const draw = () => {
    const quiet = (title, work) => el("button", { type: "button", className: "quiet", onclick: act(work) }, title);
    list.replaceChildren(...(data.imports || []).map(model => el("div", { className: "part" },
      el("strong", {}, model.name), " ", el("span", { className: "soft" }, model.damaged ? "" : `${model.points.toLocaleString("en")} points · ${model.joints.length ? `${model.joints.length} joints` : "no skeleton"}${model.sets.length > 1 ? ` · ${model.sets.length} color sets` : ""}`),
      model.damaged ? el("div", { className: "warn" }, "Its files are missing or damaged. Import it again.") : null,
      !model.damaged && model.missing.length ? el("div", { className: "warn" }, `These pictures were not among the files, so those parts have one color: ${model.missing.join(", ")}`) : null,
      !model.damaged && model.clear.length ? el("div", { className: "soft" }, "See-through parts are left out, because the game shows characters without them. You can still add them under Choose pieces.") : null,
      el("div", { className: "row tools" },
        ...(model.damaged ? [] : [quiet("Use as whole character", () => use(model)), quiet("Choose pieces", () => pick(model)),
          quiet("Name and joints", async () => { matching = matching === model.id ? null : model.id; draw(); })]),
        quiet("Delete", async () => {
          if (!confirm(`Delete ${model.name} from your imported models?`)) return;
          await api("/api/import_remove", { id: model.id });
          await refreshImports();
          draw();
        })),
      matching === model.id && !model.damaged ? matchBox(model) : null)));
  };
  draw();
  return { node: el("div", {}, el("div", { className: "row" }, button, input), note, chooser, list), draw };
}
