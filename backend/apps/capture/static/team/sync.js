/* The send queue (ADR-0007 §2.2). Everything is saved on the phone first; this sends it when
 * the network allows, in order: the answers -> the owner's permissions -> the call's answer on
 * when the home is free -> the photos (board photo first) and the voice note -> Send. Every call
 * is safe to repeat, so after a lost answer it simply runs again. No internet: it waits and tries
 * again (2 s, 4 s, ... up to a minute), when the phone comes back online, and when the app opens.
 * A file the teammate deleted after it reached the server ("removing") is deleted there first. */
import { Offline, Refused, api, putFile, signedOut } from "./api.js";
import { CONTACT_PURPOSES, MEDIA_PURPOSE, apiBody, availabilityBody, availabilityKey, ready } from "./draft.js";
import { allDrafts, deleteDraft, deleteFile, filesOf, getDraft, patchDraft, patchFile } from "./store.js";

const LINK_LIFETIME_MS = 14 * 60 * 1000; // presigned upload links live 15 minutes (rules.py)
const MAX_BACKOFF_MS = 60 * 1000;
const PURPOSES = [...CONTACT_PURPOSES, MEDIA_PURPOSE];
// Photos and videos of the inside need the owner's photo permission; the board photo (a public
// sign) and our teammate's voice note don't (apps/media/models.py TEAM_KINDS).
const NEEDS_PHOTO_PERMISSION = new Set(["photo", "clip"]);
const DONE = ["sent", "failed"];
const CAMERA_FILES = new Set(["board_photo", "photo", "clip"]);

let running = null;
let timer = null;
let failures = 0;
let again = false; // a file needs another try soon (an upload link ran out)
let dirty = false; // something changed while the queue was running: run once more right after
const listeners = new Set();
export const status = { offline: false, signedOut: false, lastRun: null };

/** Call back after every run (the app redraws the waiting count, banners, problems). */
export const onSync = (listener) => listeners.add(listener);
const tell = (event) => listeners.forEach((listener) => listener(event));

function retryLater() {
  failures += 1;
  const wait = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** failures);
  clearTimeout(timer);
  timer = setTimeout(() => syncNow(status.user), wait);
}

/** Run the queue now (one run at a time). A call while it runs waits for it, and the queue then
 * runs once more: a change made meanwhile (an answer, a voice note, Send) may have come after
 * the running pass looked, and must not wait for the next tap. */
export function syncNow(user) {
  status.user = user;
  if (!user) return Promise.resolve();
  if (running) {
    dirty = true;
    return running;
  }
  running = (async () => {
    clearTimeout(timer);
    again = false;
    try {
      do {
        dirty = false;
        for (const draft of await allDrafts()) {
          if (draft.user === user) await syncDraft(draft.ref);
        }
      } while (dirty);
      failures = 0;
      status.offline = false;
      status.signedOut = false;
      if (again) retryLater();
    } catch (error) {
      if (signedOut(error)) {
        status.signedOut = true;
      } else if (error instanceof Offline) {
        status.offline = true;
        retryLater();
      } else {
        console.error(error); // a bug: keep the data, try again later
        retryLater();
      }
    } finally {
      status.lastRun = new Date();
      running = null;
      tell(status);
    }
  })();
  return running;
}

async function countFiles(user, which) {
  let count = 0;
  for (const draft of await allDrafts()) {
    if (draft.user !== user) continue;
    count += (await filesOf(draft.ref)).filter(which).length;
  }
  return count;
}

/** How many photos and videos wait to go (F1-22 "4 photos waiting to go": the words name
 * photos, so a voice note is not counted here). */
export const waitingCount = (user) =>
  countFiles(user, (f) => CAMERA_FILES.has(f.kind) && ![...DONE, "removing"].includes(f.state));

/** Everything the queue still has to do with files, voice notes and deletions included. */
export const pendingCount = (user) => countFiles(user, (f) => !DONE.includes(f.state));

const problemFrom = (error, where) => ({
  where,
  code: error.code,
  fields: error.body?.fields || null,
  missing: error.body?.missing || null,
});

