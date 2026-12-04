/* The team's offline phone app (P3-I10, ADR-0007): state, taps and the camera. Screens are in
 * screens.js, the queue in sync.js, the phone's storage in store.js.
 *
 * Rules kept here: every tap is saved on the phone at once (SC-5: nothing is lost); Back keeps
 * the answers; a draft goes to the server only with a pin, a size and a type; the owner's
 * permissions are never pre-ticked; after Send the phone forgets the owner's number, the pin
 * and the photos. */
import { Offline, Refused, api, signedOut } from "./api.js";
import {
  CONTACT_PURPOSES, MEDIA_PURPOSE, STEPS, draftFromServer, filesFromServer, missing, newDraft, nextStep, previousStep,
  roomFiles, stepFor,
} from "./draft.js";
import { areaFor, distanceM } from "./geo.js";
import { getLanguage, inr, otherLanguage, setLanguage, t, todayIso } from "./i18n.js";
import * as streetMap from "./map.js";
import { checkPhoto, contentType } from "./photo.js";
import * as screens from "./screens.js";
import * as store from "./store.js";
import { onSync, pendingCount, status as syncStatus, syncNow, waitingCount } from "./sync.js";
import { box, esc } from "./ui.js";
import * as voice from "./voice.js";

const app = document.getElementById("app");
const body = document.body;

const state = {
  view: "boot",
  me: null,
  areas: [],
  serverDrafts: [],
  local: [],
  draft: null,
  files: [],
  waiting: 0,
  banner: null,
  signin: {},
  gps: {},
  helpOpen: false,
  showMissing: false,
  returnToCheck: false,
  amountOpen: {},
  canRecord: voice.canRecord(), // F1-19 offers "Hold to speak" only where the phone can record
  voice: { status: "idle" }, // idle | asking | recording | short | no_mic
  playing: null, // the id of the voice note playing now
  fixVoice: {}, // the reviewer's spoken note on F1-20 (P3-I17): {status: "playing"} or {error}
  mapReady: false, // the street map (F1-03, P3-I15) has loaded
  hasTiles: Boolean(document.body.dataset.tiles), // a tile address is set on the server
  online: navigator.onLine,
  moving: false, // "Move the pin" is on
  room: null, // F1-17-room (P3-I18): the room whose photos show ("video" for the short video)
};
const urls = new Map(); // file id -> object URL of its photo or voice note (freed when the draft closes)
// P3-I18: short-lived links to the small pictures (and the voice note) of files our side already
// has but this phone no longer holds. Kept in memory only, never saved; each one is logged there.
const links = new Map(); // media id -> {url, at}
const asked = new Map(); // media id -> when we last asked (a link not given yet isn't asked again at once)
const LINK_LIFE_MS = 50 * 60 * 1000; // the server's links live an hour (apps/media/rules.py VIEW_URL_TTL)
const ASK_AGAIN_MS = 60 * 1000;
let pendingTake = null;

/* ---- Drawing ---------------------------------------------------------------------------- */

function build() {
  switch (state.view) {
    case "signin": return screens.signinScreen(state);
    case "list": return screens.listScreen(state);
    case "step": return screens.stepScreen(state);
    case "photo_check": return screens.photoCheckScreen(state);
    case "room": return screens.roomScreen(state);
    case "sent": return screens.sentScreen(state);
    case "offline": return screens.offlineScreen(state);
    case "consent": return screens.consentErrorScreen(state);
    case "signout": return screens.signoutScreen(state);
    default: return screens.bootScreen(state);
  }
}

/** The yellow "No internet" line at the top (standard §7), and "Internet is back". */
function bannerHtml() {
  const line = (kind, name, key) => box(`${kind} banner`, name, esc(t(key)));
  if (syncStatus.signedOut && state.view !== "signin") return line("info", "login", "capture.signin.again");
  if (state.banner === "offline" && state.view !== "offline") {
    // The start screen says it in full; inside a step, one short line keeps the step on screen.
    return line("warn", "cloud_off", state.view === "list" ? "common.offline" : "capture.offline.title");
  }
  if (state.banner === "back") return line("info", "sync", "common.back_online");
  return "";
}

function render() {
  const screen = build();
  const lang = getLanguage();
  app.innerHTML =
    `<div class="screen" lang="${lang}" data-screen="${screen.id}" data-kind="${screen.kind || "app"}"` +
    ` data-scroll="${screen.scroll ? 1 : 0}" data-steps-expected="${screen.steps ? 1 : 0}">` +
    `${screen.top}<div class="content${screen.tight ? " tight" : ""}">${bannerHtml()}${screen.body}</div>` +
    `${screen.bottom ? `<div class="bottom">${screen.bottom}</div>` : ""}</div>` +
    (state.helpOpen ? screens.helpSheet(body.dataset.helpPhone) : "");
  for (const bar of app.querySelectorAll("[data-pct]")) bar.style.width = `${bar.dataset.pct}%`;
  const holder = app.querySelector("[data-map]");
  if (holder) showStreetMap(holder);
  loadLinks();
}

/* ---- Pictures our side has, for a home reopened from there (P3-I18) -------------------------- */

function linkFor(file) {
  const link = file.media?.id ? links.get(file.media.id) : null;
  return link && Date.now() - link.at < LINK_LIFE_MS ? link.url : null;
}

