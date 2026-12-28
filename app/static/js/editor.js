/* Second step: corrections to the boxes found by the app, by mouse, touch or keyboard.
   The page is changed here at once and saved on the server shortly after. */
import {num, t} from "./i18n.js";
import {slotOf, usePage} from "./stack.js";
import {S, boxTypes, currentPage, groupOf, isSelected, layoutURL, pageOf, pages, swatch, typeName} from "./state.js";
import {$, el, request} from "./ui.js";

const HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"], SMALLEST = 8, SVG = "http://www.w3.org/2000/svg";
const past = [], future = []; // boxes of a page before and after a change: {n, blocks}
const unsaved = new Map(); // page number -> timer
let app = null, drag = null, tapped = null, saving = Promise.resolve(), count = 0;

const editable = (page) => S.step === "boxes" && !!page && !page.stale;
/** Page of the selected box, and the box. */
const home = () => pageOf(S.selected);
const selected = () => home()?.blocks.find((b) => b.id === S.selected);
const layerOf = (page) => slotOf($("pane-original"), page.n).querySelector(".boxes");
const copyOf = (page) => ({n: page.n, blocks: JSON.stringify(page.blocks)});
const area = ([x1, y1, x2, y2]) => (x2 - x1) * (y2 - y1);
export const shape = (tag, attributes) => {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v);
  return e;
};

/* ---- Drawing ---- */
/** Boxes of a page, the small ones above the large ones so that all can be reached. */
export function drawBoxes(svg, page, click) {
  const focused = svg.contains(document.activeElement) && document.activeElement.dataset.id, edit = editable(page);
  svg.replaceChildren();
  svg.classList.toggle("editing", edit);
  if (!page) return;
  svg.setAttribute("viewBox", `0 0 ${page.w} ${page.h}`);
  const rect = ([x1, y1, x2, y2], type, cls) => {
    const {color} = groupOf(type), e = shape("rect", {x: x1, y: y1, width: x2 - x1, height: y2 - y1, stroke: color, fill: color, class: cls});
    svg.append(e);
    return e;
  };
  if (!S.hidden.has("column")) page.columns.forEach(([x1, y1, x2, y2]) => rect([x1 - 6, y1 - 6, x2 + 6, y2 + 6], "column", "column"));
  for (const b of page.blocks.filter((x) => !S.hidden.has(x.type)).sort((a, b) => area(b.bbox) - area(a.bbox))) {
    const e = rect(b.bbox, b.type, isSelected(b.id) ? "selected" : "");
    const name = b.score == null ? typeName(b.type) : t("box_title", {type: typeName(b.type), confidence: num(b.score * 100, 0)});
    e.append(shape("title", {}));
    e.firstChild.textContent = name;
    e.dataset.id = b.id;
    e.setAttribute("tabindex", 0); e.setAttribute("role", "button"); e.setAttribute("aria-label", name);
    if (!edit) e.addEventListener("click", (k) => click(b.id, k));
    e.addEventListener("keydown", (k) => { if (k.key === "Enter" || k.key === " ") { k.preventDefault(); k.stopPropagation(); click(b.id, k); } });
  }
  if (edit && home() === page) drawHandles(svg, page);
  if (focused) svg.querySelector(`[data-id="${focused}"]`)?.focus({preventScroll: true});
}
const spot = ([x1, y1, x2, y2], h) => [h.includes("w") ? x1 : h.includes("e") ? x2 : (x1 + x2) / 2, h.includes("n") ? y1 : h.includes("s") ? y2 : (y1 + y2) / 2];
/** Handles of the selected box, always the same size on screen. */
function drawHandles(svg, page) {
  const b = selected();
  if (!S.hidden.has(b.type)) {
    const [x1, y1, x2, y2] = b.bbox, s = (matchMedia("(pointer:coarse)").matches ? 20 : 11) / scale(page);
    svg.append(svg.querySelector(".selected")); // above the others
    for (const h of HANDLES) {
      if (h.length === 1 && (h === "n" || h === "s" ? x2 - x1 : y2 - y1) < 4 * s) continue; // no room between the corners
      const [x, y] = spot(b.bbox, h);
      const e = shape("rect", {x: x - s / 2, y: y - s / 2, width: s, height: s, class: "handle", style: `cursor:${h}-resize`, stroke: groupOf(b.type).color});
      e.dataset.handle = h;
      svg.append(e);
    }
  }
}
/** While dragging, shapes are changed in place: a finger loses its grip if the shape under it is replaced. */
function reshape(b, page) {
  const svg = layerOf(page), [x1, y1, x2, y2] = b.bbox;
  let e = svg.querySelector(`[data-id="${b.id}"]`);
  if (!e) {
    const {color} = groupOf(b.type);
    svg.append(e = shape("rect", {stroke: color, fill: color, class: "selected"}));
    e.dataset.id = b.id;
  }
  for (const [k, v] of Object.entries({x: x1, y: y1, width: x2 - x1, height: y2 - y1})) e.setAttribute(k, v);
  for (const h of svg.querySelectorAll(".handle")) {
    const [x, y] = spot(b.bbox, h.dataset.handle), s = h.getAttribute("width");
    h.setAttribute("x", x - s / 2); h.setAttribute("y", y - s / 2);
  }
  box.hidden = true;
}
/** Type and delete button beside the selected box, inside the page. */
const box = $("box-tools"), pick = $("box-type"); // they move from sheet to sheet
export function placeTools() {
  const page = home(), b = editable(page) && !drag?.moved && selected();
  box.hidden = !b || S.hidden.has(b.type);
  if (box.hidden) return;
  const layer = layerOf(page), k = scale(page), [x1, y1, x2, y2] = b.bbox.map((v) => v * k), sheet = layer.getBoundingClientRect();
  if (box.parentElement !== layer.parentElement) layer.after(box);
  if (!pick.options.length) pick.replaceChildren(...boxTypes().map((type) => el("option", {value: type}, typeName(type))));
  pick.value = b.type;
  box.style.setProperty("--color", groupOf(b.type).color);
  const h = box.offsetHeight + 8, top = y1 - h >= 0 ? y1 - h : y2 + h <= sheet.height ? y2 + 8 : y1 + 8;
  box.style.top = `${top}px`;
  box.style.left = `${Math.max(0, Math.min(x1, sheet.width - box.offsetWidth))}px`;
}
const scale = (page) => (layerOf(page).getBoundingClientRect().width || 1) / page.w;

