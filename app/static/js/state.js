/* What is on screen, shared by all the modules. */
import {t} from "./i18n.js";
import {el} from "./ui.js";

export const S = {
  conf: null, doc: null, layout: null, run: null, uploading: "", mode: "faithful", step: "document", view: "formatted", page: 1, markdown: "",
  hidden: new Set(), selected: null, picked: new Set(), detail: false, drawing: false, dpi: null, zoom: "auto", side: true, overlay: false, dismissed: new Set(), error: "",
  compared: null, differences: null, watching: false,
};

/** Whole pages read for their Markdown only, instead of a copy of the document made from its boxes. */
export const contentOnly = () => S.mode === "content";
export const active = (job) => !!job && (job.status === "queued" || job.status === "running");
/** Options of two results that give the pictures the same descriptions. */
export const sameDescriptions = (a, b) => a.descriptions === b.descriptions && (!a.descriptions || a.descriptor === b.descriptor && a.decider === b.decider);
/** Boxes of a compared page whose words are different according to the decision model: [id, probability that they are the same]. */
export const doubted = (c) => Object.entries(c.judged || {}).filter(([, v]) => v < (c.same ?? 0.4)); // results of earlier versions do not tell the threshold
/** Pages on screen: in the second step those being corrected, then those of the result. */
export const pages = () => (S.step === "boxes" ? S.layout : S.run)?.pages || [];
/** A box on screen, given its id. */
export const boxOf = (id) => pageOf(id)?.blocks.find((b) => b.id === id);
/** Selected by itself, or together with other pictures. */
export const isSelected = (id) => id === S.selected || S.picked.has(id);
export const currentPage = () => pages()[S.page - 1] || null;
/** Page of a box. */
export const pageOf = (id) => id && pages().find((p) => p?.blocks.some((b) => b.id === id)) || null;
/** Parts of a page to look into: missing or in excess in the check, read differently by other models in the comparison. */
export function problems(n) {
  const p = S.run?.pages[n - 1], c = p?.compare, boxOf = (id) => p.blocks.find((b) => b.id === id)?.bbox;
  if (S.step === "compare") return (S.differences?.get(n) || []).map(boxOf).filter(Boolean);
  if (S.step !== "verify" || !c) return [];
  const doubtful = [...(c.diffs || []).map((d) => d.block), ...doubted(c).map(([id]) => id)];
  return [...c.missing.map((m) => m.bbox), ...[...new Set(doubtful)].map(boxOf).filter(Boolean)];
}
export const fidelity = (n) => S.run?.pages[n - 1]?.compare?.fidelity;
export const runURL = (rest = "") => `/api/runs/${S.run.id}${rest}`;
/** A page as it is in the file, to show until its boxes are found. */
export const previewURL = (n) => `/api/documents/${S.doc.id}/preview/${n}`;
export const layoutURL = (rest = "") => `/api/documents/${S.doc.id}/layout${rest}`;
export const typeName = (type) => t(`types.${type}`);
export const groupOf = (type) => S.conf.groups.find((g) => g.types.includes(type));
export const groupName = (g) => t(`groups.${g.id}`);
export const groupHidden = (g) => g.types.every((k) => S.hidden.has(k));
export const swatch = (g) => el("i", {className: "swatch", style: `--color:${g.color}`});
export const boxTypes = () => S.conf.groups.flatMap((g) => g.types).filter((k) => k !== "column");
/** Every completed result knows the boxes it was made with: after a correction it is no longer up to date. Whole pages only change when they are turned or cut. */
export const outdated = () => !!S.run && !!S.layout && (contentOnly() ? S.run.pages.some((p) => p.image !== S.layout.pages[p.n - 1]?.image) : S.run.boxes !== S.layout.boxes);
