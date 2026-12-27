/* Measures shown in the panel and in the comparison between models. */
import {metricText, num, pct, t} from "./i18n.js";

export const seconds = (v) => `${num(v)} s`;
const count = (v) => num(v, 0);
const METRICS = [
  ["fidelity", pct], ["found", pct], ["kept", pct], ["layout_sim", pct], ["missing", count], ["extra", count], ["text_sim", pct], ["diffs", count], ["jev_sim", pct], ["cer", pct], ["wer", pct], ["native_f1", pct],
  ["total_s", seconds], ["page_s", seconds], ["ocr_page_s", seconds], ["descriptions_s", (v, m) => m.times?.descriptions ? seconds(m.times.descriptions) : t("na")],
  ["tok_s", (v) => v ? `${num(v)} tok/s` : t("na")], ["tokens", count], ["blocks", count], ["reused", count], ["failed", count],
  ["fallback", count], ["words", count], ["layout_conf", pct],
];
/** Same for all the compared models, or changed by the descriptions and by the boxes read before: they do not compare the models. */
const NOT_COMPARED = ["total_s", "page_s", "descriptions_s", "blocks", "layout_conf"];

/** [name, explanation, value of each run], only for the measures that at least one run has. */
export function metricRows(runs, comparing = false) {
  return METRICS.filter(([key]) => !comparing || !NOT_COMPARED.includes(key))
    .map(([key, show]) => [...metricText(key), runs.map((r) => show(r.metrics[key], r.metrics))])
    .filter(([, , values]) => values.some((v) => v !== t("na")));
}
