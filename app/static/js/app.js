import {dateTime, loadLocale, message, metricText, num, pct, t} from "./i18n.js";
import {$, copy, el, getJSON, menuButton, openMenu, postJSON, request, save} from "./ui.js";

const DPI = [100, 150, 200, 300, 400];
const ZOOMS = [50, 75, 100, 125, 150, 200, 300];
const DOCKED = matchMedia("(min-width:900px)"), WIDE = matchMedia("(min-width:1200px)");
const S = {
  conf: null, doc: null, uploading: "", run: null, page: 1, tab: "original", tabChosen: false, markdown: "",
  hidden: new Set(), selected: null, detail: false, dpi: null, zoom: "auto", side: true, overlay: false, dismissed: new Set(), error: "",
  compared: null, comparedPages: "", watching: false,
};

const active = (r) => r && (r.status === "queued" || r.status === "running");
const currentModel = () => S.conf.models.find((m) => m.id === $("model").value);
const currentPage = () => S.run?.pages[S.page - 1] || null;
const typeName = (type) => t(`types.${type}`);
const runURL = (rest = "") => `/api/runs/${S.run.id}${rest}`;

/** Wraps an action: its errors end up in the notices. */
const guard = (action) => async (...args) => {
  S.error = "";
  try { await action(...args); } catch (e) { console.warn(e); S.error = e.message; }
  notices();
};

/* ---- Notices ---- */
function notices() {
  const list = [];
  if (S.error) list.push([S.error, true]);
  if (S.conf && !S.conf.dmr) list.push([t("dmr_missing", {url: S.conf.dmr_url}), false]);
  if (S.run?.error) list.push([message(S.run.error), true]);
  for (const w of S.run?.warnings || []) list.push([message(w), false]);
  $("notices").replaceChildren(...list.filter(([text]) => !S.dismissed.has(text)).map(([text, error]) =>
    el("div", {className: `notice${error ? " error" : ""}`}, el("span", {}, text),
      el("button", {title: t("dismiss"), ariaLabel: t("dismiss"), onclick: () => { if (text === S.error) S.error = ""; else S.dismissed.add(text); notices(); }}, "×"))));
}

/* ---- Panel: docked beside the document, or a drawer over it on small windows ----
   It starts open on wide windows and closed on the others; when docked, the choice of the user is remembered. */
function showPanel(open) {
  document.body.dataset.panel = open ? "open" : "closed";
  $("panel-toggle").setAttribute("aria-expanded", open);
}
function setPanel(open) {
  showPanel(open);
  if (DOCKED.matches) localStorage.setItem("panel", open ? "open" : "closed");
}
const panelOpen = () => document.body.dataset.panel === "open";
const placePanel = () => {
  const saved = localStorage.getItem("panel");
  showPanel(DOCKED.matches && (saved ? saved === "open" : WIDE.matches));
};

/* ---- Settings and models ---- */
async function loadConf() {
  S.conf = await getJSON("/api/config");
  if (!$("layout").options.length) {
    await loadLocale(S.conf.locale);
    $("layout").replaceChildren(...S.conf.layouts.map((l) => el("option", {value: l.id}, l.name)));
    $("layout").value = S.conf.default_layout;
    $("language").replaceChildren(...S.conf.languages.map((l) => el("option", {value: l}, t(`languages.${l}`))));
    S.dpi = S.conf.default_dpi;
    dpiOptions();
  }
  const chosen = $("model").value;
  $("model").replaceChildren(...S.conf.models.map((m) => el("option", {value: m.id}, m.ready ? m.name : t("to_download", {name: m.name}))));
  $("model").value = chosen || S.conf.models[0].id;
  modelStatus();
  if (S.doc && S.tab === "compare") drawCompare();
  if ([...S.conf.models, ...Object.values(S.conf.helpers)].some((m) => m.pull?.state === "running")) setTimeout(guard(loadConf), 2000);
}
function pullRow(m) {
  if (m.ready || !S.conf.dmr) return [];
  if (m.pull?.state === "running") return [` ${t("downloading", {name: m.name, percent: m.pull.percent})}`];
  const button = el("button", {onclick: guard(async () => { await postJSON(`/api/models/${m.id}/pull`); await loadConf(); })},
    m.size_gb ? t("download_model_size", {name: m.name, size: num(m.size_gb, 2)}) : t("download_model", {name: m.name}));
  return m.pull?.state === "error" ? [` ${t("download_failed", {detail: m.pull.error})}`, button] : [button];
}
const modelReady = () => { const m = currentModel(); return m.ready && (m.engine !== "dmr" || S.conf.dmr); };
/** Settings can be changed on the start screen; beside a document they only tell how it was read. */
function modelStatus() {
  const m = currentModel(), {descriptor, decider} = S.conf.helpers, describe = $("descriptions").checked;
  $("model-status").replaceChildren(...S.doc ? [] : [...pullRow(m),
    ...(describe && !descriptor.ready ? [` ${t("need_descriptor")}`, ...pullRow(descriptor)] : []),
    ...((describe || S.conf.similarity === "jev") && !decider.ready ? [` ${t("need_decider")}`, ...pullRow(decider)] : [])]);
  for (const id of ["model", "layout", "language", "dpi", "descriptions"]) $(id).disabled = !!(S.doc || S.uploading);
  $("settings").title = S.doc ? t("settings_locked") : "";
  $("layout").disabled ||= m.engine === "structure";
  $("layout").title = m.engine === "structure" ? t("note_structure") : "";
  drawStart();
}
function drawStart() {
  const ready = modelReady();
  $("file").disabled = !ready || !!S.uploading;
  $("drop-area").classList.toggle("disabled", $("file").disabled);
  $("drop-help").textContent = S.uploading ? t("uploading", {name: S.uploading}) : t(ready ? "drop_help" : "model_not_ready");
}
/** Above the resolution of the file nothing is gained: options stop at the first one that reaches it. */
function dpiOptions(doc = S.doc) {
  const max = doc?.resolution?.dpi, last = max ? DPI.findIndex((v) => v * 1.05 >= max) : -1;
  const list = last < 0 ? DPI : DPI.slice(0, last + 1);
  $("dpi").replaceChildren(...list.map((v) => el("option", {value: v}, v)));
  $("dpi").value = list.includes(S.dpi) ? S.dpi : list.at(-1);
}

