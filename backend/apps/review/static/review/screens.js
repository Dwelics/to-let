/* The screens of the simple review screen (P3-I11), built to the approved F5 designs
 * (docs/screens/designs/F5-simple-review/README.md). Each returns {id, top, body, bottom} and
 * how the design checks should read it (kind, scroll). Pure drawing: app.js keeps the state
 * and handles the taps. Every word comes from the copy deck through t() (D-36); the server
 * sends codes and numbers only. The parts are the team app's (static/team/ui.js). */
import { formatDate, has, inr, months, otherLanguage, t } from "../team/i18n.js";
import {
  box, button, chip, esc, fact, field, icon, link, linkAsButton, p, rowItem, thumbIcon, title, topbar,
} from "../team/ui.js";

const otherWord = () => ({ lang: otherLanguage(), text: t("common.lang_switch") });
const top = (options = {}) => topbar({ ...options, otherLanguageWord: otherWord() });

/** The words of an API error code (D-36): error.<code>, else a plain "try again". */
export function errorText(code, missing = []) {
  if (code === "incomplete" && missing.length) return t("error.incomplete", { items: missingWords(missing) });
  return has(`error.${code}`) ? t(`error.${code}`) : t("error.server");
}

function missingWords(items) {
  return items
    .map((item) => (item.code === "photos" ? t("missing.photos", { n: item.count }) : t(`missing.${item.code}`)))
    .join(", ");
}

/** "3 hours ago" from minutes (the server counts them, so the phone's clock doesn't matter). */
export function ago(minutes) {
  const hours = Math.floor((minutes || 0) / 60);
  if (hours < 1) return t("fmt.just_now");
  if (hours === 1) return t("fmt.hour_ago");
  if (hours < 24) return t("fmt.hours_ago", { n: hours });
  const days = Math.floor(hours / 24);
  return days === 1 ? t("fmt.yesterday") : t("fmt.days_ago", { n: days });
}

/** "today" / "yesterday" / "9 days ago" from whole days. */
function daysAgo(days) {
  if (!days) return t("fmt.today");
  return days === 1 ? t("fmt.yesterday") : t("fmt.days_ago", { n: days });
}

const bhk = (code) => (code ? t(`choice.bhk.${code}`) : "");
const roomName = (room, number) => (room ? `${t(`choice.room.${room}`)}${number > 1 ? ` ${number}` : ""}` : "");

/* ---- Sign-in, help ---------------------------------------------------------------------- */

export function bootScreen() {
  return { id: "boot", kind: "list", top: top({ back: false, team: true }), body: p(t("common.please_wait")) };
}

export function signinScreen(state) {
  const s = state.signin || {};
  return {
    id: "signin",
    top: top({ back: false, team: true }),
    body:
      title(t("capture.signin.title")) +
      (s.again ? box("info", "login", esc(t("capture.signin.again"))) : "") +
      field(t("capture.signin.name"), "username", s.username || "", { kind: "username" }) +
      field(t("capture.signin.password"), "password", "", { kind: "password", error: s.error || "" }) +
      // Demo mode only (ADR-0010 D-55): the one-tap sign-in on /demo/, no password.
      (document.body.dataset.demo === "1"
        ? `<div class="links-left"><a class="btn-link" href="/demo/">${icon("login")}<span>${esc(t("demo.team_link"))}</span></a></div>`
        : ""),
    bottom: button("primary", "login", s.busy ? t("common.please_wait") : t("capture.signin.go"), { action: "signin" }),
  };
}

/** SC-9: on every screen, the same place. Our team's number when it is set in .env. */
export function helpSheet(helpPhone) {
  const digits = String(helpPhone || "").replace(/\D/g, "");
  const actions = digits
    ? linkAsButton("call", "call", t("help.call"), `tel:+${digits}`).replace(" data-main", "") +
      `<a class="btn" href="https://wa.me/${esc(digits)}" target="_blank" rel="noopener">${icon("chat")}<span>${esc(t("help.whatsapp"))}</span></a>`
    : "";
  return `<div class="sheet-back" data-action="help_close"><div class="sheet" role="dialog" aria-modal="true" aria-labelledby="help-title">
    <h1 class="title" id="help-title">${esc(t("help.title"))}</h1>${actions}${p(t("help.hours"), "muted")}
    ${button("outline", "close", t("common.close"), { action: "help_close" })}</div></div>`;
}

