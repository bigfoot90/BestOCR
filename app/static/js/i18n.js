/* Texts of the interface. To add a language, translate locales/it.json: no sentence is written in the code. */
let catalog = {};

export async function loadLocale(locale) {
  catalog = await (await fetch(`locales/${locale}.json`)).json();
  document.documentElement.lang = locale;
  for (const e of document.querySelectorAll("[data-i18n]")) e.textContent = t(e.dataset.i18n);
  for (const e of document.querySelectorAll("[data-i18n-title]")) {
    e.title = t(e.dataset.i18nTitle);
    e.setAttribute("aria-label", e.title);
  }
}
const lookup = (path) => path.split(".").reduce((node, key) => node?.[key], catalog);
const fill = (text, args) => text.replace(/\{(\w+)\}/g, (all, key) => key in args ? message(args[key]) : all);

/** Text of the interface: t("cancel") or t("types.table"). */
export function t(path, args = {}) {
  const text = lookup(path.includes(".") ? path : `ui.${path}`);
  return typeof text === "string" ? fill(text, args) : path;
}
/** Message from the server, {key, args}: arguments can be messages too. */
export function message(m) {
  if (!m?.key) return String(m ?? "");
  const text = lookup(`messages.${m.key}`);
  return text ? fill(text, m.args || {}) : `${m.key} ${JSON.stringify(m.args || {})}`;
}
export const metricText = (key) => lookup(`metrics.${key}`) || [key, ""];
export const num = (v, digits = 1) => v == null ? t("na") : v.toLocaleString(catalog.locale, {maximumFractionDigits: digits});
export const pct = (v) => v == null ? t("na") : `${num(v * 100, 1)} %`;
export const dateTime = (seconds) => new Date(seconds * 1000).toLocaleString(catalog.locale, {dateStyle: "short", timeStyle: "short"});
