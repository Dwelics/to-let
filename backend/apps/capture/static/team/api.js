/* Talking to the server. The team API answers {"detail", "error"} on refusals; screens show
 * the deck's words for `error` (error.<code>), never `detail` (staff English, D-36). */

const TIMEOUT_MS = 20000;
const UPLOAD_TIMEOUT_MS = 10 * 60 * 1000; // a big video on a slow network

/** No answer at all: no internet, a timeout, or the server is down. Try again later. */
export class Offline extends Error {}

/** The server answered with a refusal. `code` is the API's error code. */
export class Refused extends Error {
  constructor(status, body) {
    super(body?.error || `http_${status}`);
    this.status = status;
    this.code = body?.error || (status >= 500 ? "server" : "error");
    this.body = body || {};
  }
}

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function request(url, options, timeout) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } catch {
    throw new Offline("network");
  } finally {
    clearTimeout(timer);
  }
}

/** Call the team API: returns the JSON answer, throws Offline or Refused. */
export async function api(method, path, body) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRFToken"] = csrfToken();
  const response = await request(
    `/api/v1/${path}`,
    {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
    },
    TIMEOUT_MS,
  );
  let data = {};
  try {
    data = response.status === 204 ? {} : await response.json();
  } catch {
    data = {};
  }
  if (response.status >= 500) throw new Offline("server"); // our side: try again later
  if (!response.ok) throw new Refused(response.status, data);
  return data;
}

/** Send a file straight to storage with the presigned PUT (ADR-0004). True when stored;
 * false when the link was refused (expired or wrong); throws Offline without an answer. */
export async function putFile(upload, blob) {
  const response = await request(
    upload.url,
    { method: upload.method || "PUT", headers: upload.headers || {}, body: blob, credentials: "omit" },
    UPLOAD_TIMEOUT_MS,
  );
  if (response.status >= 500) throw new Offline("storage");
  return response.ok;
}

/** The answer means "this phone is no longer signed in". */
export const signedOut = (error) =>
  error instanceof Refused && ["not_authenticated", "authentication_failed"].includes(error.code);
