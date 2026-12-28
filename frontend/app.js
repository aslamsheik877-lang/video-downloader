const lookupForm = document.getElementById("lookup-form");
const urlInput = document.getElementById("video-url");
const pasteBtn = document.getElementById("paste-btn");
const checkBtn = document.getElementById("check-btn");
const statusBox = document.getElementById("status-box");

const previewCard = document.getElementById("preview-card");
const previewThumb = document.getElementById("preview-thumb");
const previewDuration = document.getElementById("preview-duration");
const previewTitle = document.getElementById("preview-title");
const previewUploader = document.getElementById("preview-uploader");

const downloadForm = document.getElementById("download-form");
const downloadBtn = document.getElementById("download-btn");
const progressWrap = document.getElementById("progress-wrap");
const progressLabel = document.getElementById("progress-label");
const progressPct = document.getElementById("progress-pct");
const jobProgress = document.getElementById("job-progress");
const saveLink = document.getElementById("save-link");

let currentUrl = "";
let pollTimer = null;

function setStatus(message, type = "info") {
  if (!message) {
    statusBox.hidden = true;
    statusBox.textContent = "";
    statusBox.className = "status-box";
    return;
  }
  statusBox.textContent = message;
  statusBox.className = "status-box";
  if (type === "error") statusBox.classList.add("is-error");
  if (type === "success") statusBox.classList.add("is-success");
  statusBox.hidden = false;
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

function stopPolling() {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function resetProgress() {
  stopPolling();
  progressWrap.hidden = true;
  progressLabel.textContent = "Preparing...";
  progressPct.textContent = "";
  jobProgress.removeAttribute("value");
  saveLink.hidden = true;
  saveLink.href = "#";
}

function validHttpUrl(raw) {
  try {
    const u = new URL(raw.trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

async function apiJson(path, options = {}) {
  const res = await fetch(path, options);
  let data = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (!res.ok) {
    throw new Error(data.error || `Request fail hui (${res.status}).`);
  }
  return data;
}

pasteBtn.addEventListener("click", async () => {
  try {
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      setStatus("Clipboard access available nahi hai — link manually paste karo.", "error");
      urlInput.focus();
      return;
    }
    const text = (await navigator.clipboard.readText()).trim();
    if (text) {
      urlInput.value = text;
      setStatus("");
      urlInput.focus();
    } else {
      setStatus("Clipboard khaali hai.", "error");
    }
  } catch {
    setStatus("Paste permission nahi mili — input par tap karke paste karo.", "error");
    urlInput.focus();
  }
});

lookupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  resetProgress();

  const rawUrl = urlInput.value.trim();
  if (!validHttpUrl(rawUrl)) {
    setStatus("Sahi http/https video link paste karo.", "error");
    urlInput.focus();
    return;
  }

  checkBtn.disabled = true;
  checkBtn.textContent = "Checking...";
  previewCard.hidden = true;
  setStatus("Video info fetch ho rahi hai...");

  try {
    const info = await apiJson("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: rawUrl }),
    });

    currentUrl = rawUrl;
    previewTitle.textContent = info.title || "Untitled video";
    previewUploader.textContent = info.uploader || "";

    const dur = formatDuration(info.duration);
    if (dur) {
      previewDuration.textContent = dur;
      previewDuration.hidden = false;
    } else {
      previewDuration.hidden = true;
    }

    if (info.thumbnail && validHttpUrl(info.thumbnail)) {
      previewThumb.src = info.thumbnail;
      previewThumb.hidden = false;
    } else {
      previewThumb.removeAttribute("src");
      previewThumb.hidden = true;
    }

    previewCard.hidden = false;
    setStatus("");
  } catch (err) {
    setStatus(err.message || "Video info nahi mil saki.", "error");
  } finally {
    checkBtn.disabled = false;
    checkBtn.textContent = "Check Video";
  }
});

downloadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!currentUrl) return;

  resetProgress();
  const selected = downloadForm.querySelector('input[name="quality"]:checked');
  const quality = selected ? selected.value : "720";

  downloadBtn.disabled = true;
  checkBtn.disabled = true;
  progressWrap.hidden = false;
  progressLabel.textContent = "Queue mein lag raha hai...";
  progressPct.textContent = "";
  jobProgress.removeAttribute("value");
  setStatus("");

  try {
    const job = await apiJson("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: currentUrl, quality }),
    });
    pollJob(job.job_id);
  } catch (err) {
    progressWrap.hidden = true;
    downloadBtn.disabled = false;
    checkBtn.disabled = false;
    setStatus(err.message || "Download start nahi ho paya.", "error");
  }
});

async function pollJob(jobId) {
  try {
    const data = await apiJson(`/api/jobs/${encodeURIComponent(jobId)}`);

    if (data.status === "queued") {
      progressLabel.textContent = "Queue mein hai — thoda wait karo...";
      progressPct.textContent = "";
      jobProgress.removeAttribute("value");
      pollTimer = setTimeout(() => pollJob(jobId), 1200);
      return;
    }

    if (data.status === "downloading") {
      const pct = Number(data.progress) || 0;
      progressLabel.textContent = pct >= 99 ? "Processing / merging..." : "Downloading...";
      if (pct > 0) {
        jobProgress.value = Math.min(100, pct);
        progressPct.textContent = `${pct}%`;
      } else {
        jobProgress.removeAttribute("value");
        progressPct.textContent = "";
      }
      pollTimer = setTimeout(() => pollJob(jobId), 1200);
      return;
    }

    if (data.status === "ready" && data.download_url) {
      jobProgress.value = 100;
      progressLabel.textContent = "Ready!";
      progressPct.textContent = "100%";

      saveLink.href = data.download_url;
      if (data.file_name) {
        saveLink.setAttribute("download", data.file_name);
      }
      saveLink.hidden = false;

      setStatus("Video ready hai! Download shuru ho raha hai...", "success");
      downloadBtn.disabled = false;
      checkBtn.disabled = false;

      // Auto-trigger direct browser download from signed Railway link
      const a = document.createElement("a");
      a.href = data.download_url;
      a.rel = "noopener";
      if (data.file_name) a.download = data.file_name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      return;
    }

    if (data.status === "error") {
      progressWrap.hidden = true;
      downloadBtn.disabled = false;
      checkBtn.disabled = false;
      setStatus(data.error || "Download fail ho gaya.", "error");
      return;
    }

    pollTimer = setTimeout(() => pollJob(jobId), 1500);
  } catch (err) {
    progressWrap.hidden = true;
    downloadBtn.disabled = false;
    checkBtn.disabled = false;
    setStatus(err.message || "Status check fail hua.", "error");
  }
}
