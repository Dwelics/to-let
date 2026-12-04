/* The screens of the field capture flow, built to the approved F1 designs
 * (docs/screens/designs/F1-field-capture/README.md). Each returns {id, top, body, bottom} and
 * how the design checks should read it (kind, steps, scroll). Pure drawing: app.js keeps the
 * state and handles the taps. */
import { CONTACT_PURPOSES, MEDIA_PURPOSE, ROOMS, missing, position, roomFiles, stepsLeft } from "./draft.js";
import { formatDate, has, inr, likelyDates, months, otherLanguage, t, todayIso } from "./i18n.js";
import { distanceM, pinDrawing } from "./geo.js";
import {
  box, button, chip, chips, esc, fact, field, icon, link, linkAsButton, p, rowItem, stages,
  thumbIcon, thumbImage, title, topbar, yesno,
} from "./ui.js";

const notSaid = () => t("capture.not_said");
/** The "Owner didn't say" chip of a question: saves null = "Ask owner", never 0 (D-25). */
const ns = () => [null, "help", notSaid()];
const otherWord = () => ({ lang: otherLanguage(), text: t("common.lang_switch") });
const top = (options = {}) => topbar({ ...options, otherLanguageWord: otherWord() });

/** The words of an API error code (D-36): error.<code>, else a plain "try again". */
export function errorText(code) {
  return has(`error.${code}`) ? t(`error.${code}`) : t("error.server");
}

function missingWords(items) {
  return items
    .map((item) => (item.code === "photos" ? t("missing.photos", { n: item.count }) : t(`missing.${item.code}`)))
    .join(", ");
}

/** The reviewer's words from Send back (P3-I16), as a short line under the home's row. */
function fixLine(server) {
  const fix = server?.fix;
  if (fix?.note) return `<p class="muted fix-note">${esc(t("capture.fix.note", { note: fix.note }))}</p>`;
  // The reviewer only spoke (P3-I17): it plays on F1-20, through a logged call.
  if (fix?.voice) return `<p class="muted fix-note">${esc(t("capture.fix.voice_waiting"))}</p>`;
  return "";
}

/** F1-20: "Hear what the reviewer said" (P3-I17). The note plays from our storage through a
 * logged call (app.js); the line under it says why it didn't, in words. */
function fixVoice(fixVoiceState = {}) {
  const playing = fixVoiceState.status === "playing";
  const words = t("capture.fix.voice_play");
  const name = playing ? `${t("voice.stop")} · ${words}` : words;
  const play =
    `<button type="button" class="voice-play" data-action="fix_voice" aria-label="${esc(name)}">` +
    `${icon(playing ? "stop_circle" : "play_circle")}<span>${esc(playing ? t("voice.stop") : words)}</span></button>`;
  const why = fixVoiceState.error ? `<span class="bad">${esc(errorText(fixVoiceState.error))}</span>` : "";
  return play + why;
}

function homeHead(a, area) {
  const size = a.bhk ? t(`choice.bhk.${a.bhk}`) : "";
  if (!size) return t("capture.list.new");
  return area ? `${size} · ${area}` : size;
}

function stageBar(step) {
  const { stage, n, total } = position(step);
  return stages(stage, n, total);
}

const next = (extra = {}) => button("primary", "arrow_forward", t("common.next"), { action: "next", ...extra });

/* ---- Before the flow ------------------------------------------------------------------- */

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

/* ---- F1-01 Homes you are adding ------------------------------------------------------------ */

function localRow(entry) {
  const { draft, files } = entry;
  const area = draft.a.area?.name || draft.server?.locality?.name || "";
  let status = `${t("status.draft")} · ${t("capture.list.steps_left", { n: stepsLeft(draft) })}`;
  let statusIcon = "edit";
  let cls = "muted";
  if (draft.problem) {
    status = draft.problem.code === "incomplete" ? t("capture.check.missing", { items: missingWords(draft.problem.missing || []) }) : errorText(draft.problem.code);
    statusIcon = "warning";
    cls = "bad";
  } else if (draft.sendRequested) {
    status = t("capture.sending");
    statusIcon = "cloud_upload";
  } else if (draft.server?.publication_state === "needs_correction") {
    status = `${t("status.needs_correction")}: ${t(`reason.${draft.server.state_reason || "other"}`)}`;
    statusIcon = "warning";
    cls = "bad";
  }
  const board = files.find((f) => f.kind === "board_photo" && f.url);
  const thumb = board ? thumbImage(board.url) : thumbIcon("edit_note");
  const extra = !draft.problem && !draft.sendRequested ? fixLine(draft.server) : "";
  return rowItem(thumb, homeHead(draft.a, area), statusIcon, status, cls, { action: "open", ref: draft.ref }, null, extra);
}

const SERVER_LOOK = {
  submitted: ["schedule", "muted"],
  in_review: ["schedule", "muted"],
  needs_correction: ["warning", "bad"],
  rejected: ["block", "bad"],
  published: ["visibility", "ok"],
};