/* ---- F5-01 Homes to check ----------------------------------------------------------------- */

/** Demo mode only: the way back to Try To-Let's tour (ADR-0011 §4). */
function demoBack() {
  return document.body.dataset.demo === "1"
    ? `<div class="links-left"><a class="btn-link" href="/demo/" data-demo-back>${icon("arrow_back")}<span>${esc(t("demo.back_to_try"))}</span></a></div>`
    : "";
}

export function queueScreen(state) {
  const q = state.queue || { count: 0, homes: [] };
  const signout = `<div class="links">${link("logout", t("capture.signout"), { action: "signout" })}</div>` + demoBack();
  const problem = state.error ? box("danger", "warning", esc(errorText(state.error.code))) : "";
  if (!q.count) {
    return {
      id: "F5-01-empty",
      top: top({ back: false, team: true }),
      body: title(t("review.queue.title")) + problem + `<div class="center gap">${icon("task_alt", "big-icon ok")}${p(t("review.queue.empty"))}</div>`,
      bottom: button("primary", "refresh", t("review.queue.refresh"), { action: "refresh" }) + signout,
    };
  }
  const rows = q.homes.map((home) =>
    rowItem(
      thumbIcon("home"),
      `${bhk(home.bhk)} · ${home.area}`,
      "person",
      home.posted
        ? `${t(`review.posted.${home.posted}`)} · ${ago(home.waiting_minutes)}`
        : t("review.queue.added_by", { staff: home.added_by || "-", when: ago(home.waiting_minutes) }),
      "muted",
      { action: "open", id: home.id },
    ),
  );
  return {
    id: "F5-01",
    scroll: q.homes.length > 3,
    top: top({ back: false, team: true }),
    body:
      title(t("review.queue.title")) + problem +
      `<div class="fact-big">${esc(q.count === 1 ? t("review.queue.one") : t("review.queue.count", { n: q.count }))}</div>` +
      p(t("review.queue.oldest", { when: ago(q.oldest_minutes) }), "muted") +
      `<div class="rows">${rows.join("")}</div>`,
    bottom: button("primary", "play_arrow", t("review.queue.start"), { action: "start" }) + signout,
  };
}

/* ---- F5-02 / F5-03 One home ----------------------------------------------------------------- */

const ROOM_ICON = { hall: "weekend", bedroom: "bed", kitchen: "kitchen", bathroom: "bathtub" };

/** A warning from the server (codes + numbers) as one plain sentence (copy deck). */
export function warningText(w) {
  switch (w.code) {
    case "old_answer":
      return w.days === null ? t("error.confirmation_too_old") : t("review.warn.old_answer", { n: w.days });
    case "incomplete": return t("error.incomplete", { items: missingWords(w.missing || []) });
    case "same_photo": return t("review.warn.same_photo");
    case "far_photo": {
      const km = w.metres >= 1000;
      const distance = km ? t("fmt.km", { n: (w.metres / 1000).toFixed(1) }) : t("fmt.metres", { n: w.metres });
      return t("review.warn.far_photo", { distance });
    }
    case "same_place": return t("review.warn.same_place", { bhk: bhk(w.bhk) });
    case "pin_outside": return t("review.warn.pin_outside", { area: w.area });
    case "same_number": return w.homes === 1 ? t("review.warn.same_number_one") : t("review.warn.same_number", { n: w.homes });
    case "quality": return t(`quality.${w.flag}`, { room: roomName(w.room) || t("choice.media_kind.photo") });
    // Why the automatic checks sent a home posted on the website to a person (ADR-0011 D-64).
    case "posted": return has(`review.problem.${w.problem}`) ? t(`review.problem.${w.problem}`) : "";
    default: return "";
  }
}

function availabilityText(a) {
  if (a.state === "available_now") return t("availability.available_now");
  if (a.state === "available_from") return t("availability.available_from", { date: formatDate(a.date) });
  if (a.state === "occupied_until") return t("availability.occupied_until", { date: formatDate(a.date) });
  return has(`availability.${a.state}`) ? t(`availability.${a.state}`) : t("availability.unknown");
}

