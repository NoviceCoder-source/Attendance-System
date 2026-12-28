/* Shared helpers: device id, CSRF-protected JSON POST and one-shot geolocation. No libraries. */
(function () {
  "use strict";
  const KEY = "att_device_id";

  function deviceId() {
    let id = null;
    try { id = localStorage.getItem(KEY); } catch (e) { /* private mode */ }
    if (!id) {
      id = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
        : Date.now().toString(36) + Math.random().toString(36).slice(2);
      try { localStorage.setItem(KEY, id); } catch (e) { /* ignore */ }
    }
    return id;
  }

  function csrf() {
    const m = document.querySelector("meta[name=csrf-token]");
    return m ? m.content : "";
  }

  async function postJSON(url, body) {
    const res = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify(Object.assign({ device_id: deviceId() }, body || {})),
    });
    let data = {};
    try { data = await res.json(); } catch (e) { data = { ok: false, message: "Unexpected server response." }; }
    return data;
  }

  /* Location is requested once, only when the student checks in/out. It is never tracked. */
  function locate(timeoutMs) {
    return new Promise(function (resolve, reject) {
      if (!navigator.geolocation) { reject(new Error("This browser cannot share location.")); return; }
      navigator.geolocation.getCurrentPosition(
        function (p) { resolve({ latitude: p.coords.latitude, longitude: p.coords.longitude, accuracy: p.coords.accuracy }); },
        function (err) {
          const msg = err.code === 1 ? "Location permission was denied. Allow location for this site and retry."
            : "Could not get your location. Turn on GPS and retry.";
          reject(new Error(msg));
        },
        { enableHighAccuracy: true, timeout: timeoutMs || 15000, maximumAge: 0 }
      );
    });
  }

  function show(el, ok, text) {
    if (!el) return;
    el.className = "alert mt-3 " + (ok ? "alert-success" : "alert-danger");
    el.textContent = text;
    el.hidden = false;
  }

  /* Every password field gets a View button. Fields are hidden again before the form is sent. */
  function addPasswordToggles() {
    document.querySelectorAll("input[type=password]").forEach(function (input) {
      const group = document.createElement("div");
      group.className = "input-group";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-outline-secondary";
      input.parentNode.insertBefore(group, input);
      group.append(input, btn);
      function set(visible) {
        input.type = visible ? "text" : "password";
        btn.textContent = visible ? "Hide" : "View";
        btn.setAttribute("aria-label", visible ? "Hide password" : "View password");
      }
      set(false);
      btn.addEventListener("click", function () { set(input.type === "password"); });
      if (input.form) input.form.addEventListener("submit", function () { set(false); });
    });
  }
  addPasswordToggles(); // the script is deferred, so the page is already parsed

  window.Att = { deviceId: deviceId, postJSON: postJSON, locate: locate, show: show };

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () { navigator.serviceWorker.register("/sw.js").catch(function () {}); });
  }
})();
