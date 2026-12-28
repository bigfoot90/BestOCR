/* Column with all the pages in small: it shows their boxes and the part on screen, and scrolls the document like a scrollbar. */
import {pct, t} from "./i18n.js";
import {shape} from "./editor.js";
import {centre, mainPane, toPage, visiblePart} from "./stack.js";
import {S, fidelity, groupOf, layoutURL, pages, previewURL, problems, runURL} from "./state.js";
import {$, el} from "./ui.js";

let grab = null; // {y, top}: where the drag started
const pieces = (n) => S.run?.pages[n - 1]?.compare?.missing?.length || 0;

/** Thick frames around the parts of a page to look into, wide enough not to cover them. */
export const frames = (page, boxes) => boxes.map(([x1, y1, x2, y2]) => {
  const pad = page.w / 90;
  return shape("rect", {x: x1 - pad, y: y1 - pad, width: x2 - x1 + 2 * pad, height: y2 - y1 + 2 * pad, class: "issue"});
});

/** The size of a page is known when its boxes are found: before, it is the one of its picture. */
function sized({target: img}) {
  const thumb = img.parentElement;
  if (!thumb.classList.contains("wait")) return;
  thumb.style.aspectRatio = `${img.naturalWidth}/${img.naturalHeight}`;
  drawView();
}
export function drawMinimap() {
  const rail = $("rail"), total = S.doc?.pages || 0;
  rail.hidden = S.step === "document" || !total;
  if (rail.hidden) return;
  if (rail.dataset.doc !== S.doc.id || rail.children.length !== total) {
    rail.dataset.doc = S.doc.id;
    rail.replaceChildren(...Array.from({length: total}, (_, i) => el("button", {onclick: (e) => { if (!e.detail) toPage(i + 1); }}, // from the keyboard
      el("span", {className: "thumb"}, el("img", {alt: "", loading: "lazy", draggable: false, onload: sized}), shape("svg", {preserveAspectRatio: "none"}), el("span", {className: "view", hidden: true})),
      el("span", {className: "n"}, i + 1), el("b", {}))));
  }
  for (let n = 1; n <= total; n++) drawThumb(n);
  drawView();
}
export function drawThumb(n) {
  const b = $("rail").children[n - 1];
  if (!b) return;
  const [thumb, , value] = b.children, [img, svg] = thumb.children, found = S.layout.pages[n - 1], p = pages()[n - 1];
  thumb.classList.toggle("wait", !p);
  // Until its boxes are found, the picture of the large page. A page turned after the result is still as it was in the result.
  const src = !p ? previewURL(n) : found?.image === p.image ? layoutURL(`/thumbs/${n}.jpg?v=${p.image}`) : runURL(`/pages/${n}.png`);
  if (img.getAttribute("src") !== src) img.src = src;
  if (p) {
    thumb.style.aspectRatio = `${p.w}/${p.h}`;
    svg.setAttribute("viewBox", `0 0 ${p.w} ${p.h}`);
  }
  const areas = [...(p?.columns || []).map((bbox) => ({bbox, type: "column"})), ...(p?.blocks || [])].filter((x) => !S.hidden.has(x.type));
  // Where there is something to look into, the other boxes step back.
  svg.classList.toggle("issues", S.step === "verify" || S.step === "compare");
  svg.replaceChildren(...areas.map(({bbox: [x1, y1, x2, y2], type}) => {
    const {color} = groupOf(type);
    return shape("rect", {x: x1, y: y1, width: x2 - x1, height: y2 - y1, fill: color, stroke: color, class: type});
  }), ...frames(p, problems(n)));
  const v = S.step === "boxes" ? null : fidelity(n), diffs = S.step === "compare" ? S.differences?.get(n)?.length : null;
  value.textContent = diffs != null ? t(diffs === 1 ? "rail_difference" : "rail_differences", {count: diffs}) : v != null ? pct(v) : S.step === "boxes" && p ? t("rail_boxes", {count: p.blocks.length}) : "";
  value.classList.toggle("long", diffs != null || v == null); // left out where the column is narrow
  value.classList.toggle("low", diffs != null ? diffs > 0 : v != null && (v < 0.9 || pieces(n) > 0));
  b.title = v == null ? t("page_title", {page: n, pages: S.doc.pages}) : t(pieces(n) ? "rail_pieces" : "rail_fidelity", {page: n, value: pct(v), count: pieces(n)});
}
/** The layer over the part on screen. A long column scrolls with the document, so that it always reaches both ends. */
export function drawView() {
  const rail = $("rail"), pane = mainPane();
  if (rail.hidden || !pane) return;
  const parts = [...rail.children].map((_, i) => visiblePart(pane, i + 1));
  let first = null, last = null;
  [...rail.children].forEach((b, i) => {
    const view = b.querySelector(".view"), part = parts[i];
    b.setAttribute("aria-current", i + 1 === S.page ? "page" : "false");
    view.hidden = !part;
    if (!part) return;
    for (const [side, v] of [["left", part.x1], ["top", part.y1], ["right", 1 - part.x2], ["bottom", 1 - part.y2]]) view.style[side] = `${(v * 100).toFixed(2)}%`;
    first ??= view; last = view;
  });
  const longer = rail.scrollHeight - rail.clientHeight;
  if (longer <= 0) return;
  const done = pane.scrollTop / Math.max(1, pane.scrollHeight - pane.clientHeight), zero = rail.getBoundingClientRect().top - rail.scrollTop;
  const top = first && first.getBoundingClientRect().top - zero, height = first && last.getBoundingClientRect().bottom - zero - top;
  const pad = parseFloat(getComputedStyle(rail).paddingTop);
  rail.scrollTop = first ? top - pad - done * (rail.clientHeight - height - 2 * pad) : done * longer;
}