/** The files the open screen shows as pictures (or plays): the board photo on F1-02, the voice
 * note on F1-19, one room's photos (or the video) on F1-17-room. */
function shownFiles() {
  if (!state.draft) return [];
  if (state.view === "room") return roomFiles(state.files, state.room);
  if (state.view !== "step") return [];
  if (state.draft.step === "board") return state.files.filter((f) => f.kind === "board_photo");
  if (state.draft.step === "note") return state.files.filter((f) => f.kind === "voice_note");
  return [];
}

/** Ask our side for links to what the open screen shows but this phone no longer holds (a home
 * reopened from there, or photos sent before the app was reopened). Only those files, only
 * when online; the server logs every link it gives. No answer: the icons stay. */
async function loadLinks() {
  const ref = state.draft?.ref;
  if (!ref || !state.draft.server || !navigator.onLine) return;
  const now = Date.now();
  const wanted = shownFiles()
    .filter((f) => f.media?.id && f.state === "sent" && !f.url && now - (asked.get(f.media.id) || 0) > ASK_AGAIN_MS)
    .map((f) => f.media.id);
  if (!wanted.length) return;
  wanted.forEach((id) => asked.set(id, now));
  let answer;
  try {
    answer = await api("POST", `team/drafts/${ref}/media-links`, { media: wanted });
  } catch (error) {
    if (signedOut(error)) syncStatus.signedOut = true;
    return;
  }
  const at = Date.now();
  for (const [id, url] of Object.entries(answer.links || {})) links.set(id, { url, at });
  if (state.draft?.ref !== ref) return;
  state.files = await withUrls(await liveFiles(ref));
  renderSoon();
}

/* ---- The street map on F1-03 (P3-I15) --------------------------------------------------------- */

function showStreetMap(holder) {
  const a = state.draft?.a;
  if (!a?.location) return;
  const area = state.areas.find((x) => x.slug === a.area?.slug);
  streetMap.showMap(holder, {
    ref: state.draft.ref,
    pin: a.location,
    gps: a.gps || (a.location.moved ? null : a.location),
    area: area?.boundary || null,
    movable: state.moving && state.online,
    moved: pinMoved,
    label: t(state.moving ? "capture.pin.move_hint" : "capture.pin.title"),
  });
}

/** The teammate moved the map under the pin: that place is the pin now (saved at once). */
async function pinMoved(lat, lng) {
  const area = areaFor(lat, lng, state.areas);
  await change((d) => {
    d.a.gps = d.a.gps || d.a.location; // keep where the phone itself was
    d.a.location = { lat, lng, accuracy_m: null, at: new Date().toISOString(), moved: true };
    d.a.area = area ? { slug: area.slug, name: area.name } : null;
  });
  renderSoon();
}

/** Load the street map when the pin step opens; draw again once it is there. */
function prepareStreetMap() {
  if (state.mapReady) return;
  streetMap.loadMap().then((ok) => {
    state.mapReady = ok;
    if (ok && state.view === "step" && state.draft?.step === "pin") renderSoon();
  });
}

/** Redraw, unless the teammate is typing (a redraw would take the keyboard away) or holding the
 * mic (the screen redraws when the recording ends). */
function renderSoon() {
  if (voice.isBusy() || streetMap.isMoving()) return;
  const active = document.activeElement;
  if (active && app.contains(active) && ["INPUT", "TEXTAREA"].includes(active.tagName)) {
    active.addEventListener("blur", () => setTimeout(render, 0), { once: true });
    return;
  }
  render();
}

/* ---- Loading what the screens show -------------------------------------------------------- */

/** A draft's files as the screens show them: not those deleted here and waiting for the queue to
 * delete them on our side too ("removing"). */
const liveFiles = async (ref) => (await store.filesOf(ref)).filter((f) => f.state !== "removing");

async function loadDraft(ref) {
  state.draft = (await store.getDraft(ref)) || null;
  state.files = state.draft ? await withUrls(await liveFiles(ref)) : [];
}

/** Each file's picture: its blob on this phone, else a link from our side (P3-I18), else none. */
async function withUrls(files) {
  for (const file of files) {
    if (file.blob && !urls.has(file.id) && file.kind !== "clip") urls.set(file.id, URL.createObjectURL(file.blob));
    file.url = urls.get(file.id) || linkFor(file);
  }
  return files;
}

function freeUrls() {
  for (const url of urls.values()) URL.revokeObjectURL(url);
  urls.clear();
}

async function loadList() {
  const drafts = (await store.allDrafts()).filter((d) => d.user === state.me?.user);
  drafts.sort((x, y) => y.updatedAt.localeCompare(x.updatedAt));
  state.local = [];
  for (const draft of drafts) state.local.push({ draft, files: await withUrls(await liveFiles(draft.ref)) });
  state.serverDrafts = (await store.getMeta(`server:${state.me?.user}`, [])) || [];
  state.waiting = await waitingCount(state.me?.user);
}