function serverRow(server) {
  const [statusIcon, cls] = SERVER_LOOK[server.publication_state] || ["schedule", "muted"];
  let status = t(`status.${server.publication_state}`);
  if (["needs_correction", "rejected"].includes(server.publication_state) && server.state_reason) {
    status += `: ${t(`reason.${server.state_reason}`)}`;
  }
  const head = homeHead({ bhk: server.home.bhk }, server.locality?.name);
  if (server.editable) return rowItem(thumbIcon(statusIcon), head, statusIcon, status, cls, { action: "open_server", ref: server.client_ref }, null, fixLine(server));
  return `<div class="rowitem">${thumbIcon(statusIcon)}<div class="grow"><div class="strong">${esc(head)}</div>${fact(statusIcon, status, cls)}</div></div>`;
}

export function listScreen(state) {
  const local = state.local || [];
  const localRefs = new Set(local.map((entry) => entry.draft.ref));
  const fromServer = (state.serverDrafts || []).filter((server) => !localRefs.has(server.client_ref));
  const rows = [...local.map(localRow), ...fromServer.map(serverRow)];
  const waiting = state.waiting || 0;
  const footer = waiting
    ? fact("cloud_upload", t("capture.offline.waiting", { n: waiting }), "muted")
    : local.length
      ? fact("smartphone", t("common.saved_here"), "muted")
      : rows.length
        ? fact("task_alt", t("capture.list.all_sent"), "muted")
        : "";
  return {
    id: "F1-01",
    kind: "app",
    scroll: rows.length > 4,
    top: top({ back: false, team: true }),
    body:
      title(t("capture.list.title")) +
      (rows.length ? `<div class="rows">${rows.join("")}</div>` : p(t("capture.list.empty"), "muted")) +
      footer,
    bottom:
      button("primary", "photo_camera", t("capture.list.new"), { action: "new" }) +
      `<div class="links">${link("logout", t("capture.signout"), { action: "signout" })}</div>`,
  };
}

/* ---- Stage 1: at the board ------------------------------------------------------------------ */

function boardStep(state) {
  const board = state.files.find((f) => f.kind === "board_photo");
  // A board photo our side has but this phone no longer holds shows once its small picture
  // arrives (P3-I18); until then (or without internet) the screen says it is sent.
  const picture = board?.url
    ? `<div class="photo shot" data-input><img src="${esc(board.url)}" alt="${esc(t("choice.media_kind.board_photo"))}"></div>`
    : board
      ? `<div class="photo shot small" data-input>${icon("photo_camera", "big-icon")}</div>` + fact("check_circle", t("capture.board.sent"), "ok")
      : `<div class="photo viewfinder" data-input><div class="frame"></div>${icon("photo_camera", "big-icon")}</div>`;
  return {
    id: "F1-02",
    body:
      stageBar("board") + title(t("capture.board.title")) + picture + p(t("capture.board.hint")) +
      fact("lock", t("capture.board.team_only"), "muted"),
    bottom: board
      ? next() + button("outline", "photo_camera", t("capture.camera.retake"), { action: "take", kind: "board_photo" })
      : button("primary", "photo_camera", t("capture.take_photo"), { action: "take", kind: "board_photo" }),
  };
}

const OSM_CREDIT = "© OpenStreetMap contributors"; // the licence's own words, the same in every language

/** The street map (P3-I15): app.js puts the map into it after drawing; the pin stays in the
 * middle; the credit sits on the map, always visible, and links to the licence. */
function liveMap() {
  return (
    `<div class="pinmap live" data-map data-input>${icon("location_on.fill", "map-pin")}` +
    `<a class="map-credit small-ok" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener"><span>${esc(OSM_CREDIT)}</span></a></div>`
  );
}

