/* Everything the app keeps on the phone, in IndexedDB (ADR-0007 §2.1):
 * - drafts: one record per board, saved on every tap (key: the draft's client_ref);
 * - files:  the photos and videos as blobs, until the server has them (key: a local id);
 * - meta:   small settings (the language, who is signed in, our area shapes).
 * Each change is one read-modify-write transaction, so the screens and the send queue can
 * work at the same time without overwriting each other. */

const DB_NAME = "tolet-team";
const DB_VERSION = 1;
let opening = null;

function open() {
  if (!opening) {
    opening = new Promise((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains("drafts")) db.createObjectStore("drafts", { keyPath: "ref" });
        if (!db.objectStoreNames.contains("files")) {
          const files = db.createObjectStore("files", { keyPath: "id" });
          files.createIndex("ref", "ref");
        }
        if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta", { keyPath: "key" });
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }
  return opening;
}

function done(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function run(storeName, mode, work) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeName, mode);
    let result;
    Promise.resolve(work(tx.objectStore(storeName)))
      .then((value) => {
        result = value;
      })
      .catch((error) => {
        tx.abort();
        reject(error);
      });
    tx.oncomplete = () => resolve(result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error("aborted"));
  });
}

export const getDraft = (ref) => run("drafts", "readonly", (s) => done(s.get(ref)));
export const allDrafts = () => run("drafts", "readonly", (s) => done(s.getAll()));
export const putDraft = (draft) => run("drafts", "readwrite", (s) => done(s.put(draft)));
export const deleteDraft = (ref) => run("drafts", "readwrite", (s) => done(s.delete(ref)));

/** Change a draft in one transaction: change(draft) edits it in place (or returns false to
 * skip). Returns the saved draft, or undefined if it no longer exists. */
export function patchDraft(ref, change) {
  return run("drafts", "readwrite", async (store) => {
    const draft = await done(store.get(ref));
    if (!draft) return undefined;
    if (change(draft) === false) return draft;
    draft.updatedAt = new Date().toISOString();
    await done(store.put(draft));
    return draft;
  });
}

export const getFile = (id) => run("files", "readonly", (s) => done(s.get(id)));
export const putFile = (file) => run("files", "readwrite", (s) => done(s.put(file)));
export const deleteFile = (id) => run("files", "readwrite", (s) => done(s.delete(id)));
export const filesOf = (ref) => run("files", "readonly", (s) => done(s.index("ref").getAll(ref)));
export const allFiles = () => run("files", "readonly", (s) => done(s.getAll()));

export function patchFile(id, change) {
  return run("files", "readwrite", async (store) => {
    const file = await done(store.get(id));
    if (!file) return undefined;
    if (change(file) === false) return file;
    await done(store.put(file));
    return file;
  });
}

export async function getMeta(key, fallback = null) {
  const row = await run("meta", "readonly", (s) => done(s.get(key)));
  return row ? row.value : fallback;
}

export const setMeta = (key, value) => run("meta", "readwrite", (s) => done(s.put({ key, value })));

/** A random id (the draft's client_ref is a UUID v4). */
export function newId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}