async function refreshFromServer() {
  if (!state.me) return;
  try {
    const answer = await api("GET", "team/drafts");
    await store.setMeta(`server:${state.me.user}`, answer.drafts);
    if (!state.areas.length) {
      const areas = await api("GET", "team/areas");
      state.areas = areas.areas;
      await store.setMeta("areas", state.areas);
    }
  } catch (error) {
    if (signedOut(error)) syncStatus.signedOut = true;
    else if (!(error instanceof Offline)) console.error(error);
  }
}

/* The phone's own Back button (Android) works like the app's Back: each screen we open adds a
 * history entry, and going back pops one. `depth` = entries we added in this visit. */
let depth = 0;

function pushHistory() {
  try {
    history.pushState({ team: depth + 1 }, "");
    depth += 1;
  } catch {
    /* some browsers limit history changes: Back in the top bar still works */
  }
}

window.addEventListener("popstate", (event) => {
  const index = event.state?.team || 0;
  const backwards = index < depth;
  depth = index;
  if (backwards) back(); // a Forward press changes nothing: the screen stays where it is
});

/** The top bar's Back: through the browser's history when we added to it (so both Backs
 * stay in step), else straight back. */
function backButton() {
  if (depth > 0) history.back();
  else back();
}

async function show(view, { push = !["list", "signin", "boot"].includes(view) } = {}) {
  leaveVoice();
  if (push && view !== state.view) pushHistory();
  state.view = view;
  state.showMissing = false;
  state.moving = false;
  if (view === "list") {
    freeUrls();
    state.draft = null;
    state.files = [];
    await loadList();
  }
  render();
  window.scrollTo(0, 0);
  app.querySelector(".content")?.scrollTo(0, 0);
}

/* ---- Answers: saved on every tap ------------------------------------------------------------ */

async function change(update) {
  if (!state.draft) return;
  state.draft = await store.patchDraft(state.draft.ref, (draft) => {
    update(draft);
    draft.rev = (draft.rev || 0) + 1;
  });
  kick();
}

/** Where the teammate is (the step, steps done): saved, but not a change to send. */
async function remember(update) {
  if (!state.draft) return;
  state.draft = await store.patchDraft(state.draft.ref, update);
}

let kickTimer = null;
/** Send soon after a change (one run for a burst of taps). */
function kick(delay = 800) {
  clearTimeout(kickTimer);
  kickTimer = setTimeout(() => syncNow(state.me?.user), delay);
}

const parseAmount = (text) => {
  const digits = String(text).replace(/\D/g, "");
  return digits ? Number(digits) : undefined;
};

function setAnswer(draft, name, value) {
  if (value === undefined) delete draft.a[name];
  else draft.a[name] = value;
}

/** A chip was tapped: one answer (pick) or one more/less in a list (toggle). */
async function pick(field, value, multi) {
  if (field.startsWith("consent:")) {
    const purpose = field.slice(8);
    await change((d) => {
      d.consents[purpose] = value;
      d.consentAt[purpose] = new Date().toISOString();
    });
  } else if (field.startsWith("cost:")) {
    const name = field.slice(5);
    if (value === "amount") {
      state.amountOpen[name] = true;
      if (typeof state.draft.a[name] !== "number" || state.draft.a[name] === 0) await change((d) => delete d.a[name]);
    } else {
      state.amountOpen[name] = false;
      await change((d) => setAnswer(d, name, value));
    }
  } else if (field === "free_state") {
    state.freeChoice = value;
    state.otherDate = false;
    if (value === "available_now") await change((d) => (d.a.free = { state: value, date: null, at: new Date().toISOString() }));
  } else if (field === "free_date") {
    if (value === "other") {
      state.otherDate = true;
    } else {
      state.otherDate = false;
      await change((d) => (d.a.free = { state: state.freeChoice || d.a.free?.state, date: value, at: new Date().toISOString() }));
    }
  } else if (field === "floor") {
    await change((d) => setAnswer(d, "floor", value === "3+" ? Math.max(3, d.a.floor || 3) : value));
  } else if (multi) {
    await change((d) => {
      let list = Array.isArray(d.a[field]) ? [...d.a[field]] : [];
      list = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
      if (field === "parking") list = value === "none" && list.includes("none") ? ["none"] : list.filter((x) => x !== "none" || value === "none");
      d.a[field] = list.length ? list : null;
    });
  } else {
    await change((d) => {
      setAnswer(d, field, value);
      if (field === "deposit" && value === null) d.a.deposit = null;
    });
  }
  render();
}

/** Typing: saved as the teammate types, without redrawing (the keyboard stays). */
async function typed(input) {
  const name = input.dataset.field;
  const value = input.value;
  if (["username", "password"].includes(name)) return;
  if (name === "phone") {
    state.phoneError = "";
    app.querySelector('[data-action="call"]')?.setAttribute("href", screens.telHref(value));
    await change((d) => (d.a.phone = value.replace(/[^\d+ ]/g, "").trim()));
    return;
  }
  if (name === "free_date_other") {
    if (value) await change((d) => (d.a.free = { state: state.freeChoice || d.a.free?.state, date: value, at: new Date().toISOString() }));
    return;
  }
  if (name === "floor_number") {
    const floor = parseAmount(value);
    await change((d) => setAnswer(d, "floor", floor === undefined ? 3 : Math.min(60, floor)));
    return;
  }
  if (["rent", "deposit", "lease"].includes(name) || name.startsWith("cost:")) {
    const key = name.startsWith("cost:") ? name.slice(5) : name;
    const amount = parseAmount(value);
    input.value = amount === undefined ? "" : inr(amount); // Indian grouping as you type (§7)
    await change((d) => setAnswer(d, key, amount));
    const hint = app.querySelector('[data-hint="deposit"]');
    if (hint) hint.textContent = screens.depositHint(state.draft.a) || " ";
    if (name === "deposit") app.querySelector('[data-field="deposit"][data-action="pick"]')?.setAttribute("aria-pressed", "false");
    return;
  }
  await change((d) => (d.a[name] = value));
}