/* ---- Documents and runs ---- */
/** After a reload, back to the document on screen or to the one being processed; otherwise the start screen. */
async function restore() {
  const docs = await getJSON("/api/documents"), last = localStorage.getItem("document");
  await openDoc(docs.find((d) => d.id === last && d.runs.length) || docs.find((d) => d.runs.some(active)) || null);
}
/** Result shown for a document: the one chosen in the comparison, otherwise the latest started from the settings. */
const mainRun = (doc) => doc.runs.find((r) => r.id === localStorage.getItem(`result:${doc.id}`))
  || doc.runs.findLast((r) => !r.options.comparison) || doc.runs.findLast((r) => r.status === "done");
/** Shows a document with its result, or the start screen without one. */
async function openDoc(doc) {
  Object.assign(S, {doc, compared: null, comparedPages: "", run: null, page: 1, selected: null, detail: false, markdown: "", tab: "original", tabChosen: false});
  dpiOptions();
  if (doc) {
    localStorage.setItem("document", doc.id);
    const r = doc.resolution, size = t("file_info", {name: doc.name, size: num(doc.size / 1048576, 2), pages: doc.pages === 1 ? t("page_one") : t("page_many", {count: doc.pages})});
    $("file-info").textContent = r?.dpi ? `${size}, ${t(r.estimated ? "resolution_guess" : "resolution", {dpi: r.dpi})}` : size;
    const main = mainRun(doc);
    if (main) { await openRun(main.id); showSettings(S.run); }
    watch();
  } else localStorage.removeItem("document");
  modelStatus(); draw();
}
/** The settings follow the result on screen, so that they always tell how it was made. */
function showSettings(run) {
  const {options: o} = run;
  for (const [id, value] of [["model", run.model], ["layout", o.layout], ["language", o.language]]) {
    if ([...$(id).options].some((x) => x.value === value)) $(id).value = value;
  }
  if (!o.comparison) $("descriptions").checked = o.descriptions;
  S.dpi = o.dpi;
  dpiOptions(); modelStatus();
}
/** `refresh`: only if the same run is still on screen when the answer arrives. */
async function openRun(id, refresh = false) {
  const run = await getJSON(`/api/runs/${id}`), markdown = await (await request(`/api/runs/${id}/markdown`)).text();
  if (refresh && S.run?.id !== id) return;
  Object.assign(S, {run, markdown});
  // With enough room, the result, from its first page, is shown next to the original without further steps.
  if (!S.tabChosen && S.run.pages[0]?.ready && $("stage").clientWidth >= 1250) S.tab = "formatted";
  if (active(S.run)) setTimeout(guard(() => poll(id)), 1200);
}
/** Follows the runs of the comparison, which stay in the background. */
const comparing = () => (S.doc?.runs || []).filter((r) => r.options.comparison && active(r));
function watch() {
  if (S.watching || !comparing().length) return;
  S.watching = true;
  setTimeout(guard(async () => {
    S.watching = false;
    const id = S.doc?.id, docs = await getJSON("/api/documents");
    if (S.doc?.id !== id) return watch();
    S.doc = docs.find((d) => d.id === id) || S.doc;
    progress();
    if (S.tab === "compare") drawCompare();
    watch();
  }), 1500);
}
async function poll(id) {
  if (S.run?.id !== id) return;
  const shape = () => [S.page, S.tab, currentPage()?.ready, currentPage()?.blocks.length, !!currentPage()?.compare].join();
  const before = shape(), old = currentPage();
  await openRun(id, true);
  if (S.run?.id !== id) return;
  if (active(S.run)) {
    if (shape() !== before) draw();
    else { progress(); notices(); await updateDescriptions(old); }
    return;
  }
  const docs = await getJSON("/api/documents");
  if (S.run?.id !== id) return;
  S.doc = docs.find((d) => d.id === S.doc.id) || S.doc;
  draw();
}
/** The file starts the recognition, with the settings on screen. */
const scan = guard(async (files) => {
  if (!files.length || S.uploading) return;
  if (files.length > 1) throw new Error(t("one_file"));
  if (!modelReady()) throw new Error(t("model_not_ready"));
  if (S.doc && !await newScan()) return;
  const dpi = S.dpi;
  let doc = null;
  S.uploading = files[0].name; modelStatus(); // from here on the settings cannot change
  try {
    const body = new FormData();
    body.append("file", files[0]);
    doc = await (await request("/api/documents", {method: "POST", body})).json();
    dpiOptions(doc);
    doc.runs = [await postJSON(`/api/documents/${doc.id}/runs`, {model: $("model").value, dpi: +$("dpi").value, language: $("language").value,
      descriptions: $("descriptions").checked, layout: $("layout").value})];
  } catch (e) {
    if (doc) await request(`/api/documents/${doc.id}`, {method: "DELETE"}).catch(() => {}); // without a run it could not be opened again
    dpiOptions();
    throw e;
  } finally { S.uploading = ""; modelStatus(); }
  if (!DOCKED.matches) showPanel(false);
  await openDoc(doc);
  S.dpi = dpi; // the file may allow less than what was chosen: the choice stays for the next one
});
/** Back to the start screen. False if the user prefers to let the current work finish. */
async function newScan() {
  const running = new Set([S.run, ...comparing()].filter(active).map((r) => r.id));
  if (running.size && !confirm(t("confirm_new_scan"))) return false;
  for (const id of running) await postJSON(`/api/runs/${id}/cancel`);
  await openDoc(null);
  return true;
}
const removeDoc = guard(async () => {
  if (!confirm(t("confirm_delete", {name: S.doc.name}))) return;
  await request(`/api/documents/${S.doc.id}`, {method: "DELETE"});
  await openDoc(null);
});
const downloadAs = guard(async (format) => {
  $("download").disabled = true;
  try {
    const r = await request(runURL(`/download/${format}`));
    save(await r.blob(), decodeURIComponent(r.headers.get("content-disposition").split("''")[1]));
  } finally { $("download").disabled = false; }
});
const useResult = guard(async (id) => {
  Object.assign(S, {selected: null, detail: false, tab: "formatted", tabChosen: true});
  localStorage.setItem(`result:${S.doc.id}`, id);
  await openRun(id); showSettings(S.run); draw();
});
const runLabel = (r) => t("result_name", {model: r.model_name, dpi: r.options.dpi, date: dateTime(r.created)});

