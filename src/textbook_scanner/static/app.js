(() => {
  const modal = document.getElementById('preview-modal');
  const host = document.getElementById('preview-image-host');
  const sourceSelect = document.getElementById('preview-source');
  const zoom = document.getElementById('preview-zoom');
  const feedback = document.getElementById('review-feedback');
  const reason = document.getElementById('review-reason');
  const panel = document.getElementById('job-panel');
  const message = document.getElementById('job-message');
  const cancel = document.getElementById('cancel-job');
  const settingsForm = document.querySelector('.settings-form');
  const dirtyBadge = document.getElementById('settings-dirty-badge');
  const approveAllBtn = document.getElementById('approve-all-btn');
  const cards = () => [...document.querySelectorAll('.page-card')];
  let currentCard = null, currentData = null, image = null, returnFocus = null;
  let viewToken = 0, filter = 'all', changing = false, busy = false, settingsDirty = false;
  let activeJob = null, pollTimer = null, retries = 0;
  const warnings = /low_|error|failed|mismatch|review|unavailable|pending/;

  function setSettingsDirty(dirty) {
    settingsDirty = dirty;
    if (dirtyBadge) dirtyBadge.classList.toggle('hidden', !dirty);
  }
  settingsForm?.addEventListener('input', () => setSettingsDirty(true));
  settingsForm?.addEventListener('change', () => setSettingsDirty(true));

  async function responseJSON(response) {
    const data = await response.json();
    if (!response.ok) {
      const detail = typeof data.detail === 'string' ? data.detail :
        Array.isArray(data.detail) ? data.detail.map(item => item.msg).join('; ') : 'Request failed. Please try again.';
      throw new Error(detail);
    }
    return data;
  }

  function filterPages() {
    const all = cards();
    let visible = 0;
    all.forEach(card => {
      const show = filter === 'all' || card.dataset.attention === 'true';
      card.classList.toggle('hidden', !show);
      if (show) visible++;
    });
    document.querySelectorAll('[data-page-filter]').forEach(button => {
      const active = button.dataset.pageFilter === filter;
      button.classList.toggle('btn-primary', active);
      button.setAttribute('aria-pressed', String(active));
    });
    const flaggedCount = all.filter(card => card.dataset.attention === 'true').length;
    const count = document.querySelector('[data-count-flagged]');
    if (count) count.textContent = flaggedCount;
    if (approveAllBtn) approveAllBtn.classList.toggle('hidden', flaggedCount === 0);
    const included = document.querySelector('[data-count-included]');
    if (included) included.textContent = all.filter(card => card.dataset.excluded !== 'true').length;
    const empty = document.getElementById('filter-empty');
    if (empty) empty.classList.toggle('hidden', visible !== 0 || all.length === 0);
  }

  function applyZoom() {
    if (!image || !zoom) return;
    const value = Number(zoom.value);
    image.style.width = value === 100 ? 'auto' : `${value}%`;
    image.style.maxWidth = value === 100 ? '100%' : 'none';
    image.style.maxHeight = value === 100 ? '60vh' : 'none';
  }

  function setSource() {
    if (!image || !currentData) return;
    const url = currentData.images[sourceSelect.value] || currentData.images.source;
    image.src = url;
    image.alt = `Page ${currentData.page_no}, ${sourceSelect.selectedOptions[0].textContent}`;
    applyZoom();
  }

  function reviewButtons() {
    document.querySelectorAll('[data-review-edit]').forEach(button => {
      button.disabled = busy || changing || !currentData ||
        (button.dataset.reviewEdit === 'approve' && currentData.status !== 'preprocessed');
    });
  }

  function fillInspector(data) {
    currentData = data;
    document.getElementById('preview-title').textContent = `Page ${data.page_no} · ${data.name}`;
    const descriptions = {
      low_edge_confidence: 'Paper edges were uncertain; check the margins or save a manual crop.',
      low_resolution: 'The source has limited detail for its physical page size.',
      orientation_review: 'Orientation was uncertain. Check the image and rotate manually if needed.',
      orientation_unavailable: 'Automatic orientation needs Tesseract. Check the image manually.',
      dewarp_review: 'Curl correction was not accepted; the uncorrected image was kept.',
      manual_pending: 'Manual edits are saved but not processed yet.',
      error: 'Processing failed. Fix or explicitly exclude this page before creating a PDF.'
    };
    const explanations = data.flags.filter(flag => descriptions[flag]).map(flag => descriptions[flag]);
    if (data.dewarp?.status === 'review') explanations.push(data.dewarp.reason.replaceAll('_', ' '));
    if (data.ocr_check?.warning === 'no_text') explanations.push('No searchable text was found. Check whether this page is picture-only.');
    if (data.ocr_check?.warning === 'low_text') explanations.push('OCR found much less text than on most pages. Check for missed passages.');
    if (data.ocr_check?.used_before_curl) explanations.push('The published PDF uses the image before curl correction because it retained the expected phrases.');
    reason.textContent = explanations.join(' ') || 'No warnings detected. You only need to edit this page if something looks off.';
    const crop = data.crop || [0, 0, 1, 1];
    ['left', 'top', 'right', 'bottom'].forEach((key, index) => {
      document.getElementById(`crop-${key}`).value = Math.round(crop[index] * 1000) / 10;
    });
    document.getElementById('expected-phrases').value = data.expected_phrases.join('\n');
    document.getElementById('page-curl').value = data.curl;
    const ocrTextBox = document.getElementById('preview-ocr-text');
    const ocrPanel = document.getElementById('ocr-text-panel');
    if (ocrTextBox && ocrPanel) {
      const txt = (data.ocr_text || '').trim();
      ocrTextBox.textContent = txt || 'No searchable text extracted yet for this page.';
      ocrPanel.classList.toggle('hidden', data.excluded);
    }
    document.getElementById('split-controls').classList.toggle('hidden', data.side === 'single');
    document.querySelector('[data-review-edit="exclude"]').textContent = data.excluded ? 'Include in PDF' : 'Exclude from PDF';
    sourceSelect.querySelector('[value="before"]').disabled = !data.images.before;
    sourceSelect.querySelector('[value="camera"]').disabled = !data.images.camera;
    reviewButtons();
  }

  async function openCard(card) {
    const token = ++viewToken;
    if (!modal.open) {
      returnFocus = document.activeElement;
      modal.showModal();
    }
    currentCard = card;
    currentData = null;
    document.getElementById('preview-title').textContent = card.dataset.title;
    feedback.textContent = 'Loading page details…';
    reason.textContent = '';
    host.replaceChildren();
    image = document.createElement('img');
    image.alt = card.dataset.title;
    image.src = card.dataset.full;
    host.appendChild(image);
    zoom.value = '100';
    sourceSelect.value = 'work';
    reviewButtons();
    try {
      const data = await responseJSON(await fetch(`/api/projects/${card.dataset.projectId}/pages/${card.dataset.pageNo}`, {cache: 'no-store'}));
      if (token !== viewToken || !modal.open) return;
      fillInspector(data);
      if (data.status !== 'preprocessed') sourceSelect.value = 'source';
      else if (data.ocr_check?.used_before_curl && data.images.before) sourceSelect.value = 'before';
      setSource();
      feedback.textContent = busy ? 'A job is running; previews are read-only until it finishes.' : 'Original photos are always kept. Saved edits apply on the next Process book run.';
    } catch (error) {
      if (token === viewToken) feedback.textContent = error.message;
    }
  }

  function closePreview() {
    if (!modal?.open) return;
    ++viewToken;
    modal.close();
    host.replaceChildren();
    image = null;
    currentData = null;
    const target = returnFocus?.isConnected && !returnFocus.closest('.hidden') ? returnFocus :
      document.querySelector(`[data-page-filter="${filter}"]`);
    target?.focus();
  }

  function navigate(direction) {
    const all = cards();
    if (!all.length) return;
    const start = all.indexOf(currentCard);
    const step = direction === 'previous' ? -1 : 1;
    for (let count = 1; count <= all.length; count++) {
      const card = all[(start + step * count + all.length) % all.length];
      if (direction === 'flagged' ? card.dataset.attention === 'true' : !card.classList.contains('hidden')) {
        openCard(card);
        return;
      }
    }
    feedback.textContent = 'No unresolved flagged pages remain.';
  }

  function showStaleOutput() {
    const link = document.querySelector('.output-primary');
    if (link && !document.getElementById('output-stale')) {
      const notice = document.createElement('p');
      notice.id = 'output-stale';
      notice.className = 'calibration-notice';
      notice.textContent = 'This PDF is from the previous run. Process the book to apply your changes.';
      link.before(notice);
    }
  }

  async function editPage(action) {
    if (!currentData || busy || changing) return;
    let payload;
    if (action === 'approve') payload = {approved: true};
    if (action === 'rotate') payload = {rotation: (currentData.rotation + 90) % 360};
    if (action === 'exclude') payload = {excluded: !currentData.excluded};
    if (action === 'reset') payload = {reset: true};
    if (action === 'up' || action === 'down') payload = {move: action};
    if (action === 'crop') payload = {crop: ['left','top','right','bottom'].map(key => Number(document.getElementById(`crop-${key}`).value) / 100)};
    if (action === 'split') payload = {split: Number(document.getElementById('split-position').value) / 100};
    if (action === 'phrases') payload = {expected_phrases: document.getElementById('expected-phrases').value.split('\n').filter(text => text.trim())};
    if (action === 'curl') payload = {curl: document.getElementById('page-curl').value};
    const card = currentCard;
    const token = viewToken;
    changing = true;
    reviewButtons();
    try {
      const data = await responseJSON(await fetch(`/api/projects/${card.dataset.projectId}/pages/${card.dataset.pageNo}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
      }));
      card.dataset.attention = String(!data.excluded && (Boolean(data.ocr_check?.warning) || (!data.approved && data.flags.some(flag => warnings.test(flag)))));
      card.dataset.excluded = String(data.excluded);
      card.classList.toggle('is-excluded', data.excluded);
      const meta = card.querySelector('.page-meta');
      const label = document.createElement('span');
      label.className = 'badge';
      label.textContent = data.excluded ? 'Excluded' : data.approved ? 'Approved' : 'Edits saved';
      meta.replaceChildren(label);
      if (action !== 'approve') showStaleOutput();
      filterPages();
      if (token === viewToken && modal.open) {
        fillInspector(data);
        feedback.textContent = action === 'approve' ? 'Image approved.' : 'Saved. Process book will apply the change; your original is untouched.';
      }
    } catch (error) {
      if (token === viewToken) feedback.textContent = error.message;
    } finally {
      changing = false;
      reviewButtons();
    }
  }

  function setBusy(value) {
    busy = value;
    document.querySelectorAll('[data-job-kind], [data-use-engine], .settings-form input, .settings-form select, .settings-form button, .calibration-upload input, .calibration-upload button').forEach(button => button.disabled = value);
    reviewButtons();
    cancel?.classList.toggle('hidden', !value);
  }

  function setStatus(status) {
    const badge = document.getElementById('job-status');
    if (badge) { badge.textContent = status; badge.className = `badge badge-${status}`; }
    if (panel) {
      panel.classList.remove('hidden', 'is-running', 'is-queued', 'is-done', 'is-error', 'is-idle', 'is-cancelled');
      panel.classList.add(`is-${status}`);
    }
  }

  function timing(data) {
    const label = document.getElementById('job-timing');
    if (!label || !data.started_at) return;
    const elapsed = Math.max(0, Math.round(((data.finished_at ? Date.parse(data.finished_at) : Date.now()) - Date.parse(data.started_at)) / 1000));
    let text = `${Math.floor(elapsed / 60)}m ${elapsed % 60}s elapsed`;
    if (data.status === 'running' && data.progress > 10 && data.progress < 100) {
      const remaining = Math.round(elapsed * (100 - data.progress) / data.progress / 60);
      text += ` · roughly ${remaining < 1 ? 'under a minute' : `${remaining}m`} remaining`;
    }
    label.textContent = text;
  }

  async function pollJob() {
    if (!activeJob) return;
    try {
      const data = await responseJSON(await fetch(`/api/jobs/${activeJob}`, {cache: 'no-store'}));
      retries = 0;
      const progress = document.getElementById('job-progress');
      if (progress) progress.style.width = `${data.progress || 0}%`;
      if (message) message.textContent = data.message || '';
      const log = document.getElementById('job-log');
      if (log) { log.textContent = data.log || ''; log.scrollTop = log.scrollHeight; }
      if (cancel) { cancel.disabled = data.cancel_requested; cancel.textContent = data.cancel_requested ? 'Cancellation requested…' : 'Cancel safely'; }
      setStatus(data.status);
      timing(data);
      if (['done', 'error', 'cancelled'].includes(data.status)) {
        setBusy(false);
        if (data.status === 'done') window.setTimeout(() => window.location.reload(), 400);
        return;
      }
      pollTimer = window.setTimeout(pollJob, 1000);
    } catch (error) {
      if (message) message.textContent = 'Connection interrupted. The job may still be running; reconnecting…';
      pollTimer = window.setTimeout(pollJob, Math.min(15000, 1000 * 2 ** Math.min(++retries, 4)));
    }
  }

  async function startJob(kind, projectId) {
    if (busy) return;
    let options = {method: 'POST'};
    let url = `/projects/${projectId}/jobs/${kind}`;
    if (document.getElementById('force-process')?.checked) url += '?force=true';
    let pendingSettings = null;
    if (['process', 'import', 'preprocess', 'pdf', 'ocr'].includes(kind) && settingsForm && settingsDirty) {
      pendingSettings = new FormData(settingsForm);
    }
    const calibrationForm = document.querySelector('.calibration-upload');
    const calibrationFile = calibrationForm?.querySelector('input[type="file"]')?.files?.[0];
    let pendingCalibration = null;
    if (['process', 'preprocess'].includes(kind) && calibrationForm && calibrationFile) {
      pendingCalibration = new FormData(calibrationForm);
    }
    if (kind === 'compare') {
      const input = document.getElementById('comparison-pages');
      const pages = input.value.trim() ? input.value.split(',').map(value => Number(value.trim())) : [];
      if (pages.length > 10 || pages.some(value => !Number.isInteger(value) || value < 1)) {
        input.setCustomValidity('Use up to 10 positive page numbers, separated by commas.'); input.reportValidity(); return;
      }
      input.setCustomValidity('');
      url = `/api/projects/${projectId}/compare`;
      options = {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({pages})};
    }
    if (pollTimer) window.clearTimeout(pollTimer);
    setBusy(true);
    setStatus('queued');
    if (message) message.textContent = pendingSettings ? 'Saving settings…' : 'Starting…';
    try {
      if (pendingSettings) {
        await responseJSON(await fetch(`/projects/${projectId}/settings?ajax=1`, {method: 'POST', body: pendingSettings}));
        setSettingsDirty(false);
      }
      if (pendingCalibration) {
        const calResponse = await fetch(calibrationForm.action, {method: 'POST', body: pendingCalibration});
        if (!calResponse.ok) throw new Error('Could not upload white-sheet reference.');
      }
      if (message) message.textContent = 'Starting…';
      const data = await responseJSON(await fetch(url, options));
      activeJob = data.job_id;
      pollJob();
    } catch (error) {
      setBusy(false);
      setStatus('error');
      if (message) message.textContent = error.message;
    }
  }

  async function approveAllFlagged(projectId) {
    if (busy || changing) return;
    changing = true;
    if (approveAllBtn) approveAllBtn.disabled = true;
    try {
      await responseJSON(await fetch(`/api/projects/${projectId}/pages/approve-all`, {method: 'POST'}));
      cards().forEach(card => {
        if (card.dataset.excluded === 'true') return;
        const meta = card.querySelector('.page-meta');
        if (meta?.querySelector('.badge-error')) return;
        const hasOcrWarn = [...(meta?.querySelectorAll('.flag-warn') || [])].some(el => /searchable text/i.test(el.textContent));
        card.dataset.attention = String(hasOcrWarn);
        meta?.querySelectorAll('.flag-warn').forEach(el => {
          if (!/searchable text/i.test(el.textContent)) el.classList.remove('flag-warn');
        });
        if (meta && !meta.querySelector('.badge-done')) {
          const badge = document.createElement('span');
          badge.className = 'badge badge-done';
          badge.textContent = 'Approved';
          meta.prepend(badge);
        }
      });
      filterPages();
    } catch (error) {
      if (message) message.textContent = error.message;
    } finally {
      changing = false;
      if (approveAllBtn) approveAllBtn.disabled = false;
    }
  }

  document.addEventListener('click', event => {
    const card = event.target.closest('.page-card');
    if (card) { openCard(card); return; }
    const action = event.target.closest('[data-review-edit]');
    if (action) { editPage(action.dataset.reviewEdit); return; }
    const navigation = event.target.closest('[data-review-nav]');
    if (navigation) { navigate(navigation.dataset.reviewNav); return; }
    if (event.target.closest('[data-close-modal]')) closePreview();
    const approveAll = event.target.closest('[data-approve-all]');
    if (approveAll) { approveAllFlagged(approveAll.dataset.approveAll); return; }
    const pageFilter = event.target.closest('[data-page-filter]');
    if (pageFilter) { filter = pageFilter.dataset.pageFilter; filterPages(); }
    const job = event.target.closest('[data-job-kind]');
    if (job) startJob(job.dataset.jobKind, job.dataset.projectId);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && modal?.open) { event.preventDefault(); closePreview(); return; }
    if (/INPUT|SELECT|TEXTAREA/.test(event.target.tagName)) return;
    if (modal?.open) {
      const shortcuts = {ArrowLeft: () => navigate('previous'), ArrowRight: () => navigate('next'), a: () => editPage('approve'), r: () => editPage('rotate'), f: () => navigate('flagged')};
      const action = shortcuts[event.key] || shortcuts[event.key.toLowerCase()];
      if (action) { event.preventDefault(); action(); }
    } else {
      const card = event.target.closest('.page-card');
      if (card && ['Enter', ' '].includes(event.key)) { event.preventDefault(); openCard(card); }
    }
  });
  modal?.addEventListener('cancel', event => { event.preventDefault(); closePreview(); });
  sourceSelect?.addEventListener('change', setSource);
  zoom?.addEventListener('input', applyZoom);
  cancel?.addEventListener('click', async () => {
    if (!activeJob) return;
    try { await responseJSON(await fetch(`/api/jobs/${activeJob}/cancel`, {method: 'POST'})); cancel.disabled = true; cancel.textContent = 'Cancellation requested…'; }
    catch (error) { if (message) message.textContent = error.message; }
  });
  document.querySelectorAll('[data-use-engine]').forEach(button => button.addEventListener('click', async () => {
    if (busy) return;
    button.disabled = true;
    try {
      const data = await responseJSON(await fetch(`/api/projects/${button.dataset.projectId}/engine`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({engine: button.dataset.useEngine})}));
      const select = document.querySelector('[name="ocr_engine"]'); if (select) select.value = data.engine;
      showStaleOutput();
      if (message) message.textContent = 'Engine saved. Process book to apply it.';
    } catch (error) { if (message) message.textContent = error.message; }
    finally { button.disabled = false; }
  }));
  window.addEventListener('pagehide', () => { if (pollTimer) window.clearTimeout(pollTimer); ++viewToken; });
  function nativePickerReady() {
    if (window.pywebview?.api?.choose_directory) {
      document.querySelectorAll('[data-folder-picker]').forEach(button => button.classList.remove('hidden'));
    }
    if (window.pywebview?.api?.open_folder) {
      document.querySelectorAll('[data-open-folder]').forEach(button => button.classList.remove('hidden'));
    }
  }
  window.addEventListener('pywebviewready', nativePickerReady);
  nativePickerReady();
  const newSourceDir = document.getElementById('new-source-dir');
  const newTitle = document.getElementById('new-title');
  if (newSourceDir && newTitle) {
    let manualTitle = Boolean(newTitle.value.trim());
    newTitle.addEventListener('input', () => { manualTitle = Boolean(newTitle.value.trim()); });
    const syncFolderTitle = () => {
      if (manualTitle) return;
      const parts = newSourceDir.value.trim().replace(/[\\/]+$/, '').split(/[\\/]/);
      const leaf = parts[parts.length - 1] || '';
      if (leaf) newTitle.value = leaf;
    };
    newSourceDir.addEventListener('change', syncFolderTitle);
    newSourceDir.addEventListener('input', syncFolderTitle);
  }
  document.querySelectorAll('[data-open-folder]').forEach(button => button.addEventListener('click', () => {
    window.pywebview?.api?.open_folder?.(button.dataset.openFolder);
  }));
  document.querySelectorAll('[data-save-pdf]').forEach(link => link.addEventListener('click', async event => {
    if (!window.pywebview?.api?.save_pdf) return;
    event.preventDefault();
    const feedbackEl = document.getElementById('save-pdf-feedback');
    try {
      const saved = await window.pywebview.api.save_pdf(Number(link.dataset.savePdf));
      if (saved && feedbackEl) {
        feedbackEl.textContent = `Saved to ${saved}`;
        feedbackEl.classList.remove('hidden');
      }
    } catch (error) {
      if (feedbackEl) {
        feedbackEl.textContent = error.message || 'Could not save PDF.';
        feedbackEl.classList.remove('hidden');
      }
    }
  }));
  document.querySelectorAll('[data-confirm-delete]').forEach(form => form.addEventListener('submit', event => {
    const title = form.dataset.confirmDelete || 'this book';
    if (!window.confirm(`Delete "${title}" and its generated files? Original camera photos will not be deleted.`)) {
      event.preventDefault();
    }
  }));
  document.querySelectorAll('[data-folder-picker]').forEach(button => button.addEventListener('click', async () => {
    if (busy || !window.pywebview?.api?.choose_directory) return;
    button.disabled = true;
    const input = document.getElementById(button.dataset.folderPicker);
    try {
      const directory = await window.pywebview.api.choose_directory(input.value);
      if (directory) { input.value = directory; input.dispatchEvent(new Event('change', {bubbles: true})); input.focus(); }
    } catch (error) {
      input.setCustomValidity('The native folder picker could not open. You can still enter the path manually.');
      input.reportValidity();
      window.setTimeout(() => input.setCustomValidity(''), 3000);
    } finally { button.disabled = busy; }
  }));
  filterPages();
  if (panel?.dataset.jobId) { activeJob = panel.dataset.jobId; setBusy(true); pollJob(); }
})();
