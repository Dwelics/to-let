// Post a home (ADR-0011): the phone's place on the basics page, and the video page's files.
// Our own small file, no other script. Each file goes straight to our storage through a
// short-lived signed address (like the team app), then we are told it is there.
"use strict";

(function () {
  const csrf = () => {
    const input = document.querySelector("input[name=csrfmiddlewaretoken]");
    return input ? input.value : "";
  };

  // --- The basics page: "I'm at the home: use my place" --------------------------------------
  const place = document.querySelector("[data-place]");
  if (place && "geolocation" in navigator) {
    const button = place.querySelector("[data-use-phone]");
    const lat = place.querySelector("[data-lat]");
    const lng = place.querySelector("[data-lng]");
    const status = place.querySelector("[data-place-status]");
    const area = place.querySelector("[data-area]");
    button.hidden = false;
    button.addEventListener("click", () => {
      button.disabled = true;
      navigator.geolocation.getCurrentPosition(
        (where) => {
          lat.value = where.coords.latitude.toFixed(6);
          lng.value = where.coords.longitude.toFixed(6);
          status.textContent = "✓ " + place.dataset.found;
          status.classList.add("ok");
          button.classList.add("done");
          button.disabled = false;
        },
        () => {
          status.textContent = place.dataset.denied;
          status.classList.remove("ok");
          button.disabled = false;
          if (area) area.focus();
        },
        { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 },
      );
    });
    if (area) {
      area.addEventListener("change", () => {
        if (area.value) { lat.value = ""; lng.value = ""; status.textContent = ""; }
      });
    }
  }

  // --- The video page ----------------------------------------------------------------------------
  const box = document.querySelector("[data-recorder]");
  if (!box) return;
  const words = JSON.parse(box.dataset.words || "{}");
  const post = box.dataset.post;
  const progress = box.querySelector("[data-progress]");
  const bar = box.querySelector("[data-progress-bar]");
  const status = box.querySelector("[data-status]");
  const preview = box.querySelector("[data-preview]");
  const recordWords = box.querySelector("[data-record-words]");
  const recordLabel = box.querySelector("[data-record]");
  const MAX_CLIP = 300 * 1024 * 1024;
  const MIN_SECONDS = 5;

  const say = (el, text, good) => {
    if (!el) return;
    el.textContent = text;
    el.classList.toggle("ok", !!good);
    el.classList.toggle("bad", good === false);
  };

  const typeOf = (file, kind) => {
    const t = (file.type || "").split(";")[0].toLowerCase();
    if (t) return t;
    if (kind === "clip") return /\.mov$/i.test(file.name) ? "video/quicktime" : "video/mp4";
    return "image/jpeg";
  };

  const send = (file, kind, onProgress) =>
    fetch(`/post/${post}/media/`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify({ kind, content_type: typeOf(file, kind), size: file.size }),
    })
      .then((r) => r.json().then((body) => ({ ok: r.ok, body })))
      .then(({ ok, body }) => {
        if (!ok) throw new Error(body.error || "start");
        return new Promise((resolve, reject) => {
          const xhr = new XMLHttpRequest();
          xhr.open(body.method || "PUT", body.url);
          Object.entries(body.headers || {}).forEach(([k, v]) => xhr.setRequestHeader(k, v));
          xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
          xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve(body.id) : reject(new Error("put")));
          xhr.onerror = () => reject(new Error("put"));
          xhr.send(file);
        });
      })
      .then((id) =>
        fetch(`/post/${post}/media/${id}/done/`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-CSRFToken": csrf() },
        }).then((r) => { if (!r.ok) throw new Error("done"); return r.json(); }),
      );

  const seconds = (file) =>
    new Promise((resolve) => {
      const v = document.createElement("video");
      v.preload = "metadata";
      v.onloadedmetadata = () => resolve(v.duration || 0);
      v.onerror = () => resolve(0);
      v.src = URL.createObjectURL(file);
    });

  // The video
  const videoInput = box.querySelector("#video-input");
  if (videoInput) {
    videoInput.addEventListener("change", async () => {
      const file = videoInput.files[0];
      if (!file) return;
      if (file.size > MAX_CLIP) { say(status, words.big, false); return; }
      const length = await seconds(file);
      if (length && length < MIN_SECONDS) { say(status, words.short, false); return; }
      preview.src = URL.createObjectURL(file);
      preview.hidden = false;
      progress.hidden = false;
      bar.style.width = "0%";
      recordLabel.classList.add("busy");
      say(status, words.sending);
      try {
        await send(file, "clip", (part) => { bar.style.width = `${Math.round(part * 100)}%`; });
        bar.style.width = "100%";
        say(status, "✓ " + words.ready, true);
        recordWords.textContent = words.again;
        recordLabel.classList.add("done");
      } catch (e) {
        say(status, words.failed, false);
      } finally {
        recordLabel.classList.remove("busy");
        videoInput.value = "";
      }
    });
  }

  // The To-Let board's photo (a neighbour's post)
  const boardInput = box.querySelector("#board-input");
  if (boardInput) {
    const boardStatus = box.querySelector("[data-board-status]");
    boardInput.addEventListener("change", async () => {
      const file = boardInput.files[0];
      if (!file) return;
      say(boardStatus, words.sending);
      try {
        await send(file, "board_photo");
        say(boardStatus, "✓ " + words.sent, true);
        box.querySelector("[data-board-label]").classList.add("done");
      } catch (e) {
        say(boardStatus, words.failed, false);
      } finally {
        boardInput.value = "";
      }
    });
  }

  // More photos (optional)
  const photosInput = box.querySelector("#photos-input");
  if (photosInput) {
    const photosStatus = box.querySelector("[data-photos-status]");
    let sent = 0;
    photosInput.addEventListener("change", async () => {
      const files = Array.from(photosInput.files).slice(0, 15);
      for (const file of files) {
        say(photosStatus, `${words.sending} (${sent + 1})`);
        try {
          await send(file, "photo");
          sent += 1;
        } catch (e) {
          say(photosStatus, words.failed, false);
        }
      }
      if (sent) say(photosStatus, `✓ ${sent}`, true);
      photosInput.value = "";
    });
  }
})();