/* ---- Drawing ---- */
function progress() {
  const list = comparing(), run = active(S.run) ? S.run : list.find((r) => r.status === "running") || list[0];
  $("progress").hidden = !run;
  if (!run) return;
  $("phase").textContent = run === S.run ? message(run.phase) : t("run_of", {model: run.model_name, phase: run.phase});
  $("bar").value = run.progress;
}
const seconds = (v) => `${num(v)} s`;
const METRICS = [
  ["total_s", seconds], ["page_s", seconds], ["ocr_page_s", seconds], ["descriptions_s", (v, m) => seconds(m.times?.descriptions)],
  ["tok_s", (v) => v ? `${num(v)} tok/s` : t("na")], ["tokens", (v) => num(v, 0)], ["blocks", (v) => num(v, 0)], ["failed", (v) => num(v, 0)],
  ["fallback", (v) => num(v, 0)], ["words", (v) => num(v, 0)], ["layout_conf", pct], ["found", pct], ["missing", (v) => num(v, 0)], ["layout_sim", pct], ["text_sim", pct],
  ["diffs", (v) => num(v, 0)], ["jev_sim", pct], ["cer", pct], ["wer", pct], ["native_f1", pct],
];
function draw() {
  progress(); notices();
  const run = S.run, done = run?.status === "done", hasPages = !!run?.pages.length, m = run?.metrics;
  document.body.dataset.view = S.doc ? "document" : "start";
  for (const id of ["toolbar", "document-menu", "new-scan", "file-info", "bottombar"]) $(id).hidden = !S.doc;
  $("metrics-box").hidden = !m?.total_s;
  if (m?.total_s) $("metrics").replaceChildren(...METRICS.map(([key, show]) => [key, show(m[key], m)]).filter(([, v]) => v !== t("na")).flatMap(([key, v]) => {
    const [name, title] = metricText(key);
    return [el("dt", {title}, name), el("dd", {title}, v)];
  }));
  const total = S.doc?.pages || 1;
  S.page = Math.max(1, Math.min(S.page, total));
  $("page-number").textContent = t("page_of", {page: S.page, pages: total});
  $("page-number").title = t("page_title", {page: S.page, pages: total});
  $("previous").disabled = S.page <= 1; $("next").disabled = S.page >= total;
  $("download").hidden = !(done || active(run)) || S.tab === "compare"; // there, each result has its own button
  $("download").disabled = !done; $("download").title = t(done ? "download" : "download_wait");
  $("metrics-of").textContent = run ? runLabel(run) : "";

  const tab = S.tab, sheets = tab === "markdown" || tab === "formatted";
  for (const b of $("tabs").children) { b.setAttribute("aria-selected", b.dataset.tab === tab); b.tabIndex = b.dataset.tab === tab ? 0 : -1; }
  $("side").hidden = !sheets; $("side").setAttribute("aria-pressed", S.side);
  const both = sheets && S.side && $("stage").clientWidth >= 700;
  $("panes").classList.toggle("split", both);
  $("pane-start").hidden = !!S.doc;
  $("pane-original").hidden = !S.doc || !(tab === "original" || both);
  for (const name of ["markdown", "formatted", "verify", "compare"]) $(`pane-${name}`).hidden = !S.doc || tab !== name;
  $("zoom-group").hidden = !(tab === "original" || sheets);
  if (!S.doc) { $("legend").hidden = true; $("detail").hidden = true; return; }
  drawOriginal();
  if (tab === "markdown") $("pane-markdown").textContent = hasPages ? S.markdown : t("run_first");
  if (tab === "formatted") drawFormatted();
  if (tab === "verify") drawVerify();
  if (tab === "compare") drawCompare();
  applyZoom();
}
const groupOf = (type) => S.conf.groups.find((g) => g.types.includes(type));
const groupName = (g) => t(`groups.${g.id}`);
const groupHidden = (g) => g.types.every((k) => S.hidden.has(k));
/** Groups with at least one box on the page, with how many. */
function drawnGroups() {
  const p = currentPage();
  if (!p) return [];
  const types = [...p.blocks.map((b) => b.type), ...p.columns.map(() => "column")];
  return S.conf.groups.map((g) => [g, types.filter((k) => g.types.includes(k)).length]).filter(([, n]) => n);
}
function toggleGroup(g) {
  const show = groupHidden(g);
  for (const k of g.types) show ? S.hidden.delete(k) : S.hidden.add(k);
  drawOriginal();
}
const hideGroups = (groups) => { for (const g of groups) for (const k of g.types) S.hidden.add(k); drawOriginal(); };
const swatch = (g) => el("i", {className: "swatch", style: `--color:${g.color}`});
const showAll = () => { S.hidden.clear(); drawOriginal(); };
const hideAll = () => hideGroups(S.conf.groups);
const boxItems = () => [...drawnGroups().map(([g, n]) => ({label: `${groupName(g)} (${n})`, icon: swatch(g), checked: !groupHidden(g), keep: true, run: () => toggleGroup(g)})),
  "-", {label: t("show_all"), keep: true, run: showAll}, {label: t("hide_all"), keep: true, run: hideAll}];

