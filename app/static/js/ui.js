/* Small building blocks: elements, requests and menus. */
import {message, t} from "./i18n.js";

export const $ = (id) => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? e[k] = v : e.setAttribute(k, v);
  e.append(...children);
  return e;
}
export async function request(url, options) {
  let r;
  try { r = await fetch(url, options); } catch { throw new Error(t("app_down")); }
  if (r.ok) return r;
  const detail = await r.json().then((b) => b.detail, () => null);
  throw new Error(detail?.key ? message(detail) : t("http_error", {status: r.status}));
}
export const getJSON = async (url) => (await request(url)).json();
const sendJSON = (method) => async (url, body) =>
  (await request(url, {method, headers: {"Content-Type": "application/json"}, body: body && JSON.stringify(body)})).json();
export const postJSON = sendJSON("POST"), putJSON = sendJSON("PUT");

export async function copy(text) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  const area = el("textarea", {value: text, style: "position:fixed;opacity:0"}); // clipboard API needs HTTPS or localhost
  document.body.append(area); area.select(); document.execCommand("copy"); area.remove();
}
export function save(blob, name) {
  const url = URL.createObjectURL(blob);
  el("a", {href: url, download: name}).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

let closeCurrent = null;
export function closeMenu() { closeCurrent?.(); }

/**
 * Menu at a point, or below a button.
 * Items: {label, run, checked, icon, disabled, keep}, "-" for a separator, or a string for a heading.
 * `keep` leaves the menu open after the click; items is a function so that the menu can be redrawn.
 */
export function openMenu(at, items) {
  closeMenu();
  const back = document.activeElement;
  const menu = el("div", {className: "menu", role: "menu", tabIndex: -1});
  const buttons = () => [...menu.querySelectorAll("button:not(:disabled)")];
  const fillMenu = () => {
    const index = buttons().indexOf(document.activeElement);
    menu.replaceChildren(...items().filter(Boolean).map((i) => {
      if (i === "-") return el("hr");
      if (typeof i === "string") return el("p", {}, i);
      const b = el("button", {role: i.checked == null ? "menuitem" : "menuitemcheckbox", disabled: !!i.disabled,
        onclick: () => { if (i.keep) { i.run(); fillMenu(); } else { closeMenu(); i.run(); } }});
      if (i.checked != null) b.setAttribute("aria-checked", i.checked);
      if (i.icon) b.append(i.icon);
      b.append(i.label);
      return b;
    }));
    buttons()[index]?.focus();
  };
  fillMenu();
  document.body.append(menu);
  const button = at instanceof Element ? at : null, box = button?.getBoundingClientRect();
  const x = box ? box.left : at.x, y = box ? box.bottom + 4 : at.y;
  menu.style.left = `${Math.max(4, Math.min(x, innerWidth - menu.offsetWidth - 4))}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - menu.offsetHeight - 4))}px`;
  button?.setAttribute("aria-expanded", "true");
  const outside = (e) => { if (!menu.contains(e.target) && !button?.contains(e.target)) closeMenu(); };
  const keys = (e) => {
    const list = buttons(), i = list.indexOf(document.activeElement);
    const next = {ArrowDown: i + 1, ArrowUp: i < 0 ? -1 : i - 1, Home: 0, End: -1}[e.key];
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); closeMenu(); }
    else if (next != null) { e.preventDefault(); list.at(next % list.length)?.focus(); }
    e.stopPropagation();
  };
  closeCurrent = () => {
    closeCurrent = null;
    menu.remove();
    button?.setAttribute("aria-expanded", "false");
    removeEventListener("pointerdown", outside, true); removeEventListener("resize", closeMenu); removeEventListener("blur", closeMenu);
    if (back?.isConnected) back.focus({preventScroll: true});
  };
  menu.addEventListener("keydown", keys);
  menu.addEventListener("contextmenu", (e) => e.preventDefault());
  addEventListener("pointerdown", outside, true); addEventListener("resize", closeMenu); addEventListener("blur", closeMenu);
  menu.focus({preventScroll: true});
}
/** Button that opens a menu, and closes it when pressed again. */
export function menuButton(button, items) {
  button.setAttribute("aria-haspopup", "menu");
  button.setAttribute("aria-expanded", "false");
  button.addEventListener("click", () => button.getAttribute("aria-expanded") === "true" ? closeMenu() : openMenu(button, items));
}