/* ---- Changes ---- */
function remember(page) {
  past.push(copyOf(page));
  if (past.length > 200) past.shift();
  future.length = 0;
}
/** Redraws and saves: to be called after every change. */
function changed(page) {
  page.version = (page.version || 0) + 1;
  clearTimeout(unsaved.get(page.n));
  unsaved.set(page.n, setTimeout(() => save(page.n), 400));
  app.changed(page.n);
}
function save(n) {
  clearTimeout(unsaved.get(n));
  const layout = S.layout, url = layoutURL(`/pages/${n}`);
  saving = saving.then(async () => {
    const page = layout.pages[n - 1], {version, image} = page;
    const blocks = page.blocks.map(({id, type, bbox}) => ({id, type, bbox}));
    const r = await (await request(url, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({blocks})})).json();
    layout.boxes = r.boxes;
    const now = layout.pages[n - 1];
    if (now.version !== version || now.image !== image) return; // changed again meanwhile: another save is on its way
    unsaved.delete(n);
    Object.assign(now, {blocks: r.page.blocks, columns: r.page.columns, edited: r.page.edited}); // in reading order
    if (S.layout === layout) app.changed(n);
  }).catch((e) => app.failed(e));
  return saving;
}
/** Waits until every correction is on the server. */
export async function flush() {
  await Promise.all([...unsaved.keys()].map(save));
  if (unsaved.size) throw new Error(t("not_saved"));
}
export const isEdited = (n) => past.some((x) => x.n === n) || !!S.layout?.pages[n - 1]?.edited;
/** The boxes of a page, or of all, were found again: the old corrections cannot be brought back. */
export function forget(n) {
  for (const k of n ? [n] : [...unsaved.keys()]) { clearTimeout(unsaved.get(k)); unsaved.delete(k); }
  for (const list of [past, future]) list.splice(0, Infinity, ...list.filter((x) => n && x.n !== n));
  if (!n || home()?.n === n) S.selected = null;
  if (!n || drag?.page.n === n) drag = null;
  if (!n) S.drawing = false;
}
/** Changes under way or not yet drawn on a page: it must not be drawn again from outside. */
export const busy = (n) => !!drag?.moved && (!n || drag.page.n === n);
export const canUndo = () => past.length > 0;
export const canRedo = () => future.length > 0;
/** Takes back the last change, wherever it is, and shows its page. */
export function undo(back = true) {
  const [from, to] = back ? [past, future] : [future, past], last = from.at(-1), page = last && S.layout.pages[last.n - 1];
  if (!editable(page)) return;
  from.pop();
  to.push(copyOf(page));
  page.blocks = JSON.parse(last.blocks);
  if (S.selected && !selected()) S.selected = null;
  changed(page);
  app.show(page.n);
}
export function setType(type) {
  const b = selected();
  if (!b || b.type === type) return;
  const page = home();
  remember(page);
  b.type = type;
  S.hidden.delete(type);
  changed(page);
}
export function removeBox() {
  const page = home(), b = selected();
  if (!b) return;
  remember(page);
  page.blocks = page.blocks.filter((x) => x !== b);
  S.selected = null;
  changed(page);
}
const create = (bbox, type = "text") => ({id: `n${Date.now().toString(36)}-${count++}`, type, raw: "manual", bbox, score: null});
/** New box in a known place, such as a piece reported by the verification. */
export function addBox(page, bbox) {
  const b = create(clamp([bbox[0] - 6, bbox[1] - 6, bbox[2] + 6, bbox[3] + 6], page));
  remember(page);
  page.blocks.push(b);
  S.hidden.delete(b.type); S.selected = b.id;
  changed(page);
}
export const setDrawing = (on) => { S.drawing = on; if (on) S.selected = null; app.changed(); };
const clamp = ([x1, y1, x2, y2], page) => [Math.max(0, x1), Math.max(0, y1), Math.min(page.w, x2), Math.min(page.h, y2)];
function shift(b, [x1, y1, x2, y2], dx, dy, page) {
  dx = Math.max(-x1, Math.min(page.w - x2, dx)); dy = Math.max(-y1, Math.min(page.h - y2, dy));
  b.bbox = [x1 + dx, y1 + dy, x2 + dx, y2 + dy];
}
function stretch(b, box, handle, dx, dy, page) {
  let [x1, y1, x2, y2] = box;
  if (handle.includes("w")) x1 = Math.max(0, Math.min(x2 - SMALLEST, x1 + dx));
  if (handle.includes("e")) x2 = Math.min(page.w, Math.max(x1 + SMALLEST, x2 + dx));
  if (handle.includes("n")) y1 = Math.max(0, Math.min(y2 - SMALLEST, y1 + dy));
  if (handle.includes("s")) y2 = Math.min(page.h, Math.max(y1 + SMALLEST, y2 + dy));
  b.bbox = [x1, y1, x2, y2];
}