function drawOriginal() {
  const p = currentPage();
  const src = p ? runURL(`/pages/${p.n}.png`) : `/api/documents/${S.doc.id}/preview/${S.page}`;
  if (!$("image").src.endsWith(src)) $("image").src = src;
  const svg = $("boxes-layer"), ns = svg.namespaceURI;
  svg.replaceChildren();
  $("legend").hidden = !p || $("pane-original").hidden;
  if (!p) { $("detail").hidden = true; return; }
  svg.setAttribute("viewBox", `0 0 ${p.w} ${p.h}`);
  const rect = ([x1, y1, x2, y2], color, cls) => {
    const e = document.createElementNS(ns, "rect");
    for (const [k, v] of Object.entries({x: x1, y: y1, width: x2 - x1, height: y2 - y1, stroke: color, fill: color, class: cls})) e.setAttribute(k, v);
    svg.append(e);
    return e;
  };
  if (!S.hidden.has("column")) p.columns.forEach(([x1, y1, x2, y2]) => rect([x1 - 6, y1 - 6, x2 + 6, y2 + 6], groupOf("column").color, "column"));
  for (const b of p.blocks) {
    if (S.hidden.has(b.type)) continue;
    const e = rect(b.bbox, groupOf(b.type).color, b.id === S.selected ? "selected" : ""), title = document.createElementNS(ns, "title");
    title.textContent = typeName(b.type);
    e.append(title);
    e.dataset.id = b.id;
    e.addEventListener("click", () => select(b.id, S.tab === "original"));
  }
  $("legend").replaceChildren(...drawnGroups().map(([g, n]) =>
    el("button", {ariaPressed: !groupHidden(g), title: t("legend_help"), onclick: () => toggleGroup(g)}, swatch(g), `${groupName(g)} ${n}`)));
  drawDetail();
}
/** Selects a block in every view. `detail` also opens its card. */
function select(id, detail = S.detail) {
  S.selected = id; S.detail = detail;
  drawOriginal(); mark(); applyZoom();
  for (const pane of ["pane-original", "pane-formatted"]) {
    if (!$(pane).hidden) $(pane).querySelector(`[data-id="${id}"]`)?.scrollIntoView({block: "nearest", inline: "nearest"});
  }
}
const mark = () => document.querySelectorAll(".doc-block").forEach((e) => e.classList.toggle("selected", e.dataset.id === S.selected));
const math = (source, display) => {
  const e = el(display ? "div" : "span");
  katex.render(source, e, {throwOnError: false, displayMode: display, trust: false});
  return e;
};
function drawDetail() {
  const p = currentPage(), b = p?.blocks.find((x) => x.id === S.selected), box = $("detail");
  box.hidden = !b || !S.detail || !["original", "formatted", "markdown"].includes(S.tab);
  if (box.hidden) return;
  const list = el("dl"), row = (k, v) => v && list.append(el("dt", {}, t(k)), el("dd", {}, v));
  row("raw_class", b.raw); row("confidence", b.score == null ? "" : pct(b.score)); row("ocr_time", b.secs ? seconds(b.secs) : "");
  row("note", (b.notes || []).map(message).join(". ")); row("description", b.desc_note && message(b.desc_note));
  const caption = p.blocks.find((x) => x.id === b.caption);
  row("caption", caption && (b.caption_conf ? t("caption_confidence", {text: caption.text, value: pct(b.caption_conf)}) : caption.text));
  box.replaceChildren(el("header", {}, el("h3", {}, typeName(b.type)), el("button", {className: "icon flat", title: t("close"), ariaLabel: t("close"), onclick: () => { S.detail = false; drawDetail(); applyZoom(); }}, "×")), list);
  if (b.text) box.append(b.type === "formula" ? math(b.text, true) : el("p", {style: "white-space:pre-wrap"}, b.text));
  if (b.table) box.append(el("table", {}, ...b.table.map((r) => el("tr", {}, ...r.map((c) => el(c.head ? "th" : "td", {colSpan: c.cs, rowSpan: c.rs}, c.text))))));
  if (b.description) box.append(el("p", {}, el("b", {}, `${t("description")}. `), b.description));
}
/** Rebuilt page of a run. `current` tells whether it is still wanted when the answer arrives. */
async function fillPage(box, run, page, current) {
  const html = await (await request(`/api/runs/${run.id}/pages/${page}.html`)).text();
  if (!current()) return false;
  box.innerHTML = html; // generated by the server, with all the text coming from the models already escaped
  box.lang = run.options.language || S.conf.languages[0];
  box.querySelectorAll(".tex").forEach((e) => e.replaceChildren(math(e.textContent, e.classList.contains("display"))));
  settle(box);
  return true;
}
/** Puts every block at the height it has in the original. What the app adds, such as descriptions, uses the blank space that follows. */
function settle(box) {
  const width = box.clientWidth, body = box.querySelector(".page-body");
  if (!width || !body) return;
  const top = box.getBoundingClientRect().top, px = (v) => v * width / 100;
  body.style.paddingTop = 0;
  for (const band of body.children) {
    band.style.marginTop = 0;
    for (const e of band.querySelectorAll(".doc-block")) {
      e.style.marginTop = 0;
      const place = e.getBoundingClientRect().top - top, height = e.firstElementChild?.offsetHeight || 0;
      const target = px(+e.dataset.y) + (px(+e.dataset.h) - height) / 2;
      e.style.marginTop = `${Math.max(place > 0 ? 0.3 : 0, (target - place) / width * 100)}cqw`;
    }
  }
}
/** Replaces the loaders of the page on screen with the descriptions that have arrived, without redrawing the rest. */
async function updateDescriptions(old) {
  const p = currentPage(), run = S.run, box = $("page"), pane = $("pane-formatted"), md = $("pane-markdown");
  if (S.tab === "markdown" && md.textContent !== S.markdown) md.textContent = S.markdown;
  const changed = p && old ? p.blocks.filter((b, i) => b.description !== old.blocks[i].description || b.desc_pending !== old.blocks[i].desc_pending) : [];
  if (!changed.length) return;
  drawOriginal();
  if (S.tab !== "formatted") return;
  const fresh = el("template");
  fresh.innerHTML = await (await request(`/api/runs/${run.id}/pages/${p.n}.html`)).text();
  if (S.run?.id !== run.id || currentPage()?.n !== p.n) return;
  const top = pane.scrollTop;
  for (const b of changed) {
    const place = box.querySelector(`[data-id="${b.id}"]`), next = fresh.content.querySelector(`[data-id="${b.id}"] > .description`);
    place?.querySelector(":scope > .description")?.remove();
    if (place && next) place.append(next);
  }
  settle(box);
  pane.scrollTop = top;
}
const drawFormatted = guard(async () => {
  const box = $("page"), id = S.run?.id, page = S.page;
  if (!currentPage()?.ready) { box.replaceChildren(el("p", {className: "empty"}, t(active(S.run) ? "page_wait" : "run_first"))); return; }
  const pane = $("pane-formatted"), top = box.dataset.shown === `${id}-${page}` ? pane.scrollTop : 0;
  if (!await fillPage(box, S.run, page, () => S.run?.id === id && S.page === page)) return;
  box.dataset.shown = `${id}-${page}`;
  pane.scrollTop = top; // redrawing the same page does not move the reader
  box.querySelectorAll(".doc-block").forEach((e) => e.addEventListener("click", () => select(e.dataset.id)));
  mark();
  box.querySelector(".selected")?.scrollIntoView({block: "nearest"});
});