/** Note a refusal on the draft. It waits there until the teammate changes the draft (its
 * `rev` goes up), so a refused answer is not sent again and again. */
async function setProblem(ref, problem) {
  await patchDraft(ref, (draft) => {
    draft.problem = { ...problem, rev: draft.rev || 0 };
    if (problem.where === "send") draft.sendRequested = false;
    if (problem.code === "media_consent_missing") {
      // The server has no photo permission from the owner (e.g. it was withdrawn). Never send
      // the old Yes again by itself: the teammate asks the owner again (F1-23 -> F1-16).
      delete draft.consents[MEDIA_PURPOSE];
      delete draft.synced.consents[MEDIA_PURPOSE];
    }
  });
}

/** A refusal for this draft (not "no internet", not "signed out"): note it and stop here. */
function isRefusal(error) {
  return error instanceof Refused && !signedOut(error);
}

async function syncDraft(ref) {
  let draft = await getDraft(ref);
  if (!draft || !ready(draft)) return; // the board photo, pin and number wait on the phone
  if (draft.problem && draft.problem.where !== "send" && draft.problem.rev === (draft.rev || 0)) {
    return; // refused before, and nothing changed since: the teammate sees why
  }

  // 1. The answers (create on the first call).
  const body = apiBody(draft);
  const key = JSON.stringify(body);
  if (!draft.server || draft.synced.answers !== key) {
    try {
      const server = await api("PUT", `team/drafts/${ref}`, body);
      draft = await patchDraft(ref, (d) => {
        d.server = server;
        d.synced.answers = key;
        if (d.problem && d.problem.where !== "send") d.problem = null;
      });
    } catch (error) {
      if (!isRefusal(error)) throw error;
      await setProblem(ref, problemFrom(error, "answers"));
      return;
    }
  }

  // 2. The owner's spoken permissions, Yes or No each (F1-15, F1-16).
  for (const purpose of PURPOSES) {
    const granted = draft.consents[purpose];
    if (granted === undefined || draft.synced.consents[purpose] === granted) continue;
    try {
      const server = await api("POST", `team/drafts/${ref}/consents`, {
        purpose,
        granted,
        occurred_at: draft.consentAt[purpose],
      });
      draft = await patchDraft(ref, (d) => {
        d.server = server;
        d.synced.consents[purpose] = granted;
      });
    } catch (error) {
      if (!isRefusal(error)) throw error;
      await setProblem(ref, problemFrom(error, "permission"));
      return;
    }
  }

  // 3. When it is free, as the owner said on the call.
  const free = draft.a.free;
  if (free && draft.synced.availability !== availabilityKey(free)) {
    try {
      const server = await api("POST", `team/drafts/${ref}/availability`, availabilityBody(free));
      draft = await patchDraft(ref, (d) => {
        d.server = server;
        d.synced.availability = availabilityKey(free);
      });
    } catch (error) {
      if (!isRefusal(error)) throw error;
      await setProblem(ref, problemFrom(error, "availability"));
      return;
    }
  }

  // 4. Files the teammate deleted after they reached the server: delete them there too (a voice
  // note recorded again, or deleted, must not reach the reviewer).
  for (const file of await filesOf(ref)) {
    if (file.state !== "removing") continue;
    if (file.media?.id) {
      try {
        await api("DELETE", `media/${file.media.id}`);
      } catch (error) {
        if (!isRefusal(error)) throw error; // no internet: try again later
        // Refused: it is gone already (not_found), or not ours to delete. Nothing more to do.
      }
    }
    await deleteFile(file.id);
  }

  // 5. Photos, videos and the voice note: the board photo first, then in the order they were made.
  const files = (await filesOf(ref)).sort(
    (x, y) => (x.kind === "board_photo" ? 0 : 1) - (y.kind === "board_photo" ? 0 : 1) || x.takenAt.localeCompare(y.takenAt),
  );
  for (const file of files) {
    if ([...DONE, "removing"].includes(file.state) || !file.kept) continue;
    if (NEEDS_PHOTO_PERMISSION.has(file.kind) && !draft.synced.consents[MEDIA_PURPOSE]) continue;
    const outcome = await uploadFile(file, draft);
    if (outcome === "stop") return;
  }

  // 6. Send, once the teammate asked and nothing is left on the phone.
  draft = await getDraft(ref);
  if (!draft?.sendRequested) return;
  const pending = (await filesOf(ref)).filter((f) => f.kept && !DONE.includes(f.state));
  if (pending.length || draft.synced.answers !== JSON.stringify(apiBody(draft))) return;
  try {
    const server = await api("POST", `team/drafts/${ref}/submit`);
    if (["submitted", "in_review"].includes(server.publication_state)) {
      // Sent: the server has everything. Clear the phone (the owner's number, the pin, photos).
      for (const file of await filesOf(ref)) await deleteFile(file.id);
      await deleteDraft(ref);
      tell({ sent: ref, server });
    }
  } catch (error) {
    if (!isRefusal(error)) throw error;
    await setProblem(ref, problemFrom(error, "send"));
  }
}