/* ---- Pointer ---- */
function place(e, p) {
  const r = layerOf(p).getBoundingClientRect(), k = p.w / r.width;
  return [Math.max(0, Math.min(p.w, (e.clientX - r.left) * k)), Math.max(0, Math.min(p.h, (e.clientY - r.top) * k))];
}
function down(e) {
  const layer = e.target.closest(".boxes"), page = layer && pages()[layer.parentElement.dataset.page - 1];
  if (!editable(page) || e.button || drag) return;
  usePage(page.n);
  const {handle, id} = e.target.dataset, touch = e.pointerType === "touch", known = S.selected === id;
  // A finger on an empty area scrolls the page: there, a box is drawn only after pressing the button.
  const kind = S.drawing || e.shiftKey ? "draw" : handle ? "resize" : id ? "move" : touch ? "" : "draw";
  // The first touch only selects, when the finger leaves, so that the page can still be scrolled.
  if (touch && !kind || touch && kind === "move" && !known) { tapped = {id: id || null}; return; }
  const b = kind === "draw" ? null : page.blocks.find((x) => x.id === (id || S.selected));
  if (kind === "move" && !known) app.select(id);
  layer.querySelector(`[data-id="${S.selected}"]`)?.focus({preventScroll: true});
  drag = {kind, handle, b, from: place(e, page), box: b && [...b.bbox], x: e.clientX, y: e.clientY, moved: false, page};
  e.preventDefault();
  layer.setPointerCapture(e.pointerId);
}
function move(e) {
  if (!drag || !drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 4) return;
  const {page} = drag, at = place(e, page), [dx, dy] = [at[0] - drag.from[0], at[1] - drag.from[1]];
  if (!drag.moved) {
    drag.moved = true;
    remember(page);
    if (drag.kind === "draw") { $("pane-original").querySelectorAll(".handle").forEach((h) => h.remove()); drag.b = create([...drag.from, ...drag.from]); S.hidden.delete("text"); page.blocks.push(drag.b); S.selected = drag.b.id; }
  }
  if (drag.kind === "move") shift(drag.b, drag.box, dx, dy, page);
  else if (drag.kind === "resize") stretch(drag.b, drag.box, drag.handle, dx, dy, page);
  else drag.b.bbox = [Math.min(drag.from[0], at[0]), Math.min(drag.from[1], at[1]), Math.max(drag.from[0], at[0]), Math.max(drag.from[1], at[1])];
  reshape(drag.b, page);
  app.reshaped(page.n);
}
function up() {
  if (tapped) { const {id} = tapped; tapped = null; app.select(id); return; }
  if (!drag) return;
  const {kind, moved, b, page} = drag;
  if (moved && kind === "draw" && Math.min(b.bbox[2] - b.bbox[0], b.bbox[3] - b.bbox[1]) < SMALLEST) { giveUp(); return; }
  drag = null;
  if (moved) { S.drawing = false; changed(page); } else if (kind === "draw") { S.drawing = false; app.select(null); }
}
/** Puts the page back as it was before the current drag. */
function giveUp() {
  if (!drag) return false;
  const {moved, page} = drag;
  drag = null;
  if (moved) page.blocks = JSON.parse(past.pop().blocks);
  if (!selected()) S.selected = null;
  app.changed(page.n);
  return true;
}

