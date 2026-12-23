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
        t.textContent = d.toLocaleString();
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

  document.body.addEventListener("htmx:beforeRequest", () => {
    const f = document.getElementById("flash");
    if (f) f.innerHTML = "";
  });
})();