/** Change a file the queue is working on, unless the teammate deleted it meanwhile (it may be
 * gone, or marked "removing"): then nothing is changed, and the next run deletes it. */
const update = (id, change) => patchFile(id, (f) => (f.state === "removing" ? false : change(f)));
const dropped = (file) => !file || file.state === "removing";

/** One photo, video or voice note: start -> PUT to storage -> finish (ADR-0004). "stop" ends
 * this draft's run (the owner's permission is missing); anything else moves on to the next file. */
async function uploadFile(start, draft) {
  let file = start;
  const publicId = draft.server.public_id;
  const fresh = file.upload && Date.now() - Date.parse(file.upload.at) < LINK_LIFETIME_MS;
  if (!file.media || (!file.stored && !fresh)) {
    if (file.media && file.media.status === "awaiting_upload") {
      // An old link that ran out: remove that empty item (best effort; the server also cleans
      // up unfinished uploads after a day).
      await api("DELETE", `media/${file.media.id}`).catch(() => null);
    }
    const body = { kind: file.kind, content_type: file.type, size_bytes: file.size };
    if (file.room) body.room = file.room; // the board photo and the voice note have none
    try {
      const answer = await api("POST", `listings/${publicId}/media`, body);
      file = await update(file.id, (f) => {
        f.media = answer.media;
        f.upload = { ...answer.upload, at: new Date().toISOString() };
        f.stored = false;
        f.state = "sending";
      });
      if (dropped(file)) {
        await api("DELETE", `media/${answer.media.id}`).catch(() => null); // deleted meanwhile
        return "next";
      }
    } catch (error) {
      if (!isRefusal(error)) throw error;
      if (error.code === "media_consent_missing") {
        await setProblem(draft.ref, problemFrom(error, "photos"));
        return "stop";
      }
      await update(file.id, (f) => {
        f.state = "failed";
        f.error = `error.${error.code}`;
      });
      return "next";
    }
  }
  if (!file.stored) {
    if (!(await putFile(file.upload, file.blob))) {
      await update(file.id, (f) => {
        f.upload = null; // refused link: start again on the next run
      });
      again = true;
      return "next";
    }
    file = await update(file.id, (f) => {
      f.stored = true;
    });
    if (dropped(file)) {
      again = true; // the next run deletes it on the server
      return "next";
    }
  }
  try {
    const answer = await api("POST", `media/${file.media.id}/finish`);
    const done = await update(file.id, (f) => {
      f.media = answer.media;
      if (answer.media.status === "failed") {
        f.state = "failed";
        f.error = `media_failure.${answer.media.failure}`;
      } else {
        f.state = "sent";
        // The server has it now: free the phone's space. A voice note keeps its sound until
        // Send, so the teammate can still play it (it is small).
        if (f.kind !== "voice_note") f.blob = null;
      }
    });
    if (dropped(done)) again = true;
  } catch (error) {
    if (!isRefusal(error)) throw error;
    await update(file.id, (f) => {
      f.stored = false; // "upload_missing": send the file again
      f.upload = null;
    });
    again = true;
  }
  return "next";
}