function pinStep(state) {
  const a = state.draft.a;
  const gps = state.gps || {};
  let body = stageBar("pin") + title(t("capture.pin.title"));
  let bottom;
  if (a.location) {
    const { lat, lng, accuracy_m: accuracy } = a.location;
    const area = state.areas.find((x) => x.slug === a.area?.slug) || null;
    // "Move the pin" needs the street map: the map has loaded and the phone is online.
    const canMove = state.mapReady && state.online && state.hasTiles;
    const moving = canMove && state.moving;
    body += state.mapReady
      ? liveMap()
      : `<div data-input>${pinDrawing(area, lat, lng, accuracy)}</div><p class="credit small-ok">${esc(OSM_CREDIT)}</p>`;
    if (moving) body += fact("open_with", t("capture.pin.move_hint"));
    if (a.location.moved) {
      const from = a.gps || a.location;
      body += fact("open_with", t("capture.pin.moved", { n: Math.round(distanceM(from, a.location)) }));
    } else {
      body += accuracy <= 30
        ? fact("my_location", t("capture.pin.gps_good", { n: Math.max(1, Math.round(accuracy)) }))
        : fact("my_location", t("capture.pin.gps_weak", { n: Math.round(accuracy) }), "bad");
    }
    const outside = state.areas.length && !a.area;
    body += outside
      ? box("warn", "warning", esc(t("capture.pin.outside")))
      : a.area
        ? fact("map", t("capture.pin.area", { area: a.area.name }))
        : "";
    if (!moving) body += fact("lock", t("capture.pin.private"), "muted");
    const again = (kind) => button(kind, "refresh", t("capture.pin.again"), { action: "gps" });
    const move = button("outline", "open_with", t("capture.pin.move"), { action: "move_pin" });
    if (moving) bottom = outside ? again("primary") : button("primary", "check", t("capture.pin.yes"), { action: "next" }) + again("outline");
    else if (outside) bottom = again("primary") + (canMove ? move : "");
    else bottom = button("primary", "check", t("capture.pin.yes"), { action: "next" }) + (canMove ? move : again("outline"));
    return { id: moving ? "F1-03-move" : "F1-03", tight: true, body, bottom };
  } else {
    body += gps.status === "error" ? box("warn", "warning", esc(t("capture.pin.no_gps"))) : p(t("capture.pin.finding"));
    body += fact("lock", t("capture.pin.private"), "muted");
    bottom = button("primary", "refresh", t("capture.pin.again"), { action: "gps" });
  }
  return { id: "F1-03", tight: true, body, bottom };
}

export function telHref(phone) {
  return `tel:+91${String(phone || "").replace(/\D/g, "").slice(-10)}`;
}

function callStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-04",
    body:
      stageBar("call") + title(t("capture.call.title")) +
      field(t("capture.owner.phone"), "phone", a.phone || "", { kind: "phone", prefix: "+91", error: state.phoneError || "" }) +
      box("info", "record_voice_over", esc(t("capture.owner.script"))),
    bottom:
      linkAsButton("call", "call", t("capture.owner.call"), telHref(a.phone), { action: "call" }) +
      `<div class="links">${link("schedule", t("capture.owner.later"), { action: "later" })}</div>`,
  };
}

/* ---- Stage 2: the owner's answers --------------------------------------------------------- */

function whoStep(state) {
  const a = state.draft.a;
  const missingRole = state.showMissing && !a.role;
  return {
    id: "F1-05",
    body:
      stageBar("who") + title(t("capture.owner.title")) +
      chips(t("capture.owner.role"), "role", [
        ["owner", "person", t("choice.lister_role.owner")],
        ["broker", "handshake", t("choice.lister_role.broker")],
        ["caretaker", "family_restroom", t("choice.lister_role.caretaker")],
      ], a.role, { missing: missingRole }) +
      field(t("capture.owner.name"), "name", a.name || "", { kind: "text" }),
    bottom: next(),
  };
}

export function depositHint(a) {
  if (!a.rent || !a.deposit) return "";
  const n = Math.round((a.deposit / a.rent) * 10) / 10;
  return t("capture.money.deposit_months", { n });
}

const amountText = (value) => (typeof value === "number" && value > 0 ? inr(value) : "");

function moneyStep(state) {
  const a = state.draft.a;
  const lease = a.listing_type === "lease";
  let body =
    stageBar("money") + title(t("ask.rent_or_lease")) +
    chips(null, "listing_type", [
      ["rent", "home", t("choice.listing_type.rent")],
      ["lease", "key", t("choice.listing_type.lease")],
    ], a.listing_type || "rent");
  if (lease) {
    body +=
      field(t("capture.money.lease_amount"), "lease", amountText(a.lease), { kind: "amount", prefix: "₹" }) +
      chips(t("capture.money.lease_months"), "lease_months", [
        [11, null, months(11)], [12, null, months(12)], [24, null, months(24)], [36, null, months(36)], ns(),
      ], a.lease_months);
  } else {
    const notSaidChip = `<div class="chips">${chip("help", notSaid(), a.deposit === null, { action: "pick", field: "deposit", value: "null" })}</div>`;
    body +=
      field(t("capture.money.rent"), "rent", amountText(a.rent), { kind: "amount", prefix: "₹" }) +
      field(t("capture.money.deposit"), "deposit", amountText(a.deposit), {
        kind: "amount",
        prefix: "₹",
        hint: depositHint(a) || " ",
        after: notSaidChip,
      });
  }
  return { id: "F1-06", body, bottom: next() };
}

function freeStep(state) {
  const a = state.draft.a;
  const free = a.free || {};
  const choosing = state.freeChoice || free.state;
  const needsDate = ["available_from", "occupied_until"].includes(choosing);
  const dates = likelyDates();
  const date = free.state === choosing ? free.date : null;
  const other = state.otherDate || (date && !dates.includes(date));
  let body =
    stageBar("free") + title(t("capture.free.title")) +
    chips(null, "free_state", [
      ["available_now", "check_circle", t("capture.free.now")],
      ["available_from", "calendar_month", t("capture.free.from")],
      ["occupied_until", "groups", t("capture.free.occupied")],
    ], choosing, { stack: true });
  if (needsDate) {
    const options = [...dates.map((d) => [d, null, formatDate(d)]), ["other", "calendar_month", t("capture.free.other_date")]];
    const picker = other
      ? `<div class="field"><input type="date" data-field="free_date_other" value="${esc(date || "")}" min="${esc(todayIso())}" aria-label="${esc(t("capture.free.other_date"))}"></div>`
      : "";
    body += chips(t("capture.free.date"), "free_date", options, other ? "other" : date, {
      missing: state.showMissing && !date,
      note: picker,
    });
  }
  return { id: "F1-07", body, bottom: next() };
}

