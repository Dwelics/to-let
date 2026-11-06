/* The simple review screen (P3-I11, the F5 designs): state, taps and the review API. Screens
 * are in screens.js; the parts, words and formats are the team app's (static/team).
 *
 * Rules kept here: one home at a time, the longest-waiting first; every decision is one call
 * to the review API, which goes through the same lifecycle as the back office; the board
 * photo, the voice note and the owner's number open only through logged calls, never kept
 * on the phone; nothing is saved on the phone except the language. */
import { Offline, Refused, api, signedOut } from "../team/api.js";
import { getLanguage, otherLanguage, setLanguage } from "../team/i18n.js";
import * as screens from "./screens.js";

const app = document.getElementById("app");
const body = document.body;

const state = {
  view: "boot",
  me: null,
  queue: null,
  home: null,
  picked: null, // the photo shown big: a photo's id, or "board"
  boardUrl: null, // a short-lived link, only after the reviewer opened the board photo
  playing: null, // the voice note playing now
  form: {}, // the answers of the open form (reason, note, check)
  done: null, // after a decision: {state, left, next}
  phone: null, // the owner's number, only on the call screen
  error: null, // {code, missing} from the server, shown as copy-deck words
  message: null, // a copy-deck key: what just worked
  helpOpen: false,
  busy: false,
  signin: {},
};

/* ---- Drawing ---------------------------------------------------------------------------- */

function build() {
  switch (state.view) {
    case "signin": return screens.signinScreen(state);
    case "queue": return screens.queueScreen(state);
    case "home": return screens.homeScreen(state);
    case "fix": return screens.fixScreen(state);
    case "reject": return screens.rejectScreen(state);
    case "remove": return screens.removeScreen(state);
    case "rented": return screens.rentedScreen(state);
    case "done": return screens.doneScreen(state);
    case "more": return screens.moreScreen(state);
    case "too_old": return screens.tooOldScreen(state);
    case "call": return screens.callScreen(state);
    case "check": return screens.checkScreen(state);
    default: return screens.bootScreen(state);
  }
}

function render() {
  const screen = build();
  const lang = getLanguage();
  // The note box keeps what was typed when the language changes (the form holds it).
  app.innerHTML =
    `<div class="screen" lang="${lang}" data-screen="${screen.id}" data-kind="${screen.kind || "app"}"` +
    ` data-scroll="${screen.scroll ? 1 : 0}" data-steps-expected="0">` +
    `${screen.top}<div class="content${screen.tight ? " tight" : ""}">${screen.body}</div>` +
    `${screen.bottom ? `<div class="bottom">${screen.bottom}</div>` : ""}</div>` +
    (state.helpOpen ? screens.helpSheet(body.dataset.helpPhone) : "");
}

/* The phone's own Back button works like the screen's Back: each screen we open adds a
 * history entry, and going back pops one (the same way as the team app). */
let depth = 0;

function pushHistory() {
  try {
    history.pushState({ review: depth + 1 }, "");
    depth += 1;
  } catch {
    /* some browsers limit history changes: Back in the top bar still works */
  }
}

window.addEventListener("popstate", (event) => {
  const index = event.state?.review || 0;
  const backwards = index < depth;
  depth = index;
  if (backwards) back();
});

function backButton() {
  if (depth > 0) history.back();
  else back();
}

const ROOT_VIEWS = ["queue", "signin", "boot", "done"];

function show(view, { push = !ROOT_VIEWS.includes(view), keepMessage = false } = {}) {
  stopPlaying();
  if (push && view !== state.view) pushHistory();
  state.view = view;
  if (view !== "call") state.phone = null; // the owner's number lives only on the call screen
  if (!keepMessage) state.message = null;
  render();
  window.scrollTo(0, 0);
  app.querySelector(".content")?.scrollTo(0, 0);
}

/** Back: a form goes back to its home, a home back to the list. */
function back() {
  state.error = null;
  state.helpOpen = false;
  if (["fix", "reject", "remove", "rented", "more", "too_old", "call", "check"].includes(state.view)) {
    state.phone = null; // the number is not kept once the call screen closes
    return show("home", { push: false });
  }
  if (state.view === "home" || state.view === "done") return openQueue();
  return undefined;
}

/* ---- Talking to the server ------------------------------------------------------------- */

/** The answer of ask() when the session ended: the sign-in screen is already open. */
const SIGNED_OUT = Symbol("signed out");

/** One call; a refusal becomes state.error (shown as words) and null; "signed out" opens the
 * sign-in screen and answers SIGNED_OUT, so the caller stops. */
