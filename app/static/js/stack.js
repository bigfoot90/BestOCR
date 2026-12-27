/* Pages one under the other, as in a word processor. In every pane each page is an element with data-page;
   where the page also has a text, a list or more versions, its sheet is the element with the class "map". */
import {S, pages} from "./state.js";
import {$} from "./ui.js";

const PANES = {boxes: ["pane-original"], result: ["pane-original", "pane-formatted", "pane-markdown"], verify: ["pane-verify"], compare: ["pane-compare"]};
const open = () => (PANES[S.step] || []).map($).filter((p) => !p.hidden);
/** Pane that gives the position in the document. */
export const mainPane = () => open()[0] || null;
export const slotOf = (pane, n) => pane.querySelector(`[data-page="${n}"]`);
export const slots = (pane) => [...pane.querySelectorAll("[data-page]")];
const sheetOf = (pane, n) => { const slot = slotOf(pane, n); return slot?.querySelector(".map") || slot; };
/** One element for each page of the document, made again only for another document. */
export function fillSlots(pane, make) {
  const total = S.doc.pages;
  if (pane.dataset.doc === S.doc.id && slots(pane).length === total) return;
  pane.dataset.doc = S.doc.id;
  pane.replaceChildren(...Array.from({length: total}, (_, i) => { const e = make(i + 1); e.dataset.page = i + 1; return e; }));
}

/** Where every page is, in px from the top of the document, with the blank space (gap) that follows it. */
function marks(pane) {
  const box = pane.getBoundingClientRect(), list = slots(pane), first = list[0]?.getBoundingClientRect().top - box.top + pane.scrollTop;
  const zero = Math.min(first, parseFloat(getComputedStyle(pane).paddingTop)); // the space above the first page is above every page
  const all = list.map((e) => { const r = e.getBoundingClientRect(); return {n: +e.dataset.page, top: r.top - box.top + pane.scrollTop - zero, size: r.height || 1, gap: 1}; });
  all.forEach((m, i) => { if (all[i + 1]) m.gap = Math.max(1, all[i + 1].top - m.top - m.size); });
  return all;
}
/** Page at a height of the pane, and how far down: 0 is its top, 1 its end, up to 2 in the space that follows. Negative before the first page. */
function position(pane, height = 0) {
  const y = pane.scrollTop + height, list = marks(pane), m = list.findLast((x) => x.top <= y + 1) || list[0];
  if (!m) return {n: 1, f: 0};
  const d = y - m.top;
  return {n: m.n, f: d < -1 ? d / m.top : d <= m.size ? Math.max(0, d) / m.size : Math.min(2, 1 + (d - m.size) / m.gap)};
}
function place(pane, {n, f}, height = 0) {
  const m = marks(pane)[n - 1];
  if (!m) return;
  const y = m.top + (f < 0 ? f * m.top : f <= 1 ? f * m.size : m.size + (f - 1) * m.gap) - height;
  if (Math.abs(pane.scrollTop - y) > 1.5) pane.scrollTop = y;
}
/** Puts a point of a sheet, given as a fraction of its sides, in the middle of the pane. */
export function centre(pane, n, fx, fy) {
  const r = sheetOf(pane, n)?.getBoundingClientRect(), p = pane.getBoundingClientRect();
  if (!r) return;
  pane.scrollTop += r.top + fy * r.height - (p.top + pane.clientHeight / 2);
  pane.scrollLeft += r.left + fx * r.width - (p.left + pane.clientWidth / 2);
}
/** Part of a sheet that is on screen, as fractions of its sides, or null. */
export function visiblePart(pane, n) {
  const r = sheetOf(pane, n)?.getBoundingClientRect(), p = pane.getBoundingClientRect();
  if (!r?.width || !r.height) return null;
  const cut = (v) => Math.max(0, Math.min(1, v));
  const part = {x1: cut((p.left - r.left) / r.width), x2: cut((p.left + pane.clientWidth - r.left) / r.width),
    y1: cut((p.top - r.top) / r.height), y2: cut((p.top + pane.clientHeight - r.top) / r.height)};
  return part.x2 > part.x1 && part.y2 > part.y1 ? part : null;
}
/** Page that takes the most space on screen, the first one if there are more. */
function visiblePage(pane) {
  const top = pane.scrollTop, end = top + pane.clientHeight;
  let best = 1, most = 0;
  for (const m of marks(pane)) {
    const shown = Math.min(end, m.top + m.size) - Math.max(top, m.top);
    if (shown > most + 1) { best = m.n; most = shown; }
  }
  return best;
}