function homeStep(state) {
  const a = state.draft.a;
  const floorChip = a.floor === undefined || a.floor === null ? a.floor : a.floor >= 3 ? "3+" : a.floor;
  const floorBox =
    floorChip === "3+"
      ? `<div class="field"><input type="text" inputmode="numeric" pattern="[0-9]*" data-field="floor_number" value="${esc(a.floor ?? 3)}" aria-label="${esc(t("capture.home.floor_number"))}"></div>`
      : "";
  return {
    id: "F1-08",
    body:
      stageBar("home") + title(t("capture.home.title")) +
      chips(t("capture.home.size"), "bhk", ["1rk", "1bhk", "2bhk", "3bhk", "4bhk_plus"].map((v) => [v, null, t(`choice.bhk.${v}`)]), a.bhk, {
        missing: state.showMissing && !a.bhk,
      }) +
      chips(t("capture.home.type"), "home_type", [
        ["house_portion", "stairs", t("choice.home_type.house_portion")],
        ["independent_house", "house", t("choice.home_type.independent_house")],
        ["apartment", "apartment", t("choice.home_type.apartment")],
        ["villa", "villa", t("choice.home_type.villa")],
      ], a.home_type, { missing: state.showMissing && !a.home_type }) +
      chips(t("capture.home.floor"), "floor", [
        [0, null, t("capture.home.ground")], [1, null, "1"], [2, null, "2"], ["3+", null, "3+"],
      ], floorChip, { note: floorBox }),
    bottom: next(),
  };
}

function peopleStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-09",
    tight: true,
    body:
      stageBar("people") + title(t("capture.who.title")) +
      chips(t("capture.who.people"), "tenants", [
        ["family", "family_restroom", t("choice.tenant_type.family")],
        ["bachelor_men", "person", t("choice.tenant_type.bachelor_men")],
        ["bachelor_women", "person", t("choice.tenant_type.bachelor_women")],
      ], a.tenants, { multi: true }) +
      chips(t("capture.extras.max_people"), "max_people", [
        ...[2, 3, 4, 5, 6].map((n) => [n, null, String(n)]), [0, null, t("capture.extras.no_limit")], ns(),
      ], a.max_people) +
      fact("block", t("capture.who.never"), "muted"),
    bottom: next(),
  };
}

function foodStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-10",
    body:
      stageBar("food") + title(t("capture.food.title")) +
      chips(t("capture.who.food"), "food", [
        ["any", "restaurant", t("choice.food_preference.any")],
        ["vegetarian_only", "eco", t("choice.food_preference.vegetarian_only")],
        ns(),
      ], a.food) +
      chips(t("capture.who.pets"), "pets", [[true, "pets", t("common.yes")], [false, "close", t("common.no")], ns()], a.pets),
    bottom: next(),
  };
}

function waterStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-11",
    body:
      stageBar("water") + title(t("capture.extras.title")) +
      chips(t("capture.extras.water"), "water", [
        ["municipal", "water_drop", t("choice.water_source.municipal")],
        ["borewell", "water_drop", t("choice.water_source.borewell")],
        ["tanker", "local_shipping", t("choice.water_source.tanker")],
        ["other", null, t("choice.water_source.other")],
      ], a.water, { multi: true }) +
      chips(t("capture.extras.parking"), "parking", [
        ["bike", "two_wheeler", t("listing.parking_bike")],
        ["car", "directions_car", t("listing.parking_car")],
        ["none", "block", t("listing.parking_none")],
      ], a.parking, { multi: true }),
    bottom: next(),
  };
}

/** One cost: type the amount, "None" (0) or "Owner didn't say" (null). `required` (a broker's
 * fee, D-47): no "didn't say", and Next waits for an answer. */
function costQuestion(state, name, labelKey, { required = false } = {}) {
  const value = state.draft.a[name];
  const typing = state.amountOpen?.[name] || (typeof value === "number" && value > 0);
  const chosen = typing ? "amount" : value;
  const box_ = typing
    ? `<div class="field"><span class="prefix">₹</span><input type="text" inputmode="numeric" pattern="[0-9,]*" data-field="cost:${name}" data-kind="amount" value="${esc(amountText(value))}" aria-label="${esc(t(labelKey))}"></div>`
    : "";
  const options = [["amount", "edit", t("capture.costs.type_amount")], [0, null, t("common.none")]];
  if (!required) options.push(ns());
  const unanswered = required && state.showMissing && typeof value !== "number";
  return chips(t(labelKey), `cost:${name}`, options, chosen, { note: box_, missing: unanswered });
}