/* ---- Steps ------------------------------------------------------------------------------------ */

const PHONE_DIGITS = (value) => {
  let digits = String(value || "").replace(/\D/g, "");
  if (digits.length === 12 && digits.startsWith("91")) digits = digits.slice(2);
  if (digits.length === 11 && digits.startsWith("0")) digits = digits.slice(1);
  return digits;
};

/** What this step still needs before Next (the rest is checked at Send, F1-20). */
function blocking(step) {
  const { a, consents } = state.draft;
  if (step === "board") return !state.files.some((f) => f.kind === "board_photo");
  if (step === "pin") return !a.location;
  if (step === "who") return !a.role;
  if (step === "free") {
    const choice = state.freeChoice || a.free?.state;
    return ["available_from", "occupied_until"].includes(choice) && !(a.free?.state === choice && a.free.date);
  }
  if (step === "home") return !a.bhk || !a.home_type;
  // D-47 (P4-I13): a broker's fee is needed (an amount, or "None") before a broker's home goes.
  if (step === "costs") return a.role === "broker" && typeof a.broker_fee !== "number";
  if (step === "permissions") return CONTACT_PURPOSES.some((purpose) => consents[purpose] === undefined);
  return false;
}

async function goTo(step, { push = true } = {}) {
  leaveVoice();
  if (push && !(state.view === "step" && state.draft?.step === step)) pushHistory();
  await remember((d) => {
    d.step = step;
  });
  state.showMissing = false;
  state.freeChoice = undefined;
  state.otherDate = false;
  state.moving = false;
  state.view = "step";
  if (step === "pin") prepareStreetMap();
  if (step === "pin" && !state.draft.a.location) findLocation();
  render();
  app.querySelector(".content")?.scrollTo(0, 0);
}

async function next() {
  const step = state.draft.step;
  if (blocking(step)) {
    state.showMissing = true;
    render();
    return;
  }
  await remember((d) => {
    d.done[step] = true;
  });
  if (state.returnToCheck && step !== "check") {
    state.returnToCheck = false;
    await goTo("check");
    return;
  }
  if (step === "permissions" && state.draft.consents[MEDIA_PURPOSE] !== undefined && state.files.some((f) => f.kind === "photo")) {
    await goTo("photos");
    return;
  }
  await goTo(nextStep(step));
}

async function back() {
  const quiet = { push: false }; // going back never adds history
  if (["photo_check", "consent", "offline", "signout", "room"].includes(state.view)) {
    if (state.draft) await goTo(state.draft.step, quiet);
    else await show("list");
    return;
  }
  if (state.view !== "step") {
    await show("list");
    return;
  }
  if (state.returnToCheck) {
    state.returnToCheck = false;
    await goTo("check", quiet);
    return;
  }
  const step = state.draft.step;
  if (step === "board") await show("list");
  else await goTo(step === "note" && !state.draft.consents[MEDIA_PURPOSE] ? "photos_ok" : previousStep(step), quiet);
}

async function startNew() {
  const draft = newDraft(state.me.user);
  draft.a.listing_type = "rent";
  await store.putDraft(draft);
  freeUrls();
  await loadDraft(draft.ref);
  state.returnToCheck = false;
  state.amountOpen = {};
  await goTo("board");
}

async function open(ref) {
  freeUrls();
  await loadDraft(ref);
  if (!state.draft) return show("list");
  state.amountOpen = {};
  state.returnToCheck = false;
  if (state.draft.problem?.where === "photos") return show("consent");
  await goTo(state.draft.step || "board");
}

async function openServer(ref) {
  const server = (state.serverDrafts || []).find((s) => s.client_ref === ref);
  if (!server?.editable) return;
  // Its files first, then the draft, so a draft on this phone always has them (P3-I18). A file
  // already here (e.g. deleted and waiting to go) stays as it is.
  for (const file of filesFromServer(server)) {
    if (!(await store.getFile(file.id))) await store.putFile(file);
  }
  await store.putDraft(draftFromServer(server, state.me.user));
  await open(ref);
}

/** F1-17-room (P3-I18): one room's photos (or the short video): see them, delete one that is
 * not good, take another. Back returns to the checklist (F1-17). */
async function showRoom(room) {
  leaveVoice();
  if (!(state.view === "room" && state.room === room)) pushHistory();
  state.view = "room";
  state.room = room;
  state.showMissing = false;
  render();
  app.querySelector(".content")?.scrollTo(0, 0);
}

/** Delete one photo or video: here at once; one our side already has is deleted there too by
 * the queue (audited there as media.remove). */
