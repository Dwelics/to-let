/* Watch (ADR-0010 D-53): the only script on the seeker website besides the code page's.
 * Without it the page still works (the videos have their own controls, Save is a form, Share is
 * a WhatsApp link). With it:
 * - the home in view plays (muted) and the others pause; only the next video is loaded;
 * - on mobile data a video waits for a tap and says how many MB it may cost (plan SC-10);
 * - tap the picture to pause or play; Sound turns the sound on for every home;
 * - a thin line shows how far the video is; ArrowDown / ArrowUp move on a laptop;
 * - Save without leaving the page; Share opens the phone's own share sheet when it has one. */
(() => {
  "use strict";
  const feed = document.querySelector("[data-feed]");
  if (!feed) return;
  const reels = Array.from(feed.querySelectorAll("[data-reel]"));
  const net = navigator.connection;
  const costly = Boolean(net && (net.saveData || net.type === "cellular" || /(^|-)(2g|3g)$/.test(net.effectiveType || "")));
  let sound = false;
  let current = null;

  const videoOf = (reel) => (reel ? reel.querySelector("video") : null);

  for (const reel of reels) {
    const video = videoOf(reel);
    if (!video) continue;
    video.controls = false; // our own controls from here on
    video.disableRemotePlayback = true; // no "cast" button over the top bar
    const ask = reel.querySelector("[data-play]");
    if (ask) {
      const words = ask.querySelector("[data-pattern]");
      words.textContent = words.dataset.pattern.replace("#", video.dataset.mb || "1");
    }
    const soundButton = reel.querySelector("[data-sound]");
    if (soundButton) soundButton.hidden = false;
  }

  function play(reel) {
    const video = videoOf(reel);
    if (!video) return;
    const ask = reel.querySelector("[data-play]");
    if (costly && !video.dataset.allowed) {
      if (ask) ask.hidden = false;
      return;
    }
    if (ask) ask.hidden = true;
    video.muted = !sound;
    const started = video.play();
    if (started && started.catch) {
      started.catch(() => { if (ask) ask.hidden = false; });
    }
  }

  function pause(reel) {
    const video = videoOf(reel);
    if (video && !video.paused) video.pause();
  }

  function warm(reel) {
    const video = videoOf(reel);
    if (video && video.preload === "none" && !costly) video.preload = "metadata";
  }

  // The eye (D-68): a reel on screen for 2 s counts as seen, once (the server counts a browser
  // once a day for a home).
  const token = () => {
    const input = feed.querySelector("[name=csrfmiddlewaretoken]");
    return input ? input.value : "";
  };
  let seenTimer = 0;
  function countSeen(reel) {
    clearTimeout(seenTimer);
    if (!reel.dataset.seen || reel.dataset.counted) return;
    seenTimer = setTimeout(() => {
      reel.dataset.counted = "1";
      fetch(reel.dataset.seen, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": token() } })
        .catch(() => {});
    }, 2000);
  }

  const watcher = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const reel = entry.target;
      if (entry.isIntersecting && entry.intersectionRatio >= 0.6) {
        current = reel;
        play(reel);
        warm(reels[reels.indexOf(reel) + 1]);
        countSeen(reel);
      } else {
        pause(reel);
      }
    }
  }, { root: feed, threshold: [0, 0.6, 1] });
  reels.forEach((reel) => watcher.observe(reel));

  feed.addEventListener("click", (event) => {
    const ask = event.target.closest("[data-play]");
    if (ask) {
      const reel = ask.closest("[data-reel]");
      const video = videoOf(reel);
      if (video) video.dataset.allowed = "1";
      play(reel);
      return;
    }
    const soundButton = event.target.closest("[data-sound]");
    if (soundButton) {
      sound = !sound;
      feed.querySelectorAll("[data-sound]").forEach((b) => b.setAttribute("aria-pressed", String(sound)));
      const video = videoOf(current);
      if (video) video.muted = !sound;
      return;
    }
    const media = event.target.closest("[data-media]");
    if (media && media.tagName === "VIDEO") {
      const reel = media.closest("[data-reel]");
      if (media.paused) {
        media.dataset.allowed = "1";
        play(reel);
      } else {
        media.pause();
      }
    }
  });

  feed.addEventListener("timeupdate", (event) => {
    const video = event.target;
    const reel = video.closest && video.closest("[data-reel]");
    const bar = reel && reel.querySelector("[data-progress]");
    if (bar && video.duration) bar.style.width = `${(100 * video.currentTime) / video.duration}%`;
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.target.closest("input, textarea, select")) return;
    const by = { ArrowDown: 1, PageDown: 1, ArrowUp: -1, PageUp: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    feed.scrollBy({ top: by * feed.clientHeight, behavior: "smooth" });
  });

  feed.addEventListener("submit", async (event) => {
    const form = event.target.closest("[data-save]");
    if (!form) return;
    event.preventDefault();
    const token = form.querySelector("[name=csrfmiddlewaretoken]");
    try {
      const answer = await fetch(form.action, {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json", "X-CSRFToken": token ? token.value : "" },
      });
      if (!answer.ok) throw new Error(String(answer.status));
      const { saved } = await answer.json();
      const button = form.querySelector("button");
      button.classList.toggle("on", saved);
      button.setAttribute("aria-pressed", String(saved));
      button.querySelector("[data-words]").textContent = saved ? button.dataset.on : button.dataset.off;
    } catch {
      form.submit(); // the form without the script: the page reloads where it was
    }
  });

  feed.addEventListener("click", async (event) => {
    const share = event.target.closest("[data-share]");
    if (!share || !navigator.share) return;
    event.preventDefault();
    try {
      await navigator.share({ title: share.dataset.title, url: share.dataset.url });
    } catch {
      /* the person closed the share sheet */
    }
  });
})();
