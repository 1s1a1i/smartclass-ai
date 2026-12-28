// SmartClass AI client behaviour.
(function () {
  "use strict";

  // Theme toggle (persisted per browser)
  const root = document.documentElement;
  const saved = localStorage.getItem("sc-theme");
  if (saved) root.setAttribute("data-bs-theme", saved);
  const toggle = document.getElementById("themeToggle");
  if (toggle) toggle.addEventListener("click", () => {
    const next = root.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
    root.setAttribute("data-bs-theme", next);
    localStorage.setItem("sc-theme", next);
  });

  // Toast dismissal and auto-hide
  document.querySelectorAll(".toast").forEach((t) => {
    t.querySelector("[data-toast-close]")?.addEventListener("click", () => t.remove());
    setTimeout(() => t.remove(), 6000);
  });

  // Confirmation dialogs on forms/buttons
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (!window.confirm(form.dataset.confirm)) e.preventDefault();
    });
  });

  // Live search and status filter in the attendance table
  const rows = document.querySelectorAll("[data-row]");
  const search = document.getElementById("searchBox");
  const filter = document.getElementById("filterStatus");
  function applyFilters() {
    const q = (search?.value || "").toLowerCase().trim();
    const st = filter?.value || "";
    rows.forEach((row) => {
      const status = row.querySelector(".status-select")?.value || row.dataset.status;
      const okName = !q || row.dataset.name.includes(q);
      const okStatus = !st || status === st;
      row.style.display = okName && okStatus ? "" : "none";
    });
  }
  search?.addEventListener("input", applyFilters);
  filter?.addEventListener("change", applyFilters);

  // Quick actions: mark all present / absent / reset (client-side until saved)
  document.querySelectorAll("[data-set-all]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const value = btn.dataset.setAll;
      document.querySelectorAll(".status-select").forEach((s) => { s.value = value; });
      markDirty();
    });
  });

  // Autosave drafts to the server. The "saved" badge only appears after the server confirms.
  const cfg = window.SC_ATTENDANCE;
  const state = document.getElementById("saveState");
  const form = document.getElementById("attendanceForm");
  let dirty = false, timer = null;
  function markDirty() {
    if (!cfg || !cfg.editable) return;
    dirty = true;
    if (state) state.textContent = "Unsaved changes";
    clearTimeout(timer);
    timer = setTimeout(sendDraft, 1500);
    try {
      localStorage.setItem("sc-draft-" + cfg.sessionId, JSON.stringify(collect()));
    } catch (e) { /* storage may be unavailable; server copy is still authoritative */ }
  }
  function collect() {
    const updates = {};
    document.querySelectorAll("[data-row]").forEach((row) => {
      const sel = row.querySelector(".status-select");
      if (!sel) return;
      const sid = sel.name.replace("status_", "");
      const arrival = row.querySelector(".arrival")?.value || null;
      const remarks = row.querySelector("input[name^=remarks_]")?.value || "";
      updates[sid] = { status: sel.value, arrival_time: arrival, remarks: remarks };
    });
    return updates;
  }
  async function sendDraft() {
    if (!cfg || !dirty) return;
    if (state) state.textContent = "Saving…";
    try {
      const res = await fetch(cfg.draftUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json",
                   "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content },
        credentials: "same-origin",
        body: JSON.stringify({ updates: collect() }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        dirty = false;
        localStorage.removeItem("sc-draft-" + cfg.sessionId);
        if (state) state.textContent = "Saved to server " + new Date().toLocaleTimeString();
      } else {
        if (state) state.textContent = "Not saved: " + (data.error || "server error") + ". Your edits are kept on this device.";
      }
    } catch (e) {
      if (state) state.textContent = "Offline — draft kept on this device and will sync when you reconnect.";
    }
  }
  if (form && cfg && cfg.editable) {
    form.addEventListener("change", markDirty);
    form.addEventListener("input", markDirty);
    window.addEventListener("online", sendDraft);
    // Restore an unsynced local draft if the page was reloaded before sync finished
    try {
      const local = localStorage.getItem("sc-draft-" + cfg.sessionId);
      if (local) {
        const updates = JSON.parse(local);
        Object.entries(updates).forEach(([sid, v]) => {
          const sel = form.querySelector(`[name="status_${sid}"]`);
          if (sel) sel.value = v.status;
          const arr = form.querySelector(`[name="arrival_${sid}"]`);
          if (arr && v.arrival_time) arr.value = v.arrival_time;
          const rem = form.querySelector(`[name="remarks_${sid}"]`);
          if (rem) rem.value = v.remarks || "";
        });
        if (state) state.textContent = "Restored unsynced draft from this device.";
        markDirty();
      }
    } catch (e) { /* ignore corrupt local data */ }
  }

  // Service worker: caches the application shell only (never student records)
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
})();