async function deleteMedia(id) {
  const file = state.files.find((f) => f.id === id);
  if (!file) return;
  await dropFile(file);
  await change((d) => (d.updatedAt = new Date().toISOString()));
  state.files = await withUrls(await liveFiles(state.draft.ref));
  state.waiting = await waitingCount(state.me.user);
  render();
}

/* ---- The pin: the phone's location --------------------------------------------------------------- */

function findLocation() {
  if (!navigator.geolocation) {
    state.gps = { status: "error" };
    return renderSoon();
  }
  state.gps = { status: "finding" };
  navigator.geolocation.getCurrentPosition(
    async (position) => {
      const { latitude: lat, longitude: lng, accuracy } = position.coords;
      const area = areaFor(lat, lng, state.areas);
      state.gps = { status: "ok" };
      state.moving = false; // the phone's own location again: confirm it, or move it again
      await change((d) => {
        d.a.location = { lat, lng, accuracy_m: Math.round(accuracy), at: new Date().toISOString() };
        d.a.gps = { ...d.a.location };
        d.a.area = area ? { slug: area.slug, name: area.name } : null;
      });
      if (state.view === "step" && state.draft.step === "pin") renderSoon();
    },
    () => {
      state.gps = { status: "error" };
      if (state.view === "step") renderSoon();
    },
    { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
  );
  renderSoon();
}

/* ---- Photos and videos ------------------------------------------------------------------------ */

/* The camera opens through two file inputs that live outside the redrawn screen: a redraw
 * while the camera is open must not lose the photo. */
function cameraInput(accept, name) {
  const input = Object.assign(document.createElement("input"), { type: "file", accept, className: "hidden-input", tabIndex: -1 });
  input.setAttribute("capture", "environment");
  input.setAttribute("aria-hidden", "true");
  input.dataset.file = name;
  input.addEventListener("change", () => fileChosen(input));
  body.append(input);
  return input;
}
const photoInput = cameraInput("image/*", "photo");
const clipInput = cameraInput("video/*", "clip");

function take(kind, room) {
  pendingTake = { kind, room: room || null };
  // Must run inside the tap itself, or the phone won't open the camera.
  (kind === "clip" ? clipInput : photoInput).click();
}

async function fileChosen(input) {
  const chosen = input.files?.[0];
  input.value = "";
  if (!chosen || !state.draft || !pendingTake) return;
  const { kind, room } = pendingTake;
  pendingTake = null;
  const record = {
    id: store.newId(),
    ref: state.draft.ref,
    kind,
    room: kind === "board_photo" ? "" : room,
    blob: chosen,
    type: contentType(chosen),
    size: chosen.size,
    takenAt: new Date().toISOString(),
    kept: kind !== "photo",
    state: "waiting",
  };
  if (kind === "board_photo") {
    // One board photo: a new shot replaces the old one (deleted on our side too, if it went).
    for (const old of state.files.filter((f) => f.kind === "board_photo")) await dropFile(old);
  }
  const flags = kind === "photo" ? await checkPhoto(chosen) : [];
  record.kept = kind !== "photo" || flags.length === 0;
  await store.putFile(record);
  await change((d) => (d.updatedAt = new Date().toISOString()));
  state.files = await withUrls(await liveFiles(state.draft.ref));
  state.waiting = await waitingCount(state.me.user);
  if (flags.length) {
    // From a room's own screen (F1-17-room), the photo check leads back there.
    state.check = { fileId: record.id, flags, room: state.view === "room" ? state.room : null };
    state.view = "photo_check";
    render();
    return;
  }
  render();
}

async function keepPhoto(keep) {
  const id = state.check?.fileId;
  if (!id) return goTo("photos");
  const file = state.files.find((f) => f.id === id);
  if (!keep && file) take("photo", file.room); // "Take again" opens the camera at once (same tap)
  if (keep) await store.patchFile(id, (f) => (f.kept = true));
  else await store.deleteFile(id);
  state.files = await withUrls(await liveFiles(state.draft.ref));
  const room = state.check.room;
  state.check = null;
  kick(200);
  if (room) return showRoom(room);
  return goTo("photos");
}

/* ---- The voice note (F1-19, P3-I14) -------------------------------------------------------------- */

/** While recording, only the mic and its line change (no redraw under the finger). */
function showVoice() {
  app.querySelector('[data-action="voice_hold"]')?.classList.toggle("on", state.voice.status === "recording");
  const line = app.querySelector("[data-voice-label]");
  if (line) {
    line.textContent = screens.voiceLabel(state.voice);
    line.classList.toggle("bad", ["short", "no_mic"].includes(state.voice.status));
  }
}

function holdToSpeak() {
  if (!state.draft || !state.canRecord || voice.isBusy()) return;
  const ref = state.draft.ref; // the board this note belongs to, even if the screen changes
  stopPlaying();
  state.voice = { status: "asking" };
  showVoice();
  voice.hold({
    tick: (seconds) => {
      state.voice = { status: "recording", seconds };
      showVoice();
    },
    done: async (result) => {
      if (result.short) {
        state.voice = { status: "short" };
        return render();
      }
      state.voice = { status: "idle" };
      return saveVoice(ref, result);
    },
    refused: () => {
      state.voice = { status: "no_mic" };
      render();
    },
  });
}

/** One voice note per board: a new one replaces the old (deleted on the server too, if sent). */
async function saveVoice(ref, { blob, type, seconds }) {
  if (!(await store.getDraft(ref))) return; // sent or gone meanwhile
  for (const old of await store.filesOf(ref)) {
    if (old.kind === "voice_note" && old.state !== "removing") await dropFile(old);
  }
  await store.putFile({
    id: store.newId(),
    ref,
    kind: "voice_note",
    room: "",
    blob,
    type,
    size: blob.size,
    seconds: Math.round(seconds * 10) / 10,
    takenAt: new Date().toISOString(),
    kept: true,
    state: "waiting",
  });
  await store.patchDraft(ref, (d) => {
    d.rev = (d.rev || 0) + 1; // a change: a refusal noted on the draft may be tried again
  });
  kick(); // the queue sends it soon
  if (state.draft?.ref !== ref) return;
  state.draft = await store.getDraft(ref);
  state.files = await withUrls(await liveFiles(ref));
  render();
}

/** Forget a file on the phone; one the server has already is deleted there by the queue. */
async function dropFile(file) {
  if (file.media?.id) {
    await store.patchFile(file.id, (f) => {
      f.state = "removing";
      f.blob = null;
    });
  } else {
    await store.deleteFile(file.id);
  }
  const url = urls.get(file.id);
  if (url) URL.revokeObjectURL(url);
  urls.delete(file.id);
}

async function deleteVoice(id) {
  const file = state.files.find((f) => f.id === id);
  if (!file) return;
  stopPlaying();
  await dropFile(file);
  await change((d) => (d.updatedAt = new Date().toISOString())); // the queue deletes it there
  state.voice = { status: "idle" };
  state.files = await withUrls(await liveFiles(state.draft.ref));
  render();
}

let player = null;

function togglePlay(id) {
  const playing = state.playing === id;
  stopPlaying();
  const file = state.files.find((f) => f.id === id);
  if (playing || !file?.url) return render();
  player = new Audio(file.url); // a blob on the phone: the page's media-src allows blob:
  state.playing = id;
  const ended = () => {
    if (state.playing !== id) return;
    player = null;
    state.playing = null;
    renderSoon();
  };
  player.addEventListener("ended", ended);
  player.play().catch(ended);
  render();
}

function stopPlaying() {
  player?.pause();
  player = null;
  state.playing = null;
  if (state.fixVoice.status === "playing") state.fixVoice = {};
}

/** The reviewer's spoken note of a sent-back home (P3-I17): the server logs the listen and
 * gives a short-lived link to our storage; nothing is kept on the phone. Needs the internet. */
async function playFixVoice() {
  const playing = state.fixVoice.status === "playing";
  stopPlaying();
  state.fixVoice = {};
  const ref = state.draft?.ref;
  if (playing || !ref) return render();
  let answer;
  try {
    answer = await api("POST", `team/drafts/${ref}/fix-voice`, {});
  } catch (error) {
    if (signedOut(error)) {
      syncStatus.signedOut = true; // the sign-in banner shows; nothing else changes
      return render();
    }
    state.fixVoice = { ref, error: error instanceof Offline ? "network" : error.code || "server" };
    return render();
  }
  if (state.draft?.ref !== ref) return undefined; // the teammate moved on meanwhile
  player = new Audio(answer.url); // our storage: the page's media-src allows it
  state.fixVoice = { ref, status: "playing" };
  const ended = () => {
    if (state.fixVoice.status !== "playing") return;
    player = null;
    state.fixVoice = {};
    renderSoon();
  };
  player.addEventListener("ended", ended);
  player.addEventListener("error", () => {
    if (state.fixVoice.status !== "playing") return;
    player = null;
    state.fixVoice = { ref, error: "network" };
    renderSoon();
  });
  player.play().catch(ended);
  return render();
}

/** Leaving the step: stop playing, and end a recording (it is kept if long enough). */
function leaveVoice() {
  stopPlaying();
  voice.release();
  if (["short", "no_mic"].includes(state.voice.status)) state.voice = { status: "idle" };
}

/* ---- Send ---------------------------------------------------------------------------------------- */

async function send() {
  const ref = state.draft.ref;
  await change((d) => {
    d.sendRequested = true;
    if (d.problem?.where === "send") d.problem = null;
  });
  state.sending = true;
  render();
  clearTimeout(kickTimer);
  await syncNow(state.me.user);
  state.sending = false;
  const left = await store.getDraft(ref);
  if (!left) {
    freeUrls();
    state.draft = null;
    state.files = [];
    await refreshFromServer();
    return show("sent");
  }
  await loadDraft(ref);
  state.waiting = await waitingCount(state.me.user);
  if (syncStatus.offline || !navigator.onLine) return show("offline");
  if (left.problem?.where === "photos") return show("consent");
  render();
}

/* ---- Signing in and out ---------------------------------------------------------------------------- */

async function signIn() {
  const username = app.querySelector('[data-field="username"]')?.value.trim() || "";
  const password = app.querySelector('[data-field="password"]')?.value || "";
  state.signin = { ...state.signin, username, busy: true, error: "" };
  render();
  const attempt = () => api("POST", "team/signin", { username, password });
  try {
    let me;
    try {
      me = await attempt();
    } catch (error) {
      if (!(error instanceof Refused && error.code === "permission_denied")) throw error;
      await api("GET", "team/me").catch(() => null); // no CSRF cookie yet: get one, try again
      me = await attempt();
    }
    await signedIn(me);
  } catch (error) {
    const code = error instanceof Offline ? "network" : error.code;
    state.signin = { username, busy: false, error: screens.errorText(code) };
    render();
  }
}

async function signedIn(me) {
  state.me = me;
  syncStatus.signedOut = false;
  await store.setMeta("me", me);
  if (!localStorage.getItem("tolet-team-lang") && me.language) applyLanguage(me.language);
  state.signin = {};
  await refreshFromServer();
  await show("list");
  syncNow(me.user).then(afterSync);
}

async function signOut(confirmed) {
  const unsent = state.local.length;
  if (!confirmed && (unsent || state.waiting)) {
    state.unsent = unsent || state.waiting;
    return show("signout");
  }
  await api("POST", "team/signout", {}).catch(() => null);
  links.clear();
  asked.clear();
  state.me = null;
  await store.setMeta("me", null);
  state.signin = {};
  await show("signin");
}

/* ---- Language and help --------------------------------------------------------------------------- */

function applyLanguage(language) {
  setLanguage(language);
  try {
    localStorage.setItem("tolet-team-lang", language);
  } catch {
    /* private mode: the language is still used for this visit */
  }
}

/* ---- Events ------------------------------------------------------------------------------------- */

const json = (text) => (text === undefined ? undefined : JSON.parse(text));

app.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target || !app.contains(target)) return;
  const { action } = target.dataset;
  if (action === "call") {
    // The phone's dialler opens through the tel: link; remember when the call began.
    const digits = PHONE_DIGITS(app.querySelector('[data-field="phone"]')?.value ?? state.draft.a.phone);
    if (digits.length !== 10) {
      event.preventDefault();
      state.phoneError = t("error.invalid_phone");
      return render();
    }
    await change((d) => {
      d.a.phone = digits;
      d.a.callAt = new Date().toISOString();
      d.done.call = true;
    });
    setTimeout(() => goTo("who"), 300);
    return;
  }
  if (target.tagName === "A") return;
  event.preventDefault();
  switch (action) {
    case "help": state.helpOpen = true; return render();
    case "help_close": if (event.target.closest(".sheet") && target.classList.contains("sheet-back")) return; state.helpOpen = false; return render();
    case "language": applyLanguage(otherLanguage()); return render();
    case "back": return backButton();
    case "next": return next();
    case "pick": return pick(target.dataset.field, json(target.dataset.value), false);
    case "toggle": return pick(target.dataset.field, json(target.dataset.value), true);
    case "take": return take(target.dataset.kind, target.dataset.room);
    case "retake": return keepPhoto(false);
    case "keep": return keepPhoto(true);
    case "gps": state.moving = false; return findLocation();
    case "move_pin": state.moving = true; return render();
    case "media": {
      const granted = target.dataset.value === "true";
      await change((d) => {
        d.consents[MEDIA_PURPOSE] = granted;
        d.consentAt[MEDIA_PURPOSE] = new Date().toISOString();
        d.done.photos_ok = true;
        if (d.problem?.where === "photos") d.problem = null;
      });
      return goTo(granted ? "photos" : "note");
    }
    case "later": {
      const digits = PHONE_DIGITS(app.querySelector('[data-field="phone"]')?.value ?? state.draft.a.phone);
      if (digits.length === 10) await change((d) => (d.a.phone = digits));
      return show("list");
    }
    case "change": state.returnToCheck = state.draft.step === "check"; return goTo(target.dataset.step);
    case "fix": state.returnToCheck = true; return goTo(stepFor(target.dataset.step, state.draft));
    case "send": return send();
    case "voice_play": return togglePlay(target.dataset.id);
    case "fix_voice": return playFixVoice();
    case "voice_delete": return deleteVoice(target.dataset.id);
    case "room": return showRoom(target.dataset.room);
    case "media_delete": return deleteMedia(target.dataset.id);
    case "new": return startNew();
    case "open": return open(target.dataset.ref);
    case "open_server": return openServer(target.dataset.ref);
    case "list": return show("list");
    case "try_now": await syncNow(state.me?.user); return afterSync();
    case "signin": return signIn();
    case "signout": return signOut(false);
    case "signout_now": return signOut(true);
    default: return undefined;
  }
});

