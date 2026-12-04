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

  // --- The basics as slides (D-67): one question a screen, the guide says a word on each -------
  const form = document.querySelector("form[data-slides]");
  if (form) slides(form);

  function slides(form) {
    const all = Array.from(form.querySelectorAll("[data-slide]"));
    const main = document.querySelector('[data-main][form="' + form.id + '"]');
    const back = document.querySelector("[data-back]");
    const fill = document.querySelector("[data-slide-fill]");
    const guide = document.querySelector("[data-buddy]");
    const bubble = guide && guide.querySelector("[data-buddy-say]");
    const lines = JSON.parse(form.dataset.lines || "{}");
    const hints = JSON.parse(form.dataset.hints || "{}");
    const money = JSON.parse(form.dataset.money || "{}");
    const amount = form.querySelector("#amount");
    const deposit = form.querySelector("#deposit");
    const amountChips = form.querySelector("[data-amount-chips]");
    const depositChips = form.querySelector("[data-deposit-chips]");
    const usual = form.querySelector("[data-usual]");
    if (!all.length || !main) return;

    const grouped = (n) => new Intl.NumberFormat("en-IN").format(n); // Indian grouping (standard §8.2)
    const words = (pattern, values) => pattern.replace(/\{(\w+)\}/g, (_, k) => values[k]);
    const digits = (input) => Number((input.value || "").replace(/\D/g, "")) || 0;
    const picked = (name) => {
      const input = form.querySelector('input[name="' + name + '"]:checked');
      return input ? input.value : "";
    };
    const lease = () => picked("listing_type") === "lease";
    const showAmount = (n) =>
      lease() && n >= 100000 ? words(money.lakh, { n: String(Math.round(n / 10000) / 10).replace(/\.0$/, "") }) : words(money.money, { amount: grouped(n) });

    // The amounts to tap: the usual ones for this size here; the deposit as months of the rent.
    function chip(text, value, input, onPick, sub) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (sub ? " two-line" : "");
      const top = document.createElement("span");
      top.textContent = text;
      b.append(top);
      if (sub) {
        const small = document.createElement("span");
        small.className = "chip-sub";
        small.textContent = sub;
        b.append(small);
      }
      b.dataset.value = String(value);
      b.setAttribute("aria-pressed", String(digits(input) === value));
      b.addEventListener("click", () => {
        input.value = String(value);
        b.parentElement.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c === b)));
        input.dispatchEvent(new Event("input", { bubbles: true }));
        if (onPick) onPick();
      });
      return b;
    }
    function amountsFor() {
      const kind = hints[lease() ? "lease" : "rent"] || {};
      const area = (form.querySelector("[data-area]") || {}).value || "";
      const bhk = picked("bhk");
      return ((kind[area] || {})[bhk] || (kind[""] || {})[bhk] || []);
    }
    function drawAmounts() {
      if (!amountChips) return;
      amountChips.replaceChildren(...amountsFor().map((n) => chip(showAmount(n), n, amount, () => later(next))));
      if (usual) usual.hidden = !amountChips.children.length;
    }
    function drawDeposits() {
      if (!depositChips) return;
      const rent = digits(amount);
      depositChips.replaceChildren(
        ...(rent && !lease() ? hints.months || [] : []).map((m) =>
          chip(words(money.money, { amount: grouped(rent * m) }), rent * m, deposit, () => later(next), words(money.months, { n: m })),
        ),
      );
    }
    amount.addEventListener("input", () => {
      amountChips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(Number(c.dataset.value) === digits(amount))));
      drawDeposits();
    });
    deposit.addEventListener("input", () => {
      depositChips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(Number(c.dataset.value) === digits(deposit))));
    });
    form.addEventListener("change", (e) => {
      if (["bhk", "listing_type", "area"].includes(e.target.name)) { drawAmounts(); drawDeposits(); }
    });

    // One slide at a time.
    let at = Math.max(0, all.findIndex((s) => s.querySelector(".has-error")));
    let timer = 0;
    const later = (step) => { clearTimeout(timer); timer = setTimeout(step, 420); };
    const done = (slide) =>
      Array.from(slide.querySelectorAll("[data-need]")).every((q) => {
        const input = q.querySelector("input[type=radio]:checked, input[type=text]");
        return input && (input.type === "radio" || digits(input) > 0);
      }) && (slide.dataset.slide !== "place" || Boolean((form.querySelector("[data-area]") || {}).value || (form.querySelector("[data-lat]") || {}).value));

    function show(i, from) {
      at = Math.max(0, Math.min(all.length - 1, i));
      all.forEach((s, n) => {
        s.classList.toggle("on", n === at);
        s.classList.toggle("from-left", n === at && from === "left");
        s.setAttribute("aria-hidden", String(n !== at));
      });
      if (fill) fill.style.width = `${Math.round(((at + 1) / all.length) * 100)}%`;
      const line = lines[all[at].dataset.slide];
      if (bubble && line) bubble.textContent = line;
      if (guide && from) {
        guide.classList.remove("cheer");
        void guide.offsetWidth; // start the little hop again
        guide.classList.add("cheer");
      }
      const content = form.closest(".content");
      if (content) content.scrollTop = 0;
      if (all[at].dataset.slide === "money") drawAmounts();
      if (all[at].dataset.slide === "deposit") drawDeposits();
    }
    function next() {
      if (!done(all[at])) {
        all[at].classList.remove("nudge");
        void all[at].offsetWidth;
        all[at].classList.add("nudge");
        return;
      }
      if (at < all.length - 1) show(at + 1, "right");
      else form.requestSubmit ? form.requestSubmit() : form.submit();
    }

    form.classList.add("slides-on");
    document.body.classList.add("slides-page");
    main.addEventListener("click", (e) => {
      e.preventDefault();
      next();
    });
    if (back) {
      back.addEventListener("click", (e) => {
        if (at > 0) { e.preventDefault(); show(at - 1, "left"); }
      });
    }
    // A single choice that answers the screen moves on by itself, like a quiz.
    form.addEventListener("change", (e) => {
      const slide = e.target.closest("[data-slide]");
      if (slide && slide.hasAttribute("data-auto") && e.target.type === "radio" && done(slide)) later(next);
    });
    form.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target.matches("input[type=text]")) { e.preventDefault(); next(); }
    });
    // Swipe left for the next question, right to go back.
    let x0 = null;
    form.addEventListener("touchstart", (e) => { x0 = e.touches[0].clientX; }, { passive: true });
    form.addEventListener("touchend", (e) => {
      if (x0 === null) return;
      const dx = e.changedTouches[0].clientX - x0;
      x0 = null;
      if (dx < -70) next();
      else if (dx > 70 && at > 0) show(at - 1, "left");
    });
    show(at);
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