/** The photos seekers will see, big, then the small ones; the board photo opens only through a
 * logged call (team only, ADR-0004), so it shows as a lock until the reviewer taps it. */
function gallery(home, state) {
  const items = home.photos || [];
  const pick = state.picked;
  const current = pick === "board" ? null : items.find((x) => x.id === pick) || items[0];
  let big = "";
  if (pick === "board" && state.boardUrl) {
    big = `<div class="photo big"><img src="${esc(state.boardUrl)}" alt="${esc(t("review.home.board_tag"))}"></div>` + p(t("review.home.board_tag"), "muted center-text");
  } else if (current?.kind === "clip" && current.clip) {
    big = `<div class="photo big"><video src="${esc(current.clip)}" poster="${esc(current.display || "")}" controls preload="none" playsinline aria-label="${esc(t("choice.media_kind.clip"))}"></video></div>` + p(`${t("choice.media_kind.clip")} · ${roomName(current.room, current.room_number)}`, "muted center-text");
  } else if (current) {
    big = `<div class="photo big"><img src="${esc(current.display || current.thumb || "")}" alt="${esc(roomName(current.room, current.room_number))}"></div>` + p(roomName(current.room, current.room_number), "muted center-text");
  }
  const thumbs = items.map((item) => {
    const name = item.kind === "clip" ? `${t("choice.media_kind.clip")} · ${roomName(item.room, item.room_number)}` : roomName(item.room, item.room_number);
    const on = item.id === current?.id && pick !== "board";
    const picture = item.thumb ? `<img src="${esc(item.thumb)}" alt="">` : icon(ROOM_ICON[item.room] || "photo_camera");
    return `<button type="button" class="tile${on ? " on" : ""}" data-action="pick" data-id="${esc(item.id)}" aria-label="${esc(name)}" aria-pressed="${on}">${picture}${item.kind === "clip" ? `<span class="tile-mark">${icon("videocam")}</span>` : ""}</button>`;
  });
  if (home.board) {
    const on = pick === "board";
    thumbs.push(`<button type="button" class="tile lock${on ? " on" : ""}" data-action="board" aria-label="${esc(t("review.home.board_tag"))}" aria-pressed="${on}">${icon("lock")}</button>`);
  }
  const boardNote = home.board && pick !== "board" ? fact("lock", t("review.home.board_tag"), "muted") : "";
  return big + (thumbs.length ? `<div class="tiles">${thumbs.join("")}</div>` : "") + boardNote;
}

function price(l) {
  if (l.listing_type === "lease") {
    if (!l.lease_amount) return t("common.ask_owner");
    return l.lease_term_months ? t("listing.lease", { amount: inr(l.lease_amount), n: l.lease_term_months }) : t("fmt.money", { amount: inr(l.lease_amount) });
  }
  return l.rent_amount ? t("listing.rent", { amount: inr(l.rent_amount) }) : t("common.ask_owner");
}

/** Known, none (0) or "Ask owner" (null), never silently blank (D-25). */
function value(amount, words) {
  if (amount === null || amount === undefined) return t("common.ask_owner");
  if (amount === 0) return t("common.none");
  return words(amount);
}

function costs(l) {
  const money = (n) => t("fmt.money", { amount: inr(n) });
  const rows = [];
  if (l.listing_type !== "lease") rows.push([t("listing.cost.deposit"), value(l.deposit_amount, money)]);
  rows.push([t("listing.cost.maintenance"), value(l.maintenance_amount, money)]);
  if (l.lister_role === "broker") rows.push([t("listing.cost.broker_fee"), value(l.brokerage_amount, money)]);
  rows.push([t("listing.cost.painting"), value(l.painting_charge_amount, money)]);
  if (l.other_charges_amount) rows.push([t("listing.cost.other"), money(l.other_charges_amount)]);
  rows.push([t("listing.cost.notice"), value(l.notice_period_months, months)]);
  rows.push([t("listing.cost.lock_in"), value(l.lock_in_months, months)]);
  return `<div class="costs">${rows.map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("")}</div>`;
}