function costsStep(state) {
  const broker = state.draft.a.role === "broker";
  return {
    id: "F1-12",
    tight: broker,
    body:
      stageBar("costs") + title(t("capture.costs.title")) +
      costQuestion(state, "maintenance", "capture.costs.maintenance") +
      costQuestion(state, "painting", "capture.costs.painting") +
      (broker ? costQuestion(state, "broker_fee", "capture.costs.broker_fee", { required: true }) : ""),
    bottom: next(),
  };
}

function leaveStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-13",
    body:
      stageBar("leave") + title(t("capture.leave.title")) +
      chips(t("capture.terms.notice"), "notice", [[1, null, months(1)], [2, null, months(2)], [3, null, months(3)], ns()], a.notice) +
      chips(t("capture.terms.lock_in"), "lock_in", [[0, null, t("capture.terms.no_rule")], [6, null, months(6)], [11, null, months(11)], ns()], a.lock_in),
    bottom: next(),
  };
}

function visitStep(state) {
  const a = state.draft.a;
  return {
    id: "F1-14",
    body:
      stageBar("visit") + title(t("capture.visit.title")) +
      chips(t("capture.free.keys"), "keys", [
        ["owner", "person", t("choice.keys_with.owner")],
        ["neighbour", "home", t("choice.keys_with.neighbour")],
        ["current_tenant", "groups", t("choice.keys_with.current_tenant")],
        ["caretaker", "support_agent", t("choice.keys_with.caretaker")],
      ], a.keys) +
      chips(t("capture.terms.visit"), "visit", [
        ["morning", "wb_sunny", t("visit.morning")],
        ["evening", "nights_stay", t("visit.evening")],
        ["weekends", "weekend", t("visit.weekends")],
      ], a.visit, { multi: true }),
    bottom: next(),
  };
}

function permissionsStep(state) {
  const consents = state.draft.consents;
  const unanswered = CONTACT_PURPOSES.filter((purpose) => consents[purpose] === undefined);
  const show = state.showMissing && unanswered.length;
  return {
    id: "F1-15",
    tight: true,
    body:
      stageBar("permissions") + title(t("capture.contact_ok.title")) +
      p(show ? t("capture.contact_ok.answer_each") : t("capture.contact_ok.hint"), show ? "muted bad" : "muted") +
      CONTACT_PURPOSES.map((purpose) => yesno(t(`consent.${purpose}`), `consent:${purpose}`, consents[purpose], show && unanswered.includes(purpose))).join(""),
    bottom: next(),
  };
}

/* ---- Stage 3: photos ------------------------------------------------------------------------ */

function photosOkStep() {
  return {
    id: "F1-16",
    body:
      stageBar("photos_ok") + title(t("capture.photos_ok.title")) +
      `<div class="center">${icon("photo_camera", "big-icon")}</div>` +
      p(t("consent.media_capture"), "p strong") + p(t("capture.photos_ok.body")),
    bottom:
      button("primary", "check", t("capture.photos_ok.yes"), { action: "media", value: "true" }) +
      button("outline", "close", t("capture.photos_ok.no"), { action: "media", value: "false" }),
  };
}

const ROOM_ICON = { hall: "weekend", bedroom: "bed", kitchen: "kitchen", bathroom: "bathtub" };

/** The tap on a checklist row: a room with photos opens its own screen (see them, delete one,
 * take another, P3-I18); a room without any opens the camera at once. */
const rowAction = (has, room, kind) =>
  has ? `data-action="room" data-room="${room}"` : `data-action="take" data-kind="${kind}" data-room="${kind === "clip" ? "other" : room}"`;

