/* Word differences between readings of the same boxes: a word is marked when at least one other reading does not have it. */
import {active} from "./state.js";
import {el, request} from "./ui.js";

const plain = (s) => s.replace(/[’‘`]/g, "'").replace(/[“”«»]/g, '"').replace(/[–—−]/g, "-");
const ADDED = ".description,.marker"; // written by the app, or list markers measured on the scan

/** Words of a block of a rebuilt page, in order: {text, parts} where parts are the pieces of text nodes they are made of, or an element for a formula. */
function words(block) {
  const out = [], pieces = [];
  let text = "", last = null;
  const walk = (node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const holder = node.parentElement.closest("p,td,th,h1,h2,li,div");
      if (holder !== last) { text += " "; last = holder; }
      pieces.push({node, from: text.length});
      text += node.data;
    } else if (node.nodeType === Node.ELEMENT_NODE && !node.matches(ADDED)) {
      if (node.matches(".tex")) { // a formula is a single word, whatever its spaces
        text += " ";
        out.push({text: (node.dataset.tex || node.textContent).replace(/\s+/g, ""), formula: node, at: text.length});
        text += "\u0000 ";
      } else if (node.tagName === "BR") text += " ";
      else node.childNodes.forEach(walk);
    }
  };
  walk(block);
  for (const m of text.matchAll(/[^\s\u0000]+/g)) out.push({text: plain(m[0]), at: m.index, end: m.index + m[0].length, pieces});
  return out.sort((a, b) => a.at - b.at);
}

/** Longest common sequence: for each word of a, its place in b, or undefined. */
function common(a, b) {
  const w = b.length + 1, table = new Uint16Array((a.length + 1) * w);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) table[i * w + j] = a[i] === b[j] ? table[(i + 1) * w + j + 1] + 1 : Math.max(table[(i + 1) * w + j], table[i * w + j + 1]);
  }
  const place = [];
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) place[i++] = j++;
    else if (table[(i + 1) * w + j] >= table[i * w + j + 1]) i++;
    else j++;
  }
  return place;
}

/** Marks the words of a that are not in b (`odd`), and those of b followed by a word that only a has (`gap`). */
function mark(a, b, place) {
  let last = -1;
  a.forEach((x, i) => {
    if (place[i] !== undefined) { last = place[i]; return; }
    x.odd = true;
    if (b.length) b[Math.max(0, last)].gap = true;
  });
}
/** Marks the words that the check did not find in the original (`added`). A phrase is looked for whole, the spaces do not count. */
function markAdded(list, block) {
  for (const phrase of JSON.parse(block?.dataset.added || "[]")) {
    const wanted = plain(phrase).replace(/\s+/g, "");
    for (let i = 0; i < list.length; i++) {
      let text = "", j = i;
      while (j < list.length && text.length < wanted.length) text += list[j++].text;
      if (text === wanted) for (const x of list.slice(i, j)) x.added = true;
    }
  }
}
/** Compares the same block in several pages. Returns the words of each one, marked where the readings disagree. */
function compareBlock(blocks) {
  const lists = blocks.map((b) => b ? words(b) : []);
  lists.forEach((list, i) => markAdded(list, blocks[i]));
  const texts = lists.map((l) => l.map((x) => x.text));
  texts.forEach((a, i) => texts.forEach((b, j) => {
    if (j <= i) return;
    const place = common(a, b), back = [];
    place.forEach((q, k) => { back[q] = k; });
    mark(lists[i], lists[j], place); mark(lists[j], lists[i], back);
  }));
  return lists;
}

const marked = (x) => x.odd || x.added;
/** Blocks read differently, or with words that the original does not seem to have: [{id, lists}], one list of words for each page. */
export function compare(pages) {
  const ids = [...new Set(pages.flatMap((p) => [...p.querySelectorAll(".doc-block")].map((e) => e.dataset.id)))];
  return ids.map((id) => ({id, lists: compareBlock(pages.map((p) => p.querySelector(`.doc-block[data-id="${CSS.escape(id)}"]`)))}))
    .filter(({lists}) => lists.some((l) => l.some(marked)));
}

/** Highlights the odd words in the pages they come from. */
export function highlight(differences) {
  for (const {lists} of differences) for (const list of lists) {
    const cuts = new Map(); // text node -> [from, to, added by the model]
    for (const x of list) {
      if (!marked(x)) continue;
      if (x.formula) { x.formula.classList.add("odd"); continue; }
      for (const {node, from} of x.pieces) {
        const a = Math.max(0, x.at - from), b = Math.min(node.length, x.end - from);
        if (a < b) cuts.set(node, [...cuts.get(node) || [], [a, b, x.added]]);
      }
    }
    for (const [node, ranges] of cuts) for (const [a, b, added] of ranges.reverse()) { // from the end, so that the positions stay valid
      const word = node.splitText(a);
      word.splitText(b - a);
      const mark = el("mark", {className: added ? "added" : ""});
      word.replaceWith(mark);
      mark.append(word);
    }
  }
}

/** The differing words of a reading with a few words around them. */
export function excerpt(list, around = 3) {
  const shown = list.map((_, i) => list.slice(Math.max(0, i - around), i + around + 1).some((x) => marked(x) || x.gap)), out = [];
  list.forEach((x, i) => {
    if (!shown[i]) { if (out.at(-1) !== " … ") out.push(" … "); return; }
    out.push(marked(x) ? el("mark", {className: x.added ? "added" : ""}, x.text) : x.text, " ");
  });
  return out;
}

/** Changes when a run ends or its check is done again, because the words added by the model are known only then, and with the descriptions on show. */
export const versionsKey = (runs) => runs.map((r) => [r.id, active(r), r.metrics?.extra, r.metrics?.fidelity, r.metrics?.described, r.options.descriptor]).join();

const cache = new Map();
/** Blocks of a page that the runs read differently. */
export async function findDifferences(runs, page) {
  const key = [page, versionsKey(runs)].join();
  if (!cache.has(key)) cache.set(key, Promise.all(runs.map(async (r) => {
    const e = el("template");
    e.innerHTML = await (await request(`/api/runs/${r.id}/pages/${page}.html`)).text();
    return e.content;
  })).then((pages) => compare(pages).map(({id}) => id), () => { cache.delete(key); return null; }));
  return cache.get(key);
}