app.addEventListener("input", (event) => {
  const input = event.target.closest("[data-field]");
  if (input && ["INPUT", "TEXTAREA"].includes(input.tagName) && input.type !== "file" && input.type !== "date") typed(input);
});

app.addEventListener("change", (event) => {
  if (event.target.type === "date") typed(event.target);
});

app.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && state.view === "signin" && event.target.dataset.field === "password") signIn();
  // "Hold to speak" from a keyboard: hold Space or Enter on the mic.
  if ([" ", "Enter"].includes(event.key) && event.target.dataset.action === "voice_hold") {
    event.preventDefault();
    if (!event.repeat) holdToSpeak();
  }
});

app.addEventListener("keyup", (event) => {
  if ([" ", "Enter"].includes(event.key) && event.target.dataset.action === "voice_hold") voice.release();
});

/* "Hold to speak": the finger down on the mic starts, the finger up anywhere stops. A long press
 * must not open the phone's menu or select text (team.css also turns those off on the mic). */
app.addEventListener("pointerdown", (event) => {
  if (!event.target.closest('[data-action="voice_hold"]') || event.button > 0) return;
  event.preventDefault();
  holdToSpeak();
});
app.addEventListener("contextmenu", (event) => {
  if (event.target.closest('[data-action="voice_hold"]')) event.preventDefault();
});
for (const name of ["pointerup", "pointercancel", "blur"]) window.addEventListener(name, () => voice.release());
document.addEventListener("visibilitychange", () => {
  if (document.hidden) leaveVoice(); // the screen went off or another app opened: keep what was said
});

