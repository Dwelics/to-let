/* Voice notes on F1-19 (P3-I14, D-35): "Hold to speak" records with the phone's microphone
 * (MediaRecorder) while the finger stays on the button. app.js keeps the recording on the phone
 * like a photo (IndexedDB) and the send queue takes it to the server, where it stays private
 * (our team only). Offered only where the phone can record (SC-8: hidden, not broken): a secure
 * page (HTTPS or localhost), the microphone API, and a format the server takes. */

export const MAX_SECONDS = 120; // apps/media/rules.py MAX_VOICE_SECONDS [E]: recording stops here
export const MIN_SECONDS = 1.5; // shorter = a tap, not a note (the server's own minimum is 1 s)
const BITS_PER_SECOND = 32000; // clear speech in Opus: about 0.5 MB for 2 minutes
// What the server takes (rules.VOICE_CONTENT_TYPES), best first. The codec part is dropped when
// the file is sent: "audio/webm;codecs=opus" goes as "audio/webm".
const FORMATS = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus", "audio/ogg"];

let format; // the first format this phone records, or null; worked out once

export function recordingFormat() {
  if (format !== undefined) return format;
  format = null;
  try {
    if (navigator.mediaDevices?.getUserMedia && typeof MediaRecorder === "function" && MediaRecorder.isTypeSupported) {
      format = FORMATS.find((type) => MediaRecorder.isTypeSupported(type)) || null;
    }
  } catch {
    format = null;
  }
  return format;
}

export const canRecord = () => recordingFormat() !== null;

/** "audio/webm;codecs=opus" -> "audio/webm" (what the server's upload check compares). */
export const baseType = (type) => String(type || "").split(";")[0].trim().toLowerCase();

/* One recording at a time. hold() = the finger went down: ask for the microphone (the first
 * time, the phone asks the teammate), then record while the finger stays down. release() = the
 * finger came up: stop. The caller hears back through:
 *   tick(seconds)  while recording (4 times a second);
 *   done(result)   {blob, type, seconds}, or {short: true} for a tap (or a finger lifted while
 *                  the phone was still asking for the microphone);
 *   refused()      no microphone: the teammate said No, or the phone has none. */
let current = null;

export const isBusy = () => current !== null; // asking for the microphone, or recording

export function hold({ tick, done, refused }) {
  if (current) return;
  const session = { held: true, recorder: null, stream: null, chunks: [], startedAt: 0, timer: null, tick, done, refused };
  current = session;
  navigator.mediaDevices
    .getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
    .then((stream) => {
      session.stream = stream;
      if (session.held) begin(session);
      else finish(session, { short: true });
    })
    .catch(() => {
      if (current === session) current = null;
      refused();
    });
}

export function release() {
  const session = current;
  if (!session) return;
  session.held = false;
  clearInterval(session.timer);
  if (session.recorder && session.recorder.state !== "inactive") session.recorder.stop();
  // Still asking for the microphone: hold() sees `held` is false when the answer comes.
}

function begin(session) {
  let recorder;
  try {
    recorder = new MediaRecorder(session.stream, { mimeType: recordingFormat(), audioBitsPerSecond: BITS_PER_SECOND });
  } catch {
    stopMicrophone(session);
    if (current === session) current = null;
    session.refused();
    return;
  }
  session.recorder = recorder;
  recorder.addEventListener("dataavailable", (event) => {
    if (event.data?.size) session.chunks.push(event.data);
  });
  recorder.addEventListener("stop", () => {
    const seconds = Math.min(MAX_SECONDS, (performance.now() - session.startedAt) / 1000);
    const type = recorder.mimeType || recordingFormat();
    const blob = new Blob(session.chunks, { type });
    finish(session, seconds < MIN_SECONDS || !blob.size ? { short: true } : { blob, type: baseType(type), seconds });
  });
  recorder.start();
  session.startedAt = performance.now();
  session.timer = setInterval(() => {
    const seconds = (performance.now() - session.startedAt) / 1000;
    if (seconds >= MAX_SECONDS) release(); // the limit: it stops by itself
    else session.tick(seconds);
  }, 250);
  session.tick(0);
}

function finish(session, result) {
  clearInterval(session.timer);
  stopMicrophone(session);
  if (current === session) current = null;
  session.done(result);
}

/** Let go of the microphone (the phone's "mic in use" sign goes off). */
function stopMicrophone(session) {
  for (const track of session.stream?.getTracks() || []) track.stop();
}
