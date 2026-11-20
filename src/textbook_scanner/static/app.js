(() => {
  const modal = document.getElementById("preview-modal");
  const previewImageHost = document.getElementById("preview-image-host");
  let modalImage = null;
  const modalTitle = document.getElementById("preview-title");
  const previewTools = document.getElementById("preview-tools");
  let previewSources = null;

  function setPreviewKind(kind) {
    if (!previewSources || !modalImage) return;
    modalImage.src = kind === "before" ? previewSources.before : previewSources.processed;
    document.querySelectorAll("[data-preview-kind]").forEach((button) => {
      const active = button.dataset.previewKind === kind;
      button.classList.toggle("btn-primary", active);
      button.setAttribute("aria-pressed", String(active));
    });
  }

  function openPreview(src, title, before) {
    if (!modal || !previewImageHost) return;
    if (!modalImage) {
      modalImage = document.createElement("img");
      modalImage.id = "preview-image";
      modalImage.alt = "Page preview";
      previewImageHost.appendChild(modalImage);
    }
    previewSources = { processed: src, before: before || src };
    setPreviewKind("processed");
    if (previewTools) previewTools.classList.toggle("hidden", !before);
    modalTitle.textContent = title || "Preview";
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");
  }

  function closePreview() {
    if (!modal) return;
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    if (modalImage) {
      modalImage.remove();
      modalImage = null;
    }
    previewSources = null;
  }

  document.addEventListener("click", (event) => {
    const card = event.target.closest(".page-card");
    if (card) {
      openPreview(card.dataset.full, card.dataset.title, card.dataset.before);
      return;
    }
    const previewButton = event.target.closest("[data-preview-kind]");
    if (previewButton) {
      setPreviewKind(previewButton.dataset.previewKind);
      return;
    }
    if (event.target.closest("[data-close-modal]")) closePreview();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closePreview();
      return;
    }
    const card = event.target.closest && event.target.closest(".page-card");
    if (card && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      openPreview(card.dataset.full, card.dataset.title, card.dataset.before);
    }
  });

  let activeJob = null;
  let pollTimer = null;

  const panel = document.getElementById("job-panel");
  const progress = document.getElementById("job-progress");
  const message = document.getElementById("job-message");
  const log = document.getElementById("job-log");
  const statusBadge = document.getElementById("job-status");
  const jobSub = document.getElementById("job-sub");

  function setBusy(busy) {
    document.querySelectorAll("[data-job-kind]").forEach((button) => {
      button.disabled = busy;
    });
  }

  function setPanelState(status) {
    if (!panel) return;
    panel.classList.remove("is-running", "is-queued", "is-done", "is-error", "is-idle");
    panel.classList.add("is-" + status);
    if (jobSub) jobSub.textContent = status.replace(/_/g, " ");
  }

  function setStatus(status) {
    if (statusBadge) {
      statusBadge.textContent = status;
      statusBadge.className = "badge badge-" + status;
    }
    setPanelState(status);
  }

  function showPanel() {
    if (panel) panel.classList.remove("hidden");
  }

  async function pollJob() {
    if (!activeJob) return;
    try {
      const response = await fetch(`/api/jobs/${activeJob}`, { cache: "no-store" });
      if (!response.ok) throw new Error("Job status unavailable");
      const data = await response.json();
      if (progress) progress.style.width = `${data.progress || 0}%`;
      if (message) message.textContent = data.message || "";
      if (log) {
        log.textContent = data.log || "";
        log.scrollTop = log.scrollHeight;
      }
      setStatus(data.status);
      if (data.status === "done") {
        setBusy(false);
        window.setTimeout(() => window.location.reload(), 650);
        return;
      }
      if (data.status === "error") {
        setBusy(false);
        return;
      }
      pollTimer = window.setTimeout(pollJob, 1000);
    } catch (error) {
      setBusy(false);
      if (message) message.textContent = error.message;
    }
  }

  async function startJob(kind, projectId, button) {
    if (pollTimer) window.clearTimeout(pollTimer);
    setBusy(true);
    showPanel();
    setStatus("running");
    if (progress) progress.style.width = "2%";
    if (message) message.textContent = "Starting…";
    if (log) log.textContent = "";
    button.disabled = true;
    try {
      const response = await fetch(`/projects/${projectId}/jobs/${kind}`, { method: "POST" });
      if (!response.ok) {
        let detail = "Could not start the job.";
        try {
          const payload = await response.json();
          detail = payload.detail || detail;
        } catch (_) { /* ignore */ }
        throw new Error(detail);
      }
      const payload = await response.json();
      activeJob = payload.job_id;
      if (panel) panel.dataset.jobId = activeJob;
      pollJob();
    } catch (error) {
      setBusy(false);
      setStatus("error");
      if (message) message.textContent = error.message;
    }
  }

  document.querySelectorAll("[data-job-kind]").forEach((button) => {
    button.addEventListener("click", () => {
      startJob(button.dataset.jobKind, button.dataset.projectId, button);
    });
  });

  if (panel && panel.dataset.jobId) {
    activeJob = panel.dataset.jobId;
    setBusy(true);
    pollJob();
  }
})();
