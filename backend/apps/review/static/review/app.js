/* The simple review screen (P3-I11, the F5 designs): state, taps and the review API. Screens
 * are in screens.js; the parts, words and formats are the team app's (static/team).
 *
 * Rules kept here: one home at a time, the longest-waiting first; every decision is one call
 * to the review API, which goes through the same lifecycle as the back office; the board
 * photo, the voice note and the owner's number open only through logged calls, never kept
 * on the phone; nothing is saved on the phone except the language. The reviewer's spoken note
 * (F5-04, P3-I17) stays in memory until Send back, then goes to our storage and the decision
 * carries its id. */
import { Offline, Refused, api, putFile, signedOut } from "../team/api.js";
import { getLanguage, otherLanguage, setLanguage } from "../team/i18n.js";
import * as voice from "../team/voice.js";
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
  playing: null, // the voice note playing now ("mine" = the reviewer's own spoken note)
  canRecord: voice.canRecord(), // F5-04 offers "Hold to speak" only where this browser records
  form: {}, // the answers of the open form (reason, note, check; voice, recording, voiceId)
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
  fitNote(app.querySelector('[data-field="note"]')); // a redraw keeps the box as big as its words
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
  voice.release(); // leaving the form ends a recording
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
let playerBlobUrl = null; // the object URL of the reviewer's own recording while it plays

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
  if (playerBlobUrl) URL.revokeObjectURL(playerBlobUrl);
  playerBlobUrl = null;
  player = null;
  state.playing = null;
}

/* ---- The reviewer's spoken note (F5-04, P3-I17) ------------------------------------------- */

/** The finger went down on "Hold to speak". Only the button and its line change while it is
 * down (a redraw would lose the finger). */
function holdVoice() {
  if (state.view !== "fix" || !state.canRecord || voice.isBusy() || state.form.recording) return;
  stopPlaying();
  const form = state.form;
  voice.hold({
    tick(seconds) {
      form.voice = { status: "recording", seconds };
      showVoiceLine(form.voice);
    },
    done(result) {
      if (result.short) form.voice = { status: "short" };
      else {
        form.voice = { status: "idle" };
        form.recording = result; // {blob, type, seconds}
        form.voiceId = null;
      }
      if (state.form === form && state.view === "fix") render();
    },
    refused() {
      form.voice = { status: "no_mic" };
      if (state.form === form && state.view === "fix") render();
    },
  });
}

function showVoiceLine(status) {
  app.querySelector('[data-action="voice_hold"]')?.classList.toggle("on", status.status === "recording");
  const line = app.querySelector("[data-voice-label]");
  if (!line) return;
  line.textContent = screens.voiceLine(status);
  line.hidden = !line.textContent;
}

function playMine() {
  const recording = state.form.recording;
  const playing = state.playing === "mine";
  stopPlaying();
  if (playing || !recording) return render();
  playerBlobUrl = URL.createObjectURL(recording.blob); // a blob: the page's media-src allows it
  player = new Audio(playerBlobUrl);
  state.playing = "mine";
  const ended = () => {
    if (state.playing !== "mine") return;
    stopPlaying();
    render();
  };
  player.addEventListener("ended", ended);
  player.addEventListener("error", ended);
  player.play().catch(ended);
  return render();
}

function deleteMine() {
  stopPlaying();
  const sent = state.form.voiceId;
  state.form.recording = null;
  state.form.voiceId = null;
  state.form.voice = { status: "idle" };
  // Already on the server (a Send back that then failed): remove it there too.
  if (sent) api("DELETE", `media/${sent}`).catch(() => null);
  render();
}

/** Send the spoken note to our storage (start -> PUT -> finish, ADR-0004). True when the
 * server has it (its id in state.form.voiceId); false with state.error set. */
async function sendRecording() {
  const form = state.form;
  const recording = form.recording;
  state.busy = true;
  try {
    const started = await api("POST", `listings/${state.home.id}/media`, {
      kind: "review_note",
      content_type: voice.baseType(recording.type),
      size_bytes: recording.blob.size,
    });
    if (!(await putFile(started.upload, recording.blob))) {
      state.error = { code: "voice_note_missing" };
      return false;
    }
    const finished = await api("POST", `media/${started.media.id}/finish`);
    if (finished.media?.status === "failed") {
      form.recording = null;
      form.voice = { status: "failed" };
      return false;
    }
    form.voiceId = started.media.id;
    return true;
  } catch (error) {
    if (signedOut(error)) {
      state.signin = { again: true };
      show("signin");
      return false;
    }
    state.error = { code: error instanceof Offline ? "network" : error.code || "server" };
    return false;
  } finally {
    state.busy = false;
  }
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

async function sendReason(path) {
  if (state.busy) return undefined;
  if (!state.form.reason) {
    state.form.missing = true;
    return render();
  }
  const payload = { reason: state.form.reason, note: (state.form.note || "").trim() };
  if (path === "send-back" && state.form.recording) {
    state.error = null;
    stopPlaying();
    // Sent once: after a failed Send back, a second try reuses the note already on the server.
    if (!state.form.voiceId && !(await sendRecording())) {
      return state.view === "fix" ? render() : undefined;
    }
    payload.voice = state.form.voiceId;
  }
  return decide(path, payload);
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
  // Try To-Let's tour (demo mode): /review/#home=<id> opens the visitor's own home at once.
  const wanted = /^#home=([a-z0-9]{6,20})$/.exec(location.hash);
  if (wanted) {
    history.replaceState(null, "", location.pathname + location.search);
    if (state.queue?.homes?.some((home) => home.id === wanted[1])) await openHome(wanted[1]);
  }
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
    case "voice_hold": return undefined; // pointerdown and pointerup do the work
    case "my_voice": return playMine();
    case "my_voice_delete": return deleteMine();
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
  if (!input) return;
  state.form.note = input.value; // kept for Send back; no redraw while typing
  fitNote(input);
});

/** The note box grows with the words (it starts small on F5-04). A size set from JavaScript is
 * allowed by the page's CSP (a style attribute written into the HTML would not be). */
function fitNote(input) {
  if (!input?.value) return;
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight + 2}px`;
}

app.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && state.view === "signin" && event.target.dataset.field === "password") signIn();
  // "Hold to speak" from a keyboard: Space or Enter held down on the button.
  if ([" ", "Enter"].includes(event.key) && event.target.closest?.('[data-action="voice_hold"]')) {
    event.preventDefault();
    if (!event.repeat) holdVoice();
  }
});

app.addEventListener("keyup", (event) => {
  if ([" ", "Enter"].includes(event.key) && event.target.closest?.('[data-action="voice_hold"]')) voice.release();
});

app.addEventListener("pointerdown", (event) => {
  if (!event.target.closest('[data-action="voice_hold"]')) return;
  event.preventDefault(); // no text selection or phone menu under a long press
  holdVoice();
});
// The finger up anywhere (or the window losing focus) stops the recording.
for (const name of ["pointerup", "pointercancel", "blur"]) window.addEventListener(name, () => voice.release());

document.addEventListener("visibilitychange", () => {
  if (document.hidden) voice.release(); // the screen going off ends a recording (kept if long enough)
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
    voice: state.form.voice?.status || "idle",
    recording: state.form.recording
      ? { seconds: state.form.recording.seconds, type: state.form.recording.type }
      : null,
    voiceSent: Boolean(state.form.voiceId),
  }),
  /** The voice note playing now: how far it got (seconds), so the test hears it play. */
  audio: () => (player ? { time: player.currentTime, duration: player.duration, paused: player.paused } : null),
};
