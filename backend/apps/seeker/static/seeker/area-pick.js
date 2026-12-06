// The place box (D-68): type an area or a PIN code and pick it from the list, or let the phone
// say where you are ("Near me" on Find a home, "I am at the home" on Post a home).
// Our own small file. Without it the box is a plain text box: the server reads the words.
"use strict";

(function () {
  document.querySelectorAll("[data-area-pick]").forEach(setUp);

  function setUp(box) {
    const input = box.querySelector("[data-where-input]");
    const list = box.querySelector("[data-where-list]");
    const area = box.querySelector("[data-where-area]");
    const pin = box.querySelector("[data-where-pin]");
    const near = box.querySelector("[data-where-near]");
    const lat = box.querySelector("[data-lat]");
    const lng = box.querySelector("[data-lng]");
    const nearButton = box.querySelector("[data-near]");
    const status = box.querySelector("[data-where-status]");
    const lang = box.dataset.lang || document.documentElement.lang || "en";
    const post = box.dataset.mode === "post";
    let items = [];
    let active = -1;
    let timer = 0;
    let asked = 0;

    const tell = (detail) => box.dispatchEvent(new CustomEvent("area-change", { bubbles: true, detail }));
    // Post a home: the area's pincode fills the home's own box when it is still empty (D-69).
    const pinBox = post && box.closest("form") ? box.closest("form").querySelector("[data-pincode]") : null;
    const fillPin = (code) => { if (pinBox && code && !pinBox.value) pinBox.value = code; };
    const say = (words, ok) => {
      if (!status) return;
      status.textContent = words || "";
      status.classList.toggle("ok", Boolean(ok));
    };
    function forgetPoint() {
      [near, lat, lng].forEach((field) => { if (field) field.value = ""; });
      if (nearButton) nearButton.classList.remove("done");
    }
    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }
    function draw() {
      list.replaceChildren(
        ...items.map((item, i) => {
          const row = document.createElement("li");
          row.id = `${list.id}-${i}`;
          row.className = "suggest-item";
          row.setAttribute("role", "option");
          row.setAttribute("aria-selected", String(i === active));
          const name = document.createElement("span");
          name.className = "suggest-name";
          name.textContent = item.label;
          row.append(name);
          if (item.sub) {
            const sub = document.createElement("span");
            sub.className = "suggest-sub";
            sub.textContent = item.sub;
            row.append(sub);
          }
          row.addEventListener("mousedown", (e) => e.preventDefault()); // the box keeps focus
          row.addEventListener("click", () => choose(i));
          return row;
        }),
      );
      list.hidden = items.length === 0;
      input.setAttribute("aria-expanded", String(!list.hidden));
      if (active >= 0) input.setAttribute("aria-activedescendant", `${list.id}-${active}`);
    }
    function choose(i) {
      const item = items[i];
      if (!item) return;
      input.value = item.label;
      if (area) area.value = item.slug || "";
      if (pin) pin.value = item.pin || "";
      forgetPoint();
      say(item.sub ? `✓ ${item.label} · ${item.sub}` : `✓ ${item.label}`, true);
      fillPin(item.pincode);
      close();
      tell(item);
    }
    async function ask(text) {
      const n = ++asked;
      try {
        const answer = await fetch(`${box.dataset.suggest}?${new URLSearchParams({ q: text, lang })}`, {
          headers: { Accept: "application/json" },
        });
        if (!answer.ok || n !== asked) return;
        items = (await answer.json()).areas || [];
        active = items.length ? 0 : -1;
        draw();
      } catch (error) {
        console.warn(error); // offline: the server reads the typed words when the form is sent
      }
    }

    input.addEventListener("input", () => {
      if (area) area.value = "";
      if (pin) pin.value = "";
      forgetPoint();
      say("");
      tell(null);
      clearTimeout(timer);
      const text = input.value.trim();
      if (text.length < 2) {
        items = [];
        close();
        return;
      }
      timer = setTimeout(() => ask(text), 140);
    });
    input.addEventListener("keydown", (e) => {
      if (list.hidden) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        active = Math.max(0, Math.min(items.length - 1, active + (e.key === "ArrowDown" ? 1 : -1)));
        draw();
        e.preventDefault();
      } else if (e.key === "Enter" && active >= 0) {
        choose(active);
        e.preventDefault();
        e.stopPropagation(); // the slides' Enter (next question) waits for a choice
      } else if (e.key === "Escape") {
        close();
      }
    });
    input.addEventListener("blur", () => setTimeout(close, 150));

    // The phone's place: rounded to ~100 m for a search; the home's own point for a post.
    if (nearButton && "geolocation" in navigator) {
      nearButton.hidden = false;
      nearButton.addEventListener("click", () => {
        nearButton.disabled = true;
        say(box.dataset.finding);
        navigator.geolocation.getCurrentPosition(
          async (where) => {
            const { latitude, longitude } = where.coords;
            if (lat) lat.value = latitude.toFixed(6);
            if (lng) lng.value = longitude.toFixed(6);
            if (near) near.value = `${latitude.toFixed(3)},${longitude.toFixed(3)}`;
            if (pin) pin.value = "";
            if (area && !post) area.value = "";
            try {
              const query = new URLSearchParams({ lat: latitude.toFixed(5), lng: longitude.toFixed(5), lang });
              const found = await (await fetch(`${box.dataset.here}?${query}`)).json();
              if (found.outside) {
                forgetPoint();
                say(found.words);
              } else {
                if (post && area) area.value = found.slug;
                fillPin(found.pincode);
                input.value = post ? found.label : `${box.dataset.nearWords} · ${found.label}`;
                say(`✓ ${found.label}${found.sub ? ` · ${found.sub}` : ""}`, true);
                nearButton.classList.add("done");
              }
            } catch (error) {
              console.warn(error);
              input.value = box.dataset.nearWords;
              nearButton.classList.add("done");
            }
            nearButton.disabled = false;
            tell(null);
          },
          () => {
            say(box.dataset.denied);
            nearButton.disabled = false;
            input.focus();
          },
          { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 },
        );
      });
    }

    // Empty hidden choices stay out of the address (/homes/?area=&pin= reads badly).
    if (input.form && !post) {
      input.form.addEventListener("submit", () => {
        [area, pin, near].forEach((field) => { if (field && !field.value) field.disabled = true; });
        const chosen = (area && area.value) || (pin && pin.value) || (near && near.value);
        if (chosen || !input.value.trim()) input.disabled = true;
      });
      // Back to this page (the browser keeps it as it was): every box works again.
      window.addEventListener("pageshow", () => {
        [input, area, pin, near].forEach((field) => { if (field) field.disabled = false; });
      });
    }
  }
})();