window.addEventListener("online", () => {
  state.banner = "back";
  state.online = true;
  renderSoon();
  syncNow(state.me?.user).then(afterSync);
});

window.addEventListener("offline", () => {
  state.banner = "offline";
  state.online = false;
  state.moving = false; // moving the pin needs the street map
  renderSoon();
});

async function afterSync() {
  if (state.banner === "back" && !syncStatus.offline) state.banner = null;
  if (syncStatus.offline) state.banner = "offline";
  if (syncStatus.signedOut && state.view !== "signin") {
    state.signin = { again: true };
    return show("signin");
  }
  if (state.view === "list") {
    await loadList();
    return renderSoon();
  }
  if (state.draft) {
    await loadDraft(state.draft.ref);
    if (!state.draft) return show("list");
    state.waiting = await waitingCount(state.me?.user);
    // The server refused photos (the owner's permission is not on record): say so at once (F1-23),
    // once per refusal, so Back still leads away from it.
    const problem = state.draft.problem;
    const seen = `${state.draft.ref}:${problem?.rev}`;
    if (problem?.where === "photos" && state.view === "step" && state.consentShown !== seen) {
      state.consentShown = seen;
      return show("consent");
    }
    renderSoon();
  }
}

onSync(async (event) => {
  if (event.sent) {
    await refreshFromServer();
  }
  if (!state.sending) afterSync();
});