async function ask(method, path, payload) {
  state.busy = true;
  try {
    return await api(method, `review/${path}`, payload);
  } catch (error) {
    if (signedOut(error)) {
      state.signin = { again: true };
      show("signin");
      return SIGNED_OUT;
    }
    if (error instanceof Offline) {
      state.error = { code: "network" };
    } else if (error instanceof Refused) {
      state.error = { code: error.code, missing: error.body?.missing || [] };
    } else {
      throw error;
    }
    return null;
  } finally {
    state.busy = false;
  }
}

async function openQueue() {
  state.home = null;
  state.done = null;
  const queue = await ask("GET", "queue");
  if (queue === SIGNED_OUT) return;
  if (queue) {
    state.queue = queue;
    state.error = null;
  }
  show("queue");
}

async function openHome(id) {
  if (!id) return openQueue();
  state.error = null;
  const home = await ask("POST", `homes/${id}/open`);
  if (home === SIGNED_OUT) return;
  if (!home) {
    // Opening failed (someone else decided it, or no internet): say so on the list.
    const queue = await ask("GET", "queue");
    if (queue === SIGNED_OUT) return;
    if (queue) state.queue = queue;
    return show("queue");
  }
  state.home = home;
  state.picked = null;
  state.boardUrl = null;
  show("home");
}

/** After a decision: the done screen (F5-06), or the error on the screen we are on. */
async function decide(path, payload) {
  if (state.busy) return;
  state.error = null;
  const answer = await ask("POST", `homes/${state.home.id}/${path}`, payload);
  if (answer === SIGNED_OUT) return;
  if (!answer) {
    if (state.error?.code === "confirmation_too_old") {
      state.error = null;
      return show("too_old");
    }
    return render();
  }
  state.done = answer;
  state.queue = null;
  show("done");
}

/** A rare action that keeps the home open (a fresh answer, a check): back to the home. */
async function refresh(path, payload, message) {
  if (state.busy) return;
  state.error = null;
  const home = await ask("POST", `homes/${state.home.id}/${path}`, payload);
  if (home === SIGNED_OUT) return;
  if (!home) return render();
  state.home = home;
  state.message = message;
  show("home", { push: false, keepMessage: true });
}

/* ---- The board photo and the voice note: through the logged views ------------------------------ */

async function openBoard() {
  const board = state.home?.board;
  if (!board) return;
  const answer = await ask("POST", `homes/${state.home.id}/media/${board.id}/board`);
  if (answer === SIGNED_OUT) return;
  if (!answer) return render();
  state.boardUrl = answer.url;
  state.picked = "board";
  render();
}

let player = null;

async function togglePlay(id) {
  const playing = state.playing === id;
  stopPlaying();
  if (playing) return render();
  const answer = await ask("POST", `homes/${state.home.id}/media/${id}/voice`);
  if (answer === SIGNED_OUT) return;
  if (!answer) return render();
  player = new Audio(answer.url); // our storage: the page's media-src allows it
  state.playing = id;
  const ended = () => {
    if (state.playing !== id) return;
    player = null;
    state.playing = null;
    render();
  };
  player.addEventListener("ended", ended);
  player.addEventListener("error", ended);
  player.play().catch(ended);
  render();
}

function stopPlaying() {
  player?.pause();
  player = null;
  state.playing = null;
}

/* ---- The owner's number (an audited "Show") ------------------------------------------------- */

async function callOwner() {
  state.error = null;
  state.phone = null;
  const answer = await ask("POST", `homes/${state.home.id}/owner-phone`);
  if (answer === SIGNED_OUT) return;
  if (!answer) return render();
  state.phone = answer.phone;
  show("call");
}

/* ---- Forms ----------------------------------------------------------------------------------- */

function openForm(view, form = {}) {
  state.form = form;
  state.error = null;
  show(view);
}

function sendReason(path) {
  if (!state.form.reason) {
    state.form.missing = true;
    return render();
  }
  return decide(path, { reason: state.form.reason, note: (state.form.note || "").trim() });
}

function saveCheck() {
  const f = state.form;
  const needsPaper = f.level === "l2_document_checked" && f.result === "passed";
  if (!f.level || !f.result || (needsPaper && !f.document_type)) {
    f.missing = true;
    return render();
  }
  const payload = { level: f.level, result: f.result, document_type: needsPaper ? f.document_type : "" };
  return refresh("check", payload, "review.check.saved");
}

/* ---- Signing in and out ---------------------------------------------------------------------- */