function photosStep(state) {
  const photos = state.files.filter((f) => f.kind === "photo" && f.kept);
  // Rooms beyond the checklist's four can come from our side (a home reopened, P3-I18).
  const extra = [...new Set(photos.map((f) => f.room))].filter((room) => room && !ROOMS.includes(room));
  const rows = [...ROOMS, ...extra].map((room) => {
    const mine = photos.filter((f) => f.room === room);
    const failed = mine.find((f) => f.state === "failed");
    const good = mine.filter((f) => f.state !== "failed").length;
    const [statusIcon, status, cls] = failed
      ? ["warning", t(failed.error || "error.server"), "bad"]
      : good
        ? ["check_circle", t("capture.photos.done", { n: good }), "ok"]
        : ["radio_button_unchecked", t("capture.photos.todo"), "muted"];
    return `<button type="button" class="rowitem" ${rowAction(mine.length > 0, room, "photo")}>${icon(ROOM_ICON[room] || "photo_camera")}<div class="grow strong">${esc(t(`choice.room.${room}`))}</div>${fact(statusIcon, status, cls)}</button>`;
  });
  const nextRoom = ROOMS.find((room) => !photos.some((f) => f.room === room && f.state !== "failed"));
  const clip = state.files.find((f) => f.kind === "clip");
  // The short video is one more row of the checklist (optional), not a second big button.
  const [clipIcon, clipStatus, clipCls] = !clip
    ? ["radio_button_unchecked", t("capture.photos.todo"), "muted"]
    : clip.state === "failed"
      ? ["warning", t(clip.error || "error.server"), "bad"]
      : ["check_circle", t("capture.photos.video_added"), "ok"];
  rows.push(
    `<button type="button" class="rowitem" ${rowAction(Boolean(clip), "video", "clip")}>${icon("videocam")}<div class="grow strong">${esc(t("capture.photos.video"))}</div>${fact(clipIcon, clipStatus, clipCls)}</button>`,
  );
  const main = nextRoom
    ? button("primary", "photo_camera", t("capture.photos.take_room", { room: t(`choice.room.${nextRoom}`) }), { action: "take", kind: "photo", room: nextRoom })
    : next();
  const moveOn = nextRoom && photos.length ? `<div class="links">${link("arrow_forward", t("common.next"), { action: "next" })}</div>` : "";
  // A checklist may scroll (like the summary of F1-20): with long Kannada words and the "No
  // internet" line it can't always fit. The main button stays at the bottom; the outside-photo
  // rule (it protects the masked location) comes first, so it is always seen.
  return {
    id: "F1-17",
    tight: true,
    scroll: true,
    body:
      stageBar("photos") + title(t("capture.photos.title")) + p(t("capture.photos.need"), "muted") +
      box("warn", "warning", esc(t("capture.photos.outside_rule"))) +
      `<div class="rows rooms" data-input>${rows.join("")}</div>`,
    bottom: main + moveOn,
  };
}

const FLAG_TEXT = {
  blurry: () => t("capture.camera.blurry"),
  too_dark: (room) => t("quality.too_dark", { room }),
  too_bright: (room) => t("quality.too_bright", { room }),
};

export function photoCheckScreen(state) {
  const file = state.files.find((f) => f.id === state.check?.fileId);
  const room = file ? t(`choice.room.${file.room}`) : "";
  const messages = (state.check?.flags || []).map((flag) => FLAG_TEXT[flag](room));
  return {
    id: "F1-18",
    steps: true,
    top: top(),
    body:
      stageBar("photos") +
      (file?.url ? `<div class="photo shot small"><img src="${esc(file.url)}" alt="${esc(room)}"></div>` : "") +
      box("warn", "warning", messages.map((m) => `<span class="strong">${esc(m)}</span>`).join("")) +
      box("info", "lightbulb", esc(t("capture.camera.tip"))),
    bottom:
      button("primary", "photo_camera", t("capture.camera.retake"), { action: "retake" }) +
      button("outline", "check", t("capture.camera.keep"), { action: "keep" }),
  };
}

/* F1-17-room (P3-I18): one room's photos (or the short video), opened from its row on F1-17.
 * The teammate sees what was taken, deletes one that is not good and takes another, e.g. the
 * photo a reviewer asked to redo. Photos our side already has show as small pictures through
 * logged links (app.js); without internet an icon stands in, and Delete still works. */

function mediaRow(file, name) {
  const picture = file.url
    ? `<img class="media-img" src="${esc(file.url)}" alt="${esc(name)}">`
    : `<div class="media-img">${icon(file.kind === "clip" ? "videocam" : "photo_camera", "big-icon")}</div>`;
  const status = file.state === "failed"
    ? fact("warning", t(file.error || "error.server"), "bad")
    : file.kind === "clip"
      ? fact("check_circle", t("capture.photos.video_added"), "ok")
      : "";
  const words = t("capture.photos.delete");
  const remove =
    `<button type="button" class="btn-link danger" data-action="media_delete" data-id="${esc(file.id)}" aria-label="${esc(`${words} · ${name}`)}">` +
    `${icon("delete")}<span>${esc(words)}</span></button>`;
  return `<div class="rowitem media-row">${picture}<div class="grow">${status}</div>${remove}</div>`;
}

export function roomScreen(state) {
  const video = state.room === "video";
  const roomWord = video ? t("capture.photos.video_title") : t(`choice.room.${state.room}`);
  const items = roomFiles(state.files, state.room);
  const rows = items.map((file, index) => mediaRow(file, `${roomWord} · ${index + 1}`));
  const main = video
    ? button("primary", "videocam", t("capture.photos.take_video"), { action: "take", kind: "clip", room: "other" })
    : button("primary", "photo_camera", t("capture.photos.take_room", { room: roomWord }), { action: "take", kind: "photo", room: state.room });
  return {
    id: "F1-17-room",
    kind: "app",
    steps: true,
    tight: true,
    scroll: items.length > 1,
    top: top(),
    body:
      stageBar("photos") +
      title(video ? roomWord : t("capture.photos.room_title", { room: roomWord })) +
      p(t("capture.photos.room_hint"), "muted") +
      (rows.length ? `<div class="rows" data-input>${rows.join("")}</div>` : p(t("capture.photos.todo"), "muted")),
    bottom: main,
  };
}

