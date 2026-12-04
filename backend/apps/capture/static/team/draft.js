/* One board = one draft (F1). The answers live in `draft.a`, saved on the phone on every tap.
 * A key that is missing means "not asked yet"; null means "Owner didn't say" (saved as
 * "Ask owner", never 0 — D-25); 0 means none. */
import { newId } from "./store.js";

/** The 17 steps of F1 in 4 stages (+ the check). Stage sizes: 3 · 11 · 3 · 1. */
export const STEPS = [
  "board", "pin", "call",
  "who", "money", "free", "home", "people", "food", "water", "costs", "leave", "visit", "permissions",
  "photos_ok", "photos", "note",
  "check",
];
const STAGE_OF = { board: 0, pin: 0, call: 0, photos_ok: 2, photos: 2, note: 2, check: 3 };
export const STAGE_SIZES = [3, 11, 3, 1];
export const CONTACT_PURPOSES = ["contact_call", "contact_whatsapp", "owner_updates"];
export const MEDIA_PURPOSE = "media_capture";
export const ROOMS = ["hall", "bedroom", "kitchen", "bathroom"];
export const MIN_PHOTOS = 3; // apps/media/rules.py MIN_READY_PHOTOS [E]

export function stageOf(step) {
  return STAGE_OF[step] ?? 1;
}

/** {stage, n, total} for the step bar (SC-5). */
export function position(step) {
  const stage = stageOf(step);
  const inStage = STEPS.filter((s) => stageOf(s) === stage);
  return { stage, n: inStage.indexOf(step) + 1, total: inStage.length };
}

export const nextStep = (step) => STEPS[Math.min(STEPS.indexOf(step) + 1, STEPS.length - 1)];
export const previousStep = (step) => STEPS[Math.max(STEPS.indexOf(step) - 1, 0)];

export function newDraft(user) {
  const now = new Date().toISOString();
  return {
    ref: newId(),
    user,
    createdAt: now,
    updatedAt: now,
    step: "board",
    done: {},
    a: {},
    consents: {},
    consentAt: {},
    server: null,
    synced: { answers: "", consents: {}, availability: "" },
    problem: null,
    sendRequested: false,
  };
}

/** A home a reviewer sent back (needs fixing): made editable on this phone from the server's
 * answers. The full owner number and the exact pin stay on the server. Its photos, videos,
 * board photo and voice note come along as files (filesFromServer, P3-I18). */
export function draftFromServer(server, user) {
  const draft = newDraft(user);
  const { home, listing, lister } = server;
  const a = draft.a;
  draft.ref = server.client_ref;
  draft.imported = true;
  draft.serverMedia = Array.isArray(server.media); // its files are on this phone: count them here
  draft.server = server;
  if (lister) {
    a.role = lister.role;
    a.name = lister.name || "";
  }
  Object.assign(a, {
    bhk: home.bhk,
    home_type: home.home_type,
    floor: home.floor_number,
    water: home.water_sources,
    parking:
      home.has_bike_parking === null && home.has_car_parking === null
        ? null
        : home.has_bike_parking || home.has_car_parking
          ? [...(home.has_bike_parking ? ["bike"] : []), ...(home.has_car_parking ? ["car"] : [])]
          : ["none"],
    listing_type: listing.listing_type,
    rent: listing.rent_amount,
    deposit: listing.deposit_amount,
    lease: listing.lease_amount,
    lease_months: listing.lease_term_months,
    maintenance: listing.maintenance_amount,
    painting: listing.painting_charge_amount,
    broker_fee: listing.brokerage_amount,
    notice: listing.notice_period_months,
    lock_in: listing.lock_in_months,
    tenants: listing.tenant_types,
    food: listing.food_preference || null,
    pets: listing.pets_allowed,
    max_people: listing.max_occupants,
    keys: listing.viewing_keys_with || null,
    visit: listing.viewing_times,
    note: listing.field_note || "",
  });
  if (server.availability_state && server.availability_state !== "unknown") {
    a.free = {
      state: server.availability_state,
      date: server.available_from || server.occupied_until || null,
      at: server.updated_at,
    };
  }
  for (const [purpose, granted] of Object.entries(server.consents || {})) {
    if (granted) draft.consents[purpose] = true;
  }
  draft.synced.consents = { ...draft.consents };
  draft.synced.availability = availabilityKey(a.free);
  for (const step of STEPS) if (step !== "check") draft.done[step] = true;
  draft.step = "check";
  return draft;
}

/** What our side already has of a home reopened on this phone (P3-I18): its photos, videos,
 * board photo and our teammate's voice note, as files that are already "sent" and hold no
 * picture (the screens get small pictures through short-lived links, each one logged).
 * Deleting one marks it "removing", and the queue deletes it on our side too. */
export function filesFromServer(server) {
  return (server.media || []).map((item, order) => ({
    id: `server-${item.id}`, // the same id every time: opening the home again adds nothing
    ref: server.client_ref,
    kind: item.kind,
    room: item.room || "",
    blob: null,
    type: "",
    size: 0,
    seconds: item.duration_seconds,
    order,
    takenAt: server.updated_at,
    kept: true,
    state: "sent",
    media: { id: item.id, kind: item.kind, status: item.status },
    fromServer: true,
  }));
}

const byOrder = (x, y) =>
  (x.fromServer ? 0 : 1) - (y.fromServer ? 0 : 1) || (x.order ?? 0) - (y.order ?? 0) || String(x.takenAt).localeCompare(String(y.takenAt));