/* ---- Zoom ---- */
/** Sheet width in px. "auto" shows the whole page if it stays readable, otherwise it fits the width. */
function sheetWidth(pane, zoom) {
  const p = currentPage(), img = $("image"), style = getComputedStyle(pane), pad = parseFloat(style.paddingLeft);
  const ratio = p ? p.w / p.h : (img.naturalWidth || 210) / (img.naturalHeight || 297);
  const width = pane.clientWidth - 2 * pad, whole = Math.min(width, (pane.clientHeight - 2 * pad) * ratio);
  if (typeof zoom === "number") return zoom / 100 * paperWidth();
  if (zoom === "width") return width;
  return zoom === "page" || whole >= 640 ? whole : Math.min(width, 1000);
}
const paperWidth = () => { const p = currentPage(); return p ? p.w / p.dpi * 96 : 794; };
function applyZoom() {
  let shown = null;
  for (const name of ["pane-original", "pane-formatted"]) {
    const pane = $(name);
    if (pane.hidden) continue;
    pane.style.overflowY = typeof S.zoom === "number" || S.zoom === "page" ? "auto" : "scroll"; // keeps the width stable
    const w = sheetWidth(pane, S.zoom);
    if (pane.firstElementChild.style.width !== `${w}px`) {
      pane.firstElementChild.style.width = `${w}px`;
      if (name === "pane-formatted") settle($("page"));
    }
    shown ??= w;
  }
  if (shown) S.percent = Math.round(shown / paperWidth() * 100);
  $("zoom").textContent = `${S.percent || 100}%`;
}
const setZoom = (z) => { S.zoom = z; applyZoom(); };
const zoomBy = (step) => setZoom(step > 0 ? ZOOMS.find((z) => z > S.percent + 1) || ZOOMS.at(-1) : ZOOMS.findLast((z) => z < S.percent - 1) || ZOOMS[0]);
const zoomItems = () => [["auto", "zoom_auto"], ["width", "zoom_width"], ["page", "zoom_page"]].map(([z, key]) => ({label: t(key), checked: S.zoom === z, run: () => setZoom(z)}))
  .concat("-", ZOOMS.map((z) => ({label: `${z}%`, checked: S.zoom === z, run: () => setZoom(z)})));