const tag = (name, words) => `<span class="tag">${icon(name)}<span>${esc(words)}</span></span>`;

function tags(home, l) {
  const out = [];
  const TENANT_ICON = { family: "family_restroom", bachelor_men: "person", bachelor_women: "person" };
  for (const type of l.tenant_types || []) out.push(tag(TENANT_ICON[type] || "person", t(`choice.tenant_type.${type}`)));
  if (l.food_preference) out.push(tag("restaurant", t(`choice.food_preference.${l.food_preference}`)));
  if (l.pets_allowed !== null && l.pets_allowed !== undefined) out.push(tag("pets", t(l.pets_allowed ? "listing.pets_yes" : "listing.pets_no")));
  if (l.max_occupants) out.push(tag("groups", t("listing.max_people", { n: l.max_occupants })));
  for (const source of home.water_sources || []) out.push(tag("water_drop", t(`choice.water_source.${source}`)));
  if (home.has_bike_parking) out.push(tag("two_wheeler", t("listing.parking_bike")));
  if (home.has_car_parking) out.push(tag("directions_car", t("listing.parking_car")));
  if (home.has_bike_parking === false && home.has_car_parking === false) out.push(tag("block", t("listing.parking_none")));
  if (l.furnishing) out.push(tag("weekend", t(`choice.furnishing.${l.furnishing}`)));
  if (l.viewing_keys_with) out.push(tag("key", t("listing.keys", { who: t(`choice.keys_with.${l.viewing_keys_with}`) })));
  for (const time of l.viewing_times || []) out.push(tag("schedule", t(`visit.${time}`)));
  return out.length ? `<div class="tags">${out.join("")}</div>` : "";
}

/** Who lists an owner's or a caretaker's home (a broker's comes first: brokerFirst). */
function whoLists(l) {
  return l.lister_role === "caretaker" ? t("choice.lister_role.caretaker") : t("listing.by_owner");
}

/** D-47 (P4-I13): for a broker's home, who lists it and the fee come first, as seekers will
 * see them ("Broker · fee ₹0" when there is none); an unknown fee stops it being shown. */
function brokerFirst(l) {
  if (l.lister_role !== "broker") return "";
  const known = l.brokerage_amount !== null && l.brokerage_amount !== undefined;
  const words = known ? t("listing.by_broker", { amount: inr(l.brokerage_amount) }) : t("review.home.broker_fee_unknown");
  return box(known ? "info" : "warn", "handshake", `<span class="strong">${esc(words)}</span>`);
}

function facts(home) {
  const c = home.confirmed || {};
  const out = [];
  if (c.source === "owner_call") out.push(fact("call", t("review.home.owner_said", { when: daysAgo(c.days) })));
  else if (c.source && has(`trust.${c.source}`)) out.push(fact("call", t(`trust.${c.source}`, { when: daysAgo(c.days) })));
  out.push(fact("calendar_month", availabilityText(home.availability)));
  out.push(fact("signpost", t("review.home.found_on", { source: t(`choice.source.${home.listing.source}`) })));
  if (home.posted) out.push(fact("smartphone", t(`review.posted.${home.posted}`))); // ADR-0011
  if (home.listing.lister_role !== "broker") out.push(fact("person", whoLists(home.listing))); // a broker's: at the top
  if (home.pin?.inside) out.push(fact("check_circle", t("review.home.pin_ok", { area: home.pin.area }), "ok"));
  return out.join("");
}

/** The voice note's big play button (P3-I14): it plays through the logged view (app.js). */
function voiceRows(home, state) {
  return (home.voice_notes || [])
    .map((note) => {
      const playing = state.playing === note.id;
      const words = t("review.home.note", { seconds: note.seconds });
      const name = `${playing ? t("voice.stop") : t("voice.play")} · ${words}`;
      return `<button type="button" class="voice-big" data-action="voice" data-id="${esc(note.id)}" aria-label="${esc(name)}">${icon(playing ? "stop_circle" : "play_circle")}<span class="grow">${esc(words)}</span><span class="voice-cue">${icon(playing ? "stop_circle" : "play_arrow")}<span>${esc(playing ? t("voice.stop") : t("voice.play"))}</span></span></button>`;
    })
    .join("");
}