async function signIn() {
  const username = app.querySelector('[data-field="username"]')?.value.trim() || "";
  const password = app.querySelector('[data-field="password"]')?.value || "";
  state.signin = { ...state.signin, username, busy: true, error: "" };
  render();
  const attempt = () => api("POST", "review/signin", { username, password });
  try {
    let me;
    try {
      me = await attempt();
    } catch (error) {
      if (!(error instanceof Refused && error.code === "permission_denied")) throw error;
      await api("GET", "review/me").catch(() => null); // no CSRF cookie yet: get one, try again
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
  if (!storedLanguage() && me.language) applyLanguage(me.language);
  state.signin = {};
  await openQueue();
}

async function signOut() {
  await api("POST", "review/signout", {}).catch(() => null);
  state.me = null;
  state.queue = null;
  state.home = null;
  state.signin = {};
  show("signin");
}

/* ---- Language and help ----------------------------------------------------------------------- */

const LANGUAGE_KEY = "tolet-team-lang"; // the same choice as the team app (one browser)

function storedLanguage() {
  try {
    return localStorage.getItem(LANGUAGE_KEY);
  } catch {
    return null;
  }
}

function applyLanguage(language) {
  setLanguage(language);
  try {
    localStorage.setItem(LANGUAGE_KEY, language);
  } catch {
    /* private mode: the language is still used for this visit */
  }
}

/* ---- Events ---------------------------------------------------------------------------------- */

app.addEventListener("click", async (event) => {
  const target = event.target.closest("[data-action]");
  if (!target || !app.contains(target)) return;
  const { action } = target.dataset;
  if (target.tagName === "A") return; // the phone's dialler (tel:) or WhatsApp
  event.preventDefault();
  switch (action) {
    case "help": state.helpOpen = true; return render();
    case "help_close": if (event.target.closest(".sheet") && target.classList.contains("sheet-back")) return; state.helpOpen = false; return render();
    case "language": applyLanguage(otherLanguage()); return render();
    case "back": return backButton();
    case "signin": return signIn();
    case "signout": return signOut();
    case "refresh": return openQueue();
    case "list": return openQueue();
    case "start": return openHome(state.queue?.homes?.[0]?.id);
    case "open": return openHome(target.dataset.id);
    case "next": return openHome(state.done?.next);
    case "pick": state.picked = target.dataset.id; return render();
    case "board": return openBoard();
    case "voice": return togglePlay(target.dataset.id);
    case "approve": return decide("approve", {});
    case "send_back": return openForm("fix");
    case "reject": return openForm("reject");
    case "more": state.error = null; return show("more");
    case "call": return callOwner();
    case "rented": return openForm("rented");
    case "remove": return openForm("remove");
    case "check": return openForm("check");
    case "reason": state.form.reason = target.dataset.value; state.form.missing = false; return render();
    case "form": state.form[target.dataset.field] = target.dataset.value; return render();
    case "send_back_now": return sendReason("send-back");
    case "reject_now": return sendReason("reject");
    case "remove_now": return sendReason("remove");
    case "rented_now": return decide("rented", {});
    case "check_now": return saveCheck();
    case "still_free": return refresh("still-free", {}, "review.call.saved");
    case "not_free": state.phone = null; return openForm("reject", { reason: "not_available" });
    default: return undefined;
  }
});

app.addEventListener("input", (event) => {
  const input = event.target.closest('[data-field="note"]');
  if (input) state.form.note = input.value; // kept for Send back; no redraw while typing
});

app.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && state.view === "signin" && event.target.dataset.field === "password") signIn();
});

document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.playing) {
    stopPlaying();
    render();
  }
});

/* ---- Start ----------------------------------------------------------------------------------- */

async function start() {
  applyLanguage(storedLanguage() || "en");
  render();
  try {
    const me = await api("GET", "review/me");
    await signedIn(me);
  } catch (error) {
    if (error instanceof Refused && error.code === "no_role") state.signin = { error: screens.errorText("no_role") };
    show("signin");
  }
}

start();

// For the end-to-end test and for support: what the screen shows, never the owner's number.
window.toletReview = {
  state: () => ({
    view: state.view,
    home: state.home?.id || null,
    picked: state.picked,
    boardOpen: Boolean(state.boardUrl),
    playing: Boolean(state.playing),
    error: state.error?.code || null,
    message: state.message,
    done: state.done,
    hasPhone: Boolean(state.phone),
  }),
  /** The voice note playing now: how far it got (seconds), so the test hears it play. */
  audio: () => (player ? { time: player.currentTime, duration: player.duration, paused: player.paused } : null),
};