/* ---- Scrollbar ---- */
/** Pixels of document for each pixel of the column. */
function pace(pane) {
  const rail = $("rail"), all = rail.lastElementChild.getBoundingClientRect().bottom - rail.firstElementChild.getBoundingClientRect().top;
  const travel = Math.min(all, rail.clientHeight) - all * pane.clientHeight / pane.scrollHeight;
  return travel > 0 ? (pane.scrollHeight - pane.clientHeight) / travel : 0;
}
function down(e) {
  const pane = mainPane();
  if (e.button || !pane) return;
  e.preventDefault();
  if (!e.target.closest(".view")) { // elsewhere than on the layer: it goes there first
    const near = [...$("rail").children].map((b, i) => ({n: i + 1, r: b.firstElementChild.getBoundingClientRect()}))
      .reduce((a, b) => Math.abs(a.r.top + a.r.bottom - 2 * e.clientY) <= Math.abs(b.r.top + b.r.bottom - 2 * e.clientY) ? a : b);
    const part = (v, from, size) => Math.max(0, Math.min(1, (v - from) / size));
    centre(pane, near.n, part(e.clientX, near.r.left, near.r.width), part(e.clientY, near.r.top, near.r.height));
  }
  grab = {y: e.clientY, top: pane.scrollTop, pace: pace(pane)};
  $("rail").setPointerCapture(e.pointerId);
  $("rail").classList.add("grabbed");
}
const release = () => { grab = null; $("rail").classList.remove("grabbed"); };
export function setupMinimap() {
  const rail = $("rail");
  rail.addEventListener("pointerdown", down);
  rail.addEventListener("pointermove", (e) => { if (grab) mainPane().scrollTop = grab.top + (e.clientY - grab.y) * grab.pace; });
  for (const type of ["pointerup", "pointercancel"]) rail.addEventListener(type, release);
  rail.addEventListener("wheel", (e) => {
    const pane = mainPane();
    if (!pane || e.ctrlKey) return;
    e.preventDefault();
    pane.scrollBy(0, e.deltaY * (e.deltaMode ? 16 : 1));
  }, {passive: false});
}