function homeTitle(home) {
  const parts = [bhk(home.home.bhk), home.home.home_type ? t(`choice.home_type.${home.home.home_type}`) : "", home.area];
  return parts.filter(Boolean).join(" · ");
}

function messageBox(state) {
  if (state.error) return box("danger", "warning", esc(errorText(state.error.code, state.error.missing)));
  if (state.message) return box("trust", "check_circle.fill", esc(t(state.message)));
  return "";
}

const decisions = () =>
  button("call", "visibility", t("review.publish"), { action: "approve" }) +
  `<div class="row">${button("outline", "undo", t("review.send_back"), { action: "send_back" })}${button("outline", "block", t("review.reject"), { action: "reject" }).replace('class="btn"', 'class="btn btn-outline-danger"')}</div>`;

export function homeScreen(state) {
  const home = state.home;
  const pos = home.position?.n ? p(t("review.home.position", { n: home.position.n, total: home.position.total }), "muted") : "";
  const warnings = (home.warnings || []).map((w) => box("warn", "warning", `<span>${esc(warningText(w))}</span>`)).join("");
  const note = home.note ? box("info", "edit_note", `<span class="strong">${esc(t("review.home.typed_note"))}</span><span>${esc(home.note)}</span>`) : "";
  const reviewing = home.can.approve;
  return {
    id: "F5-02",
    scroll: true,
    top: top(),
    body:
      pos + title(homeTitle(home)) + brokerFirst(home.listing) + messageBox(state) + warnings + gallery(home, state) +
      `<div class="fact-big">${esc(price(home.listing))}</div>` +
      facts(home) + voiceRows(home, state) + note + costs(home.listing) + tags(home.home, home.listing) +
      `<div class="links-left">${link("more_horiz", t("review.more"), { action: "more" })}</div>`,
    bottom: reviewing ? decisions() : button("primary", "list", t("review.done.to_list"), { action: "list" }),
  };
}

/* ---- F5-04 Send back, F5-05 Reject, remove (the same pattern) -------------------------------- */

const FIX_ICON = {
  missing_details: "edit_note", media_problem: "photo_camera", price_or_terms: "currency_rupee", wording: "text_fields", other: "more_horiz",
};

function reasonChips(reasons, picked, { stack = false, icons = {}, missing = false } = {}) {
  const group = reasons
    .map((reason) => chip(icons[reason] || null, t(`reason.${reason}`), picked === reason, { action: "reason", value: reason }))
    .join("");
  return `<div class="q${missing ? " missing" : ""}" data-input><div class="chips${stack ? " stack" : ""}">${group}</div>${missing ? `<p class="muted bad">${esc(t("capture.choose_first"))}</p>` : ""}</div>`;
}

/** The line under "Hold to speak": the count while recording, or what went wrong. app.js
 * changes only this line (and the button) while the finger is down, never the whole screen. */
export function voiceLine(voice = {}) {
  if (voice.status === "recording") {
    return `${t("voice.recording")} · ${t("voice.seconds", { seconds: Math.floor(voice.seconds || 0) })}`;
  }
  if (voice.status === "short") return t("voice.too_short");
  if (voice.status === "no_mic") return t("voice.no_mic");
  if (voice.status === "failed") return t("voice.failed");
  return "";
}

/** F5-04's "Hold to speak" (P3-I17): the reviewer's spoken note for the teammate. Only where
 * this browser can record (SC-8: hidden, not broken); the typed note is always right below.
 * Once spoken: Play / Stop and Delete; it goes to the server only with Send back. */
function spokenNote(state) {
  if (!state.canRecord) return "";
  const f = state.form;
  if (f.recording) {
    const words = t("voice.saved", { seconds: Math.max(1, Math.round(f.recording.seconds || 0)) });
    const playing = state.playing === "mine";
    const name = `${playing ? t("voice.stop") : t("voice.play")} · ${words}`;
    const play =
      `<button type="button" class="voice-play" data-action="my_voice" aria-label="${esc(name)}">` +
      `${icon(playing ? "stop_circle" : "play_circle")}<span>${esc(words)}</span></button>`;
    return `<div class="rowitem voice-row">${play}${link("delete", t("voice.delete"), { action: "my_voice_delete" }, "danger")}</div>`;
  }
  const voice = f.voice || {};
  const line = voiceLine(voice);
  const hold = button("outline", "mic", t("voice.hold"), { action: "voice_hold" }).replace(
    'class="btn"',
    `class="btn btn-small hold${voice.status === "recording" ? " on" : ""}"`,
  );
  const bad = ["short", "no_mic", "failed"].includes(voice.status) ? " bad" : "";
  return `<div class="q hold-q" data-input>${hold}<p class="muted${bad}" data-voice-label${line ? "" : " hidden"}>${esc(line)}</p></div>`;
}