/* ---- Verification and comparison ---- */
function drawVerify() {
  const box = $("pane-verify");
  const p = currentPage(), c = p?.compare, done = S.run?.status === "done";
  if (!p || !c && !done) { box.replaceChildren(el("p", {}, t(active(S.run) ? "verify_wait" : "run_first"))); return; }
  const hidden = new Set(S.run.hidden || []);
  const present = [...new Set(S.run.pages.flatMap((x) => x.blocks.map((b) => b.type)))];
  const groups = S.conf.groups.filter((g) => g.types.some((k) => present.includes(k)));
  const wanted = present.filter((k) => S.hidden.has(k)), changed = !c?.missing || present.some((k) => hidden.has(k) !== S.hidden.has(k));
  const picks = el("div", {className: "legend"}, el("span", {}, t("verify_boxes")), ...groups.map((g) =>
    el("button", {ariaPressed: !groupHidden(g), onclick: () => { toggleGroup(g); drawVerify(); }}, swatch(g), groupName(g))));
  if (changed && done) picks.append(el("button", {disabled: wanted.length === present.length, onclick: guard(async () => {
    await postJSON(runURL("/verify"), {hidden: wanted}); await openRun(S.run.id); draw();
  })}, t(c ? "verify_redo" : "verify_run")));
  const reference = done ? realError() : "";
  if (!c) { box.replaceChildren(picks, el("p", {}, t("verify_none")), reference); return; }
  const view = (k, name) => el("figure", {}, el("figcaption", {}, name), el("img", {src: runURL(`/compare/${p.n}/${k}.jpg?v=${[...hidden].join("-")}`), alt: name}));
  const overlay = el("input", {type: "checkbox", checked: S.overlay, onchange: () => { S.overlay = overlay.checked; drawVerify(); }});
  const block = (id) => p.blocks.find((b) => b.id === id);
  const missingText = (m) => !m.block ? t("missing_outside") : m.found < 0.1 ? t("missing_box", {type: typeName(block(m.block).type)}) :
    t("missing_part", {type: typeName(block(m.block).type), percent: Math.round((1 - m.found) * 100)});
  const table = (heads, rows) => el("table", {}, el("tr", {}, ...heads.map((h) => el("th", {scope: "col"}, h))), ...rows.map((r) => el("tr", {}, ...r.map((v) => el("td", {}, v)))));
  const low = Object.entries(c.judged || {}).filter(([, v]) => v < S.conf.jev_threshold);
  const judged = !c.judged ? [] : low.length ? [table([t("jev_check"), t("jev_text"), t("jev_probability")],
    low.map(([id, v]) => [typeName(block(id).type), (block(id).text || typeName("table")).slice(0, 90), pct(v)]))] : [el("p", {}, t("jev_ok"))];
  box.replaceChildren(picks,
    el("p", {}, el("b", {}, t(!c.missing ? "verify_old" : c.missing.length ? "verify_missing" : "verify_complete", {page: p.n, count: c.missing?.length, found: pct(c.found), layout: pct(c.layout)})), " ", t("verify_help")),
    ...(c.missing?.length ? [el("ol", {className: "missing"}, ...c.missing.map((m, i) => el("li", {}, view(`missing-${i + 1}`, missingText(m)))))] : []),
    el("label", {className: "check"}, overlay, t("overlay")),
    S.overlay ? el("div", {className: "pair one"}, view("overlay", t("overlay_name"))) : el("div", {className: "pair"}, view("original", t("tab_original")), view("result", t("result"))),
    ...(c.text == null ? [] : [el("p", {}, t("verify_text", {text: pct(c.text)})), c.diffs.length ? table([t("box"), t("in_original"), t("in_result")], c.diffs.map((d) => [typeName(block(d.block).type), d.orig || t("missing"), d.res || t("missing")])) : el("p", {}, t("no_diffs"))]),
    ...judged, el("p", {}, t("verify_visual")), reference);
}
function realError() {
  const area = el("textarea", {rows: 4, placeholder: t("reference"), ariaLabel: t("reference")}), out = el("span");
  const compute = guard(async () => {
    const r = await postJSON(runURL("/reference"), {text: area.value});
    Object.assign(S.run.metrics, {cer: r.cer, wer: r.wer});
    const listed = S.doc.runs.find((x) => x.id === S.run.id);
    if (listed) listed.metrics = S.run.metrics;
    out.textContent = ` ${t("real_result", {cer: pct(r.cer), wer: pct(r.wer), words: num(r.words, 0)})}`;
  });
  return el("details", {}, el("summary", {}, t("real_error")), area, el("button", {onclick: compute}, t("compute")), out);
}
/** Settings shared by the compared models: those of the result on screen, or the current ones. */
function comparisonOptions() {
  const o = S.run?.options;
  return {dpi: o?.dpi || +$("dpi").value, layout: o?.layout || $("layout").value, language: o?.language || $("language").value};
}
/** Latest run of a model with the shared settings. */
function comparable(model) {
  const o = comparisonOptions();
  const same = (r) => r.model === model && r.options.dpi === o.dpi && r.options.language === o.language && (r.options.layout === o.layout || model === "pp-structurev3");
  const runs = (S.doc.runs || []).filter(same);
  return runs.findLast(active) || runs.find((r) => r.id === S.run?.id && r.status === "done") || runs.findLast((r) => r.status === "done") || runs.at(-1);
}
const TIMES = ["total_s", "page_s", "descriptions_s"]; // they depend on the descriptions, so they do not compare the models
const startComparison = guard(async () => {
  const o = comparisonOptions();
  for (const m of S.conf.models.filter((x) => S.compared.has(x.id) && toProcess(x))) {
    S.doc.runs.push(await postJSON(`/api/documents/${S.doc.id}/runs`, {...o, model: m.id, descriptions: false, comparison: true}));
  }
  progress(); drawCompare(); watch();
});
const stopComparison = async () => { for (const r of comparing()) await postJSON(`/api/runs/${r.id}/cancel`); };
const toProcess = (m) => { const r = comparable(m.id); return m.ready && !active(r) && r?.status !== "done"; };
function compareState(m) {
  const r = comparable(m.id);
  if (r?.status === "queued") return t("compare_queued");
  if (r?.status === "running") return t("compare_running", {percent: Math.round(r.progress)});
  if (r?.status === "done") return t("compare_ready");
  if (!m.ready) return t("compare_missing");
  return r?.error ? message(r.error) : t("compare_todo");
}
function drawCompare() {
  const models = S.conf.models, o = comparisonOptions();
  S.compared ??= new Set(models.filter((m) => comparable(m.id)).map((m) => m.id));
  const chosen = models.filter((m) => S.compared.has(m.id)), missing = chosen.filter(toProcess);
  const toggle = (m) => { S.compared.has(m.id) ? S.compared.delete(m.id) : S.compared.add(m.id); drawCompare(); };
  const focus = document.activeElement?.dataset?.model;
  $("compare-models").replaceChildren(el("b", {}, t("compare_choose")), ...models.map((m) => {
    const box = el("input", {type: "checkbox", checked: S.compared.has(m.id), disabled: !m.ready && comparable(m.id)?.status !== "done", onchange: () => toggle(m)});
    box.dataset.model = m.id;
    const label = el("label", {className: "check"}, box, el("span", {}, m.name, " ", el("small", {}, compareState(m))));
    return m.ready ? label : el("span", {className: "check"}, label, ...pullRow(m));
  }), el("button", {className: "primary", hidden: !missing.length, onclick: startComparison}, missing.length === 1 ? t("compare_start_one") : t("compare_start_many", {count: missing.length})),
  el("p", {}, t("compare_settings", {dpi: o.dpi, layout: S.conf.layouts.find((l) => l.id === o.layout)?.name || o.layout, language: t(`languages.${o.language}`)})));
  if (focus) document.querySelector(`[data-model="${focus}"]`)?.focus();

  const runs = chosen.map((m) => comparable(m.id)).filter((r) => r?.status === "done");
  const row = (name, show, title = "") => el("tr", {title}, el("th", {scope: "row"}, name), ...runs.map((r) => el("td", {}, show(r))));
  const metrics = METRICS.filter(([key]) => !TIMES.includes(key)).map(([key, show]) => [metricText(key), (r) => show(r.metrics[key], r.metrics)])
    .filter(([, show]) => runs.some((r) => show(r) !== t("na")));
  $("compare-metrics").replaceChildren(...(runs.length ? [el("table", {},
    el("tr", {}, el("th", {}, t("metric")), ...runs.map((r) => el("th", {scope: "col"}, r.model_name))),
    ...metrics.map(([[name, title], show]) => row(name, show, title))), el("p", {}, t("compare_help"))] : chosen.length ? [] : [el("p", {}, t("compare_empty"))]));
  drawComparedPages(runs);
}
/** Original and rebuilt pages side by side. They are redrawn only when the runs or the page change. */
function drawComparedPages(runs) {
  const key = [S.page, ...runs.map((r) => r.id)].join(), box = $("compare-pages");
  if (S.comparedPages === key) return;
  S.comparedPages = key;
  if (!runs.length) { box.replaceChildren(); return; }
  const original = el("figure", {}, el("figcaption", {}, t("tab_original")), el("img", {className: "sheet", src: `/api/runs/${runs[0].id}/pages/${S.page}.png`, alt: t("original_alt")}));
  box.replaceChildren(original, ...runs.map((r) => {
    const page = el("article", {className: "sheet page"});
    guard(() => fillPage(page, r, S.page, () => S.comparedPages === key))();
    return el("figure", {}, el("figcaption", {}, r.model_name, el("button", {title: t("compare_open_help"), onclick: () => useResult(r.id)}, t("compare_open"))), page);
  }));
}

