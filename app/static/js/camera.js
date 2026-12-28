// Live camera attendance. Frames go to the server every ~1.2 s; nothing is stored in the browser.
(function () {
  "use strict";
  const root = document.getElementById("cameraRoot");
  if (!root) return;

  const cfg = {
    frame: root.dataset.frameUrl, status: root.dataset.statusUrl, stop: root.dataset.stopUrl,
    start: root.dataset.startUrl, panel: root.dataset.panelUrl, bridge: root.dataset.bridgeUrl,
    intervalMs: 1200,
  };
  const video = document.getElementById("preview");
  const overlay = document.getElementById("overlay");
  const ctx = overlay.getContext("2d");
  const messages = document.getElementById("cameraMessages");
  const stateBadge = document.getElementById("cameraState");
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const grab = document.createElement("canvas");

  let stream = null, timer = null, busy = false, failures = 0, lastFaces = [], frameW = 640, frameH = 480;

  const COLORS = { auto: "#22c55e", suggest: "#f59e0b", multiple: "#fb923c", unknown: "#ef4444", retry: "#94a3b8" };

  function setState(text, cls) {
    stateBadge.textContent = text;
    stateBadge.className = "badge " + cls;
  }
  function say(lines) {
    messages.innerHTML = "";
    (lines || []).forEach((t) => {
      const d = document.createElement("div");
      d.className = "alert alert-warning py-1 small mb-1";
      d.textContent = t;
      messages.appendChild(d);
    });
  }
  function cameraErrorText(err) {
    switch (err && err.name) {
      case "NotAllowedError":
      case "SecurityError":
        return "Camera permission was denied. Allow camera access in the browser address bar, then press Start Camera. Manual attendance is still available.";
      case "NotFoundError":
      case "OverconstrainedError":
        return "No camera was found on this device. Connect a webcam, or use manual attendance.";
      case "NotReadableError":
        return "The camera is in use by another application. Close it and press Start Camera again.";
      default:
        return "The camera could not start" + (err && err.message ? ": " + err.message : ".");
    }
  }

  async function resumeOnServer() {
    if (root.dataset.recognitionStatus === "active") return true;
    const r = await fetch(cfg.start, {
      method: "POST", credentials: "same-origin",
      headers: { "X-CSRFToken": csrf, "X-Requested-With": "fetch" },
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.ok) { say([d.error || "Recognition could not be resumed."]); return false; }
    root.dataset.recognitionStatus = "active";
    return true;
  }

  async function startCamera() {
    if (stream) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setState("Unsupported", "bg-danger");
      say(["This browser cannot use the camera here. Use Chrome, Edge or Firefox over HTTPS, or manual attendance."]);
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
    } catch (err) {
      stream = null;
      setState("Unavailable", "bg-danger");
      say([cameraErrorText(err)]);
      return;
    }
    video.srcObject = stream;
    await video.play().catch(() => {});
    stream.getVideoTracks()[0].addEventListener("ended", () => {
      stopLoop();
      setState("Disconnected", "bg-danger");
      say(["The camera stream disconnected. Reconnect it and press Start Camera, or continue with manual attendance."]);
    });
    if (!(await resumeOnServer())) return;
    setState("Live", "bg-success");
    failures = 0;
    startLoop();
  }

  function stopCamera() {
    stopLoop();
    if (stream) stream.getTracks().forEach((t) => t.stop());
    stream = null;
    video.srcObject = null;
    clearOverlay();
    setState("Camera off", "bg-secondary");
    fetch(cfg.stop, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf } })
      .then(() => { root.dataset.recognitionStatus = "stopped"; })
      .catch(() => {});
  }

  function startLoop() {
    stopLoop();
    timer = setInterval(sendFrame, cfg.intervalMs);
    sendFrame();
  }
  function stopLoop() {
    if (timer) clearInterval(timer);
    timer = null;
  }

  function sendFrame() {
    if (busy || !stream || video.readyState < 2 || !video.videoWidth) return;
    busy = true;
    frameW = 640;
    frameH = Math.round(video.videoHeight * (640 / video.videoWidth)) || 480;
    grab.width = frameW;
    grab.height = frameH;
    grab.getContext("2d").drawImage(video, 0, 0, frameW, frameH);
    grab.toBlob(async (blob) => {
      try {
        const body = new FormData();
        body.append("frame", blob, "frame.jpg");
        const r = await fetch(cfg.frame, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": csrf } });
        const d = await r.json().catch(() => ({ ok: false, error: "Unexpected server response." }));
        if (r.status === 409) {
          stopLoop();
          setState("Stopped", "bg-secondary");
          say([d.error || "Recognition is stopped."]);
          return;
        }
        if (!r.ok || !d.ok) throw new Error(d.error || ("HTTP " + r.status));
        failures = 0;
        lastFaces = d.faces || [];
        drawFaces();
        say(d.messages);
        setState("Live", "bg-success");
      } catch (err) {
        failures += 1;
        if (failures >= 3) {
          setState("Network problem", "bg-warning text-dark");
          say(["Frames are not reaching the server (" + err.message + "). Manual attendance is still available."]);
        }
      } finally {
        busy = false;
      }
    }, "image/jpeg", 0.85);
  }

  function clearOverlay() {
    ctx.clearRect(0, 0, overlay.width, overlay.height);
  }

  function drawFaces() {
    overlay.width = video.clientWidth;
    overlay.height = video.clientHeight;
    clearOverlay();
    const sx = overlay.width / frameW, sy = overlay.height / frameH;
    ctx.font = "13px system-ui, sans-serif";
    ctx.lineWidth = 3;
    lastFaces.forEach((f) => {
      const [top, right, bottom, left] = f.box;
      const color = COLORS[f.category] || "#fff";
      ctx.strokeStyle = color;
      ctx.strokeRect(left * sx, top * sy, (right - left) * sx, (bottom - top) * sy);
      let label;
      if (f.student) label = f.student.roll + " " + f.student.name + (f.score ? " · " + Math.round(f.score) : "");
      else label = f.label || f.category;
      const w = ctx.measureText(label).width + 10;
      ctx.fillStyle = color;
      ctx.fillRect(left * sx, Math.max(top * sy - 20, 0), w, 20);
      ctx.fillStyle = "#0f172a";
      ctx.fillText(label, left * sx + 5, Math.max(top * sy - 6, 14));
    });
  }

  // ---- live status panel
  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }
  async function pollStatus() {
    try {
      const r = await fetch(cfg.status, { credentials: "same-origin" });
      const d = await r.json();
      if (!d.ok) return;
      setText("statEnrolled", d.total_enrolled);
      setText("statRecognized", d.recognized);
      setText("statAwaiting", d.awaiting_verification);
      setText("statNotDetected", d.not_detected);
      setText("statUnknown", d.unknown_faces);
      setText("statCamera", d.camera);
      setText("statProgressText", d.progress + "%");
      document.getElementById("statProgress").style.width = d.progress + "%";
      document.querySelector('[role="progressbar"]').setAttribute("aria-valuenow", d.progress);
      setText("statDuplicates", d.duplicates_ignored ? d.duplicates_ignored + " repeat detections ignored" : "");
      if (d.attendance_status === "submitted") setText("statCamera", "submitted");
    } catch (e) { /* keep last values; the frame loop reports network problems */ }
  }
  async function refreshPanel() {
    const panel = document.getElementById("panel");
    if (panel.contains(document.activeElement)) return; // do not wipe a remark being typed
    try {
      const r = await fetch(cfg.panel, { credentials: "same-origin" });
      if (r.ok) panel.innerHTML = await r.text();
    } catch (e) { /* ignore */ }
  }

  // ---- retry and bridge token
  document.getElementById("btnStart").addEventListener("click", startCamera);
  document.getElementById("btnStop").addEventListener("click", stopCamera);
  document.getElementById("btnRetry").addEventListener("click", () => {
    if (!stream) { say(["Start the camera first."]); return; }
    say(["Scanning again..."]);
    sendFrame();
  });
  document.addEventListener("click", (e) => {
    if (e.target.matches("[data-retry]")) {
      if (!stream) { say(["Start the camera first, then retry detection."]); return; }
      sendFrame();
    }
  });
  document.getElementById("btnBridge").addEventListener("click", async () => {
    const r = await fetch(cfg.bridge, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf } });
    const d = await r.json().catch(() => ({}));
    const box = document.getElementById("bridgeBox");
    if (!r.ok || !d.ok) { box.textContent = "Could not create a token."; return; }
    box.innerHTML = "";
    const p = document.createElement("p");
    p.className = "small mb-1";
    p.textContent = "Copy this token now. It is shown once. Run on the classroom computer:";
    const code = document.createElement("pre");
    code.className = "small bg-dark text-light p-2 rounded";
    code.textContent = "python scripts/camera_bridge.py --server " + location.origin +
      " --session " + d.session_id + " --token " + d.token + " --source 0";
    box.append(p, code);
  });

  window.addEventListener("pagehide", () => { if (stream) stream.getTracks().forEach((t) => t.stop()); });
  setInterval(pollStatus, 2500);
  setInterval(refreshPanel, 4000);
  pollStatus();
})();