export function fixScreen(state) {
  const f = state.form;
  return {
    id: "F5-04",
    top: top(),
    body:
      title(t("review.fix.title")) + messageBox(state) +
      reasonChips(state.home.can.send_back, f.reason, { stack: true, icons: FIX_ICON, missing: f.missing }) +
      spokenNote(state) +
      field(t("review.fix.note"), "note", f.note || "", { kind: "note" }),
    bottom: button("primary", "undo", t("review.fix.send"), { action: "send_back_now" }),
    tight: state.canRecord, // "Hold to speak" + 5 reason chips + the note fit one screen in Kannada too
  };
}

function finalScreen(state, { id, titleKey, reasons, confirmIcon, confirmKey, action }) {
  const f = state.form;
  return {
    id,
    tight: true, // 7 reason chips + the warning fit one screen in Kannada too
    top: top(),
    body:
      title(t(titleKey)) + messageBox(state) +
      (reasons ? reasonChips(reasons, f.reason, { missing: f.missing }) : "") +
      box("danger", "error", `<span class="strong">${esc(t("review.reject.final"))}</span>`),
    bottom:
      button("danger", confirmIcon, t(confirmKey), { action }) +
      button("outline", "arrow_back", t("common.go_back"), { action: "back" }),
  };
}

export const rejectScreen = (state) =>
  finalScreen(state, {
    id: "F5-05", titleKey: "review.reject.title", reasons: state.home.can.reject, confirmIcon: "block", confirmKey: "review.reject.confirm", action: "reject_now",
  });

export const removeScreen = (state) =>
  finalScreen(state, {
    id: "F5-11", titleKey: "review.remove.title", reasons: state.home.can.remove, confirmIcon: "delete", confirmKey: "review.more.remove", action: "remove_now",
  });

export const rentedScreen = (state) =>
  finalScreen(state, {
    id: "F5-12", titleKey: "review.more.rented", reasons: null, confirmIcon: "home", confirmKey: "review.rented.confirm", action: "rented_now",
  });

/* ---- F5-06 Done -------------------------------------------------------------------------------- */

const OUTCOME = {
  published: ["task_alt", "ok", "review.done.title"],
  needs_correction: ["undo", "", "review.done.sent_back"],
  rejected: ["block", "bad", "review.done.rejected"],
  removed: ["task_alt", "ok", "review.done.closed"],
  closed_rented: ["task_alt", "ok", "review.done.closed"],
};

export function doneScreen(state) {
  const d = state.done;
  const [name, cls, key] = OUTCOME[d.state] || OUTCOME.published;
  const left = d.left ? t("review.done.left", { n: d.left }) : t("review.done.none_left");
  return {
    id: "F5-06",
    top: top({ back: false, team: true }),
    body: `<div class="center done">${icon(name, `big-icon ${cls}`)}${title(t(key))}${p(left)}</div>`,
    bottom:
      (d.next
        ? button("primary", "arrow_forward", t("review.done.next"), { action: "next" })
        : button("primary", "list", t("review.done.to_list"), { action: "list" })) + demoBack(),
  };
}

/* ---- F5-07 More, F5-08 Too old, the call (F5-09), a check (F5-10) ------------------------------ */

export function moreScreen(state) {
  const can = state.home.can;
  const choice = (iconName, key, action, danger = false) =>
    button("outline", iconName, t(key), { action }).replace('class="btn"', `class="btn btn-left${danger ? " btn-outline-danger" : ""}"`);
  const choices = [
    can.call && choice("call", "review.more.call_owner", "call"),
    can.rented && choice("home", "review.more.rented", "rented"),
    can.check && choice("fact_check", "review.more.record_check", "check"),
    can.remove.length && choice("delete", "review.more.remove", "remove", true),
  ].filter(Boolean);
  return { id: "F5-07", kind: "chooser", top: top(), body: title(t("review.more.title")) + messageBox(state) + `<div class="q">${choices.join("")}</div>` };
}

