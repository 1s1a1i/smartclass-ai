// Webcam capture for face enrollment. Captured frames are sent with the form, like uploaded files.
(function () {
  "use strict";
  const box = document.getElementById("captureBox");
  const form = document.getElementById("enrollForm");
  if (!box || !form) return;
  const video = document.getElementById("capVideo");
  const startBtn = document.getElementById("capStart");
  const snapBtn = document.getElementById("capSnap");
  const clearBtn = document.getElementById("capClear");
  const thumbs = document.getElementById("capThumbs");
  const count = document.getElementById("capCount");
  const captures = [];
  let stream = null;

  function render() {
    thumbs.innerHTML = "";
    captures.forEach((blob) => {
      const img = new Image();
      img.className = "thumb";
      img.alt = "Captured photo";
      img.src = URL.createObjectURL(blob);
      thumbs.appendChild(img);
    });
    count.textContent = captures.length + " captured";
  }

  startBtn.addEventListener("click", async () => {
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 960 } }, audio: false });
      video.srcObject = stream;
      await video.play();
      snapBtn.disabled = false;
    } catch (err) {
      alert("The webcam could not be used (" + (err.name || "error") + "). Upload photos instead.");
    }
  });
  snapBtn.addEventListener("click", () => {
    const c = document.createElement("canvas");
    c.width = video.videoWidth;
    c.height = video.videoHeight;
    c.getContext("2d").drawImage(video, 0, 0);
    c.toBlob((blob) => { captures.push(blob); render(); }, "image/jpeg", 0.92);
  });
  clearBtn.addEventListener("click", () => { captures.length = 0; render(); });

  form.addEventListener("submit", async (e) => {
    if (!captures.length) return; // normal upload path
    e.preventDefault();
    const data = new FormData(form);
    captures.forEach((blob, i) => data.append("captures", blob, "capture" + i + ".jpg"));
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    submit.textContent = "Checking photos...";
    const r = await fetch(form.action, { method: "POST", body: data, credentials: "same-origin" });
    window.location.href = r.url;
  });
  window.addEventListener("pagehide", () => { if (stream) stream.getTracks().forEach((t) => t.stop()); });
})();
