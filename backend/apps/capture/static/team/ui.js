/* The screen kit: small HTML builders, the same parts as the approved designs
 * (docs/screens/designs/_src/kit.js). The data-* hooks are the ones the design checks read
 * (data-main, data-input, data-steps, data-lang-switch, data-help), so scripts/
 * e2e_team_app.py runs the same SC checks on the real screens. Every word comes from t(). */
import { ICONS } from "./icons.js";
import { t } from "./i18n.js";

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

/** An icon from icons.js ("name" or "name.fill"), always next to a word (SC-6). */
export function icon(name, cls = "") {
  const paths = ICONS[name] || ICONS.help;
  return `<svg class="ic ${cls}" viewBox="0 -960 960 960" aria-hidden="true">${paths.map((d) => `<path d="${d}"/>`).join("")}</svg>`;
}

const attrs = (data) =>
  Object.entries(data)
    .filter(([, v]) => v !== undefined && v !== null)
    .map(([k, v]) => ` data-${k}="${esc(v)}"`)
    .join("");

export function topbar({ back = true, team = false, otherLanguageWord }) {
  const left = back
    ? `<button type="button" class="tb-btn" data-action="back">${icon("arrow_back")}<span>${esc(t("common.back"))}</span></button>`
    : `<div class="wordmark" lang="en">To-Let${team ? " <small>team</small>" : ""}</div>`;
  return `<div class="topbar">${left}<div class="grow"></div>
    <button type="button" class="tb-btn" data-lang-switch data-action="language">${icon("translate")}<span lang="${otherLanguageWord.lang}">${esc(otherLanguageWord.text)}</span></button>
    <button type="button" class="tb-btn" data-help data-action="help">${icon("help")}<span>${esc(t("common.help"))}</span></button></div>`;
}

const STAGES = ["capture.stage.board", "capture.stage.answers", "capture.stage.photos", "capture.stage.send"];

/** Field capture: the 4 stages, and the step inside the current stage (SC-5). */
export function stages(stage, n, total) {
  const bars = STAGES.map((_, i) => {
    if (i < stage) return '<span class="done"></span>';
    // The width is set from JavaScript after drawing (data-pct): the CSP allows no style="".
    if (i === stage) return `<span class="now"><i data-pct="${Math.round((n / total) * 100)}"></i></span>`;
    return "<span></span>";
  }).join("");
  return `<div class="stepbar" data-steps><div class="bars">${bars}</div>
    <div class="lbl">${esc(t(STAGES[stage]))} · ${esc(t("common.step", { n, total }))}</div></div>`;
}

export const title = (text) => `<h1 class="title">${esc(text)}</h1>`;
export const p = (text, cls = "p") => `<p class="${cls}">${esc(text)}</p>`;

/** kind: primary | call | danger (the screen's one filled main button, SC-1) | outline. */
export function button(kind, iconName, text, data = {}) {
  const cls = { primary: "btn btn-primary", call: "btn btn-call", danger: "btn btn-danger", outline: "btn" }[kind];
  const main = ["primary", "call", "danger"].includes(kind) ? " data-main" : "";
  return `<button type="button" class="${cls}"${main}${attrs(data)}>${iconName ? icon(iconName) : ""}<span>${esc(text)}</span></button>`;
}

/** The main button as a link (the Call button opens the phone's dialler with tel:). */
export function linkAsButton(kind, iconName, text, href, data = {}) {
  const cls = { primary: "btn btn-primary", call: "btn btn-call" }[kind];
  return `<a class="${cls}" data-main href="${esc(href)}"${attrs(data)}>${icon(iconName)}<span>${esc(text)}</span></a>`;
}

export function link(iconName, text, data = {}, cls = "") {
  return `<button type="button" class="btn-link ${cls}"${attrs(data)}>${iconName ? icon(iconName) : ""}<span>${esc(text)}</span></button>`;
}

export function chip(iconName, text, on, data) {
  return `<button type="button" class="chip" aria-pressed="${on ? "true" : "false"}"${attrs(data)}>${on ? icon("check") : iconName ? icon(iconName) : ""}<span>${esc(text)}</span></button>`;
}