/** One room's kept photos, or the short videos ("video"): those from our side first, then the
 * ones taken on this phone, in the order they were made (F1-17-room, P3-I18). */
export function roomFiles(files, room) {
  const mine = room === "video"
    ? files.filter((f) => f.kind === "clip")
    : files.filter((f) => f.kind === "photo" && f.kept && f.room === room);
  return mine.sort(byOrder);
}

/** The draft can go to the server: it has a pin (or the server has one), a size and a type. */
export const ready = (draft) =>
  Boolean((draft.a.location || draft.server?.location_set) && draft.a.bhk && draft.a.home_type);

const has = (a, key) => Object.hasOwn(a, key);

/** PUT /api/v1/team/drafts/{ref}: every answer given so far (ADR-0007 §2.2). */
export function apiBody(draft) {
  const a = draft.a;
  const body = {};
  if (a.location) {
    body.location = { lat: a.location.lat, lng: a.location.lng, accuracy_m: a.location.accuracy_m };
  }
  const home = {};
  if (a.bhk) home.bhk = a.bhk;
  if (a.home_type) home.home_type = a.home_type;
  if (has(a, "floor")) home.floor_number = a.floor;
  if (has(a, "water")) home.water_sources = a.water?.length ? a.water : null;
  if (has(a, "parking")) {
    const parking = a.parking;
    home.has_bike_parking = parking === null ? null : parking.includes("bike");
    home.has_car_parking = parking === null ? null : parking.includes("car");
  }
  body.home = home;
  if (a.phone || draft.server?.lister) {
    const lister = {};
    if (a.phone) lister.phone = a.phone;
    if (a.role) lister.role = a.role;
    if (has(a, "name")) lister.name = a.name;
    body.lister = lister;
  }
  const listing = {};
  const lease = a.listing_type === "lease";
  if (a.listing_type) listing.listing_type = a.listing_type;
  if (lease) {
    listing.rent_amount = null; // a lease here never carries a monthly rent too
    if (has(a, "lease")) listing.lease_amount = a.lease;
    if (has(a, "lease_months")) listing.lease_term_months = a.lease_months;
  } else {
    if (has(a, "rent")) listing.rent_amount = a.rent;
    if (has(a, "deposit")) listing.deposit_amount = a.deposit;
  }
  if (has(a, "maintenance")) listing.maintenance_amount = a.maintenance;
  if (has(a, "painting")) listing.painting_charge_amount = a.painting;
  if (a.role === "broker" && has(a, "broker_fee")) listing.brokerage_amount = a.broker_fee;
  if (has(a, "notice")) listing.notice_period_months = a.notice;
  if (has(a, "lock_in")) listing.lock_in_months = a.lock_in;
  if (has(a, "tenants")) listing.tenant_types = a.tenants?.length ? a.tenants : null;
  if (has(a, "food")) listing.food_preference = a.food || "";
  if (has(a, "pets")) listing.pets_allowed = a.pets;
  if (has(a, "max_people")) listing.max_occupants = a.max_people;
  if (has(a, "keys")) listing.viewing_keys_with = a.keys || "";
  if (has(a, "visit")) listing.viewing_times = a.visit?.length ? a.visit : null;
  if (has(a, "note")) listing.field_note = a.note.trim();
  body.listing = listing;
  return body;
}

export const availabilityKey = (free) => (free ? `${free.state}|${free.date || ""}|${free.at}` : "");

/** POST …/availability: what the owner said on the call (the call time makes a repeat safe). */
export function availabilityBody(free) {
  const body = { state: free.state, occurred_at: free.at };
  if (free.state === "available_from") body.available_from = free.date;
  if (free.state === "occupied_until") body.occupied_until = free.date;
  return body;
}

const photoCount = (files) => files.filter((f) => f.kind === "photo" && f.state !== "failed").length;

/** What Send still needs, as the API's item codes (copy deck missing.*). A home reopened from
 * the server counts its files here too (they came along, P3-I18); one opened before that uses
 * the server's list. */
export function missing(draft, files) {
  if (draft.imported && draft.server && !draft.serverMedia) return draft.server.missing || [];
  const a = draft.a;
  const items = [];
  if (!a.phone && !draft.server?.lister) items.push({ code: "lister" });
  if (a.listing_type === "lease") {
    if (!a.lease) items.push({ code: "lease_amount" });
  } else if (!a.rent) {
    items.push({ code: "rent_amount" });
  }
  // D-47 (P4-I13): a broker's fee must be known before Send: an amount, or 0 = no fee.
  if (a.role === "broker" && typeof a.broker_fee !== "number") items.push({ code: "broker_fee" });
  if (!a.free) items.push({ code: "availability" });
  if (!files.some((f) => f.kind === "board_photo" && f.state !== "failed")) items.push({ code: "board_photo" });
  const photos = draft.consents[MEDIA_PURPOSE] ? photoCount(files) : 0;
  if (photos < MIN_PHOTOS) items.push({ code: "photos", count: MIN_PHOTOS - photos });
  return items;
}

/** Where the teammate fixes a missing item. */
export function stepFor(code, draft) {
  return {
    lister: "call",
    rent_amount: "money",
    lease_amount: "money",
    broker_fee: "costs",
    availability: "free",
    board_photo: "board",
    pin: "pin",
    photos: draft.consents[MEDIA_PURPOSE] ? "photos" : "photos_ok",
  }[code] || "check";
}

/** Steps not finished yet (F1-01 "5 steps left"); the note is optional. */
export const stepsLeft = (draft) =>
  STEPS.filter((step) => !["note", "check"].includes(step) && !draft.done[step]).length;
