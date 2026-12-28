/* Fourth step: what is missing or in excess in the rebuilt page, compared with the original. */
import {num, pct, t} from "./i18n.js";
import {S, active, doubted, groupHidden, groupName, runURL, swatch, typeName} from "./state.js";
import {$, el, postJSON} from "./ui.js";

const table = (heads, rows) => el("table", {}, el("tr", {}, ...heads.map((h) => el("th", {scope: "col"}, h))), ...rows.map((r) => el("tr", {}, ...r.map((v) => el("td", {}, v)))));

let errorRate = null; // {run, box}: the text pasted by the user outlives a new drawing
/** actions: {guard, recheck(hidden types), fix(page, piece), toggleGroup(group), redraw} */
export function drawVerification(actions) {
  const {guard, recheck, toggleGroup, redraw} = actions, box = $("pane-verify"), {run} = S, done = run.status === "done";
  const hidden = new Set(run.hidden || []), present = [...new Set(run.pages.flatMap((x) => x.blocks.map((b) => b.type)))];
  const wanted = present.filter((k) => S.hidden.has(k)), known = run.pages.every((p) => p.compare && p.compare.check === run.options.similarity), changed = !known || present.some((k) => hidden.has(k) !== S.hidden.has(k));
  const overlay = el("input", {type: "checkbox", checked: S.overlay, onchange: () => { S.overlay = overlay.checked; redraw(); }});
  const picks = el("div", {className: "legend"}, el("span", {}, t("verify_boxes")), ...S.conf.groups.filter((g) => g.types.some((k) => present.includes(k))).map((g) =>
    el("button", {ariaPressed: !groupHidden(g), onclick: () => toggleGroup(g)}, swatch(g), groupName(g))));
  if (changed && done) picks.append(el("button", {disabled: wanted.length === present.length, onclick: () => recheck(wanted)}, t(known ? "verify_redo" : "verify_run")));
  if (errorRate?.run !== run.id) errorRate = {run: run.id, box: realError(guard)};
  // Pages already on screen are kept, so that nothing moves while the others arrive.
  const old = new Map([...box.querySelectorAll("[data-page]")].map((e) => [e.dataset.key, e]));
  const list = run.pages.map((p) => {
    const key = [run.id, p.n, JSON.stringify(p.compare), [...hidden], S.overlay, run.status].join();
    if (old.has(key)) return old.get(key);
    const e = el("section", {}, ...drawPage(p, [...hidden, p.compare?.check].join("-"), actions));
    e.dataset.page = p.n; e.dataset.key = key;
    return e;
  });
  box.replaceChildren(el("div", {className: "checks"}, el("label", {className: "check"}, overlay, t("overlay")), picks), ...list,
    el("p", {}, t("verify_help")), ...(done ? [errorRate.box] : []));
}
function drawPage(p, version, {fix}) {
  const c = p.compare;
  if (!c) return [el("h3", {}, t("page_name", {page: p.n})), el("p", {}, t(active(S.run) ? "verify_wait" : S.run.status === "done" ? "verify_none" : "run_first"))];
  const view = (k, name, ...more) => el("figure", {}, el("figcaption", {}, name), el("img", {src: runURL(`/compare/${p.n}/${k}.jpg?v=${version}`), alt: name, loading: "lazy"}), ...more);
  const sheet = (k, name, map) => { const f = view(k, name); Object.assign(f.lastElementChild, {width: p.w, height: p.h, className: map ? "map" : ""}); return f; };
  const kind = (id) => typeName(p.blocks.find((b) => b.id === id)?.type || "text");
  const say = (m) => m.added ? t("extra_words", {type: kind(m.block), words: m.added.join("», «")}) : m.extra ? t(m.with ? "extra_twice" : "extra_part", {type: kind(m.block), other: m.with ? kind(m.with) : "", percent: Math.round((m.extra - 1) * 100)}) :
    !m.block ? t("missing_outside") : m.found < 0.1 ? t("missing_box", {type: kind(m.block)}) : t("missing_part", {type: kind(m.block), percent: Math.round((1 - m.found) * 100)});
  const piece = (m, i) => el("li", {}, view(`missing-${i + 1}`, say(m), el("button", {onclick: () => fix(p.n, m)}, t(m.block ? "fix_box" : "fix_add"))));
  const low = doubted(c), judge = {model: c.judge || "JEV"};
  const text = (id) => (p.blocks.find((b) => b.id === id).text || typeName("table")).slice(0, 90);
  const judged = !c.judged ? [] : low.length ? [table([t("jev_check", judge), t("jev_text"), t("jev_probability")], low.map(([id, v]) => [kind(id), text(id), pct(v)]))] : [el("p", {}, t("jev_ok", judge))];
  const read = c.text == null ? [] : [el("p", {}, t("verify_text", {text: pct(c.text)})), c.diffs.length
    ? table([t("box"), t("in_original"), t("in_result")], c.diffs.map((d) => [kind(d.block), d.orig || t("missing"), d.res || t("missing")])) : el("p", {}, t("no_diffs"))];
  return [el("div", {className: "verdict"}, el("strong", {}, pct(c.fidelity)), el("div", {}, el("b", {}, t(c.missing.length ? "verify_pieces" : "verify_complete", {page: p.n, count: c.missing.length})),
      el("p", {}, t("verify_formula", {found: pct(c.found), layout: pct(c.layout)}))), el("button", {onclick: () => fix(p.n)}, t("go_boxes"))),
    ...(c.missing.length ? [el("ol", {className: "missing"}, ...c.missing.map(piece))] : []),
    S.overlay ? el("div", {className: "pair one"}, sheet("overlay", t("overlay_name"), true)) : el("div", {className: "pair"}, sheet("original", t("tab_original"), true), sheet("result", t("result"))),
    ...read, ...judged];
}
/** Real error rate, when the user has the right text. */
function realError(guard) {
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
