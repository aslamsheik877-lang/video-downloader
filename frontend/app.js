const lookupForm = document.getElementById("lookup-form");
const urlInput = document.getElementById("video-url");
const pasteBtn = document.getElementById("paste-btn");
const checkBtn = document.getElementById("check-btn");
const statusBox = document.getElementById("status-box");
const emptyState = document.getElementById("empty-state");

const sheet = document.getElementById("sheet");
const heroThumb = document.getElementById("hero-thumb");
const miniThumb = document.getElementById("mini-thumb");
const previewDuration = document.getElementById("preview-duration");
const previewTitle = document.getElementById("preview-title");
const previewUploader = document.getElementById("preview-uploader");
const renameBtn = document.getElementById("rename-btn");
const renameInput = document.getElementById("rename-input");

const downloadForm = document.getElementById("download-form");
const downloadBtn = document.getElementById("download-btn");
const progressWrap = document.getElementById("progress-wrap");
const progressLabel = document.getElementById("progress-label");
const progressPct = document.getElementById("progress-pct");
const jobProgress = document.getElementById("job-progress");
const saveLink = document.getElementById("save-link");

let currentUrl = "";
let customFilename = "";
let pollTimer = null;
let autoFetchTimer = null;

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

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "—";
  const mb = bytes / (1024 * 1024);
  return mb >= 100 ? `${mb.toFixed(1)}MB` : `${mb.toFixed(2)}MB`;
}

function validHttpUrl(raw) {
  try {
    const u = new URL(raw.trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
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

function resetRename() {
  renameInput.hidden = true;
  previewTitle.hidden = false;
  renameBtn.textContent = "Rename";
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

async function fetchVideoInfo(rawUrl) {
  resetProgress();
  resetRename();

  if (!validHttpUrl(rawUrl)) {
    setStatus("Sahi http/https video link paste karo.", "error");
    return;
  }

  checkBtn.disabled = true;
  checkBtn.textContent = "...";
  setStatus("Video info load ho rahi hai...");

  try {
    const info = await apiJson("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: rawUrl }),
    });

    currentUrl = rawUrl;
    customFilename = info.title || "";
    previewTitle.textContent = info.title || "Untitled video";
    renameInput.value = customFilename;
    previewUploader.textContent = info.uploader || "";

    const dur = formatDuration(info.duration);
    if (dur) {
      previewDuration.textContent = dur;
      previewDuration.hidden = false;
    } else {
      previewDuration.hidden = true;
    }

    if (info.thumbnail && validHttpUrl(info.thumbnail)) {
      heroThumb.src = info.thumbnail;
      miniThumb.src = info.thumbnail;
      heroThumb.hidden = false;
      miniThumb.hidden = false;
    } else {
      heroThumb.removeAttribute("src");
      miniThumb.removeAttribute("src");
      heroThumb.hidden = true;
      miniThumb.hidden = true;
    }

    const sizes = info.sizes || {};
    document.querySelectorAll("[data-size-for]").forEach((el) => {
      const key = el.getAttribute("data-size-for");
      el.textContent = formatSize(sizes[key]);
    });

    emptyState.hidden = true;
    sheet.hidden = false;
    setStatus("");
  } catch (err) {
    setStatus(err.message || "Video info nahi mil saki.", "error");
  } finally {
    checkBtn.disabled = false;
    checkBtn.textContent = "Go";
  }
}

pasteBtn.addEventListener("click", async () => {
  try {
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      setStatus("Clipboard access nahi mila — box mein link paste karo.", "error");
      urlInput.focus();
      return;
    }
    const text = (await navigator.clipboard.readText()).trim();
    if (!text) {
      setStatus("Clipboard khaali hai.", "error");
      return;
    }
    urlInput.value = text;
    fetchVideoInfo(text);
  } catch {
    setStatus("Paste permission nahi mili — box par tap karke paste karo.", "error");
    urlInput.focus();
  }
});

// Auto-fetch immediately when user pastes a share link
urlInput.addEventListener("paste", () => {
  if (autoFetchTimer) clearTimeout(autoFetchTimer);
  autoFetchTimer = setTimeout(() => {
    const raw = urlInput.value.trim();
    if (validHttpUrl(raw)) fetchVideoInfo(raw);
  }, 60);
});

lookupForm.addEventListener("submit", (event) => {
  event.preventDefault();
  fetchVideoInfo(urlInput.value.trim());
});

renameBtn.addEventListener("click", () => {
  if (renameInput.hidden) {
    renameInput.value = customFilename || previewTitle.textContent;
    previewTitle.hidden = true;
    renameInput.hidden = false;
    renameInput.focus();
    renameInput.select();
    renameBtn.textContent = "Save";
  } else {
    const next = renameInput.value.trim();
    if (next) {
      customFilename = next;
      previewTitle.textContent = next;
    }
    resetRename();
  }
});

renameInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    renameBtn.click();
  } else if (e.key === "Escape") {
    resetRename();
  }
});

downloadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!currentUrl) return;
  if (!renameInput.hidden) renameBtn.click();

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
      body: JSON.stringify({
        url: currentUrl,
        quality,
        filename: customFilename,
      }),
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
      progressLabel.textContent = "Queue mein hai...";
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
      if (data.file_name) saveLink.setAttribute("download", data.file_name);
      saveLink.hidden = false;

      setStatus("Video ready hai! Download shuru ho raha hai...", "success");
      downloadBtn.disabled = false;
      checkBtn.disabled = false;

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