/* ---- Keyboard ---- */
/** True if the key was used. */
export function key(e) {
  if (S.step !== "boxes") return false;
  const letter = e.key.toLowerCase();
  if (e.ctrlKey || e.metaKey) {
    if (e.altKey || letter !== "z" && letter !== "y") return false;
    undo(letter === "z" && !e.shiftKey);
    return true;
  }
  if (e.altKey) return false;
  if (e.key === "Escape") {
    if (!drag && !S.drawing && !S.selected) return false;
    S.drawing = false;
    if (!giveUp()) app.select(null);
    return true;
  }
  const b = selected(), step = e.shiftKey ? 10 : 1, by = {ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step]}[e.key];
  if (letter === "n" && editable(currentPage())) { setDrawing(!S.drawing); return true; }
  if (!b || home().stale) return false;
  if (e.key === "Delete" || e.key === "Backspace") { removeBox(); return true; }
  if (!by) return false;
  const page = home();
  if (!e.repeat) remember(page);
  shift(b, b.bbox, ...by, page);
  changed(page);
  return true;
}
/** Items of the context menu for the selected box. */
export const typeItems = () => boxTypes().map((type) => ({label: typeName(type), icon: swatch(groupOf(type)), checked: selected()?.type === type, run: () => setType(type)}));

/** actions: {changed(page), reshaped(page), show(page), select(id), failed(error)}, called by the editor to update the rest of the window. */
export function setupEditor(actions) {
  app = actions;
  const pane = $("pane-original");
  pane.addEventListener("pointerdown", down);
  pane.addEventListener("pointermove", move);
  pane.addEventListener("pointerup", up);
  pane.addEventListener("pointercancel", () => { tapped = null; giveUp(); });
  pane.addEventListener("touchstart", (e) => { if (drag) e.preventDefault(); }, {passive: false}); // it follows pointerdown: the page must not scroll during a drag
  $("box-type").addEventListener("change", (e) => setType(e.target.value));
  $("box-delete").addEventListener("click", removeBox);
  $("add-box").addEventListener("click", () => setDrawing(!S.drawing));
  $("undo").addEventListener("click", () => undo());
  $("redo").addEventListener("click", () => undo(false));
}