/* ---- Menus ---- */
const documentItems = () => [{label: t("delete_document"), run: removeDoc}];
const downloadItems = () => [["docx", "DOCX"], ["doc", "DOC"], ["pdf", "PDF"], ["markdown", "Markdown"]].map(([f, label]) => ({label, run: () => downloadAs(f)}))
  .concat("-", {label: t("copy_markdown"), run: guard(() => copy(S.markdown))});
/** What does not fit in a narrow toolbar. */
const moreItems = () => {
  const sheets = S.tab === "markdown" || S.tab === "formatted";
  return [
    sheets && {label: t("side"), checked: S.side, run: () => { S.side = !S.side; draw(); }},
    (sheets || S.tab === "original") && {label: `${t("zoom")}: ${S.percent}%…`, run: () => openMenu($("more"), zoomItems)},
  ];
};
const tableText = (table) => table.map((r) => r.map((c) => c.text.replace(/\s+/g, " ")).join("\t")).join("\n");
function blockItems(b) {
  const text = b.table ? tableText(b.table) : b.text, name = typeName(b.type), go = (tab) => { chooseTab(tab); select(b.id); };
  const group = groupOf(b.type), others = S.conf.groups.filter((g) => g !== group);
  return [name,
    text && {label: t("copy_text"), run: guard(() => copy(text))},
    b.description && {label: t("copy_description"), run: guard(() => copy(b.description))},
    {label: t("save_crop"), run: guard(async () => save(await (await request(runURL(`/crops/${b.id}.png`))).blob(), `${b.id}.png`))},
    {label: t("details"), run: () => select(b.id, true)},
    $("pane-original").hidden && {label: t("go_original"), run: () => go("original")},
    $("pane-formatted").hidden && {label: t("go_formatted"), run: () => go("formatted")},
    "-",
    {label: t("only_group", {group: groupName(group)}), run: () => { S.hidden.clear(); hideGroups(others); }},
    {label: t("hide_group", {group: groupName(group)}), run: () => hideGroups([group])},
    S.hidden.size > 0 && {label: t("show_all"), run: showAll}];
}
const pageItems = () => [
  {label: t("previous"), disabled: $("previous").disabled, run: () => turn(-1)}, {label: t("next"), disabled: $("next").disabled, run: () => turn(1)}, "-",
  ...zoomItems().slice(0, 3), "-",
  currentPage() && {label: `${t("boxes")}…`, run: () => openMenu(S.menuAt, boxItems)},
  !$("download").hidden && {label: `${t("download")}…`, disabled: $("download").disabled, run: () => openMenu(S.menuAt, downloadItems)}];
function contextMenu(e) {
  if (!S.doc || e.shiftKey || !getSelection().isCollapsed) return; // with selected text the browser menu is more useful
  const id = e.target.closest("[data-id]")?.dataset.id, b = id && currentPage()?.blocks.find((x) => x.id === id);
  e.preventDefault();
  S.menuAt = {x: e.clientX, y: e.clientY};
  if (b) select(b.id);
  openMenu(S.menuAt, () => b ? blockItems(b) : pageItems());
}

