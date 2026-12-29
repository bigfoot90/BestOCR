import {dateTime, loadLocale, message, num, pct, t} from "./i18n.js";
import {$, copy, el, getJSON, menuButton, openMenu, postJSON, putJSON, request, save} from "./ui.js";
import {S, active, boxOf, contentOnly, currentPage, fidelity, groupHidden, groupName, groupOf, isSelected, layoutURL, outdated, pageOf, pages, previewURL, runURL, sameDescriptions, swatch, typeName} from "./state.js";
import * as editor from "./editor.js";
import {around, fillSlots, forgetPlace, mainPane, restore as restorePlace, setupStack, slotOf, slots, toPage, usePage, visiblePart} from "./stack.js";
import {drawMinimap, drawThumb, drawView, setupMinimap} from "./minimap.js";
import {choices, comparing, drawComparison, forgetComparison, setupComparison, stopComparison} from "./comparison.js";
import {metricRows, seconds} from "./metrics.js";
import {fillPage, math, settle} from "./pages.js";
import {drawVerification} from "./verification.js";

const DPI = [100, 150, 200, 300, 400, 600];
const ZOOMS = [50, 75, 100, 125, 150, 200, 300];
const LAYOUT_SETTINGS = ["sheet", "sheet-width", "sheet-height", "layout", "language", "dpi"], DESCRIPTION_SETTINGS = ["descriptions", "descriptor", "decider"], READING_SETTINGS = ["model", "tables", "formula", ...DESCRIPTION_SETTINGS, "similarity"];
const DOCKED = matchMedia("(min-width:900px)"), WIDE = matchMedia("(min-width:1200px)");
const currentModel = () => S.conf.models.find((m) => m.id === $("model").value);

/** Wraps an action: its errors end up in the notices. A new action takes away the error of the one before, unless it goes on in the background. */
const guard = (action, background = false) => async (...args) => {
  if (!background) S.error = "";
  try { await action(...args); } catch (e) { fail(e); }
  notices();
};
function fail(e) { console.warn(e); S.error = e.message; notices(); }

