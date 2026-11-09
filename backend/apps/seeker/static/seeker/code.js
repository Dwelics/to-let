// The code page (F2-07, P4-I04): the only script on the seeker website (ADR-0009 §2.10).
// 1. Android Chrome can read the code from our SMS and fill it in (WebOTP): the SMS's last line
//    is "@<our address> #123456". The person taps Allow; we then send the form for them.
// 2. "Send again in 42 s" counts down; at 0 it gives way to the "Send the code again" button.
// Without this script the page still works: the keyboard offers the code (one-time-code), and
// the button shows after a reload.
(() => {
  "use strict";
  const form = document.querySelector("form[data-code]");
  const input = form && form.querySelector("input[name=code]");
  if (input && "OTPCredential" in window) {
    const stop = new AbortController();
    form.addEventListener("submit", () => stop.abort());
    navigator.credentials
      .get({ otp: { transport: ["sms"] }, signal: stop.signal })
      .then((otp) => {
        if (otp && otp.code) {
          input.value = otp.code;
          form.requestSubmit ? form.requestSubmit() : form.submit();
        }
      })
      .catch(() => {}); // dismissed, timed out or not supported: the person types it
  }

  const wait = document.querySelector("[data-wait]");
  const resend = document.querySelector("form[data-resend]");
  if (!wait || !resend) return;
  let left = Number(wait.dataset.wait) || 0;
  const pattern = wait.dataset.pattern || "";
  const tick = () => {
    left -= 1;
    if (left <= 0) {
      wait.hidden = true;
      resend.hidden = false;
      delete resend.dataset.exempt; // visible now: the design checks count it again
      return;
    }
    wait.textContent = pattern.replace("#", String(left));
    setTimeout(tick, 1000);
  };
  setTimeout(tick, 1000);
})();