/* F1-19: "Hold to speak" (P3-I14). The mic shows only where the phone can record (SC-8); the
 * typed note is always there (and the keyboard's own mic works in it, D-35). */

/** The line under the mic: what to do, the seconds while recording, or what went wrong. */
export function voiceLabel(voice = {}) {
  if (voice.status === "recording") {
    return `${t("voice.recording")} · ${t("voice.seconds", { seconds: Math.floor(voice.seconds || 0) })}`;
  }
  if (voice.status === "short") return t("voice.too_short");
  if (voice.status === "no_mic") return t("voice.no_mic");
  return t("voice.hold");
}

function micBlock(voice = {}) {
  const wrong = ["short", "no_mic"].includes(voice.status);
  return (
    `<div class="q center voice" data-input>` +
    `<button type="button" class="mic${voice.status === "recording" ? " on" : ""}" data-action="voice_hold" aria-label="${esc(t("voice.hold"))}">${icon("mic")}</button>` +
    `<div class="p strong${wrong ? " bad" : ""}" data-voice-label>${esc(voiceLabel(voice))}</div></div>`
  );
}

/** The saved note: tap it to play (or stop), and Delete. As in the approved design, the button
 * shows the play sign + "Voice note saved · 24 s"; its spoken name starts with "Play". */
function voiceRow(file, playing) {
  const remove = link("delete", t("voice.delete"), { action: "voice_delete", id: file.id }, "danger");
  if (file.state === "failed") return `<div class="rowitem voice-row">${fact("warning", t("voice.failed"), "bad")}${remove}</div>`;
  const words = t("voice.saved", { seconds: Math.max(1, Math.round(file.seconds || 0)) });
  const name = `${playing ? t("voice.stop") : t("voice.play")} · ${words}`;
  const play = file.url
    ? `<button type="button" class="voice-play" data-action="voice_play" data-id="${esc(file.id)}" aria-label="${esc(name)}">${icon(playing ? "stop_circle" : "play_circle")}<span>${esc(words)}</span></button>`
    : `<div class="grow">${fact("check_circle", words, "ok")}</div>`;
  return `<div class="rowitem voice-row">${play}${remove}</div>`;
}

export const voiceNoteOf = (files) => files.find((f) => f.kind === "voice_note" && f.state !== "removing");

function noteStep(state) {
  const note = voiceNoteOf(state.files);
  const voice = (state.canRecord ? micBlock(state.voice) : "") + (note ? voiceRow(note, state.playing === note.id) : "");
  return {
    id: "F1-19",
    tight: true,
    body:
      stageBar("note") + title(t("capture.note.title")) + p(t("capture.note.hint"), "muted") + voice +
      field(state.canRecord ? t("voice.or_type") : t("capture.check.note"), "note", state.draft.a.note || "", { kind: "note" }),
    bottom: next(),
  };
}

/* ---- Stage 4: check and send ------------------------------------------------------------------ */

function availabilityText(free) {
  if (!free) return t("availability.unknown");
  if (free.state === "available_now") return t("availability.available_now");
  const key = free.state === "available_from" ? "availability.available_from" : "availability.occupied_until";
  return t(key, { date: formatDate(free.date) });
}

