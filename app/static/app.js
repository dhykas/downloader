// Swap error responses too (the server sends a friendly fragment + HX-Retarget #flash).
htmx.config.responseHandling = [
  { code: "204", swap: false },
  { code: "[23]..", swap: true },
  { code: "[45]..", swap: true, error: true },
];

(function () {
  const KEY = "autodl";
  const done = new Set(JSON.parse(sessionStorage.getItem(KEY) || "[]"));
  const save = () => sessionStorage.setItem(KEY, JSON.stringify([...done].slice(-300)));

  function scan() {
    // Start a browser download as soon as a file is ready (hidden iframe allows several at once).
    document.querySelectorAll(".autodl").forEach((el) => {
      const id = el.dataset.id;
      if (done.has(id)) return;
      done.add(id);
      save();
      const f = document.createElement("iframe");
      f.style.display = "none";
      f.src = el.dataset.url;
      document.body.appendChild(f);
    });
    // Show stored UTC times in the visitor's local time.
    document.querySelectorAll("time[datetime]:not([data-local])").forEach((t) => {
      const d = new Date(t.getAttribute("datetime"));
      if (!isNaN(d)) {
        t.textContent = d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
        t.dataset.local = "1";
      }
    });
  }

  let timer;
  new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(scan, 50);
  }).observe(document.body, { childList: true, subtree: true });
  scan();

  // Paste button: read the clipboard, fill the link box and fetch straight away.
  // Pasting a link with Ctrl+V into the empty box also fetches it.
  const input = document.querySelector('input[name="url"]');
  const pasteBtn = document.getElementById("paste-btn");
  const looksLikeUrl = (s) => /^https?:\/\/\S+$/i.test(s);
  const fetchUrl = (text) => {
    input.value = text.trim();
    if (looksLikeUrl(input.value)) input.form.requestSubmit();
  };
  if (input && pasteBtn) {
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      pasteBtn.hidden = true; // browser can't read the clipboard: Ctrl+V still works
    }
    pasteBtn.addEventListener("click", async () => {
      try {
        const text = (await navigator.clipboard.readText()).trim();
        if (!text) throw new Error("empty");
        fetchUrl(text);
      } catch {
        input.focus();
        input.placeholder = "Clipboard not allowed here. Press Ctrl+V (or long-press → Paste).";
      }
    });
    input.addEventListener("paste", (e) => {
      if (input.value.trim()) return; // only when the box was empty
      const text = (e.clipboardData || window.clipboardData).getData("text").trim();
      if (!looksLikeUrl(text)) return;
      e.preventDefault();
      fetchUrl(text);
    });
  }

  // Mark the current page in the top bar.
  document.querySelectorAll(".nav-link").forEach((a) => {
    const p = new URL(a.href).pathname.replace(/\/$/, "");
    if (location.pathname.replace(/\/$/, "") === p) a.setAttribute("aria-current", "page");
  });

  // Shared from another app (Android share menu → /share → ?u=<link>): fetch it right away.
  const shared = new URLSearchParams(location.search).get("u");
  if (input && shared) {
    history.replaceState(null, "", location.pathname);
    fetchUrl(shared);
  }

  // Lets the phone install the site as an app (and list it in the share menu).
  const manifest = document.querySelector('link[rel="manifest"]');
  if ("serviceWorker" in navigator && manifest) {
    const base = new URL(manifest.href).pathname.replace(/\/manifest\.webmanifest$/, "");
    navigator.serviceWorker.register(base + "/sw.js", { scope: base + "/" }).catch(() => {});
  }

  document.body.addEventListener("htmx:beforeRequest", () => {
    const f = document.getElementById("flash");
    if (f) f.innerHTML = "";
  });
})();
