(() => {
  const modal = document.getElementById('preview-modal');
  const host = document.getElementById('preview-image-host');
  const stage = document.getElementById('preview-stage') || host;
  const spinner = document.getElementById('preview-spinner');
  const compareHoldBtn = document.getElementById('compare-hold-btn');
  const zoomResetBtn = document.getElementById('zoom-reset-btn');
  const cropDetails = document.getElementById('crop-details');
  const splitDetails = document.getElementById('split-controls');
  const quadDetails = document.getElementById('quad-details');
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
  function syncModalScrollLock() {
    document.documentElement.classList.toggle('modal-open', Boolean(document.querySelector('dialog[open]')));
  }
  let currentCard = null, currentData = null, image = null, returnFocus = null;
  let cropOverlay = null, splitOverlay = null, quadOverlay = null, compareSavedSource = null;
  let quadCorners = [], quadAvailable = false;
  let viewToken = 0, filter = 'all', changing = false, busy = false, settingsDirty = false;
  let activeJob = null, pollTimer = null, retries = 0, pendingReload = false;
  const warnings = /low_|error|failed|mismatch|review|unavailable|pending|blur/;

  function setSettingsDirty(dirty) {
    settingsDirty = dirty;
    if (dirtyBadge) dirtyBadge.classList.toggle('hidden', !dirty);
  }
  settingsForm?.addEventListener('input', () => setSettingsDirty(true));
  settingsForm?.addEventListener('change', () => setSettingsDirty(true));

  async function responseJSON(response) {
    const contentType = response.headers.get('content-type') || '';
    let data = null;
    if (contentType.includes('application/json')) {
      try { data = await response.json(); } catch { data = null; }
    }
    if (!response.ok) {
      let detail = 'Request failed. Please try again.';
      if (data && typeof data.detail === 'string') detail = data.detail;
      else if (data && Array.isArray(data.detail)) detail = data.detail.map(item => item.msg).join('; ');
      else if (response.status) detail = `Request failed (${response.status}${response.statusText ? ` ${response.statusText}` : ''}). Please try again.`;
      throw new Error(detail);
    }
    if (data === null) throw new Error('The server returned an unexpected response. Please try again.');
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
    if (stage && stage !== host) {
      stage.style.width = value === 100 ? 'auto' : `${value}%`;
    }
    image.style.width = value === 100 ? 'auto' : '100%';
    image.style.maxWidth = value === 100 ? '100%' : 'none';
    image.style.maxHeight = value === 100 ? '60vh' : 'none';
    syncOverlays();
  }

  function validQuadCorners(points) {
    if (!Array.isArray(points) || points.length !== 4) return false;
    let area2 = 0;
    for (let i = 0; i < 4; i++) {
      const a = points[i], b = points[(i + 1) % 4];
      area2 += a[0] * b[1] - b[0] * a[1];
    }
    if (Math.abs(area2) < 400) return false;
    const sign = Math.sign(area2);
    for (let i = 0; i < 4; i++) {
      const a = points[i], b = points[(i + 1) % 4], c = points[(i + 2) % 4];
      const cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]);
      if (cross * sign <= 0.01) return false;
    }
    return true;
  }

  function renderQuadOverlay() {
    if (!quadOverlay || quadCorners.length !== 4) return;
    const path = quadOverlay.querySelector('.quad-shade');
    const polygon = quadOverlay.querySelector('.quad-outline');
    const handles = quadOverlay.querySelectorAll('.quad-handle');
    const pts = quadCorners.map(([x, y]) => [Number(x).toFixed(2), Number(y).toFixed(2)]);
    polygon.setAttribute('points', pts.map(p => `${p[0]},${p[1]}`).join(' '));
    const outline = pts.map((p, index) => `${index === 0 ? 'M' : 'L'} ${p[0]} ${p[1]}`).join(' ') + ' Z';
    path.setAttribute('d', `M 0 0 H 100 V 100 H 0 Z ${outline}`);
    handles.forEach((handle, index) => {
      const [x, y] = quadCorners[index];
      handle.style.left = `${x}%`;
      handle.style.top = `${y}%`;
    });
    const readout = document.getElementById('quad-readout');
    if (readout) {
      const labels = ['TL', 'TR', 'BR', 'BL'];
      readout.textContent = 'Corner positions: ' + pts.map((p, index) => `${labels[index]} ${p[0]}%, ${p[1]}%`).join(' · ');
    }
  }

  function syncOverlays() {
    if (cropOverlay) {
      const showCrop = Boolean(cropDetails?.open && currentData && sourceSelect?.value !== 'camera');
      cropOverlay.classList.toggle('hidden', !showCrop);
      if (showCrop) {
        const l = Math.max(0, Math.min(98, Number(document.getElementById('crop-left')?.value || 0)));
        const t = Math.max(0, Math.min(98, Number(document.getElementById('crop-top')?.value || 0)));
        const r = Math.max(l + 2, Math.min(100, Number(document.getElementById('crop-right')?.value || 100)));
        const b = Math.max(t + 2, Math.min(100, Number(document.getElementById('crop-bottom')?.value || 100)));
        cropOverlay.style.left = `${l}%`;
        cropOverlay.style.top = `${t}%`;
        cropOverlay.style.width = `${r - l}%`;
        cropOverlay.style.height = `${b - t}%`;
      }
    }
    if (splitOverlay) {
      const showSplit = Boolean(splitDetails?.open && currentData && currentData.side !== 'single');
      splitOverlay.classList.toggle('hidden', !showSplit);
      if (showSplit) {
        const pos = Math.max(5, Math.min(95, Number(document.getElementById('split-position')?.value || 50)));
        splitOverlay.style.left = `${pos}%`;
      }
    }
    if (quadOverlay) {
      const showQuad = Boolean(quadDetails?.open && currentData && sourceSelect?.value === 'camera' && quadAvailable && quadCorners.length === 4);
      quadOverlay.classList.toggle('hidden', !showQuad);
      if (showQuad) renderQuadOverlay();
    }
  }

  function ensureOverlays() {
    if (!stage || stage === host) return;
    if (!cropOverlay) {
      cropOverlay = document.createElement('div');
      cropOverlay.className = 'crop-overlay hidden';
      for (const edge of ['left', 'top', 'right', 'bottom']) {
        const handle = document.createElement('div');
        handle.className = `crop-handle crop-handle-${edge}`;
        handle.addEventListener('pointerdown', e => {
          e.preventDefault();
          handle.setPointerCapture(e.pointerId);
          const onMove = ev => {
            const rect = stage.getBoundingClientRect();
            if (!rect.width || !rect.height) return;
            const px = Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100));
            const py = Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100));
            const inpL = document.getElementById('crop-left');
            const inpR = document.getElementById('crop-right');
            const inpT = document.getElementById('crop-top');
            const inpB = document.getElementById('crop-bottom');
            if (edge === 'left') inpL.value = Math.min(Number(inpR.value) - 2, px).toFixed(1);
            if (edge === 'right') inpR.value = Math.max(Number(inpL.value) + 2, px).toFixed(1);
            if (edge === 'top') inpT.value = Math.min(Number(inpB.value) - 2, py).toFixed(1);
            if (edge === 'bottom') inpB.value = Math.max(Number(inpT.value) + 2, py).toFixed(1);
            syncOverlays();
          };
          const onUp = () => {
            handle.removeEventListener('pointermove', onMove);
            handle.removeEventListener('pointerup', onUp);
            handle.removeEventListener('pointercancel', onUp);
          };
          handle.addEventListener('pointermove', onMove);
          handle.addEventListener('pointerup', onUp);
          handle.addEventListener('pointercancel', onUp);
        });
        cropOverlay.appendChild(handle);
      }
    }
    if (!splitOverlay) {
      splitOverlay = document.createElement('div');
      splitOverlay.className = 'split-overlay hidden';
      splitOverlay.title = 'Drag fold line';
      splitOverlay.addEventListener('pointerdown', e => {
        e.preventDefault();
        splitOverlay.setPointerCapture(e.pointerId);
        const onMove = ev => {
          const rect = stage.getBoundingClientRect();
          if (!rect.width) return;
          const px = Math.max(5, Math.min(95, ((ev.clientX - rect.left) / rect.width) * 100));
          const inp = document.getElementById('split-position');
          if (inp) inp.value = (Math.round(px * 2) / 2).toFixed(1);
          syncOverlays();
        };
        const onUp = () => {
          splitOverlay.removeEventListener('pointermove', onMove);
          splitOverlay.removeEventListener('pointerup', onUp);
          splitOverlay.removeEventListener('pointercancel', onUp);
        };
        splitOverlay.addEventListener('pointermove', onMove);
        splitOverlay.addEventListener('pointerup', onUp);
        splitOverlay.addEventListener('pointercancel', onUp);
      });
    }
    if (!quadOverlay) {
      quadOverlay = document.createElement('div');
      quadOverlay.className = 'quad-overlay hidden';
      quadOverlay.innerHTML = '<svg class="quad-shape" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path class="quad-shade" fill-rule="evenodd"/><polygon class="quad-outline"/></svg>';
      const labels = ['Top-left corner', 'Top-right corner', 'Bottom-right corner', 'Bottom-left corner'];
      for (let index = 0; index < 4; index++) {
        const handle = document.createElement('div');
        handle.className = 'quad-handle';
        handle.dataset.corner = String(index);
        handle.title = `${labels[index]} — drag to the page corner`;
        handle.addEventListener('pointerdown', e => {
          e.preventDefault();
          e.stopPropagation();
          if (busy || changing || !quadAvailable) return;
          handle.setPointerCapture(e.pointerId);
          const onMove = ev => {
            const rect = stage.getBoundingClientRect();
            if (!rect.width || !rect.height) return;
            const px = Math.max(0, Math.min(100, ((ev.clientX - rect.left) / rect.width) * 100));
            const py = Math.max(0, Math.min(100, ((ev.clientY - rect.top) / rect.height) * 100));
            const proposed = quadCorners.map((point, i) => i === index ? [px, py] : point.slice());
            if (!validQuadCorners(proposed)) return;
            quadCorners = proposed;
            syncOverlays();
          };
          const onUp = () => {
            handle.removeEventListener('pointermove', onMove);
            handle.removeEventListener('pointerup', onUp);
            handle.removeEventListener('pointercancel', onUp);
          };
          handle.addEventListener('pointermove', onMove);
          handle.addEventListener('pointerup', onUp);
          handle.addEventListener('pointercancel', onUp);
        });
        quadOverlay.appendChild(handle);
      }
    }
    stage.append(cropOverlay, splitOverlay, quadOverlay);
    syncOverlays();
  }

  function setSource() {
    if (!image || !currentData) return;
    const url = currentData.images[sourceSelect.value] || currentData.images.source;
    if (image.dataset.loadedUrl !== url) {
      spinner?.classList.remove('hidden');
      image.dataset.loadedUrl = url;
      image.src = url;
    }
    image.alt = `Page ${currentData.page_no}, ${sourceSelect.selectedOptions[0].textContent}`;
    applyZoom();
  }

  function reviewButtons() {
    document.querySelectorAll('[data-review-edit]').forEach(button => {
      button.disabled = busy || changing || !currentData ||
        (button.dataset.reviewEdit === 'approve' && currentData.status !== 'preprocessed');
    });
    document.querySelectorAll('#quad-details [data-review-edit]').forEach(button => {
      button.disabled = busy || changing || !currentData || !quadAvailable;
      if (button.dataset.reviewEdit === 'quad-reset') {
        button.disabled = button.disabled || !(currentData && Array.isArray(currentData.quad) && currentData.quad.length === 4);
      }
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
    const quadSource = Array.isArray(data.quad) && data.quad.length === 4 ? data.quad : data.quad_auto;
    quadCorners = Array.isArray(quadSource) && quadSource.length === 4
      ? quadSource.map(point => [Number(point[0]) * 100, Number(point[1]) * 100])
      : [];
    quadAvailable = Boolean(data.images.camera && quadCorners.length === 4);
    document.getElementById('quad-unavailable')?.classList.toggle('hidden', quadAvailable);
    document.getElementById('expected-phrases').value = data.expected_phrases.join('\n');
    document.getElementById('page-curl').value = data.curl;
    const ocrTextBox = document.getElementById('preview-ocr-text');
    const ocrPanel = document.getElementById('ocr-text-panel');
    if (ocrTextBox && ocrPanel) {
      const txt = (data.ocr_text || '').trim();
      ocrTextBox.textContent = txt || 'No searchable text extracted yet for this page.';
      ocrPanel.classList.toggle('hidden', data.excluded || data.reference);
    }
    document.getElementById('split-controls').classList.toggle('hidden', data.side === 'single');
    document.querySelector('[data-review-edit="exclude"]').textContent = data.excluded ? 'Include in PDF' : 'Exclude from PDF';
    sourceSelect.querySelector('[value="before"]').disabled = !data.images.before;
    sourceSelect.querySelector('[value="camera"]').disabled = !data.images.camera;
    if (compareHoldBtn) {
      const hasCompare = Boolean(data.images.before || data.images.camera);
      compareHoldBtn.classList.toggle('hidden', !hasCompare);
      compareHoldBtn.textContent = data.images.before ? 'Hold to compare before curve' : 'Hold to compare original';
    }
    syncOverlays();
    reviewButtons();
  }

  async function openCard(card) {
    const token = ++viewToken;
    if (!modal.open) {
      returnFocus = document.activeElement;
      modal.showModal();
      syncModalScrollLock();
    }
    currentCard = card;
    currentData = null;
    compareSavedSource = null;
    compareHoldBtn?.classList.remove('compare-active');
    document.getElementById('preview-title').textContent = card.dataset.title;
    feedback.textContent = 'Loading page details…';
    reason.textContent = '';
    spinner?.classList.remove('hidden');
    stage.replaceChildren();
    image = document.createElement('img');
    image.alt = card.dataset.title;
    image.addEventListener('load', () => { spinner?.classList.add('hidden'); syncOverlays(); });
    image.addEventListener('error', () => { spinner?.classList.add('hidden'); });
    image.dataset.loadedUrl = card.dataset.full;
    image.src = card.dataset.full;
    stage.appendChild(image);
    ensureOverlays();
    zoom.value = '100';
    sourceSelect.value = 'work';
    reviewButtons();
    try {
      const data = await responseJSON(await fetch(`/api/projects/${card.dataset.projectId}/pages/${card.dataset.pageNo}`, {cache: 'no-store'}));
      if (token !== viewToken || !modal.open) return;
      fillInspector(data);
      if (data.status !== 'preprocessed') sourceSelect.value = 'source';
      else if (data.ocr_check?.used_before_curl && data.images.before) sourceSelect.value = 'before';
      if (quadDetails?.open && data.images.camera) sourceSelect.value = 'camera';
      else if (splitDetails?.open && data.side !== 'single' && data.images.camera) sourceSelect.value = 'camera';
      else if (cropDetails?.open) sourceSelect.value = 'source';
      setSource();
      feedback.textContent = busy ? 'A job is running; previews are read-only until it finishes.' : 'Original photos stay safe. Edits apply on your next Process book run.';
    } catch (error) {
      if (token === viewToken) feedback.textContent = error.message;
    }
  }

  function closePreview() {
    if (!modal?.open) return;
    ++viewToken;
    modal.close();
    syncModalScrollLock();
    stage.replaceChildren();
    cropOverlay = null;
    splitOverlay = null;
    quadOverlay = null;
    quadCorners = [];
    quadAvailable = false;
    spinner?.classList.add('hidden');
    image = null;
    currentData = null;
    if (pendingReload) { window.location.reload(); return; }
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
    const hero = document.querySelector('.output-hero');
    const kicker = document.querySelector('.output-hero-kicker');
    if ((hero || kicker) && !document.getElementById('output-stale')) {
      const notice = document.createElement('span');
      notice.id = 'output-stale';
      notice.className = 'calibration-notice';
      notice.textContent = 'This PDF is from the previous run. Process again to apply your changes.';
      if (kicker) kicker.replaceChildren(notice);
      else hero?.prepend(notice);
      hero?.classList.remove('is-ready');
      hero?.classList.add('is-stale');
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
    if (action === 'quad') payload = {quad: quadCorners.map(([x, y]) => [Number(x) / 100, Number(y) / 100])};
    if (action === 'quad-reset') payload = {quad: null};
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
      const effectivelyExcluded = Boolean(data.excluded || data.reference);
      card.dataset.attention = String(!effectivelyExcluded && !data.approved && (data.status === 'error' || Boolean(data.ocr_check?.warning) || data.flags.some(flag => warnings.test(flag))));
      card.dataset.excluded = String(effectivelyExcluded);
      card.classList.toggle('is-excluded', effectivelyExcluded);
      const meta = card.querySelector('.page-meta');
      const label = document.createElement('span');
      label.className = 'badge';
      label.textContent = data.reference ? 'Reference page' : data.excluded ? 'Excluded' : data.approved ? 'Approved' : 'Edits saved';
      meta.replaceChildren(label);
      if (action === 'up' || action === 'down') {
        const sibling = action === 'up' ? card.previousElementSibling : card.nextElementSibling;
        if (sibling?.classList.contains('page-card')) {
          card.parentNode.insertBefore(card, action === 'up' ? sibling : sibling.nextSibling);
        }
      }
      if (action !== 'approve') showStaleOutput();
      filterPages();
      if (token === viewToken && modal.open) {
        fillInspector(data);
        feedback.textContent = action === 'approve'
          ? 'Image approved.'
          : action === 'quad' || action === 'quad-reset'
            ? 'Page corners saved. Process book will rebuild this page from the camera photo; your original is untouched.'
            : 'Saved. Process book will apply the change; your original is untouched.';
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
    document.querySelector('.job-footer-row')?.classList.toggle('hidden', !value);
  }

  function setStatus(status) {
    const badge = document.getElementById('job-status');
    const labels = {done: 'Ready', preprocessed_with_errors: 'Needs review'};
    if (badge) { badge.textContent = labels[status] || status.replaceAll('_', ' '); badge.className = `badge badge-${status}`; }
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
        if (['done', 'cancelled'].includes(data.status)) window.setTimeout(() => {
          if (modal?.open) { pendingReload = true; return; }
          window.location.reload();
        }, 400);
        return;
      }
      pollTimer = window.setTimeout(pollJob, 1000);
    } catch (error) {
      if (message) message.textContent = 'Connection interrupted. The job may still be running; reconnecting…';
      pollTimer = window.setTimeout(pollJob, Math.min(15000, 1000 * 2 ** Math.min(++retries, 4)));
    }
  }

  async function startJob(kind, projectId, force = false) {
    if (busy) return;
    let options = {method: 'POST'};
    let url = `/projects/${projectId}/jobs/${kind}`;
    if (force) url += '?force=true';
    let pendingSettings = null;
    if (['process', 'import', 'preprocess', 'pdf', 'ocr', 'compare'].includes(kind) && settingsForm && settingsDirty) {
      pendingSettings = new FormData(settingsForm);
    }
    const calibrationForm = document.querySelector('.calibration-upload');
    const calibrationFile = calibrationForm?.querySelector('input[type="file"]')?.files?.[0];
    let pendingCalibration = null;
    if (['process', 'preprocess', 'compare'].includes(kind) && calibrationForm && calibrationFile) {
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
    const stepSetup = document.getElementById('step-setup');
    const stepProcess = document.getElementById('step-process');
    if (stepSetup && kind === 'process') stepSetup.open = false;
    stepProcess?.classList.remove('hidden');
    document.querySelector('.job-footer-row')?.classList.remove('hidden');
    stepProcess?.scrollIntoView({behavior: 'smooth', block: 'start'});
    if (message) message.textContent = pendingSettings ? 'Saving settings…' : 'Starting…';
    try {
      if (pendingSettings) {
        await responseJSON(await fetch(`/projects/${projectId}/settings?ajax=1`, {method: 'POST', body: pendingSettings}));
        setSettingsDirty(false);
      }
      if (pendingCalibration) {
        const calResponse = await fetch(calibrationForm.action, {method: 'POST', body: pendingCalibration});
        if (!calResponse.ok || /[?&]level=error(?:&|$)/.test(calResponse.url || '')) {
          let detail = 'Could not upload white-sheet reference.';
          try {
            const html = await calResponse.text();
            const doc = new DOMParser().parseFromString(html, 'text/html');
            const flash = doc.getElementById('flash-toast');
            if (flash && flash.textContent) detail = flash.textContent.replace('×', '').trim() || detail;
          } catch (_) {}
          throw new Error(detail);
        }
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
        const blocked = Boolean(meta?.querySelector('.badge:not(.badge-done)'));
        card.dataset.attention = String(blocked);
        if (blocked) return;
        meta?.querySelectorAll('.flag-warn').forEach(el => el.classList.remove('flag-warn'));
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
    if (job) startJob(job.dataset.jobKind, job.dataset.projectId, job.dataset.force === 'true');
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && modal?.open) { event.preventDefault(); closePreview(); return; }
    if (/INPUT|SELECT|TEXTAREA/.test(event.target.tagName)) return;
    if (modal?.open) {
      if (event.key.toLowerCase() === 'c' && !event.repeat) { event.preventDefault(); beginCompare(); return; }
      const shortcuts = {ArrowLeft: () => navigate('previous'), ArrowRight: () => navigate('next'), a: () => editPage('approve'), r: () => editPage('rotate'), f: () => navigate('flagged')};
      const action = shortcuts[event.key] || shortcuts[event.key.toLowerCase()];
      if (action) { event.preventDefault(); action(); }
    } else {
      const card = event.target.closest('.page-card');
      if (card && ['Enter', ' '].includes(event.key)) { event.preventDefault(); openCard(card); }
    }
  });
  document.addEventListener('keyup', event => {
    if (modal?.open && event.key.toLowerCase() === 'c') endCompare();
  });
  function beginCompare() {
    if (!currentData || !sourceSelect || compareSavedSource !== null) return;
    const alt = currentData.images.before ? 'before' : currentData.images.camera ? 'camera' : null;
    if (!alt || sourceSelect.value === alt) return;
    compareSavedSource = sourceSelect.value;
    sourceSelect.value = alt;
    compareHoldBtn?.classList.add('compare-active');
    setSource();
  }
  function endCompare() {
    if (compareSavedSource === null || !sourceSelect) return;
    sourceSelect.value = compareSavedSource;
    compareSavedSource = null;
    compareHoldBtn?.classList.remove('compare-active');
    setSource();
  }
  compareHoldBtn?.addEventListener('pointerdown', beginCompare);
  ['pointerup', 'pointerleave', 'pointercancel'].forEach(ev => compareHoldBtn?.addEventListener(ev, endCompare));
  zoomResetBtn?.addEventListener('click', () => { if (zoom) { zoom.value = '100'; applyZoom(); } });
  function closeOtherReviewDetails(except) {
    [cropDetails, splitDetails, quadDetails].forEach(details => {
      if (details && details !== except && details.open) details.open = false;
    });
  }
  function switchPreviewSource(value) {
    if (!sourceSelect || sourceSelect.value === value) return;
    const option = sourceSelect.querySelector(`[value="${value}"]`);
    if (option && !option.disabled) {
      sourceSelect.value = value;
      setSource();
    }
  }
  cropDetails?.addEventListener('toggle', () => {
    if (cropDetails.open && currentData) {
      closeOtherReviewDetails(cropDetails);
      switchPreviewSource('source');
    }
    syncOverlays();
  });
  splitDetails?.addEventListener('toggle', () => {
    if (splitDetails.open && currentData) {
      closeOtherReviewDetails(splitDetails);
      if (currentData.side !== 'single' && currentData.images.camera) switchPreviewSource('camera');
    }
    syncOverlays();
  });
  quadDetails?.addEventListener('toggle', () => {
    if (quadDetails.open && currentData) {
      closeOtherReviewDetails(quadDetails);
      if (currentData.images.camera) switchPreviewSource('camera');
    }
    syncOverlays();
  });
  ['crop-left', 'crop-top', 'crop-right', 'crop-bottom', 'split-position'].forEach(id => {
    document.getElementById(id)?.addEventListener('input', syncOverlays);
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
  const flashToast = document.getElementById('flash-toast');
  if (flashToast) {
    if (window.location.search.includes('msg=')) {
      const url = new URL(window.location.href);
      url.searchParams.delete('msg');
      url.searchParams.delete('level');
      window.history.replaceState({}, '', url.pathname + url.search + url.hash);
    }
    const dismissFlash = () => {
      flashToast.classList.add('is-dismissing');
      window.setTimeout(() => flashToast.remove(), 220);
    };
    flashToast.querySelector('[data-close-flash]')?.addEventListener('click', dismissFlash);
    if (flashToast.classList.contains('ok')) window.setTimeout(dismissFlash, 5500);
  }
  const deleteDialog = document.getElementById('confirm-delete-dialog');
  const deleteBody = document.getElementById('delete-dialog-body');
  let pendingDeleteForm = null;
  document.querySelectorAll('dialog').forEach(dialog => dialog.addEventListener('close', syncModalScrollLock));
  document.getElementById('delete-cancel-btn')?.addEventListener('click', () => { pendingDeleteForm = null; deleteDialog?.close(); syncModalScrollLock(); });
  document.getElementById('delete-confirm-btn')?.addEventListener('click', () => {
    const form = pendingDeleteForm;
    pendingDeleteForm = null;
    deleteDialog?.close();
    syncModalScrollLock();
    form?.submit();
  });
  document.querySelectorAll('[data-confirm-delete]').forEach(form => form.addEventListener('submit', event => {
    const title = form.dataset.confirmDelete || 'this book';
    if (deleteDialog?.showModal && deleteBody) {
      event.preventDefault();
      pendingDeleteForm = form;
      deleteBody.textContent = `Delete "${title}" and its generated files? Your original camera photos will not be deleted.`;
      deleteDialog.showModal();
      syncModalScrollLock();
    } else if (!window.confirm(`Delete "${title}" and its generated files? Original camera photos will not be deleted.`)) {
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
  const lightToggle = document.getElementById('level-lighting-toggle');
  const lightRange = document.getElementById('lighting-strength');
  const lightVal = document.getElementById('lighting-strength-value');
  if (lightRange && lightVal) {
    const syncLight = () => {
      lightVal.textContent = `${lightRange.value}%`;
      if (lightToggle) lightRange.disabled = busy || !lightToggle.checked;
    };
    lightRange.addEventListener('input', syncLight);
    lightToggle?.addEventListener('change', syncLight);
    syncLight();
  }
  document.querySelectorAll('[data-fill-compare]').forEach(button => button.addEventListener('click', () => {
    const input = document.getElementById('comparison-pages');
    if (input) { input.value = button.dataset.fillCompare || ''; input.focus(); }
  }));
  const compareTabs = [...document.querySelectorAll('[data-compare-tab]')];
  const comparePanels = [...document.querySelectorAll('[data-compare-panel]')];
  compareTabs.forEach(tab => tab.addEventListener('click', () => {
    const pno = tab.dataset.compareTab;
    compareTabs.forEach(t => {
      const active = t.dataset.compareTab === pno;
      t.classList.toggle('btn-primary', active);
      t.setAttribute('aria-selected', String(active));
    });
    comparePanels.forEach(panelEl => panelEl.classList.toggle('hidden', panelEl.dataset.comparePanel !== pno));
  }));
  if (panel?.dataset.jobId) { activeJob = panel.dataset.jobId; setBusy(true); pollJob(); }
})();