/** One question = one input (SC-3). options: [[value, icon, text], ...]; `value` is the
 * current answer (a list when `multi`). A chip's data-value is JSON, so null works. */
export function chips(label, field, options, value, { multi = false, stack = false, missing = false, note = "" } = {}) {
  const isOn = (v) => (multi ? Array.isArray(value) && value.includes(v) : value === v);
  const group = options
    .map(([v, iconName, text]) => chip(iconName, text, isOn(v), { action: multi ? "toggle" : "pick", field, value: JSON.stringify(v) }))
    .join("");
  return `<div class="q${missing ? " missing" : ""}" data-input>${label ? `<div class="q-label">${esc(label)}</div>` : ""}<div class="chips${stack ? " stack" : ""}">${group}</div>${note}${missing ? `<p class="muted bad">${esc(t("capture.choose_first"))}</p>` : ""}</div>`;
}

export function yesno(text, field, value, missing = false) {
  return `<div class="q${missing ? " missing" : ""}" data-input><div class="p strong">${esc(text)}</div>
    <div class="yn">${chip("check", t("common.yes"), value === true, { action: "pick", field, value: "true" })}${chip("close", t("common.no"), value === false, { action: "pick", field, value: "false" })}</div></div>`;
}

/** A box to type in. `kind`: "amount" (₹, number pad), "phone", "number", "text", "password",
 * "note". Saved as the teammate types (data-field). */
export function field(label, fieldName, value, { kind = "text", prefix = "", hint = "", error = "", after = "", placeholder = "", inputmode } = {}) {
  const types = {
    amount: ["text", "numeric", "off"],
    phone: ["tel", "tel", "off"],
    number: ["text", "numeric", "off"],
    text: ["text", "text", "off"],
    username: ["text", "text", "username"],
    password: ["password", "text", "current-password"],
  };
  const id = `f-${fieldName.replace(/\W/g, "-")}`;
  const control =
    kind === "note"
      ? `<textarea id="${id}" data-field="${esc(fieldName)}" maxlength="500" placeholder="${esc(placeholder)}">${esc(value)}</textarea>`
      : `<input id="${id}" type="${types[kind][0]}" inputmode="${inputmode || types[kind][1]}" autocomplete="${types[kind][2]}" data-field="${esc(fieldName)}" data-kind="${kind}" value="${esc(value)}" placeholder="${esc(placeholder)}"${kind === "amount" || kind === "number" ? ' pattern="[0-9,]*"' : ""}>`;
  return `<div class="q" data-input><label class="q-label" for="${id}">${esc(label)}</label>
    <div class="field${error ? " error" : ""}">${prefix ? `<span class="prefix">${esc(prefix)}</span>` : ""}${control}</div>
    ${hint ? `<p class="muted" data-hint="${esc(fieldName)}">${esc(hint)}</p>` : ""}${error ? `<p class="muted bad">${icon("warning")} ${esc(error)}</p>` : ""}${after}</div>`;
}

/** kind: trust | warn | info | danger. `html` must already be escaped. */
export const box = (kind, iconName, html) =>
  `<div class="box ${kind}">${icon(iconName, kind === "trust" ? "" : "")}<div class="stack">${html}</div></div>`;

export const fact = (iconName, text, cls = "") => `<div class="fact ${cls}">${icon(iconName)}<span>${esc(text)}</span></div>`;

/** A row of a list: a picture or an icon, a heading, a status line. The whole row is the
 * button, unless `right` holds a button (a button in a button is not allowed). */
export function rowItem(thumb, head, statusIcon, status, statusCls = "muted", data = {}, right = null, extra = "") {
  const tag = right ? "div" : "button";
  const type = right ? "" : ' type="button"';
  return `<${tag}${type} class="rowitem"${right ? "" : attrs(data)}>${thumb}
    <div class="grow"><div class="strong">${esc(head)}</div>${fact(statusIcon, status, statusCls)}${extra}</div>${right || icon("chevron_right")}</${tag}>`;
}

export const thumbIcon = (name) => `<div class="thumb">${icon(name)}</div>`;
export const thumbImage = (url) => `<img class="thumb" src="${esc(url)}" alt="">`;