/* ---- Scrolling ---- */
let spot = {n: 1, f: 0, step: ""}; // position to go back to when the content is drawn again
let aimed = null; // height reached by the code: until the user scrolls, the page asked for stays the current one
let led = null; // pane moved to follow another one, whose scroll event is not an action of the user
let changed = () => {};
const sheets = (step) => step === "boxes" || step === "result";

/** Heights of the same blocks in the original and in the rebuilt page, where a long description can push down what follows. */
function levels(n) {
  const e = slotOf($("pane-formatted"), n), p = pages()[n - 1], list = [[0, 0]];
  if (p && e) {
    const {top, height} = e.getBoundingClientRect();
    for (const block of e.querySelectorAll(".doc-block")) {
      const b = p.blocks.find((x) => x.id === block.dataset.id), q = b && [b.bbox[1] / p.h, (block.getBoundingClientRect().top - top) / height];
      if (q && q[0] > list.at(-1)[0] && q[1] > list.at(-1)[1] && q[0] < 1 && q[1] < 1) list.push(q);
    }
  }
  list.push([1, 1]);
  return list;
}
function translate({n, f}, from, to) {
  if (f <= 0 || f >= 1 || from.id === "pane-markdown" || to.id === "pane-markdown") return {n, f};
  const [a, b] = from.id === "pane-original" ? [0, 1] : [1, 0], list = levels(n), i = list.findIndex((q) => q[a] >= f), q = list[i - 1], r = list[i];
  return {n, f: q[b] + (f - q[a]) / (r[a] - q[a]) * (r[b] - q[b])};
}
/** Side by side, moves the other pane to the same place. */
function align(from) {
  for (const to of open()) {
    if (to === from) continue;
    const {scrollTop, scrollLeft} = to;
    place(to, translate(position(from), from, to));
    if (to.id !== "pane-markdown") to.scrollLeft = from.scrollLeft;
    if (to.scrollTop !== scrollTop || to.scrollLeft !== scrollLeft) led = to;
  }
}
function scrolled(pane) {
  if (led === pane) { led = null; return; }
  if (!open().includes(pane)) return;
  align(pane);
  const main = mainPane();
  if (aimed === null || Math.abs(main.scrollTop - aimed) > 2) {
    aimed = null;
    spot = {...position(main), step: S.step};
    S.page = visiblePage(main);
  }
  changed();
}
/** After a new drawing: back to the same place, or to the same page if the step shows it in another way. */
export function restore() {
  const pane = mainPane();
  if (!pane) return;
  if (spot.step !== S.step && !(sheets(spot.step) && sheets(S.step))) spot = {n: S.page, f: 0};
  spot.step = S.step;
  // The first page starts with what is above it.
  if (spot.n === 1 && !spot.f) { if (pane.scrollTop) pane.scrollTop = 0; } else place(pane, spot);
  aimed = pane.scrollTop;
  align(pane);
  changed();
}
/** Runs a change of size and keeps in place what is at a point of the pane, by default its middle. */
export function around(change, pane = mainPane(), at = null) {
  const x = at ? at.x - pane.getBoundingClientRect().left : pane.clientWidth / 2, y = at ? at.y - pane.getBoundingClientRect().top : pane.clientHeight / 2;
  const was = position(pane, y), side = (pane.scrollLeft + x) / pane.scrollWidth;
  change();
  place(pane, was, y);
  pane.scrollLeft = side * pane.scrollWidth - x;
  aimed = null;
  scrolled(pane);
}
export function toPage(n) { S.page = n; spot = {n, f: 0, step: S.step}; restore(); }
/** The page the user is working on becomes the current one, even if another takes more space on screen. */
export function usePage(n) {
  if (S.page === n) return;
  S.page = n; aimed = mainPane().scrollTop;
  changed();
}
export const forgetPlace = () => { spot = {n: 1, f: 0, step: ""}; };
/** moved(): called when another part of the document is on screen. */
export function setupStack(moved) {
  changed = moved;
  for (const id of new Set(Object.values(PANES).flat())) $(id).addEventListener("scroll", () => scrolled($(id)));
}