/* ---- Events ---- */
const turn = (step) => {
  S.page += step; S.selected = null; draw();
  for (const pane of ["pane-original", "pane-formatted", "pane-verify"]) $(pane).scrollTop = 0;
};
const chooseTab = (tab) => { S.tab = tab; S.tabChosen = true; draw(); };
let depth = 0;
const dragging = (on) => { depth = on ? depth : 0; $("drop").hidden = !on; };
addEventListener("dragenter", (e) => { e.preventDefault(); depth++; dragging(true); });
addEventListener("dragleave", () => { if (--depth <= 0) dragging(false); });
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => { e.preventDefault(); dragging(false); scan([...e.dataTransfer.files]); });
addEventListener("keydown", (e) => {
  if (e.key === "Escape") { if (S.detail) { S.detail = false; drawDetail(); applyZoom(); } else if (!DOCKED.matches) setPanel(false); }
  if (!S.doc || e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input,select,textarea,[role=tablist]")) return;
  const action = {ArrowLeft: () => $("previous").click(), ArrowRight: () => $("next").click(), "+": () => zoomBy(1), "-": () => zoomBy(-1), 0: () => setZoom("auto")}[e.key];
  if (action) { e.preventDefault(); action(); }
});
$("panes").addEventListener("wheel", (e) => {
  if (!(e.ctrlKey || e.metaKey) || $("zoom-group").hidden) return;
  e.preventDefault();
  setZoom(Math.max(25, Math.min(400, Math.round(S.percent * (e.deltaY < 0 ? 1.1 : 0.9)))));
}, {passive: false});
$("file").addEventListener("change", (e) => { scan([...e.target.files]).then(() => { e.target.value = ""; }); });
$("new-scan").addEventListener("click", guard(newScan));
for (const id of ["model", "descriptions"]) $(id).addEventListener("change", modelStatus);
$("dpi").addEventListener("change", (e) => { S.dpi = +e.target.value; });
$("cancel").addEventListener("click", guard(() => active(S.run) ? postJSON(runURL("/cancel")) : stopComparison()));
$("panel-toggle").addEventListener("click", () => setPanel(!panelOpen()));
for (const id of ["backdrop", "panel-close"]) $(id).addEventListener("click", () => setPanel(false));
$("previous").addEventListener("click", () => turn(-1)); $("next").addEventListener("click", () => turn(1));
$("zoom-in").addEventListener("click", () => zoomBy(1)); $("zoom-out").addEventListener("click", () => zoomBy(-1));
$("side").addEventListener("click", () => { S.side = !S.side; draw(); });
$("tabs").addEventListener("click", (e) => { if (e.target.dataset.tab) chooseTab(e.target.dataset.tab); });
$("tabs").addEventListener("keydown", (e) => {
  const step = {ArrowLeft: -1, ArrowRight: 1}[e.key], list = [...$("tabs").children];
  if (step) { const next = list.at((list.findIndex((b) => b.dataset.tab === S.tab) + step) % list.length); chooseTab(next.dataset.tab); next.focus(); }
});
menuButton($("document-menu"), documentItems); menuButton($("download"), downloadItems);
menuButton($("zoom"), zoomItems); menuButton($("more"), moreItems);
for (const id of ["pane-original", "pane-formatted"]) $(id).addEventListener("contextmenu", contextMenu);
$("image").addEventListener("load", applyZoom);
/* Side by side, the two pages scroll together: the block at the top of one is at the top of the other. */
let led = null; // pane moved by the code, whose scroll event is not an action of the user
function follow(from, to) {
  if (led === from) { led = null; return; }
  if (from.hidden || to.hidden) return;
  const p = currentPage(), end = (e) => e.scrollHeight - e.clientHeight, top = $("page").getBoundingClientRect().top;
  let y = from.scrollTop / Math.max(1, end(from)) * end(to);
  if (p && from.scrollTop < end(from) - 1) {
    const scale = $("image").clientWidth / p.w, points = [[0, 0]];
    for (const e of $("page").querySelectorAll(".doc-block")) {
      const b = p.blocks.find((x) => x.id === e.dataset.id), point = b && [b.bbox[1] * scale, e.getBoundingClientRect().top - top];
      if (point && point[0] > points.at(-1)[0] && point[1] > points.at(-1)[1]) points.push(point);
    }
    points.push([$("image").clientHeight, Math.max($("page").clientHeight, points.at(-1)[1] + 1)]);
    const [a, b] = from === $("pane-original") ? [0, 1] : [1, 0], i = Math.max(1, points.findIndex((q) => q[a] >= from.scrollTop));
    const [q, r] = [points[i - 1], points[i]];
    y = q[b] + (from.scrollTop - q[a]) / Math.max(1, r[a] - q[a]) * (r[b] - q[b]);
  }
  y = Math.round(Math.max(0, Math.min(end(to), y)));
  if (Math.abs(to.scrollTop - y) > 1) { led = to; to.scrollTop = y; }
}
$("pane-original").addEventListener("scroll", () => follow($("pane-original"), $("pane-formatted")));
$("pane-formatted").addEventListener("scroll", () => follow($("pane-formatted"), $("pane-original")));
let wide = null;
new ResizeObserver(() => {
  const now = $("stage").clientWidth >= 700; // side by side needs room for two pages
  if (S.conf && wide !== now) { wide = now; draw(); } else if (S.conf) applyZoom();
}).observe($("panes"));
for (const size of [DOCKED, WIDE]) size.addEventListener("change", placePanel);

placePanel();
guard(async () => { await loadConf(); await restore(); })();