/* ---- Notices ---- */
const DESCRIBING = ["descriptions_failed", "descriptions_skipped", "extras_cancelled"]; // the missing descriptions can be asked for again
function notices() {
  const list = [], add = (text, error = false, action = null) => list.push({text, error, action});
  if (S.error) add(S.error, true);
  for (const m of S.conf ? once(everyModel().filter(failed)) : []) if (!listed.some((x) => same(x, m))) add(failure(m), true, [t("retry"), guard(() => fetchModels([m]))]);
  if (arrived.size && $("needed").hidden) add(t("download_done", {models: [...arrived].join(", ")}));
  if (S.conf && !S.conf.dmr) add(t("dmr_missing", {url: S.conf.dmr_url}));
  for (const p of S.conf?.problems || []) add(message(p));
  const layout = S.layout;
  if (layout?.error) add(message(layout.error), true);
  if (layout && !active(layout) && layout.status !== "done") add(t(contentOnly() ? "pages_incomplete" : "layout_incomplete"), false, [t("go_document"), () => go("document")]);
  for (const w of layout?.warnings || []) add(message(w));
  if (S.run && S.step !== "document" && S.step !== "boxes") {
    if (S.run.error) add(message(S.run.error), true, S.run.error.key === "model_refuses" ? [t("back_boxes"), () => go("boxes")] : null);
    if (outdated()) contentOnly() ? add(t("outdated_content"), false, [t("go_document"), () => go("document")]) : add(t("outdated"), false, [t("go_boxes"), () => go("boxes")]);
    const missing = !active(S.run) && S.run.undescribed;
    for (const w of S.run.warnings) {
      const refused = w.key === "model_failed";
      add(message(w), refused, refused ? [t("back_boxes"), () => go("boxes")] : missing && DESCRIBING.includes(w.key) ? [t("describe_missing"), () => describeAll()] : null);
    }
  }
  $("notices").replaceChildren(...list.filter(({text}) => !S.dismissed.has(text)).map(({text, error, action}) =>
    el("div", {className: `notice${error ? " error" : ""}`}, el("span", {}, text), ...(action ? [el("button", {className: "act", onclick: action[1]}, action[0])] : []),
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
  clearTimeout(refresh); refresh = 0;
  const before = S.conf ? everyModel().filter((m) => !m.ready) : [];
  S.conf = await getJSON("/api/config");
  if (!$("language").options.length) {
    await loadLocale(S.conf.locale);
    $("language").replaceChildren(...S.conf.languages.map((l) => el("option", {value: l}, t(`languages.${l}`))));
    $("sheet").replaceChildren(...Object.entries(S.conf.sheets).map(([k, [w, h]]) => el("option", {value: k}, t("sheet_size", {name: t(`sheets.${k}`), width: w, height: h}))),
      el("option", {value: "custom"}, t("sheet_custom")));
    S.dpi = S.conf.default_dpi;
    dpiOptions();
  }
  if (!S.conf.models.some((m) => m.page)) S.mode = "faithful";
  const first = !$("model").value;
  modelOptions();
  for (const id of ["layout", "tables", "formula", ...Object.keys(HELPERS)]) {
    const chosen = $(id).value, list = helpers(id);
    fill($(id), list.map((m) => modelOption(m.value, m)));
    $(id).value = chosen || list[0].value;
  }
  if (first) setReading(savedReading());
  const got = before.filter((m) => everyModel().some((x) => same(x, m) && x.ready));
  for (const m of got) if (loading(m)) arrived.add(m.name);
  if (toDownload && chosenOf(toDownload).ready) { if (S.error === toDownload.text) S.error = ""; toDownload = null; }
  settings();
  if (S.step === "compare") drawComparison();
  if (pending?.go && S.step === "document" && !lacking().length && got.length) guard(resume)();
}
let refresh = 0;
/** Fills a list only when something changes: it would close if it were open. */
function fill(select, items) {
  const wanted = el("select", {}, ...items);
  if (wanted.innerHTML !== select.innerHTML) select.replaceChildren(...wanted.childNodes);
}
/** The models beside the one that reads: setting -> their list. */
const HELPERS = {descriptor: "descriptors", decider: "deciders", similarity: "similarities"};
const helpers = (id) => id === "tables" ? [{value: "", name: t("tables_none"), ready: true}, ...S.conf.models.filter((m) => m.engine !== "ocr").map((m) => ({...m, value: m.id}))] : S.conf[HELPERS[id] || `${id}s`].map((m) => ({...m, value: HELPERS[id] && id !== "similarity" ? m.ref : m.id, name: m.name || t(`${id}_${m.id}`)}));
const everyModel = () => [...S.conf.models, ...["layout", "formula", ...Object.keys(HELPERS)].flatMap(helpers)];
const chosenOf = ({id, value}) => helpers(id).find((m) => m.value === value);
const helper = (id) => chosenOf({id, value: $(id).value});
let toDownload = null; // {id, value, text}: chosen beside a result but not there. The setting goes back, the button to download it stays
const modelOption = (value, m) => el("option", {value}, m.ready ? m.list === "models" && m.engine === "ocr" ? t("text_only", {name: m.name}) : m.name : t(m.pulls ? "to_download" : "not_available", {name: m.name}));
/** The models that can do what is wanted: not all of them can read a whole page. */
function modelOptions() {
  const chosen = $("model").value, models = S.conf.models.filter((m) => !contentOnly() || m.page);
  fill($("model"), [...new Set(models.map((m) => m.kind))].map((kind) => el("optgroup", {label: t(`models_${kind}`)}, ...models.filter((m) => m.kind === kind).map((m) => modelOption(m.id, m)))));
  $("model").value = models.some((m) => m.id === chosen) ? chosen : models[0].id;
}
function pullRow(m) {
  if (m.ready) return [];
  if (!m.up) return m.server === S.conf.dmr_url ? [] : [` ${t("server_missing", {server: m.server})}`]; // the notice about Docker Model Runner is already there
  if (!m.pulls) return [` ${t("not_served", {name: m.name, server: m.server})}`];
  if (m.pull?.state === "running") return [` ${t("downloading", {name: m.name, percent: m.pull.percent})}`];
  const button = el("button", {onclick: guard(async () => { await postJSON(`/api/${m.list}/${m.id}/pull`); await loadConf(); })},
    m.size_gb ? t("download_model_size", {name: m.name, size: num(m.size_gb, 2)}) : t("download_model", {name: m.name}));
  return m.pull?.state === "error" ? [` ${t("download_failed", {detail: m.pull.error})}`, button] : [button];
}

/* ---- Models in use: what is missing is downloaded only when the user says so, and the first step does not go on without it ---- */
const loading = (m) => !m.ready && m.pull?.state === "running" && !m.pull.stopped;
const failed = (m) => !m.ready && m.pull?.state === "error";
const same = (a, b) => a.ref === b.ref && a.server === b.server; // a model with two jobs is in two lists
const once = (models) => models.filter((m, i) => models.findIndex((x) => same(x, m)) === i);
const arrived = new Set(); // names of the models downloaded while the page is open
const failure = (m) => t("download_failed_of", {model: m.name, detail: m.pull.error});
const gigabytes = (size) => t("gigabytes", {size: num(size, 2)});
/** The models that a reader needs, [setting, model]: the classic OCR can leave tables and formulas to another one, PP-StructureV3 leaves the formulas. */
function parts(m, o = reading()) {
  const other = m.engine === "ocr" && S.conf.models.find((x) => x.id === o.tables);
  return [["model", m], ["tables", other], ["formula", (other || m).engine === "structure" && (chosenOf({id: "formula", value: o.formula}) || helper("formula"))]].filter(([, x]) => x);
}
const uses = (id) => parts(currentModel()).some(([x]) => x === id);
/** The models used with the settings on screen: [setting, model]. That of the layout has done its work after the first step. */
function inUse(step = S.step) {
  const describe = $("descriptions").checked, whole = contentOnly();
  return [["layout", step === "document" && !whole && helper("layout")], ...parts(currentModel()), ["descriptor", describe && helper("descriptor")],
    ["decider", describe && !whole && helper("decider")], ["similarity", !whole && helper("similarity")]].filter(([, m]) => m);
}
const lacking = (step) => once(inUse(step).map(([, m]) => m).filter((m) => !m.ready));
/** The missing ones that the confirmation of the boxes would use: a result still valid is not read again. */
function lackingHere() {
  const run = upToDate(), kept = (id) => run && (["model", "tables", "formula"].includes(id) || run.options[id] === $(id).value && (id === "similarity" || run.options.descriptions && !run.undescribed));
  return once(inUse().filter(([id, m]) => !m.ready && !kept(id)).map(([, m]) => m));
}
/** Downloads what is missing among these models, where their server can do it. */
async function fetchModels(models) {
  let error;
  for (const m of once(models.filter((x) => !x.ready && x.pulls && !loading(x)))) {
    if (failed(m)) S.dismissed.delete(failure(m)); // the new outcome is to be seen
    arrived.delete(m.name);
    try { await postJSON(`/api/${m.list}/${m.id}/pull`); } catch (e) { error = e; }
  }
  await loadConf();
  if (error) throw error;
}
const stopFetching = async (m) => {
  if (pending) pending.go = false;
  await request(`/api/${m.list}/${m.id}/pull`, {method: "DELETE"});
  await loadConf();
};
/** A model and where it is: arriving, there, to be downloaded, or out of reach. job: what it is for, in the list of the first step, which has one button for all of them. */
function modelRow(m, job = "") {
  const name = m.size_gb ? `${m.name} (${gigabytes(m.size_gb)})` : m.name, say = (text, className = "") => el("em", {className, title: text}, text);
  const [state, ...shown] = loading(m) ? ["loading", el("progress", {max: 100, value: m.pull.percent, ariaLabel: t("download_of", {model: m.name})}), el("b", {}, `${m.pull.percent}%`),
      el("button", {className: "flat", title: t("download_stop"), onclick: guard(() => stopFetching(m))}, t("cancel"))]
    : m.ready ? ["ready", say(t("model_ready"), "ok")]
    : !m.up ? ["silent", say(t(m.server === S.conf.dmr_url ? "server_down" : "server_missing", {server: m.server}), "bad")]
    : !m.pulls ? ["absent", say(t("not_served", {name: m.name, server: m.server}), "bad")]
    : [`missing ${failed(m) && t("download_failed", {detail: m.pull.error})}`, failed(m) ? say(t("download_failed", {detail: m.pull.error}), "bad") : say(t("model_missing_here")),
      ...job && !failed(m) ? [] : [el("button", {onclick: guard(() => fetchModels([m]))}, t(failed(m) ? "retry" : "download"))]];
  const row = el("div", {className: "progress"}, el("span", {title: name}, name, ...job ? [el("small", {}, job)] : []), ...shown);
  row.dataset.key = [name, job, state].join("|");
  return row;
}
/** Shows the rows. When only the percentages change the old ones stay, with the focus and the click they may be receiving. */
function putRows(box, rows) {
  const old = [...box.children];
  if (old.length !== rows.length || old.some((r, i) => r.dataset.key !== rows[i].dataset.key)) { box.replaceChildren(...rows); return; }
  old.forEach((r, i) => {
    for (const tag of ["progress", "b"]) if (r.querySelector(tag)) Object.assign(r.querySelector(tag), tag === "b" ? {textContent: rows[i].querySelector(tag).textContent} : {value: rows[i].querySelector(tag).value});
  });
}
let listed = []; // models with a row on screen
/** Above every step: what is arriving, and what is missing to go on. The first step has its own list. */
function drawDownloads() {
  const wanted = S.step === "document" ? [] : [...S.step === "boxes" ? lackingHere() : [], ...toDownload ? [chosenOf(toDownload)] : []], here = drawNeeded();
  const above = once([...wanted, ...everyModel().filter(loading)]).filter((m) => !m.ready && !here.some((x) => same(x, m)));
  putRows($("downloads"), above.map((m) => modelRow(m)));
  listed = [...here, ...above];
  // It looks again while something arrives, or when a server has to be started.
  const pause = everyModel().some(loading) ? 2000 : wanted.concat(here).some((m) => !m.up) ? 5000 : 0;
  if (pause && !refresh) refresh = setTimeout(guard(async () => { try { await loadConf(); } catch (e) { refresh = 0; drawDownloads(); throw e; } }, true), pause);
}
/** In the first step, the models that the settings ask for, if any is missing. Returns those shown. */
function drawNeeded() {
  const absent = S.step === "document" ? lacking() : [], box = $("needed");
  box.hidden = S.step !== "document" || !!S.uploading || !absent.length && !pending;
  if (box.hidden) return [];
  const used = inUse().filter(([id, m]) => m.server || id === "layout"), models = once(used.map(([, m]) => m)), idle = absent.filter((m) => m.pulls && !loading(m)), sizes = idle.map((m) => m.size_gb);
  $("needed-title").textContent = t(absent.length ? "needed_title" : "needed_ready");
  $("needed-help").textContent = !pending ? t("needed_help") : t(!absent.length ? "pending_ready" : pending.go ? "pending_go" : "pending", {name: pending.name});
  putRows($("needed-models"), models.map((m) => modelRow(m, used.filter(([, x]) => same(x, m)).map(([id]) => t(id === "model" ? "ocr_model" : id)).join(", "))));
  $("needed-go").hidden = !idle.length && !!absent.length;
  $("needed-go").textContent = !absent.length ? t("go_on") : t(pending ? "download_go" : "download_all") + (sizes.every(Boolean) ? ` (${gigabytes(sizes.reduce((a, b) => a + b, 0))})` : "");
  return models;
}
let pending = null; // {name, action, own, go}: what the user asked for, waiting for its models. own: about the document on screen. go: its download was confirmed, then it goes on by itself
const resume = () => { const {action} = pending; pending = null; return action(); };
/** Goes on only with all the models in use. Without them it waits in the first step, which tells what is missing. */
async function whenReady(name, action, own = false) {
  pending = null;
  if (lacking("document").length) await loadConf(); // they may have arrived, or their server was too busy to answer
  if (!lacking("document").length) return action();
  pending = {name, action, own, go: lacking("document").every(loading)};
  if (S.step === "document") settings(); else go("document");
}
const sheetName = (sheet = "") => sheet in S.conf.sheets ? t(`sheets.${sheet}`) : t("sheet_mm", {width: sheet.split("x")[0], height: sheet.split("x")[1]});
const sheetValue = () => $("sheet").value === "custom" ? `${$("sheet-width").value}x${$("sheet-height").value}` : $("sheet").value;
/** With a result on screen the settings of the descriptions act on it at once. */
const besideResult = () => S.step !== "document" && S.step !== "boxes" && !!S.run && (S.run.composed || active(S.run));
/** The settings of the pages can be changed in the first step, the model until the boxes are confirmed, the descriptions always. Then they tell how the result was made. */
function settings() {
  const beside = besideResult(), describe = $("descriptions").checked, first = S.step === "document" && !S.uploading, second = first || S.step === "boxes" && !S.uploading, whole = contentOnly();
  for (const id of LAYOUT_SETTINGS) { $(id).disabled = !first; $(id).closest("label").title = first ? "" : t("settings_layout_locked"); }
  for (const id of READING_SETTINGS) { $(id).disabled = !second; $(id).closest("label").title = second ? "" : t(whole ? "settings_content_locked" : "settings_model_locked"); }
  if (beside) for (const id of DESCRIPTION_SETTINGS) { $(id).disabled = false; $(id).closest("label").title = t(`${id}_help`); }
  if (beside) $("similarity").disabled = active(S.run);
  $("decider").closest("label").title = t("decider_help");
  if (second) for (const id of ["tables", "formula"]) $(id).closest("label").title = t(`${id}_help`);
  $("similarity").closest("label").title = t(beside && active(S.run) ? "similarity_wait" : "similarity_help");
  for (const id of ["sheet", "language", "dpi"]) $(id).closest("label").hidden = whole; // they shape the copy of the document
  $("mode").hidden = !S.conf.models.some((m) => m.page);
  for (const e of $("mode").querySelectorAll("input")) { e.checked = e.value === S.mode; e.disabled = !!S.uploading; }
  $("model-kind").textContent = t(`model_${currentModel().kind}`);
  for (const [id, wanted] of [["model", true], ["tables", !whole && currentModel().engine === "ocr"], ["formula", !whole && uses("formula")], ["layout", !whole], ["descriptor", describe || beside], ["decider", describe && !whole], ["similarity", !whole]]) $(id).closest("label").hidden = !wanted || $(id).options.length < 2;
  $("custom-sheet").hidden = whole || $("sheet").value !== "custom";
  drawStart(); drawDownloads(); drawEditBar();
}
function drawStart() {
  $("file").disabled = !!S.uploading;
  $("drop-area").classList.toggle("disabled", !!S.uploading);
  $("drop-title").textContent = t(S.doc || pending ? "drop_other" : "drop_title");
  $("drop-help").textContent = S.uploading ? t("uploading", {name: S.uploading}) : t(lacking("document").length ? "drop_help_missing" : contentOnly() ? "drop_help_content" : "drop_help");
  $("again").hidden = !S.doc || !!S.uploading;
  $("detect").disabled = active(S.layout);
  $("detect").textContent = t(contentOnly() ? "read_again" : "detect");
  $("detect-help").textContent = t(contentOnly() ? "read_again_help" : "detect_help", {name: S.doc?.name || ""});
}
/** Above the resolution of the file nothing is gained: options stop at the first one that reaches it. */
function dpiOptions(doc = S.doc) {
  const max = doc?.resolution?.dpi, last = max ? DPI.findIndex((v) => v * 1.05 >= max) : -1;
  const list = last < 0 ? DPI : DPI.slice(0, last + 1);
  $("dpi").replaceChildren(...list.map((v) => el("option", {value: v}, v)));
  $("dpi").value = list.includes(S.dpi) ? S.dpi : list.at(-1);
}
/** The model to read with is the choice of the user: it outlives a reload. Each mode has its own. */
const reading = () => ({model: $("model").value, tables: $("tables").value, formula: $("formula").value, descriptions: $("descriptions").checked, ...Object.fromEntries(Object.keys(HELPERS).map((id) => [id, $(id).value])), mode: S.mode});
const readingKey = () => contentOnly() ? "reading:content" : "reading";
const savedReading = () => JSON.parse(localStorage.getItem(readingKey()) || "{}");
function setReading(chosen) {
  for (const id of ["model", "tables", "formula", ...Object.keys(HELPERS)]) if ([...$(id).options].some((x) => x.value === chosen[id])) $(id).value = chosen[id];
  if (chosen.descriptions != null) $("descriptions").checked = chosen.descriptions;
}
/** Puts back the settings used for the document: those of its pages and, with `result`, those of the result on screen. */
function showSettings(result) {
  const o = S.layout?.options;
  if (!o) return;
  for (const [id, value] of [["layout", o.layout], ["language", o.language]]) {
    if ([...$(id).options].some((x) => x.value === value)) $(id).value = value;
  }
  const custom = !(o.sheet in S.conf.sheets);
  $("sheet").value = custom ? "custom" : o.sheet;
  if (custom) [$("sheet-width").value, $("sheet-height").value] = o.sheet.split("x");
  if (result && S.run) setReading({...S.run.options, model: S.run.model});
  S.dpi = o.dpi;
  dpiOptions();
}

/* ---- Documents, boxes and results ---- */
/** After a reload, back to the document on screen or to the one being processed; otherwise the start screen. */
async function restore() {
  const docs = (await getJSON("/api/documents")).filter((d) => d.layout), last = localStorage.getItem("document");
  await openDoc(docs.find((d) => d.id === last) || docs.find((d) => active(d.layout) || d.runs.some(active)) || null);
}
/** Result shown for a document in the present mode: the one chosen in the comparison, otherwise the latest started by the user. */
function mainRun(doc, mode = S.mode) {
  const runs = doc.runs.filter((r) => (r.options.mode || "faithful") === mode);
  return runs.find((r) => r.id === localStorage.getItem(`result:${doc.id}`)) || runs.findLast((r) => !r.options.comparison) || runs.findLast((r) => r.composed);
}
/** Shows a document at the step it has reached, or the start screen without one. */
async function openDoc(doc) {
  editor.forget(); forgetComparison(); forgetPlace();
  Object.assign(S, {doc, layout: null, run: null, page: 1, selected: null, detail: false, markdown: [], step: "document", differences: null});
  S.dismissed.clear(); S.picked.clear(); arrived.clear(); pending = null;
  dpiOptions();
  if (doc) {
    localStorage.setItem("document", doc.id);
    S.layout = await getJSON(layoutURL());
    S.step = contentOnly() ? "document" : "boxes";
    if (active(S.layout)) pollLayout();
    const main = mainRun(doc);
    if (main) { await openRun(main.id); S.step = "result"; }
    showSettings(true); watch();
  } else localStorage.removeItem("document");
  draw();
}
/** Follows the search of the boxes. Pages already on screen are kept, because they may be under correction. */
function pollLayout() {
  const layout = S.layout;
  setTimeout(guard(async () => {
    if (S.layout !== layout) return;
    let next;
    try { next = await getJSON(layoutURL()); } catch (e) { if (S.layout === layout) pollLayout(); throw e; }
    if (S.layout !== layout) return;
    const fresh = next.pages.filter((p) => { const old = layout.pages[p.n - 1]; return p.image !== old?.image || old.stale && !active(next); });
    for (const p of fresh) { if (layout.pages[p.n - 1]) editor.forget(p.n); layout.pages[p.n - 1] = p; }
    const {pages, ...rest} = next;
    Object.assign(layout, rest);
    if (active(layout)) pollLayout();
    if (!active(layout)) {
      draw();
      if (lackingHere().length) await loadConf(); // their server may have been too busy to answer
      return;
    }
    progress(); drawMinimap(); drawEditBar();
    if (S.step !== "boxes" || !fresh.length) return;
    for (const p of fresh) drawSheet(p.n);
    drawLegend(); applyZoom();
  }), 800);
}
/** Searches the boxes of the document with the settings on screen. */
async function detect(doc) {
  const o = {dpi: +$("dpi").value, language: $("language").value, layout: $("layout").value, sheet: sheetValue()};
  return postJSON(`/api/documents/${doc.id}/layout`, o);
}
const detectAgain = guard(async () => {
  if (contentOnly()) return readWhole();
  if (S.layout?.pages.some((p) => editor.isEdited(p.n)) && !confirm(t("confirm_detect"))) return;
  await whenReady(S.doc.name, searchAgain, true);
});
async function searchAgain() {
  const chosen = reading();
  await detect(S.doc);
  const docs = await getJSON("/api/documents"), {id} = S.doc;
  localStorage.removeItem(`result:${id}`);
  const doc = docs.find((d) => d.id === id);
  await openDoc(doc); // the results made before stay until the new boxes are confirmed
  setReading(chosen);
  go("boxes");
}
/** Reads the whole pages. Those already read by the same model are not read again. */
const readWhole = () => whenReady(S.doc.name, async () => {
  if (S.layout.status !== "done" && !active(S.layout)) { // stopped before its end
    Object.assign(S.layout, await detect(S.doc));
    pollLayout();
  }
  const run = await postJSON(`/api/documents/${S.doc.id}/runs`, reading());
  for (const r of S.doc.runs) if (active(r)) r.status = "cancelled"; // stopped by the server
  S.doc.runs.push(run);
  await openRun(run.id);
  if (!DOCKED.matches) showPanel(false);
  go("result");
}, true);
/** Changes what is wanted from the document: its pages and boxes are the same, the results are not. What is running goes on, unless a new reading has to start. */
const setMode = guard(async (mode) => {
  let main;
  if (S.doc) {
    await editor.flush();
    await refreshRuns();
    main = mainRun(S.doc, mode);
    if (!active(main) && !main?.composed) main = null;
    if (mode === "content" && !main && S.doc.runs.some(active) && !confirm(t("confirm_new_scan"))) { settings(); return; }
  }
  S.mode = mode;
  if (pending?.own) pending = null;
  localStorage.setItem("mode", mode);
  $("model").value = ""; // each mode starts from the first of its models
  modelOptions(); setReading(savedReading());
  if (!S.doc) { draw(); return; }
  forgetComparison();
  Object.assign(S, {run: null, markdown: [], differences: null});
  if (main) { await openRun(main.id); go("result"); }
  else if (contentOnly()) { S.step = "document"; draw(); await readWhole(); }
  else go("boxes");
});
/** Finds the boxes of the current page again, turned or uncut. */
const redoPage = guard(async (turn, cut) => {
  const p = currentPage();
  if (editor.isEdited(p.n) && !confirm(t("confirm_page", {page: p.n}))) return;
  await editor.flush();
  Object.assign(S.layout, await postJSON(layoutURL(`/pages/${p.n}/detect`), {turn, cut}));
  Object.assign(S, {selected: null, drawing: false});
  p.stale = true; // corrections would be lost
  pollLayout(); draw();
});
const refreshRuns = async () => { const {doc} = S; doc.runs = (await getJSON("/api/documents")).find((d) => d.id === doc.id)?.runs || doc.runs; };
let asked = 0, shown = 0, next = 0;
/** `refresh`: only if the same run is still on screen when the answer arrives. An answer older than the one on screen is dropped. */
async function openRun(id, refresh = false) {
  const turn = ++asked, run = await getJSON(`/api/runs/${id}`), markdown = await getJSON(`/api/runs/${id}/markdown`);
  if (refresh && S.run?.id !== id || S.run?.id === id && turn < shown) return;
  shown = turn;
  if (run.options.mode === "content") for (const p of run.pages) p.blocks = p.figures; // the only boxes of a page read whole
  Object.assign(S, {run, markdown});
  const listed = S.doc.runs.findIndex((r) => r.id === id);
  if (listed >= 0) S.doc.runs[listed] = {...S.doc.runs[listed], ...run, pages: undefined};
  if (active(run)) { clearTimeout(next); next = setTimeout(guard(() => poll(id)), 1200); }
}
async function poll(id) {
  if (S.run?.id !== id) return;
  const shape = () => [S.step, S.run.composed, S.run.status, ...S.run.pages.map((p) => `${p.ready}${!!p.compare}`)].join();
  const before = shape(), old = S.run;
  try { await openRun(id, true); } catch (e) { if (S.run?.id === id) { clearTimeout(next); next = setTimeout(guard(() => poll(id)), 3000); } throw e; }
  if (S.run?.id !== id) return;
  await updateDescriptions(old);
  if (shape() !== before) draw(); else progress();
}
/** Changes what is described in the result on screen. The other versions of the document follow, the text is not read again. */
async function changeDescriptions(send) {
  const old = S.run;
  if (!old) return;
  await send();
  await openRun(old.id, true);
  await refreshRuns();
  await updateDescriptions(old);
  draw(); watch();
}
function need(id) {
  const m = helper(id);
  if (m.ready) return;
  toDownload = {id, value: m.value, text: t(`${id}_missing`, {model: m.name})};
  throw new Error(toDownload.text);
}
let changes = Promise.resolve(); // one after the other, in the order of the clicks
/** The option and its models, as they are in the panel or as given, for the result on screen. */
const describeAll = (wanted = $("descriptions").checked) => {
  const {descriptor, decider} = reading();
  return changes = changes.then(guard(async () => {
    try {
      if (wanted) need("descriptor");
      if (wanted && !contentOnly() && S.run && decider !== S.run.options.decider) need("decider");
      await changeDescriptions(() => putJSON(runURL("/descriptions"), {descriptions: wanted, descriptor, decider}));
      localStorage.setItem(readingKey(), JSON.stringify({...reading(), descriptions: wanted}));
    } finally { if (S.run) { setReading(S.run.options); settings(); } } // after an error, as it was
  }));
};
/** Describes some pictures, whatever the option says, or takes their description off. */
const describePictures = (blocks, wanted) => {
  const ids = blocks.map((b) => b.id);
  if (S.picked.size) select(null);
  return changes = changes.then(guard(async () => {
    if (wanted) need("descriptor");
    await changeDescriptions(() => postJSON(runURL("/pictures"), {ids, describe: wanted}));
  }));
};
/** Follows the runs of the comparison, which stay in the background. */
function watch() {
  if (S.watching || !comparing().length) return;
  S.watching = true;
  setTimeout(guard(async () => {
    S.watching = false;
    const id = S.doc?.id, docs = await getJSON("/api/documents");
    if (S.doc?.id !== id) return watch();
    S.doc.runs = docs.find((d) => d.id === id)?.runs || S.doc.runs;
    progress();
    if (!comparing().length && S.run && !active(S.run)) { // it may have received the descriptions it lacked
      const old = S.run;
      await openRun(S.run.id, true);
      await updateDescriptions(old);
    }
    if (S.step === "compare") drawComparison();
    watch();
  }), 1500);
}
/** A result with the present boxes, made by the chosen model: nothing has to be read again, unless its server refused some boxes. One at work cannot change how it checks the words. */
const upToDate = () => (S.doc?.runs || []).findLast((r) => r.options.mode !== "content" && r.boxes === S.layout?.boxes && r.model === $("model").value && (currentModel().engine !== "ocr" || (r.options.tables || "") === $("tables").value) && (!uses("formula") || [undefined, $("formula").value].includes(r.options.formula)) && (active(r) ? r.options.similarity === $("similarity").value : r.composed && !r.warnings.some((w) => w.key === "model_failed")));
/** Confirms the boxes: reads them with the chosen model, or goes back to the result if it is still valid. */
const confirmBoxes = guard(async () => {
  $("confirm").disabled = true;
  try {
    await editor.flush();
    S.layout.boxes = (await getJSON(layoutURL())).boxes;
    if (!S.layout.pages.some((p) => p.blocks.length)) throw new Error(t("no_boxes"));
    let run = upToDate();
    if (lackingHere().length) await loadConf(); // they may have just disappeared, or their server was too busy to answer
    if (lackingHere().length) return;
    $("confirm").disabled = true;
    const {descriptions, descriptor, decider, similarity} = reading();
    const change = async (send) => { try { Object.assign(run, await send()); S.run = null; } catch (e) { fail(e); } };
    if (run && run.options.similarity !== similarity) await change(() => postJSON(`/api/runs/${run.id}/verify`, {hidden: run.hidden || [], similarity}));
    if (run && (run.undescribed || !sameDescriptions(run.options, {descriptions, descriptor, decider}))) // only the descriptions change. If some had failed, they are asked for once more
      await change(() => putJSON(`/api/runs/${run.id}/descriptions`, {descriptions, descriptor, decider}));
    if (!run) {
      run = await postJSON(`/api/documents/${S.doc.id}/runs`, reading());
      for (const r of S.doc.runs) if (active(r)) r.status = "cancelled"; // stopped by the server
      S.doc.runs.push(run);
      await refreshRuns(); // the other versions take the same descriptions
    }
    localStorage.setItem(`result:${S.doc.id}`, run.id);
    if (S.run?.id !== run.id) { forgetComparison(); S.differences = null; await openRun(run.id); }
  } finally { drawEditBar(); }
  if (!DOCKED.matches) showPanel(false);
  go("result"); watch();
});
/** The file is prepared as soon as the models are there, with the settings on screen. */
const scan = guard(async (files) => {
  if (!files.length || S.uploading) return;
  if (files.length > 1) throw new Error(t("one_file"));
  await whenReady(files[0].name, () => upload(files[0]));
});
async function upload(file) {
  if (!contentOnly() && $("sheet").value === "custom" && !["sheet-width", "sheet-height"].every((id) => $(id).reportValidity())) return;
  const kept = Object.fromEntries(LAYOUT_SETTINGS.map((id) => [id, $(id).value])), {dpi} = S, chosen = reading();
  if (S.doc && !await newScan()) return;
  for (const [id, value] of Object.entries(kept)) $(id).value = value;
  setReading(chosen);
  let doc = null;
  S.uploading = file.name; settings(); // from here on the settings cannot change
  try {
    const body = new FormData();
    body.append("file", file); body.append("sheet", sheetValue());
    doc = await (await request("/api/documents", {method: "POST", body})).json();
    S.dpi = dpi;
    dpiOptions(doc);
    await detect(doc);
    doc.runs = contentOnly() ? [await postJSON(`/api/documents/${doc.id}/runs`, reading())] : []; // the pages are read as soon as they are ready
  } catch (e) {
    if (doc) await request(`/api/documents/${doc.id}`, {method: "DELETE"}).catch(() => {}); // without its pages it could not be opened again
    dpiOptions();
    throw e;
  } finally { S.uploading = ""; settings(); }
  if (!DOCKED.matches) showPanel(false);
  await openDoc(doc);
  S.dpi = dpi; // the file may allow less than what was chosen: the choice stays for the next one
}
/** Back to the start screen. False if the user prefers to let the current work finish. */
async function newScan() {
  const running = new Set([S.run, ...comparing()].filter(active).map((r) => r.id));
  if ((running.size || active(S.layout)) && !confirm(t("confirm_new_scan"))) return false;
  if (active(S.layout)) await postJSON(layoutURL("/cancel"));
  else if (S.layout) await editor.flush();
  for (const id of running) await postJSON(`/api/runs/${id}/cancel`);
  await openDoc(null);
  return true;
}
const removeDoc = guard(async () => {
  if (!confirm(t("confirm_delete", {name: S.doc.name}))) return;
  await request(`/api/documents/${S.doc.id}`, {method: "DELETE"});
  localStorage.removeItem(`result:${S.doc.id}`);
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
  localStorage.setItem(`result:${S.doc.id}`, id);
  forgetComparison(); S.differences = null;
  await openRun(id);
  go("result");
});

/* ---- Steps ---- */
const steps = () => contentOnly() ? ["document", "result"] : ["document", "boxes", "result", "verify", "compare"];
const canOpen = (step) => steps().includes(step) && (step === "document" || (step === "boxes" ? !!S.layout : step === "result" ? !!S.run : !!S.run?.composed));
const isDone = (step) => ({document: !!S.layout, boxes: !!S.run && !outdated(), result: !!S.run?.composed && !outdated(),
  verify: !!S.run?.pages.length && S.run.pages.every((p) => p.compare) && !outdated(), compare: false})[step];
function go(step) {
  if (!canOpen(step)) return;
  // Settings changed in the first step and not used are given up; past the boxes, they tell how the result was made.
  if (S.layout && step !== S.step) showSettings(step !== "document" && step !== "boxes");
  Object.assign(S, {step, selected: null, detail: false, drawing: false}); S.picked.clear();
  draw();
}
function drawSteps() {
  for (const b of $("steps").children) {
    const {step} = b.dataset, current = step === S.step, done = isDone(step);
    b.hidden = !steps().includes(step) || step === "compare" && choices().length < 2; // nothing to compare with
    b.disabled = b.hidden || !canOpen(step);
    b.classList.toggle("done", done);
    b.setAttribute("aria-selected", current);
    b.tabIndex = current ? 0 : -1;
    b.firstElementChild.textContent = done && !current ? "✓" : steps().indexOf(step) + 1;
    b.title = t(b.disabled ? contentOnly() ? "locked_boxes" : `locked_${step}` : contentOnly() && step === "result" ? "step_content_help" : `step_${step}_help`);
  }
}

/* ---- Drawing ---- */
function progress() {
  const others = comparing(), job = active(S.layout) ? S.layout : active(S.run) ? S.run : others.find((r) => r.status === "running") || others[0];
  $("progress").hidden = !job;
  if (!job) return;
  const phase = message(job.phase);
  $("phase").textContent = job === S.layout ? phase : job !== S.run ? t("run_of", {model: job.model_name, phase}) : S.run.composed ? t("composed_while", {phase}) : phase;
  $("bar").value = job.progress;
  $("percent").textContent = `${job.progress}%`;
}
/** Value of the document, always on screen: the average of the pages compared so far. */
function drawFidelity() {
  const values = (S.run?.pages || []).map((p) => p.compare?.fidelity).filter((v) => v != null), mean = values.reduce((a, b) => a + b, 0) / values.length;
  $("fidelity").hidden = !values.length;
  $("fidelity-value").textContent = values.length ? pct(mean) : "";
  $("fidelity").title = t(values.length < S.run?.pages.length ? "fidelity_partial" : "fidelity_help", {pages: values.length, total: S.run?.pages.length});
  $("fidelity").classList.toggle("old", outdated());
}
/** What depends on the page on screen. */
function drawPosition() {
  const total = S.doc?.pages || 1, mine = S.step === "document" || S.step === "boxes" ? null : fidelity(S.page);
  S.page = Math.max(1, Math.min(S.page, total));
  $("page-number").textContent = t("page_of", {page: S.page, pages: total});
  $("page-number").title = t("page_title", {page: S.page, pages: total});
  $("previous").disabled = S.page <= 1; $("next").disabled = S.page >= total;
  $("page-fidelity").textContent = mine == null || total === 1 ? "" : pct(mine);
  drawEditBar();
}
/** The user has scrolled. A selected box is left when its page is no longer on screen: a key would change something unseen. */
function moved() {
  const page = S.selected && pageOf(S.selected);
  if (page && !editor.busy() && !visiblePart(mainPane(), page.n)) { select(null); return; }
  drawView();
  if ($("page-number").textContent !== t("page_of", {page: S.page, pages: S.doc.pages})) drawPosition();
}
function drawEditBar() {
  const ready = S.layout?.status === "done", busy = active(S.layout), p = S.step === "boxes" && currentPage();
  $("editbar").hidden = $("confirm").hidden = S.step !== "boxes";
  if (S.step !== "boxes") return;
  $("add-box").disabled = !p || p.stale; $("add-box").setAttribute("aria-pressed", S.drawing);
  $("pane-original").classList.toggle("drawing", S.drawing);
  $("undo").disabled = !p || !editor.canUndo(); $("redo").disabled = !p || !editor.canRedo();
  $("rotate").disabled = !p || busy; $("whole").disabled = !p || busy;
  $("rotate").title = t("rotate_help", {page: S.page});
  $("whole").hidden = !p || !p.cut && !p.whole;
  $("whole").lastElementChild.textContent = t(p?.whole ? "cut_page" : "whole_page");
  $("whole").title = t(p?.whole ? "cut_page_help" : "whole_page_help", {page: S.page});
  const valid = ready && upToDate(), absent = lackingHere();
  $("edit-hint").textContent = t(S.drawing ? "hint_draw" : busy ? "hint_wait" : absent.length ? "hint_download" : "hint_edit");
  $("confirm").textContent = t(valid ? "go_result" : "confirm");
  $("confirm").disabled = !ready || !!absent.length;
  $("confirm").title = !ready ? t("confirm_wait") : absent.length ? t("confirm_download", {models: absent.map((m) => m.name).join(", ")}) : valid ? "" : t("confirm_help", {model: currentModel().name});
}
function draw() {
  const {step} = S, inResult = step === "result", total = S.doc?.pages || 1;
  document.body.dataset.view = step === "document" ? "start" : "document";
  document.body.dataset.step = step;
  for (const id of ["document-menu", "new-scan", "file-info"]) $(id).hidden = !S.doc;
  $("bottombar").hidden = $("tools").hidden = step === "document";
  $("to-faithful").hidden = !contentOnly() || !inResult;
  $("pane-formatted").classList.toggle("content", contentOnly());
  settings(); drawSteps(); progress(); notices(); drawFidelity();
  if (S.doc) {
    const r = S.doc.resolution, size = t("file_info", {name: S.doc.name, size: num(S.doc.size / 1048576, 2), pages: total === 1 ? t("page_one") : t("page_many", {count: total})});
    $("file-info").textContent = r?.dpi ? `${size}, ${t(r.estimated ? "resolution_guess" : "resolution", {dpi: r.dpi, sheet: sheetName(S.layout?.options.sheet)})}` : size;
  }
  const m = step === "document" || step === "boxes" ? null : S.run?.metrics;
  $("metrics-box").hidden = !m?.total_s;
  if (m?.total_s) $("metrics").replaceChildren(...metricRows([S.run]).flatMap(([name, title, [value]]) => [el("dt", {title}, name), el("dd", {title}, value)]));
  $("metrics-of").textContent = S.run ? t("result_name", {model: S.run.model_name, dpi: S.run.options.dpi, date: dateTime(S.run.created)}) : "";

  drawPosition();
  $("download").hidden = !S.run || !["result", "verify"].includes(step);
  $("download").disabled = !S.run?.composed; $("download").title = t(S.run?.composed ? "download" : "download_wait");

  drawMinimap();
  const side = S.side && roomy() && S.view !== "original";
  $("views").hidden = !inResult; $("side").hidden = !inResult || S.view === "original"; $("side").setAttribute("aria-pressed", S.side);
  for (const b of $("views").children) b.setAttribute("aria-pressed", b.dataset.view === S.view);
  $("panes").classList.toggle("split", inResult && side);
  $("pane-start").hidden = step !== "document";
  $("pane-original").hidden = !(step === "boxes" || inResult && (side || S.view === "original"));
  $("pane-markdown").hidden = !(inResult && S.view === "markdown");
  $("pane-formatted").hidden = !(inResult && S.view === "formatted");
  $("pane-verify").hidden = step !== "verify"; $("pane-compare").hidden = step !== "compare";
  $("zoom-group").hidden = !(step === "boxes" || inResult);
  if (!$("pane-original").hidden) drawOriginal(); else { $("legend").hidden = true; $("detail").hidden = true; }
  if (inResult) { if (S.view === "markdown") drawMarkdown(); if (S.view === "formatted") drawFormatted(); drawDetail(); }
  if (step === "verify") drawVerification({guard, recheck, fix, toggleGroup: (g) => { toggleGroup(g); draw(); }, redraw: draw});
  if (step === "compare") drawComparison();
  applyZoom();
}
/** Side by side needs room for two pages. */
const roomy = () => $("stage").clientWidth - $("rail").offsetWidth >= 700;
const recheck = guard(async (hidden) => { await postJSON(runURL("/verify"), {hidden}); await openRun(S.run.id); draw(); });
/** Checks the words of the result on screen in another way: only the verification is done again. */
const checkWords = guard(async () => {
  try {
    need("similarity");
    await postJSON(runURL("/verify"), {hidden: S.run.hidden || [], similarity: $("similarity").value});
    localStorage.setItem(readingKey(), JSON.stringify(reading()));
    await openRun(S.run.id);
    draw();
  } finally { setReading(S.run.options); settings(); } // after an error, as it was
});
/** From a piece reported by the verification of page n to its box, or to a new one in its place. */
function fix(n, piece) {
  const page = S.layout.pages[n - 1], same = page && page.image === S.run.pages[n - 1].image;
  S.page = n;
  go("boxes");
  toPage(n);
  if (!same || !piece?.bbox) return; // the page was turned or cut again meanwhile, or there is no box to look for
  const near = (b) => Math.abs(b.bbox[0] - piece.bbox[0]) + Math.abs(b.bbox[1] - piece.bbox[1]) + Math.abs(b.bbox[2] - piece.bbox[2]) + Math.abs(b.bbox[3] - piece.bbox[3]);
  const known = page.blocks.find((b) => near(b) < (piece.block ? 6 : 30));
  if (known) select(known.id); else if (!piece.block) editor.addBox(page, piece.bbox);
  slotOf($("pane-original"), n).querySelector(".selected")?.scrollIntoView({block: "center"});
}
/** Groups with at least one box in the document, with how many. */
function drawnGroups() {
  const types = pages().flatMap((p) => [...p.blocks.map((b) => b.type), ...p.columns.map(() => "column")]);
  return S.conf.groups.map((g) => [g, types.filter((k) => g.types.includes(k)).length]).filter(([, n]) => n);
}
function toggleGroup(g) {
  const show = groupHidden(g);
  for (const k of g.types) show ? S.hidden.delete(k) : S.hidden.add(k);
  shownTypes();
}
/** Other kinds of boxes are shown, here and in the column of the pages. */
const shownTypes = () => { if (!$("pane-original").hidden) drawOriginal(); drawMinimap(); };
const hideGroups = (groups) => { for (const g of groups) for (const k of g.types) S.hidden.add(k); shownTypes(); };
const showAll = () => { S.hidden.clear(); shownTypes(); };
const hideAll = () => hideGroups(S.conf.groups);
const boxItems = () => [...drawnGroups().map(([g, n]) => ({label: `${groupName(g)} (${n})`, icon: swatch(g), checked: !groupHidden(g), keep: true, run: () => toggleGroup(g)})),
  "-", {label: t("show_all"), keep: true, run: showAll}, {label: t("hide_all"), keep: true, run: hideAll}];

/** The pages with their boxes: those under correction in the second step, those of the result in the third. */
function drawOriginal() {
  fillSlots($("pane-original"), (n) => el("div", {className: "sheet"},
    el("img", {alt: `${t("original_alt")} ${n}`, loading: "lazy", draggable: false}), editor.shape("svg", {class: "boxes"})));
  for (let n = 1; n <= S.doc.pages; n++) drawSheet(n);
  drawLegend(); drawDetail();
}
function drawSheet(n) {
  if (editor.busy(n)) return; // it is drawn again at the end of the drag
  const [img, layer] = slotOf($("pane-original"), n).children, p = pages()[n - 1];
  const src = !p ? previewURL(n) : S.step === "boxes" ? layoutURL(`/pages/${n}.png?v=${p.image}`) : runURL(`/pages/${n}.png`);
  if (img.getAttribute("src") !== src) img.src = src;
  editor.drawBoxes(layer, p, (id, e) => choose(id, e, S.step === "result" && S.view === "original"));
  if (layer.querySelector(".selected")) marked = n;
  editor.placeTools();
}
let marked = 0; // page where the selected box is drawn
/** Draws the pages where the selection was and is now. */
const drawSelection = () => { for (const n of new Set([marked, pageOf(S.selected)?.n])) if (n && n <= S.doc.pages) drawSheet(n); };
function drawLegend() {
  $("legend").hidden = !pages().length || !drawnGroups().length;
  $("legend").replaceChildren(...drawnGroups().map(([g, n]) =>
    el("button", {ariaPressed: !groupHidden(g), title: t("legend_help"), onclick: () => toggleGroup(g)}, swatch(g), `${groupName(g)} ${n}`)));
}
/** Selects a block in every view. `detail` also opens its card. */
function select(id, detail = S.detail) {
  S.selected = id; S.detail = detail; S.picked.clear();
  if (!$("pane-original").hidden) drawSelection();
  mark(); drawDetail(); drawEditBar(); applyZoom();
  if (!id || S.step === "boxes") return;
  for (const pane of ["pane-original", "pane-formatted"]) {
    if (!$(pane).hidden) $(pane).querySelector(`[data-id="${id}"]`)?.scrollIntoView({block: "nearest", inline: "nearest"});
  }
}
const mark = () => document.querySelectorAll("#pane-formatted [data-id],#pane-original .boxes:not(.editing) [data-id]").forEach((e) => e.classList.toggle("selected", isSelected(e.dataset.id)));
/** A picture joins those chosen together, or leaves them. The one selected before comes along. */
function pick(id) {
  if (!S.picked.size && S.selected !== id && boxOf(S.selected)?.picture) S.picked.add(S.selected);
  S.picked.delete(id) || S.picked.add(id);
  S.selected = null;
  mark(); drawDetail(); applyZoom();
}
/** A click selects a box. With Ctrl, ⌘ or Shift, a picture is chosen together with others. */
const choose = (id, e, detail) => (e.ctrlKey || e.metaKey || e.shiftKey) && S.step === "result" && boxOf(id)?.picture ? pick(id) : select(id, detail);
function drawDetail() {
  const p = pageOf(S.selected), b = p?.blocks.find((x) => x.id === S.selected), box = $("detail");
  box.hidden = !b || !S.detail || S.step !== "result";
  if (box.hidden) return;
  const list = el("dl"), row = (k, v) => v && list.append(el("dt", {}, t(k)), el("dd", {}, v));
  row("raw_class", b.raw === "manual" ? t("by_hand") : b.raw); row("confidence", b.score == null ? "" : pct(b.score));
  row("ocr_time", b.reused ? t("reused") : b.secs ? seconds(b.secs) : "");
  row("note", (b.notes || []).map(message).join(". ")); row("description", b.desc_note && message(b.desc_note));
  const caption = p.blocks.find((x) => x.id === b.caption);
  row("caption", caption && (b.caption_conf ? t("caption_confidence", {text: caption.text, value: pct(b.caption_conf)}) : caption.text));
  box.replaceChildren(el("header", {}, el("h3", {}, typeName(b.type)), el("button", {className: "icon flat", title: t("close"), ariaLabel: t("close"), onclick: () => { S.detail = false; drawDetail(); applyZoom(); }}, "×")), list);
  if (b.text) box.append(b.type === "formula" ? math(b.text, true) : el("p", {style: "white-space:pre-wrap"}, b.text));
  if (b.table) box.append(el("table", {}, ...b.table.map((r) => el("tr", {}, ...r.map((c) => el(c.head ? "th" : "td", {colSpan: c.cs, rowSpan: c.rs}, c.text))))));
  if (b.description) box.append(el("p", {}, el("b", {}, `${t("description")}. `), b.description));
}
function drawMarkdown() {
  const pane = $("pane-markdown");
  fillSlots(pane, () => el("section"));
  slots(pane).forEach((e, i) => {
    const text = S.run.composed || S.run.pages[i]?.ready ? `${i ? "---\n\n" : ""}${S.markdown[i]}\n` : t(seen(S.run, i + 1) ? "page_wait" : "page_next");
    if (e.textContent !== text) e.textContent = text;
  });
}
/** Shows the descriptions that have arrived or were taken off, without redrawing the rest. */
async function updateDescriptions(old) {
  if (S.step !== "result" || S.run?.id !== old.id) return;
  drawDetail();
  if (S.view === "markdown") { drawMarkdown(); restorePlace(); }
  if (S.view !== "formatted") return;
  const {run} = S;
  for (const p of run.pages) {
    const was = pageKey(old, p.n), key = pageKey(run, p.n), box = slotOf($("pane-formatted"), p.n), before = old.pages[p.n - 1]?.blocks || [];
    if (was === key) continue;
    if (box?.dataset.shown !== was || contentOnly() || !old.pages[p.n - 1]?.ready) { if (near.has(box)) fillFormatted(box); continue; }
    const changed = p.blocks.filter((b, i) => b.description !== before[i]?.description || b.desc_pending !== before[i]?.desc_pending);
    const fresh = el("template");
    fresh.innerHTML = await (await request(`/api/runs/${run.id}/pages/${p.n}.html`)).text();
    if (S.run?.id !== run.id || S.step !== "result") return;
    for (const b of changed) {
      const place = box.querySelector(`[data-id="${b.id}"]`), next = fresh.content.querySelector(`[data-id="${b.id}"] > .description`);
      place?.querySelector(":scope > .description")?.remove();
      if (place && next) place.append(next);
    }
    box.dataset.shown = key;
    settle(box);
    restorePlace();
  }
}
/** How far a page still to be completed has been read, if it is at work. */
const seen = (run, n) => active(run) && !run.pages[n - 1]?.ready && run.pages[n - 1]?.seen;
/* Rebuilt pages are filled when they are about to come on screen. */
/** What a rebuilt page depends on: when it changes, the page on screen is out of date. */
const pageKey = (run, n) => { const p = run.pages[n - 1]; return [run.id, p?.ready || seen(run, n) || `${run.composed}${active(run)}`, digest((p?.blocks || []).map((b) => b.description || !!b.desc_pending).join("\n"))].join(); };
const digest = (s) => [...s].reduce((h, c) => Math.imul(h, 31) + c.codePointAt(0) | 0, 7);
const near = new Set();
const sight = new IntersectionObserver((list) => {
  for (const {target, isIntersecting} of list) { near[isIntersecting ? "add" : "delete"](target); if (isIntersecting) fillFormatted(target); }
}, {root: $("pane-formatted"), rootMargin: "100% 0px"});
function drawFormatted() {
  const pane = $("pane-formatted"), before = slots(pane);
  fillSlots(pane, () => el("article", {className: "sheet page", onclick: (e) => { const block = e.target.closest("[data-id]"); if (block) choose(block.dataset.id, e); }}));
  if (slots(pane)[0] !== before[0]) { sight.disconnect(); near.clear(); slots(pane).forEach((e) => sight.observe(e)); }
  near.forEach(fillFormatted);
}
const fillFormatted = guard(async (box) => {
  const n = +box.dataset.page, key = S.run && pageKey(S.run, n);
  if (S.step !== "result" || S.view !== "formatted" || box.dataset.shown === key || box.dataset.wanted === key) return;
  if (!S.run.pages[n - 1]?.ready && !seen(S.run, n)) { box.replaceChildren(el("p", {className: "empty"}, t(active(S.run) ? "page_next" : contentOnly() ? "run_first_content" : "run_first"))); box.dataset.shown = key; return; }
  box.dataset.wanted = key;
  try {
    if (!await fillPage(box, S.run, n, () => box.dataset.wanted === key && S.step === "result" && S.view === "formatted" && S.run?.id === key.split(",")[0])) return;
  } finally { if (box.dataset.wanted === key) box.dataset.wanted = ""; }
  box.dataset.shown = key;
  mark(); restorePlace(); // what was filled can be taller than the room left for it
}, true);

/* ---- Zoom ---- */
const MM = 96 / 25.4;
/** Size of a page on paper, in px at 100%. Pages still to be prepared are taken as large as the others. */
function paper(p) {
  p ||= pages().find(Boolean);
  if (p) return [p.w / p.dpi * 96, p.h / p.dpi * 96];
  const {sheet = ""} = S.layout?.options || {}, [w, h] = S.conf.sheets[sheet] || sheet.split("x").map(Number);
  return [w * MM || 794, h * MM || 1123];
}
/** The same scale for all the pages, 1 being the size on paper. "auto" shows a whole page if it stays readable, otherwise it fits the width. */
function scaleOf(pane, zoom, sizes) {
  if (typeof zoom === "number") return zoom / 100;
  const style = getComputedStyle(pane), width = pane.clientWidth - 2 * parseFloat(style.paddingLeft), height = pane.clientHeight - 2 * parseFloat(style.paddingTop);
  const widest = Math.max(...sizes.map(([w]) => w)), narrowest = Math.min(...sizes.map(([w]) => w)), whole = Math.min(...sizes.map(([w, h]) => Math.min(width / w, height / h)));
  if (zoom === "width") return width / widest;
  return zoom === "page" || whole * narrowest >= 640 ? whole : Math.min(width / widest, 1000 / narrowest);
}
function applyZoom() {
  if (!S.doc || S.step === "document") return;
  const sizes = Array.from({length: S.doc.pages}, (_, i) => paper(pages()[i]));
  let shown = null;
  for (const name of ["pane-original", "pane-formatted"]) {
    const pane = $(name);
    if (pane.hidden) continue;
    const k = scaleOf(pane, S.zoom, sizes);
    let resized = false;
    slots(pane).forEach((e, i) => {
      const [w, h] = sizes[i].map((v) => `${Math.round(v * k * 10) / 10}px`);
      if (e.style.width === w && e.style.minHeight === h) return;
      Object.assign(e.style, {width: w, minHeight: h});
      resized = true;
      if (name === "pane-formatted" && e.dataset.shown) settle(e);
    });
    if (resized && name === "pane-original") { drawSelection(); editor.placeTools(); } // the handles keep their size
    shown ??= k;
  }
  if (shown) S.percent = Math.round(shown * 100);
  $("zoom").textContent = `${S.percent || 100}%`;
  restorePlace();
}
/** What is in the middle, or under the pointer, stays there. Fitting the window starts from the top of the page. */
const setZoom = (z, at) => {
  S.zoom = z;
  if (typeof z === "number" && mainPane()) around(applyZoom, at?.pane, at); else { applyZoom(); toPage(S.page); }
};
const zoomBy = (step) => setZoom(step > 0 ? ZOOMS.find((z) => z > S.percent + 1) || ZOOMS.at(-1) : ZOOMS.findLast((z) => z < S.percent - 1) || ZOOMS[0]);
const zoomItems = () => [["auto", "zoom_auto"], ["width", "zoom_width"], ["page", "zoom_page"]].map(([z, key]) => ({label: t(key), checked: S.zoom === z, run: () => setZoom(z)}))
  .concat("-", ZOOMS.map((z) => ({label: `${z}%`, checked: S.zoom === z, run: () => setZoom(z)})));

/* ---- Menus ---- */
const documentItems = () => [!$("mode").hidden && {label: t(contentOnly() ? "to_faithful" : "to_content"), run: () => setMode(contentOnly() ? "faithful" : "content")}, {label: t("delete_document"), run: removeDoc}];
const downloadItems = () => [...contentOnly() ? [] : [["docx", "DOCX"], ["doc", "DOC"], ["pdf", "PDF"]], ["markdown", "Markdown"]].map(([f, label]) => ({label, run: () => downloadAs(f)}))
  .concat("-", {label: t("copy_markdown"), run: guard(() => copy(`${S.markdown.join("\n\n---\n\n")}\n`))});
/** Pages with their value: on narrow windows it takes the place of the column with the thumbnails. */
const pageList = () => Array.from({length: S.doc.pages}, (_, i) => {
  const v = S.step === "boxes" ? null : fidelity(i + 1), label = t("page_name", {page: i + 1});
  return {label: v == null ? label : `${label}, ${pct(v)}`, checked: i + 1 === S.page, run: () => goPage(i + 1)};
});
const VIEWS = ["formatted", "markdown", "original"];
const setView = (view) => { S.view = view; S.detail = false; draw(); };
/** What does not fit in a narrow toolbar. */
const moreItems = () => [
  ...(S.step === "result" ? [...VIEWS.map((v) => ({label: t(`view_${v}`), checked: S.view === v, run: () => setView(v)})), "-",
    {label: t("side"), checked: S.side, disabled: S.view === "original", run: () => { S.side = !S.side; draw(); }}] : []),
  !$("pane-original").hidden && !contentOnly() && {label: `${t("boxes")}…`, run: () => openMenu($("more"), boxItems)},
  ["boxes", "result"].includes(S.step) && {label: `${t("zoom")}: ${S.percent}%…`, run: () => openMenu($("more"), zoomItems)}];
const tableText = (table) => table.map((r) => r.map((c) => c.text.replace(/\s+/g, " ")).join("\t")).join("\n");
const PICK = /Mac|iP(hone|ad)/.test(navigator.platform) ? "⌘" : "Ctrl";
/** Commands for the descriptions of a picture, or of all those chosen together with it. */
function pictureItems(b) {
  const chosen = S.picked.has(b.id), many = chosen && S.picked.size > 1, list = many ? [...S.picked].map(boxOf).filter(Boolean) : [b];
  const described = list.filter((x) => x.description || x.desc_pending), others = list.filter((x) => !described.includes(x)), name = (key, {length}) => t(many ? `${key}_many` : key, {count: length});
  return [others.length > 0 && {label: name("describe", others), run: () => describePictures(others, true)},
    described.length > 0 && {label: name("undescribe", described), run: () => describePictures(described, false)},
    {label: t(chosen ? "pick_out" : "pick", {key: PICK}), run: () => pick(b.id)},
    many && {label: t("pick_none"), run: () => select(null)}];
}
function blockItems(b) {
  if (S.picked.size > 1 && S.picked.has(b.id)) return [t("picked", {count: S.picked.size}), ...pictureItems(b)];
  const text = b.table ? tableText(b.table) : b.text, name = typeName(b.type), goTo = (view) => { setView(view); select(b.id); };
  const group = groupOf(b.type), others = S.conf.groups.filter((g) => g !== group);
  const show = [{label: t("only_group", {group: groupName(group)}), run: () => { S.hidden.clear(); hideGroups(others); }},
    {label: t("hide_group", {group: groupName(group)}), run: () => hideGroups([group])},
    S.hidden.size > 0 && {label: t("show_all"), run: showAll}];
  if (S.step === "boxes") return [{label: t("change_type", {type: name}), run: () => openMenu(S.menuAt, editor.typeItems)}, {label: t("delete_box"), run: editor.removeBox}, "-", ...show];
  return [name,
    ...b.picture && S.step === "result" ? [...pictureItems(b), "-"] : [],
    text && {label: t("copy_text"), run: guard(() => copy(text))},
    b.description && {label: t("copy_description"), run: guard(() => copy(b.description))},
    {label: t("save_crop"), run: guard(async () => save(await (await request(runURL(`/crops/${b.id}.png`))).blob(), `${b.id}.png`))},
    {label: t("details"), run: () => select(b.id, true)},
    !contentOnly() && {label: t("fix_box"), run: () => fix(pageOf(b.id).n, {block: b.id, bbox: b.bbox})},
    $("pane-original").hidden && {label: t("go_original"), run: () => goTo("original")},
    $("pane-formatted").hidden && {label: t("go_formatted"), run: () => goTo("formatted")},
    "-", ...show];
}
const pageItems = () => [
  {label: t("previous"), disabled: $("previous").disabled, run: () => turn(-1)}, {label: t("next"), disabled: $("next").disabled, run: () => turn(1)}, "-",
  ...(S.step === "boxes" ? [{label: t("add_box"), disabled: $("add-box").disabled, run: () => editor.setDrawing(true)}, {label: t("rotate"), disabled: $("rotate").disabled, run: rotate}, "-"] : []),
  ...zoomItems().slice(0, 3), "-",
  besideResult() && {label: t("descriptions"), checked: S.run.options.descriptions, run: () => describeAll(!S.run.options.descriptions)},
  currentPage() && !contentOnly() && {label: `${t("boxes")}…`, run: () => openMenu(S.menuAt, boxItems)},
  !$("download").hidden && {label: `${t("download")}…`, disabled: $("download").disabled, run: () => openMenu(S.menuAt, downloadItems)}];
function contextMenu(e) {
  if (!S.doc || e.shiftKey || !getSelection().isCollapsed) return; // with selected text the browser menu is more useful
  const id = e.target.closest("[data-id]")?.dataset.id || e.target.dataset.handle && S.selected, b = pageOf(id)?.blocks.find((x) => x.id === id);
  const n = e.target.closest("[data-page]")?.dataset.page;
  if (n) usePage(+n);
  e.preventDefault();
  S.menuAt = {x: e.clientX, y: e.clientY};
  if (b && !S.picked.size) select(b.id); // otherwise it can be added to the chosen ones
  openMenu(S.menuAt, () => b ? blockItems(b) : pageItems());
}

/* ---- Events ---- */
const goPage = (n) => { S.drawing = false; toPage(Math.max(1, Math.min(S.doc.pages, n))); drawPosition(); };
const turn = (step) => goPage(S.page + step);
const rotate = () => { const p = currentPage(); redoPage((p.turn + 1) % 4, !p.whole); };
let depth = 0;
const dragging = (on) => { depth = on ? depth : 0; $("drop").hidden = !on; };
const withFiles = (e) => [...e.dataTransfer?.types || []].includes("Files");
addEventListener("dragenter", (e) => { if (!withFiles(e)) return; e.preventDefault(); depth++; dragging(true); });
addEventListener("dragleave", () => { if (--depth <= 0) dragging(false); });
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => { e.preventDefault(); dragging(false); scan([...e.dataTransfer.files]); });
addEventListener("keydown", (e) => {
  if (e.target.closest("input,select,textarea") && e.key !== "Escape" || e.target.closest("[role=tablist]") && e.key.startsWith("Arrow")) return;
  if (editor.key(e)) { e.preventDefault(); return; }
  if (e.key === "Escape") { if (S.picked.size) select(null); else if (S.detail) { S.detail = false; drawDetail(); applyZoom(); } else if (!DOCKED.matches) setPanel(false); }
  if (!S.doc || S.step === "document" || e.ctrlKey || e.metaKey || e.altKey) return;
  const pane = mainPane(), by = (y) => () => pane.scrollBy({top: y, behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth"});
  const action = {ArrowLeft: () => turn(-1), ArrowRight: () => turn(1), ArrowUp: by(-60), ArrowDown: by(60),
    PageUp: by(-0.9 * pane.clientHeight), PageDown: by(0.9 * pane.clientHeight), Home: () => goPage(1), End: () => { pane.scrollTop = pane.scrollHeight; }, "+": () => zoomBy(1), "-": () => zoomBy(-1), 0: () => setZoom("auto")}[e.key];
  if (action) { e.preventDefault(); action(); }
});
// The arrows change step only until the document is touched.
addEventListener("pointerdown", (e) => { const {activeElement: a} = document; if ($("steps").contains(a) && !$("steps").contains(e.target)) a.blur(); }, true);
$("panes").addEventListener("wheel", (e) => {
  if (!(e.ctrlKey || e.metaKey) || $("zoom-group").hidden) return;
  e.preventDefault();
  setZoom(Math.max(25, Math.min(400, Math.round(S.percent * (e.deltaY < 0 ? 1.1 : 0.9)))), {x: e.clientX, y: e.clientY, pane: e.target.closest(".pane")});
}, {passive: false});
$("file").addEventListener("change", (e) => { scan([...e.target.files]).then(() => { e.target.value = ""; }); });
$("detect").addEventListener("click", detectAgain);
$("new-scan").addEventListener("click", guard(newScan));
$("needed-go").addEventListener("click", guard(async () => {
  if (pending && !lacking().length) return resume();
  if (pending) pending.go = true;
  await fetchModels(lacking());
}));
for (const id of ["sheet", "layout"]) $(id).addEventListener("change", settings);
for (const id of READING_SETTINGS) $(id).addEventListener("change", () => {
  toDownload = null;
  settings();
  if (besideResult()) { id === "similarity" ? checkWords() : describeAll(); return; }
  localStorage.setItem(readingKey(), JSON.stringify(reading()));
});
$("mode").addEventListener("change", (e) => setMode(e.target.value));
$("to-faithful").addEventListener("click", () => setMode("faithful"));
$("dpi").addEventListener("change", (e) => { S.dpi = +e.target.value; });
$("cancel").addEventListener("click", guard(async () => {
  if (active(S.layout)) await postJSON(layoutURL("/cancel"));
  else if (active(S.run)) await postJSON(runURL("/cancel"));
  else await stopComparison();
}));
$("panel-toggle").addEventListener("click", () => setPanel(!panelOpen()));
for (const id of ["backdrop", "panel-close"]) $(id).addEventListener("click", () => setPanel(false));
$("previous").addEventListener("click", () => turn(-1)); $("next").addEventListener("click", () => turn(1));
$("zoom-in").addEventListener("click", () => zoomBy(1)); $("zoom-out").addEventListener("click", () => zoomBy(-1));
$("side").addEventListener("click", () => { S.side = !S.side; draw(); });
$("views").addEventListener("click", (e) => { if (e.target.dataset.view) setView(e.target.dataset.view); });
$("fidelity").addEventListener("click", () => go("verify"));
$("steps").addEventListener("click", (e) => { const b = e.target.closest("[data-step]"); if (b) go(b.dataset.step); });
$("steps").addEventListener("keydown", (e) => {
  const by = {ArrowLeft: -1, ArrowRight: 1}[e.key], list = [...$("steps").children].filter((b) => !b.disabled);
  if (by) { const next = list.at((list.findIndex((b) => b.dataset.step === S.step) + by) % list.length); go(next.dataset.step); next.focus(); }
});
$("rotate").addEventListener("click", rotate);
$("whole").addEventListener("click", () => { const p = currentPage(); redoPage(p.turn, !!p.whole); });
$("confirm").addEventListener("click", confirmBoxes);
menuButton($("document-menu"), documentItems); menuButton($("download"), downloadItems);
menuButton($("zoom"), zoomItems); menuButton($("more"), moreItems); menuButton($("page-number"), pageList);
for (const id of ["pane-original", "pane-formatted"]) $(id).addEventListener("contextmenu", contextMenu);
setupStack(moved); setupMinimap();
let wide = null;
new ResizeObserver(() => {
  if (!S.conf) return;
  if (wide !== roomy()) { wide = roomy(); draw(); } else applyZoom();
}).observe($("panes"));
for (const size of [DOCKED, WIDE]) size.addEventListener("change", placePanel);
// Back from starting a server, or from downloading a model by hand: it is there without reloading the page.
addEventListener("focus", guard(async () => { if (S.conf && everyModel().some((m) => !m.ready)) await loadConf(); }, true));

/** Page n was corrected; without it, only the state of the tools has changed. */
function corrected(n) {
  if (S.step === "boxes") { drawSelection(); if (n) drawSheet(n); drawLegend(); }
  if (n) drawThumb(n);
  drawEditBar(); drawSteps(); drawFidelity();
}
const show = (n) => { if (!visiblePart(mainPane(), n)) toPage(n); else usePage(n); };
editor.setupEditor({changed: corrected, reshaped: drawThumb, show, select, failed: fail});
setupComparison({guard, pullRow, lacking: (m) => parts(m, S.run?.options).map(([, x]) => x).filter((x, i) => !x.ready && (!i || x.up)), // its silent server is named once
  use: useResult, watch, progress, differences: (map) => { S.differences = map; drawMinimap(); }});
S.mode = localStorage.getItem("mode") === "content" ? "content" : "faithful";
placePanel();
guard(async () => { await loadConf(); await restore(); })();
