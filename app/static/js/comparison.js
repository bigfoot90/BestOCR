/* Last step: the same boxes read by other models. Only the recognition of the text changes, so words can be compared one by one. */
import {message, num, t} from "./i18n.js";
import {compare, excerpt, findDifferences, highlight, versionsKey} from "./differences.js";
import {shape} from "./editor.js";
import {metricRows} from "./metrics.js";
import {frames} from "./minimap.js";
import {fillPage} from "./pages.js";
import {restore} from "./stack.js";
import {S, active, outdated, sameDescriptions, typeName} from "./state.js";
import {$, el, postJSON} from "./ui.js";

let app = null, shown = "";
/** actions: {guard, pullRow(model), use(run id), watch(), progress(), differences(map)} */
export const setupComparison = (actions) => { app = actions; };
export const forgetComparison = () => { S.compared = null; shown = ""; };

export const comparing = () => (S.doc?.runs || []).filter((r) => r.options.comparison && r.id !== S.run?.id && active(r));
/** Latest result of a model with the same boxes and descriptions as the one on screen. */
function resultOf(model) {
  const runs = S.doc.runs.filter((r) => r.model === model && r.boxes === S.run.boxes && sameDescriptions(r.options, S.run.options));
  return runs.find((r) => r.id === S.run.id) || runs.findLast(active) || runs.findLast((r) => r.composed) || runs.at(-1);
}
const read = async (model, {descriptions, descriptor}) => S.doc.runs.push(await postJSON(`/api/documents/${S.doc.id}/runs`, {model, descriptions, descriptor, comparison: true}));
/** Descriptions switched on or off, or written by another model, after a comparison: the other versions follow. The text of the same boxes is not read again. */
export async function alignComparison(run) {
  const done = S.doc.runs.filter((r) => r.boxes === run.boxes && r.composed);
  for (const {id, ready} of S.conf.models) {
    const mine = done.filter((r) => r.model === id);
    if (ready && id !== run.model && mine.length && !mine.some((r) => sameDescriptions(r.options, run.options))) await read(id, run.options);
  }
  app.watch();
}
const toRead = (m) => { const r = resultOf(m.id); return m.ready && !active(r) && !r?.composed; };
const start = async () => {
  for (const m of S.conf.models.filter((x) => S.compared.has(x.id) && toRead(x))) await read(m.id, S.run.options);
  app.progress(); drawComparison(); app.watch();
};
export const stopComparison = async () => { for (const r of comparing()) await postJSON(`/api/runs/${r.id}/cancel`); };
function state(m) {
  const r = resultOf(m.id);
  if (r?.id === S.run.id) return t("compare_current");
  if (r?.composed) return t("compare_ready");
  if (r?.status === "queued") return t("compare_queued");
  if (r?.status === "running") return t("compare_running", {percent: Math.round(r.progress)});
  if (!m.ready) return t("compare_missing");
  return r?.error ? message(r.error) : t("compare_todo");
}
/** Models to choose from. The one of the result on screen may have been taken off the list since. */
export const choices = () => !S.run || S.conf.models.some((m) => m.id === S.run.model) ? S.conf.models : [{id: S.run.model, name: S.run.model_name, ready: true}, ...S.conf.models];
export function drawComparison() {
  const models = choices();
  S.compared ??= new Set(models.filter((m) => resultOf(m.id)).map((m) => m.id));
  const chosen = models.filter((m) => S.compared.has(m.id)), todo = chosen.filter(toRead);
  const toggle = (m) => { S.compared.has(m.id) ? S.compared.delete(m.id) : S.compared.add(m.id); drawComparison(); };
  const focus = document.activeElement?.dataset?.model;
  $("compare-models").replaceChildren(el("b", {}, t("compare_choose")), ...models.map((m) => {
    const box = el("input", {type: "checkbox", checked: S.compared.has(m.id), disabled: m.id === S.run.model || !m.ready && !resultOf(m.id)?.composed, onchange: () => toggle(m)});
    box.dataset.model = m.id;
    const label = el("label", {className: "check"}, box, el("span", {}, m.name, " ", el("small", {}, state(m))));
    return m.ready ? label : el("span", {className: "check"}, label, ...app.pullRow(m));
  }), el("button", {className: "primary", hidden: !todo.length, disabled: outdated(), title: outdated() ? t("outdated") : "", onclick: app.guard(start)}, todo.length === 1 ? t("compare_start_one", {model: todo[0].name}) : t("compare_start_many", {count: todo.length})),
  el("p", {}, t("compare_same_boxes")));
  if (focus) document.querySelector(`[data-model="${focus}"]`)?.focus();

  const runs = chosen.map((m) => resultOf(m.id)).filter((r) => r?.composed);
  $("compare-metrics").replaceChildren(...(runs.length > 1 ? [el("h3", {}, t("metrics")), el("table", {},
    el("tr", {}, el("th", {}, t("metric")), ...runs.map((r) => el("th", {scope: "col"}, r.model_name))),
    ...metricRows(runs, true).map(([name, title, values]) => el("tr", {title}, el("th", {scope: "row"}, name), ...values.map((v) => el("td", {}, v))))),
    el("p", {}, t("compare_help"))] : []));
  app.guard(() => drawVersions(runs))();
}
/** For every page the original and the versions side by side, then only the boxes they read differently. Drawn again when the runs change. */
async function drawVersions(runs) {
  const key = versionsKey(runs), pages = $("compare-pages"); // the end of a run counts too: its descriptions have arrived
  if (shown === key) return;
  shown = key;
  sight.disconnect();
  $("compare-summary").textContent = t(runs.length > 1 ? "compare_marked" : "compare_one");
  const differences = new Map(); // page -> blocks read differently
  pages.replaceChildren(...S.run.pages.map((p) => {
    const versions = runs.map((r) => ({r, box: el("article", {className: "sheet page", style: `aspect-ratio:${p.w}/${p.h}`})}));
    const section = el("section", {}, el("h3", {}, t("page_name", {page: p.n})), el("div", {className: "versions"},
      el("figure", {}, el("figcaption", {}, t("tab_original")), el("div", {className: "sheet map"}, el("img", {src: `/api/runs/${S.run.id}/pages/${p.n}.png`, alt: t("original_alt"), loading: "lazy", width: p.w, height: p.h}), shape("svg", {class: "issues", viewBox: `0 0 ${p.w} ${p.h}`}))),
      ...versions.map(({r, box}) => el("figure", {}, el("figcaption", {}, r.model_name, r.id === S.run.id ? el("small", {}, t("compare_current"))
        : el("button", {title: t("compare_open_help"), onclick: () => app.use(r.id)}, t("compare_open"))), box))), el("div", {className: "differences"}));
    section.dataset.page = p.n;
    fillers.set(section, () => fillSection(section, p, versions, () => shown === key));
    sight.observe(section);
    return section;
  }));
  restore();
  app.differences(differences);
  if (runs.length < 2) return;
  for (const p of S.run.pages) { // one page at a time in the background
    const ids = await findDifferences(runs, p.n);
    if (shown !== key) return;
    if (ids) differences.set(p.n, ids);
    app.differences(differences);
  }
}
/* Pages are filled when they are about to come on screen. */
const fillers = new WeakMap();
const sight = new IntersectionObserver((list) => {
  for (const {target, isIntersecting} of list) if (isIntersecting) { sight.unobserve(target); app.guard(fillers.get(target))(); }
}, {root: $("pane-compare"), rootMargin: "100% 0px"});
async function fillSection(section, p, versions, current) {
  try { await Promise.all(versions.map(({r, box}) => fillPage(box, r, p.n, current))); } catch (e) { if (current()) sight.observe(section); throw e; }
  if (!current()) return;
  for (const {box} of versions) box.style.aspectRatio = ""; // descriptions may need more room
  if (versions.length > 1) {
    const found = compare(versions.map((v) => v.box)), total = p.blocks.length, kind = (id) => typeName(p.blocks.find((b) => b.id === id)?.type || "text");
    highlight(found);
    section.querySelector(".issues").replaceChildren(...frames(p, found.map(({id}) => p.blocks.find((b) => b.id === id).bbox)));
    for (const {id} of found) for (const {box} of versions) box.querySelector(`.doc-block[data-id="${CSS.escape(id)}"]`)?.classList.add("issue");
    const having = (key) => found.filter(({lists}) => lists.some((l) => l.some((x) => x[key]))).length, different = having("odd"), added = having("added");
    const result = different ? t(different === 1 ? "compare_found_one" : "compare_found_many", {page: p.n, count: num(different, 0), total: num(total, 0)}) : t("compare_equal", {page: p.n});
    section.firstElementChild.textContent = added ? t(added === 1 ? "compare_added_one" : "compare_added_many", {result, count: num(added, 0)}) : result;
    if (found.length) section.querySelector(".differences").replaceChildren(el("table", {}, el("tr", {}, el("th", {scope: "col"}, t("tab_original")), ...versions.map(({r}) => el("th", {scope: "col"}, r.model_name))),
      ...found.map(({id, lists}) => el("tr", {}, el("td", {}, el("small", {}, kind(id)), el("img", {src: `/api/runs/${S.run.id}/crops/${id}.png`, alt: kind(id), loading: "lazy"})),
        ...lists.map((words) => el("td", {}, ...(words.length ? excerpt(words) : [el("i", {}, t("compare_nothing"))])))))));
  }
  restore();
}