function checkStep(state) {
  const { draft, files } = state;
  const a = draft.a;
  const items = missing(draft, files);
  const problem = draft.problem;
  let top_ = items.length
    ? box("warn", "warning", esc(t("capture.check.missing", { items: missingWords(items) })))
    : box("trust", "check_circle.fill", esc(t("capture.check.all_set")));
  if (problem && problem.where !== "send") top_ = box("danger", "warning", esc(errorText(problem.code))) + top_;
  if (problem?.where === "send" && problem.code !== "incomplete") top_ = box("danger", "warning", esc(errorText(problem.code))) + top_;
  if (problem?.where === "send" && problem.code === "incomplete" && problem.missing?.length) {
    top_ = box("warn", "warning", esc(t("error.incomplete", { items: missingWords(problem.missing) })));
  }
  const fix = draft.server?.publication_state === "needs_correction" ? draft.server.fix : null;
  if (fix) {
    const lines = [`<span class="strong">${esc(`${t("status.needs_correction")}: ${t(`reason.${fix.reason || "other"}`)}`)}</span>`];
    if (fix.note) lines.push(`<span>${esc(t("capture.fix.note", { note: fix.note }))}</span>`);
    if (fix.voice) lines.push(fixVoice(state.fixVoice?.ref === draft.ref ? state.fixVoice : {}));
    top_ = box("warn", "undo", lines.join("")) + top_;
  }
  const change = (step) => link(null, t("common.change"), { action: "change", step });
  const size = [a.bhk && t(`choice.bhk.${a.bhk}`), a.home_type && t(`choice.home_type.${a.home_type}`)].filter(Boolean).join(" · ");
  const floor = a.floor === undefined || a.floor === null ? t("common.ask_owner") : a.floor === 0 ? t("listing.floor_ground") : t("listing.floor", { n: a.floor });
  const lease = a.listing_type === "lease";
  const askOwner = (value, words) => (value === null || value === undefined ? t("common.ask_owner") : words);
  const price = lease
    ? a.lease ? t("fmt.money", { amount: inr(a.lease) }) : t("common.ask_owner")
    : a.rent ? t("listing.rent", { amount: inr(a.rent) }) : t("common.ask_owner");
  const second = lease
    ? `${t("choice.listing_type.lease")} · ${askOwner(a.lease_months, months(a.lease_months))}`
    : askOwner(a.deposit, t("listing.deposit", { amount: inr(a.deposit) }));
  // A home reopened from our side counts the photos that came along too (P3-I18).
  const photos = draft.imported && !draft.serverMedia
    ? t("capture.photos.title")
    : t("listing.photo_count", { n: files.filter((f) => f.kind === "photo" && f.kept && f.state !== "failed").length });
  // "1 voice note · Your note" (as designed), or the step's question when there is neither.
  const voiceNote = voiceNoteOf(files);
  const hasVoice = voiceNote && voiceNote.state !== "failed";
  const noteWords = [hasVoice && t("capture.check.voice_note"), a.note && t("capture.check.note")].filter(Boolean).join(" · ");
  const rows = [
    rowItem(thumbIcon("bed"), size || t("capture.home.title"), "stairs", floor, "muted", {}, change("home")),
    rowItem(thumbIcon("currency_rupee"), price, "savings", second, "muted", {}, change("money")),
    rowItem(thumbIcon("calendar_month"), availabilityText(a.free), "location_on", a.area?.name || draft.server?.locality?.name || "", "muted", {}, change("free")),
    rowItem(thumbIcon("photo_library"), photos, hasVoice ? "mic" : "edit_note", noteWords || t("capture.note.title"), "muted", {}, change("photos")),
  ];
  const sending = draft.sendRequested && state.sending;
  const bottom = sending
    ? button("primary", "sync", t("capture.sending"), { action: "noop" })
    : items.length
      ? button("primary", "arrow_forward", t("common.continue"), { action: "fix", step: items[0].code })
      : button("primary", "send", t("capture.check.send"), { action: "send" });
  return { id: "F1-20", scroll: true, body: stageBar("check") + title(t("capture.check.title")) + top_ + `<div class="rows">${rows.join("")}</div>`, bottom };
}

const STEP_SCREENS = {
  board: boardStep, pin: pinStep, call: callStep, who: whoStep, money: moneyStep, free: freeStep,
  home: homeStep, people: peopleStep, food: foodStep, water: waterStep, costs: costsStep,
  leave: leaveStep, visit: visitStep, permissions: permissionsStep, photos_ok: photosOkStep,
  photos: photosStep, note: noteStep, check: checkStep,
};

export function stepScreen(state) {
  const screen = STEP_SCREENS[state.draft.step](state);
  return { kind: "app", steps: true, top: top(), ...screen };
}

/* ---- After Send, and the two "something is in the way" screens ------------------------------ */

export function sentScreen() {
  return {
    id: "F1-21",
    top: top({ back: false, team: true }),
    body: `<div class="center sent">${icon("task_alt", "big-icon ok")}${title(t("capture.sent.title"))}${p(t("capture.sent.body"))}</div>`,
    bottom:
      button("primary", "photo_camera", t("capture.sent.next"), { action: "new" }) +
      `<div class="links">${link("list", t("capture.list.title"), { action: "list" })}</div>`,
  };
}

export function offlineScreen(state) {
  return {
    id: "F1-22",
    top: top(),
    body:
      box("warn", "cloud_off", esc(t("common.offline"))) + title(t("capture.offline.title")) + p(t("capture.offline.body")) +
      fact("cloud_upload", t("capture.offline.waiting", { n: state.waiting || 0 })),
    bottom:
      button("primary", "arrow_forward", t("capture.offline.keep_working"), { action: "list" }) +
      button("outline", "sync", t("capture.offline.try_now"), { action: "try_now" }),
  };
}

export function consentErrorScreen() {
  return {
    id: "F1-23",
    top: top(),
    body:
      `<div class="center">${icon("no_photography", "big-icon bad")}</div>` +
      title(t("error.media_consent_missing")) + p(t("capture.photos_ok.body")),
    bottom: button("primary", "record_voice_over", t("capture.ask_owner_now"), { action: "change", step: "photos_ok" }),
  };
}

export function signoutScreen(state) {
  return {
    id: "signout",
    top: top(),
    body: title(t("capture.signout")) + p(t("capture.signout.waiting", { n: state.unsent || 0 })),
    bottom:
      button("danger", "logout", t("capture.signout"), { action: "signout_now" }) +
      button("outline", "arrow_back", t("common.go_back"), { action: "list" }),
  };
}

/* ---- Help (SC-9: on every screen, the same place) -------------------------------------------- */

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