/* ---- Start ----------------------------------------------------------------------------------------- */

async function start() {
  let language = "en";
  try {
    language = localStorage.getItem("tolet-team-lang") || "en";
  } catch {
    /* private mode */
  }
  applyLanguage(language);
  render();
  if ("serviceWorker" in navigator && body.dataset.worker) {
    navigator.serviceWorker.register(body.dataset.worker, { scope: "/team/" }).catch((error) => console.warn(error));
  }
  navigator.storage?.persist?.().catch(() => false); // ask the browser not to clear the drafts
  state.me = await store.getMeta("me");
  state.areas = (await store.getMeta("areas", [])) || [];
  if (!navigator.onLine) state.banner = "offline";
  try {
    const me = await api("GET", "team/me");
    await signedIn(me);
    return;
  } catch (error) {
    if (error instanceof Offline && state.me) {
      state.banner = "offline";
      await show("list");
      return;
    }
    if (error instanceof Refused && error.code === "no_role") state.signin = { error: screens.errorText("no_role") };
    else if (state.me) state.signin = { again: true };
    await show("signin");
  }
}

start();

// For the end-to-end test and for support: what the app knows, without the owner's number.
window.toletTeam = {
  version: body.dataset.version,
  today: todayIso,
  steps: STEPS,
  state: () => ({
    view: state.view,
    ref: state.draft?.ref || null,
    onServer: Boolean(state.draft?.server),
    step: state.draft?.step || null,
    waiting: state.waiting,
    problem: state.draft?.problem?.code || null,
    missing: state.draft ? missing(state.draft, state.files) : null,
    canRecord: state.canRecord,
    voice: state.voice.status,
    playing: Boolean(state.playing),
    fixVoice: state.fixVoice.status || state.fixVoice.error || null,
    mapReady: state.mapReady,
    moving: state.moving,
    // How far the pin was moved by hand from the phone's location (metres), or null.
    movedBy: state.draft?.a.location?.moved && state.draft.a.gps ? distanceM(state.draft.a.gps, state.draft.a.location) : null,
    room: state.view === "room" ? state.room : null,
    // The open board's files as the screens show them (P3-I18): from our side or this phone,
    // and whether a picture shows. No numbers, no links.
    files: state.files.map((f) => ({ kind: f.kind, room: f.room, state: f.state, fromServer: Boolean(f.fromServer), picture: Boolean(f.url) })),
  }),
  /** What is playing now: how far it got (seconds), so the test hears it play. */
  audio: () => (player ? { time: player.currentTime, duration: player.duration, paused: player.paused } : null),
  /** Files still to send or delete (voice notes too), and the voice note of the open board. */
  pending: async () => ({
    count: await pendingCount(state.me?.user),
    voice: (state.draft ? await store.filesOf(state.draft.ref) : [])
      .filter((f) => f.kind === "voice_note")
      .map((f) => ({ state: f.state, seconds: f.seconds, type: f.type, size: f.size, onServer: Boolean(f.media), hasSound: Boolean(f.blob) })),
  }),
};