export function tooOldScreen(state) {
  const can = state.home.can;
  return {
    id: "F5-08",
    top: top(),
    body: `<div class="center">${icon("history", "big-icon")}</div>` + title(t("error.confirmation_too_old")) + messageBox(state),
    bottom:
      (can.call ? button("call", "call", t("review.more.call_owner"), { action: "call" }) : button("primary", "arrow_back", t("common.go_back"), { action: "back" })) +
      (can.call ? button("outline", "arrow_back", t("common.go_back"), { action: "back" }) : ""),
  };
}

/** "+919845012345" -> "+91 98450 12345" (Western digits in both languages, standard §8). */
export function phoneWords(phone) {
  const digits = String(phone || "").replace(/\D/g, "");
  const local = digits.length === 12 && digits.startsWith("91") ? digits.slice(2) : digits;
  return local.length === 10 ? `+91 ${local.slice(0, 5)} ${local.slice(5)}` : String(phone || "");
}

export function callScreen(state) {
  const can = state.home.can;
  const phone = state.phone;
  const question = can.still_free
    ? `<div class="q" data-input><div class="p strong">${esc(t("review.call.free"))}</div>
      <div class="yn">${chip("check", t("common.yes"), false, { action: "still_free" })}${chip("close", t("common.no"), false, { action: "not_free" })}</div></div>`
    : "";
  return {
    id: "F5-09",
    top: top(),
    body:
      title(t("review.more.call_owner")) + messageBox(state) +
      (phone ? `<div class="fact-big" lang="en">${esc(phoneWords(phone))}</div>` : p(t("common.please_wait"), "muted")) +
      question,
    bottom: phone
      ? linkAsButton("call", "call", t("capture.owner.call"), `tel:+${String(phone).replace(/\D/g, "")}`, { action: "dial" })
      : button("primary", "arrow_back", t("common.go_back"), { action: "back" }),
  };
}

const LEVELS = [
  ["l1_owner_callback", "call"],
  ["l2_document_checked", "fact_check"],
  ["l3_field_visit", "home"],
];
const RESULTS = [
  ["passed", "check_circle", "review.check.passed"],
  ["failed", "close", "review.check.failed"],
  ["inconclusive", "help", "review.check.unsure"],
];
const PAPERS = ["e_khata", "property_tax", "electricity_bill", "sale_deed", "other"];

export function checkScreen(state) {
  const f = state.form;
  const question = (label, field_, options, picked, missing, stack = false) =>
    `<div class="q${missing ? " missing" : ""}" data-input><div class="q-label">${esc(label)}</div><div class="chips${stack ? " stack" : ""}">${options
      .map(([v, iconName, words]) => chip(iconName, words, picked === v, { action: "form", field: field_, value: v }))
      .join("")}</div>${missing ? `<p class="muted bad">${esc(t("capture.choose_first"))}</p>` : ""}</div>`;
  const levels = LEVELS.map(([v, iconName]) => [v, iconName, t(`verification.${v}`)]);
  const results = RESULTS.map(([v, iconName, key]) => [v, iconName, t(key)]);
  const needsPaper = f.level === "l2_document_checked" && f.result === "passed";
  const papers = PAPERS.map((v) => [v, null, t(`choice.document_type.${v}`)]);
  return {
    id: "F5-10",
    scroll: needsPaper,
    top: top(),
    body:
      title(t("review.more.record_check")) + messageBox(state) +
      question(t("review.check.which"), "level", levels, f.level, f.missing && !f.level, true) +
      question(t("review.check.result"), "result", results, f.result, f.missing && !f.result) +
      (needsPaper ? question(t("review.check.paper"), "document_type", papers, f.document_type, f.missing && !f.document_type) : ""),
    bottom: button("primary", "fact_check", t("review.check.save"), { action: "check_now" }),
  };
}
