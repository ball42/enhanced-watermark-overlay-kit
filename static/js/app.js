/* ── EWOK Application ──────────────────────── */

(function () {
  'use strict';

  // ── State ───────────────────────────────────
  let currentFilename = null;
  let processedFilename = null;
  let photoName = ''; // as the person named the file
  let textOverlayCount = 0;
  let imageOverlayCount = 0;
  let previewTimer = null;
  let previewAbort = null; // the in-flight render's AbortController
  let previewDirty = false; // an edit arrived during that render

  // ── DOM refs ────────────────────────────────
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => document.querySelectorAll(sel);

  const uploadArea = $('#uploadArea');
  const fileInput = $('#fileInput');
  const statusMessage = $('#statusMessage');
  const controlsGrid = $('#controlsGrid');
  const previewContainer = $('#previewContainer');
  const downloadSection = $('#downloadSection');
  const compareBtn = $('#compareBtn');
  const processBtn = $('#processBtn');
  const downloadBtn = $('#downloadBtn');
  const backgroundBtn = $('#useAsBackground');
  const resetBtn = $('#resetBtn');
  const textOverlaysContainer = $('#textOverlays');
  const addTextBtn = $('[data-action="add-text"]');
  const imageOverlaysContainer = $('#imageOverlays');
  const addImageOverlayBtn = $('[data-action="add-image-overlay"]');

  // Range display bindings
  const rangeBindings = [
    { input: 'opacity', display: 'opacityValue', suffix: '%' },
    { input: 'saturation', display: 'saturationValue', suffix: '%' },
    { input: 'resize', display: 'resizeValue', suffix: '%' },
    { input: 'brightness', display: 'brightnessValue', suffix: '%' },
    { input: 'contrast', display: 'contrastValue', suffix: '%' },
    { input: 'blurSharpen', display: 'blurSharpenValue', suffix: '' },
    { input: 'rotation', display: 'rotationValue', suffix: '\u00b0' },
    { input: 'watermarkOpacity', display: 'watermarkOpacityValue', suffix: '%' },
  ];

  // ── Colour fields ───────────────────────────
  // Every swatch gets its hex beside it as text (hex-field.js, shared with
  // the template designer).
  const { attachHex } = window.EwokHex;

  // ── Initialization ──────────────────────────

  function init() {
    $$('input[type="color"][data-hex-name]').forEach((swatch) => attachHex(swatch, swatch.dataset.hexName));
    bindUpload();
    bindButtons();
    bindRangeInputs();
    bindBackgroundType();
    bindEffectStrengthDelegation();
    bindLivePreview();
    bindCompare();
  }

  // ── Upload ──────────────────────────────────

  function bindUpload() {
    uploadArea.addEventListener('click', () => fileInput.click());

    uploadArea.addEventListener('dragover', (e) => {
      e.preventDefault();
      uploadArea.classList.add('dragover');
    });

    uploadArea.addEventListener('dragleave', () => {
      uploadArea.classList.remove('dragover');
    });

    uploadArea.addEventListener('drop', (e) => {
      e.preventDefault();
      uploadArea.classList.remove('dragover');
      if (e.dataTransfer.files.length > 0) {
        handleFileUpload(e.dataTransfer.files[0]);
      }
    });

    fileInput.addEventListener('change', (e) => {
      if (e.target.files.length > 0) {
        handleFileUpload(e.target.files[0]);
      }
      // Empty the input so choosing the same file again fires change,
      // for example after "This upload expired".
      fileInput.value = '';
    });
  }

  // ── Talking to EWOK ─────────────────────────

  // Every failure reads as one plain sentence: the server's own message for
  // a refused request, never Python's text or the browser's "Failed to fetch".
  const NOT_RUNNING = 'EWOK is not running. Start it with uv run ewok.';
  const UNEXPECTED = 'EWOK hit an error; the log has details.';

  // POST to EWOK and read its JSON. A request that never reached the server
  // comes back as { ok: false, error: NOT_RUNNING }; an answer that is not
  // JSON (a crash page, a proxy) as UNEXPECTED. An abort still throws.
  async function callEwok(url, options) {
    let response;
    try {
      response = await fetch(url, { method: 'POST', ...options });
    } catch (err) {
      if (err.name === 'AbortError') throw err;
      return { ok: false, status: 0, error: NOT_RUNNING };
    }
    let body;
    try {
      body = await response.json();
    } catch (err) {
      if (err.name === 'AbortError') throw err;
      body = null;
    }
    if (!body || typeof body !== 'object') {
      return { ok: false, status: response.status, error: UNEXPECTED };
    }
    if (!response.ok || !body.success) {
      return { ok: false, status: response.status, error: body.error || UNEXPECTED, body };
    }
    return { ok: true, status: response.status, body };
  }

  async function handleFileUpload(file) {
    const formData = new FormData();
    formData.append('file', file);
    showStatus('Uploading image...', 'info');

    const reply = await callEwok('/api/upload', { body: formData });
    if (!reply.ok) {
      showStatus('Not uploaded: ' + reply.error, 'error');
      showToast('Not uploaded: ' + reply.error, 'error');
      return;
    }
    const result = reply.body;
    cancelPreview(); // a render of the previous image must not land on this one
    setLoading(processBtn, false);
    // A replaced photo keeps the current settings, so render them on the new one.
    const hadPhoto = currentFilename !== null;
    currentFilename = result.filename;
    photoName = file.name;
    // The last result belongs to the previous photo: never show or download it.
    processedFilename = null;
    downloadSection.style.display = 'none';
    compareBtn.style.display = 'none';
    showStatus(
      `Image uploaded — ${result.dimensions.width}\u00d7${result.dimensions.height}`,
      'success'
    );
    showControls();
    showPreview();
    processBtn.disabled = false;
    if (hadPhoto) schedulePreview();
  }

  // ── Buttons ─────────────────────────────────

  function bindButtons() {
    processBtn.addEventListener('click', processImage);
    downloadBtn.addEventListener('click', downloadImage);
    backgroundBtn.addEventListener('click', useAsBackground);
    resetBtn.addEventListener('click', resetAll);
    addTextBtn.addEventListener('click', addTextOverlay);
    addImageOverlayBtn.addEventListener('click', addImageOverlay);

    // Rotation preset buttons
    $$('[data-rotation]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const val = btn.getAttribute('data-rotation');
        $('#rotation').value = val;
        $('#rotationValue').textContent = val + '\u00b0';
      });
    });

    // Toggle buttons
    bindSwitch($('[data-action="toggle-wallpaper"]'), toggleWallpaperMode);
    bindSwitch($('[data-action="toggle-background"]'), toggleBackground);

    // Section collapse — click, or Enter/Space when the header has focus
    $$('[data-section]').forEach((header) => {
      const toggle = () => toggleSection(header.getAttribute('data-section'));
      header.addEventListener('click', toggle);
      header.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          toggle();
        }
      });
    });
  }

  // ── Range inputs ────────────────────────────

  function bindRangeInputs() {
    rangeBindings.forEach(({ input, display, suffix }) => {
      const el = document.getElementById(input);
      const disp = document.getElementById(display);
      if (el && disp) {
        el.addEventListener('input', () => {
          disp.textContent = el.value + suffix;
        });
      }
    });
  }

  // ── Background type switcher ────────────────

  function bindBackgroundType() {
    const bgType = $('#backgroundType');
    if (!bgType) return;

    bgType.addEventListener('change', () => {
      $$('.bg-options').forEach((p) => (p.style.display = 'none'));
      const map = {
        color: 'colorOptions',
        gradient: 'gradientOptions',
        pattern: 'patternOptions',
      };
      const target = document.getElementById(map[bgType.value]);
      if (target) target.style.display = 'block';
    });
  }

  // ── Delegated effect strength display ───────

  function bindEffectStrengthDelegation() {
    document.addEventListener('input', (e) => {
      if (e.target.classList.contains('effect-strength')) {
        const span = e.target.nextElementSibling;
        if (span && span.classList.contains('effect-strength-value')) {
          span.textContent = e.target.value;
        }
      }
      if (e.target.classList.contains('text-opacity')) {
        const span = e.target.nextElementSibling;
        if (span && span.classList.contains('text-opacity-value')) {
          span.textContent = e.target.value + '%';
        }
      }
      if (e.target.classList.contains('image-overlay-opacity')) {
        const span = e.target.nextElementSibling;
        if (span && span.classList.contains('image-overlay-opacity-value')) {
          span.textContent = e.target.value + '%';
        }
      }
    });
  }

  // ── Live preview ────────────────────────────

  // Any edit in the controls re-renders the preview after a short pause,
  // as the template designer does. The Update preview button stays.
  const PREVIEW_DELAY = 400;

  function schedulePreview() {
    if (!currentFilename) return;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(processImage, PREVIEW_DELAY);
  }

  // Only for a new photo or Reset: the server still finishes an aborted render.
  function cancelPreview() {
    clearTimeout(previewTimer);
    if (previewAbort) previewAbort.abort();
    previewAbort = null;
    previewDirty = false;
  }

  function bindLivePreview() {
    const onEdit = (e) => {
      // An overlay file schedules a render once its upload is done.
      if (e.target.type === 'file') return;
      // A hex field renders through its swatch, once the hex is whole.
      if (e.target.classList.contains('color-hex')) return;
      schedulePreview();
    };
    controlsGrid.addEventListener('input', onEdit);
    controlsGrid.addEventListener('change', onEdit);
    // Buttons and switches change settings without input events.
    controlsGrid.addEventListener('click', (e) => {
      const control = e.target.closest('button, [role="switch"]');
      if (!control || control.closest('.action-bar, #downloadSection')) return;
      if (/^add-/.test(control.dataset.action || '')) return; // a new, empty overlay
      schedulePreview();
    });
  }

  function setStale(stale) {
    const img = $('#preview-image');
    if (img) img.classList.toggle('is-stale', stale);
  }

  // ── Process Image ───────────────────────────

  // The settings on screen, for a preview or a Download.
  function currentSettings() {
    const data = {
      filename: currentFilename,
      opacity: parseInt($('#opacity').value, 10),
      saturation: parseInt($('#saturation').value, 10),
      resize: parseInt($('#resize').value, 10),
      brightness: parseInt($('#brightness').value, 10),
      contrast: parseInt($('#contrast').value, 10),
      blur_sharpen: parseInt($('#blurSharpen').value, 10),
      rotation: parseInt($('#rotation').value, 10),
      text_overlays: getTextOverlays(),
      image_overlays: getImageOverlays(),
      background: getBackgroundConfig(),
      watermark: getWatermarkConfig(),
      output_format: $('#outputFormat').value,
    };

    if ($('#wallpaperMode').checked) {
      data.wallpaper_mode = true;
      data.wallpaper_preset = $('#wallpaperPreset').value;
      data.fit_mode = $('#fitMode').value;
    }
    return data;
  }

  async function processImage() {
    if (!currentFilename) return;
    clearTimeout(previewTimer);
    // One render at a time: an aborted fetch does not stop the server, so
    // edits during a render ask for one more render when it ends.
    if (previewAbort) {
      previewDirty = true;
      return;
    }

    const controller = new AbortController();
    previewAbort = controller;
    previewDirty = false;
    setLoading(processBtn, true);
    setStale(true);
    showStatus('Updating preview\u2026', 'info');

    const data = {
      ...currentSettings(),
      // Screen sized: Download asks for the full-size result.
      preview: true,
      // The server removes the result this render replaces.
      previous_filename: processedFilename,
    };

    try {
      const reply = await callEwok('/api/process', {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
        signal: controller.signal,
      });
      const result = reply.body;
      if (previewAbort !== controller) return; // a newer render replaced this one

      if (reply.ok) {
        processedFilename = result.processed_filename;
        const warnings = result.warnings || [];
        showStatus(
          `Processed — ${result.dimensions.width}\u00d7${result.dimensions.height}` +
            (warnings.length ? `, with ${warnings.length} problem${warnings.length > 1 ? 's' : ''}: ${warnings.join(' ')}` : ''),
          warnings.length ? 'warning' : 'success'
        );
        if (warnings.length) showToast(warnings.join(' '), 'warning');
        showPreview();
        downloadSection.style.display = 'block';
        compareBtn.style.display = '';
      } else if (reply.status === 410) {
        showStatus(reply.error, 'error');
        showToast(reply.error, 'error');
        forgetUpload();
        return;
      } else {
        showStatus('Not processed: ' + reply.error, 'error');
        showToast('Not processed: ' + reply.error, 'error');
      }
    } catch (err) {
      if (err.name === 'AbortError' || previewAbort !== controller) return;
      // A bug on this page, not a server reply: still one plain sentence.
      console.error(err);
      showStatus('Not processed: ' + UNEXPECTED, 'error');
      showToast('Not processed: ' + UNEXPECTED, 'error');
    }

    previewAbort = null;
    if (previewDirty) {
      processImage(); // the edits made while this render ran
      return;
    }
    setStale(false);
    setLoading(processBtn, false);
  }

  // The upload was cleaned up: nothing can be made from it any more, so
  // nothing offers to.
  function forgetUpload() {
    showOriginal(false); // while there is still one to let go of
    cancelPreview();
    currentFilename = null;
    setStale(false);
    setLoading(processBtn, false);
    processBtn.disabled = true;
    downloadSection.style.display = 'none';
    compareBtn.style.display = 'none';
  }

  // ── Download ────────────────────────────────

  // The server's answer for the full-size result of these settings: the
  // preview is screen sized.
  async function fullSize(button, settings) {
    setLoading(button, true);
    showStatus('Making the full-size image\u2026', 'info');
    let reply;
    try {
      reply = await callEwok('/api/process', {
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(settings),
      });
    } catch (err) {
      console.error(err);
      reply = { ok: false, error: UNEXPECTED };
    }
    setLoading(button, false);
    return reply;
  }

  // Save the full-size result of the settings on screen now.
  async function downloadImage() {
    if (!currentFilename || !processedFilename) return;
    const reply = await fullSize(downloadBtn, currentSettings());
    if (!reply.ok) {
      showStatus('Not downloaded: ' + reply.error, 'error');
      showToast('Not downloaded: ' + reply.error, 'error');
      return;
    }
    const link = document.createElement('a');
    link.href = '/api/download/' + reply.body.processed_filename;
    link.download = '';
    document.body.append(link);
    link.click();
    link.remove();
    const { width, height } = reply.body.dimensions;
    showStatus(`Downloaded — ${width}\u00d7${height}`, 'success');
  }

  // ── To the template designer ────────────────

  // The full-size result goes to the designer's library, and the designer
  // opens with it as the background of this tab's design.
  async function useAsBackground() {
    if (!currentFilename || !processedFilename) return;
    const refuse = (why) => {
      showStatus('Not used: ' + why, 'error');
      showToast('Not used: ' + why, 'error');
    };
    // A PNG whatever the download format is, so the picture is compressed once.
    const made = await fullSize(backgroundBtn, { ...currentSettings(), output_format: 'png' });
    if (!made.ok) {
      refuse(made.error);
      return;
    }
    let asset;
    try {
      const response = await fetch('/api/template/backgrounds/photo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ filename: made.body.processed_filename, name: photoName }),
      });
      asset = await response.json().catch(() => ({}));
      if (!response.ok) {
        refuse(asset.error || UNEXPECTED);
        return;
      }
    } catch (err) {
      refuse(NOT_RUNNING);
      return;
    }
    try {
      sessionStorage.setItem('ewok-use-background', JSON.stringify(asset.id)); // template.js takes it from here
    } catch (err) {
      showStatus(`Kept in the library as ${asset.id}. In the template designer, choose it under Canvas, Background.`, 'success');
      return;
    }
    window.location.href = '/template';
  }

  // ── Reset ───────────────────────────────────

  function resetAll() {
    cancelPreview();
    setLoading(processBtn, false);
    currentFilename = null;
    processedFilename = null;
    controlsGrid.style.display = 'none';
    statusMessage.textContent = '';
    statusMessage.className = '';
    textOverlaysContainer.innerHTML = '';
    downloadSection.style.display = 'none';
    compareBtn.style.display = 'none';
    processBtn.disabled = true;
    textOverlayCount = 0;
    fileInput.value = ''; // so the same file can be chosen again

    // Reset image overlays
    imageOverlaysContainer.innerHTML = '';
    imageOverlayCount = 0;

    // Every control goes back to its default in index.html: sliders,
    // watermark, background, wallpaper and the format selector.
    controlsGrid.querySelectorAll('input[id], select[id]').forEach((el) => {
      if (el.tagName === 'SELECT') {
        const initial = Array.from(el.options).findIndex((o) => o.defaultSelected);
        el.selectedIndex = Math.max(initial, 0);
      } else if (el.type === 'checkbox') {
        el.checked = el.defaultChecked;
      } else {
        el.value = el.defaultValue;
      }
    });
    rangeBindings.forEach(({ input, display, suffix }) => {
      $('#' + display).textContent = $('#' + input).value + suffix;
    });
    $$('input[type="color"]').forEach((swatch) => swatch.hexField && swatch.hexField.show());
    $('#backgroundType').dispatchEvent(new Event('change')); // show the color options

    // Reset toggles: the switches say Off again, in words and to assistive tech
    $('#wallpaperOptions').style.display = 'none';
    $('#backgroundOptions').style.display = 'none';
    syncSwitch($('#wallpaperMode').parentElement, false);
    syncSwitch($('#enableBackground').parentElement, false);

    // Reset preview
    previewContainer.innerHTML = '<p>Upload an image to see preview</p>';
  }

  // ── Sections ────────────────────────────────

  function toggleSection(sectionId) {
    const content = document.getElementById(sectionId + '-content');
    const icon = document.getElementById(sectionId + '-icon');
    if (!content || !icon) return;

    const isCollapsed = content.classList.toggle('collapsed');
    icon.classList.toggle('collapsed', isCollapsed);

    // ARIA
    const header = icon.closest('[data-section]');
    if (header) {
      header.setAttribute('aria-expanded', String(!isCollapsed));
    }
  }

  // ── Toggle Modes ────────────────────────────

  // The toggles are labels around a hidden checkbox: make each a real,
  // focusable switch that says On or Off in words, not just in color.
  function bindSwitch(el, onToggle) {
    el.setAttribute('role', 'switch');
    el.setAttribute('tabindex', '0');
    el.setAttribute('aria-checked', 'false');
    const state = document.createElement('span');
    state.className = 'toggle-state';
    state.textContent = 'Off';
    el.insertBefore(state, el.querySelector('.toggle-switch'));
    el.addEventListener('click', (e) => {
      e.preventDefault(); // the label would also flip the hidden checkbox
      onToggle();
    });
    el.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        onToggle();
      }
    });
  }

  function syncSwitch(el, on) {
    el.classList.toggle('active', on);
    el.setAttribute('aria-checked', String(on));
    el.querySelector('.toggle-state').textContent = on ? 'On' : 'Off';
  }

  function toggleWallpaperMode() {
    const cb = $('#wallpaperMode');
    const button = cb.parentElement;
    cb.checked = !cb.checked;
    syncSwitch(button, cb.checked);
    $('#wallpaperOptions').style.display = cb.checked ? 'block' : 'none';
  }

  function toggleBackground() {
    const cb = $('#enableBackground');
    const button = cb.parentElement;
    cb.checked = !cb.checked;
    syncSwitch(button, cb.checked);
    $('#backgroundOptions').style.display = cb.checked ? 'block' : 'none';
    adjustFontSizesForBackground(cb.checked);
  }

  function adjustFontSizesForBackground(enabled) {
    const watermarkSize = $('#watermarkSize');
    if (enabled && watermarkSize.value === '2') {
      watermarkSize.value = '4';
    } else if (!enabled && watermarkSize.value === '4') {
      watermarkSize.value = '2';
    }

    $$('.overlay-size').forEach((input) => {
      if (enabled && input.value === '24') input.value = '48';
      else if (!enabled && input.value === '48') input.value = '24';
    });
  }

  // ── Overlay rows ───────────────────────────

  // Each control in an overlay row is named with the row's number ("Text 2
  // size"), so a screen reader can tell the rows apart. Numbers follow the
  // order on screen and are redone after a Delete.
  function nameRows(container, selector, kind) {
    container.querySelectorAll(selector).forEach((row, i) => {
      const n = i + 1;
      const title = row.querySelector('.image-overlay-title');
      if (title) title.textContent = `Image Overlay #${n}`;
      row.querySelectorAll('[data-name]').forEach((el) => {
        const name = el.dataset.name;
        el.setAttribute('aria-label', name === 'Delete'
          ? `Delete ${kind.toLowerCase()} ${n}` : `${kind} ${n} ${name}`);
      });
    });
  }

  // Focus goes to the next row's Delete, or to the Add button when there is
  // no next row, so a keyboard user keeps their place.
  function removeRow(row, container, selector, kind, addBtn) {
    let next = row.nextElementSibling;
    while (next && !next.matches(selector)) next = next.nextElementSibling;
    row.remove();
    nameRows(container, selector, kind);
    const target = next && next.querySelector('[data-name="Delete"]');
    (target || addBtn).focus(); // the click itself schedules the preview
  }

  // ── Text Overlays ──────────────────────────

  function getDefaultFontSize() {
    const bgEnabled = $('#enableBackground').checked;
    return bgEnabled ? 48 : 24;
  }

  function addTextOverlay() {
    textOverlayCount++;
    const uid = `text-overlay-${textOverlayCount}`;
    const defaultSize = getDefaultFontSize();
    const div = document.createElement('div');
    div.className = 'text-overlay-item';
    div.innerHTML = `
      <div class="text-overlay-header">
        <input type="text" class="overlay-text" data-name="text" placeholder="Enter your text" style="flex:1;font-weight:500;">
        <button type="button" class="rb-btn rb-btn--outline rb-btn--sm ewok-btn--danger" data-action="remove-overlay" data-name="Delete">
          <i class="fas fa-trash" aria-hidden="true"></i> Delete
        </button>
      </div>
      <div class="overlay-settings">
        <div class="setting-row">
          <div class="setting-group">
            <span class="setting-label" id="${uid}-position">Position</span>
            <div class="position-inputs" role="group" aria-labelledby="${uid}-position">
              <input type="text" class="overlay-x" data-name="X position" value="50%" placeholder="X" title="Horizontal position (px or %)">
              <input type="text" class="overlay-y" data-name="Y position" value="50%" placeholder="Y" title="Vertical position (px or %)">
            </div>
          </div>
          <div class="setting-group">
            <span class="setting-label">Align</span>
            <div class="alignment-group" role="group" data-name="alignment">
              <button type="button" class="align-btn" data-align="left" title="Left align" aria-label="Left align" aria-pressed="false">
                <i class="fas fa-align-left"></i>
              </button>
              <button type="button" class="align-btn active" data-align="center" title="Center align" aria-label="Center align" aria-pressed="true">
                <i class="fas fa-align-center"></i>
              </button>
              <button type="button" class="align-btn" data-align="right" title="Right align" aria-label="Right align" aria-pressed="false">
                <i class="fas fa-align-right"></i>
              </button>
            </div>
          </div>
          <div class="setting-group">
            <label for="${uid}-overlay-size">Size</label>
            <div class="size-input-group">
              <input type="number" id="${uid}-overlay-size" data-name="size" class="overlay-size" value="${defaultSize}" min="8" max="200">
              <button type="button" class="size-mode-btn" data-mode="px" title="Toggle px/% sizing">px</button>
            </div>
          </div>
          <div class="setting-group">
            <label for="${uid}-overlay-color">Color</label>
            <input type="color" id="${uid}-overlay-color" data-name="color" class="overlay-color" value="#FFFFFF">
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-group">
            <label for="${uid}-overlay-font">Font</label>
            <select id="${uid}-overlay-font" data-name="font" class="overlay-font">
              <option value="">Default</option>
              <option value="Arial" style="font-family:Arial">Arial</option>
              <option value="Times New Roman" style="font-family:'Times New Roman'">Times New Roman</option>
              <option value="Courier New" style="font-family:'Courier New'">Courier New</option>
              <option value="Georgia" style="font-family:Georgia">Georgia</option>
              <option value="Verdana" style="font-family:Verdana">Verdana</option>
              <option value="Impact" style="font-family:Impact">Impact</option>
              <option value="Comic Sans MS" style="font-family:'Comic Sans MS'">Comic Sans MS</option>
            </select>
          </div>
          <div class="setting-group">
            <label for="${uid}-text-opacity">Text Opacity</label>
            <div class="strength-control">
              <input type="range" id="${uid}-text-opacity" data-name="text opacity" class="text-opacity" min="0" max="100" value="100">
              <span class="text-opacity-value">100%</span>
            </div>
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-group">
            <label for="${uid}-text-effect">Effect</label>
            <select id="${uid}-text-effect" data-name="effect" class="text-effect">
              <option value="none">None</option>
              <option value="shadow">Shadow</option>
              <option value="outline">Outline</option>
              <option value="glow">Glow</option>
            </select>
          </div>
          <div class="setting-group effect-color-group">
            <label for="${uid}-effect-color">Effect Color</label>
            <input type="color" id="${uid}-effect-color" data-name="effect color" class="effect-color" value="#000000">
          </div>
          <div class="setting-group">
            <label for="${uid}-effect-strength">Strength</label>
            <div class="strength-control">
              <input type="range" id="${uid}-effect-strength" data-name="effect strength" class="effect-strength" min="1" max="10" value="3">
              <span class="effect-strength-value">3</span>
            </div>
          </div>
        </div>
      </div>`;
    div.querySelectorAll('input[type="color"]').forEach((swatch) => attachHex(swatch));
    textOverlaysContainer.appendChild(div);
    nameRows(textOverlaysContainer, '.text-overlay-item', 'Text');

    div.querySelector('[data-action="remove-overlay"]').addEventListener('click', () => {
      removeRow(div, textOverlaysContainer, '.text-overlay-item', 'Text', addTextBtn);
    });

    // Alignment buttons — toggle active state
    div.querySelectorAll('.align-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        div.querySelectorAll('.align-btn').forEach((b) => {
          b.classList.remove('active');
          b.setAttribute('aria-pressed', 'false');
        });
        btn.classList.add('active');
        btn.setAttribute('aria-pressed', 'true');
      });
    });

    // Size mode toggle — switch between px and %
    const sizeModeBtn = div.querySelector('.size-mode-btn');
    const sizeInput = div.querySelector('.overlay-size');
    sizeModeBtn.addEventListener('click', () => {
      if (sizeModeBtn.dataset.mode === 'px') {
        sizeModeBtn.dataset.mode = '%';
        sizeModeBtn.textContent = '%';
        sizeInput.min = 1;
        sizeInput.max = 50;
        sizeInput.value = 5;
      } else {
        sizeModeBtn.dataset.mode = 'px';
        sizeModeBtn.textContent = 'px';
        sizeInput.min = 8;
        sizeInput.max = 200;
        sizeInput.value = getDefaultFontSize();
      }
    });

    // Effect type visibility
    const effectSelect = div.querySelector('.text-effect');
    const effectColorGroup = div.querySelector('.effect-color-group');
    effectSelect.addEventListener('change', () => {
      effectColorGroup.style.display =
        effectSelect.value === 'none' || effectSelect.value === 'glow' ? 'none' : 'flex';
    });
    // Initial state
    effectColorGroup.style.display = 'none';
  }

  function getTextOverlays() {
    const overlays = [];
    $$('.text-overlay-item').forEach((item) => {
      const text = item.querySelector('.overlay-text').value;
      if (text.trim()) {
        const sizeMode = item.querySelector('.size-mode-btn').dataset.mode;
        const sizeValue = parseInt(item.querySelector('.overlay-size').value, 10);

        const fontFamily = item.querySelector('.overlay-font').value;
        const textOpacity = parseInt(item.querySelector('.text-opacity').value, 10);

        const overlay = {
          text,
          x: item.querySelector('.overlay-x').value,
          y: item.querySelector('.overlay-y').value,
          color: item.querySelector('.overlay-color').value,
          alignment: item.querySelector('.align-btn.active').dataset.align,
          text_effect: item.querySelector('.text-effect').value,
          effect_color: item.querySelector('.effect-color').value,
          effect_strength: parseInt(item.querySelector('.effect-strength').value, 10),
          text_opacity: textOpacity,
        };

        if (fontFamily) {
          overlay.font_family = fontFamily;
        }

        if (sizeMode === '%') {
          overlay.size_percent = sizeValue;
        } else {
          overlay.size = sizeValue;
        }

        overlays.push(overlay);
      }
    });
    return overlays;
  }

  // ── Image Overlays ─────────────────────────

  function addImageOverlay() {
    imageOverlayCount++;
    const uid = `image-overlay-${imageOverlayCount}`;
    const div = document.createElement('div');
    div.className = 'image-overlay-item';
    div.innerHTML = `
      <div class="image-overlay-header">
        <span class="image-overlay-title"></span>
        <button type="button" class="rb-btn rb-btn--outline rb-btn--sm ewok-btn--danger" data-action="remove-image-overlay" data-name="Delete">
          <i class="fas fa-trash" aria-hidden="true"></i> Delete
        </button>
      </div>
      <div class="overlay-settings">
        <div class="image-upload-group">
          <label class="rb-btn rb-btn--outline rb-btn--sm ewok-btn--neutral image-upload-btn">
            <i class="fas fa-upload" aria-hidden="true"></i> Choose Image
            <input type="file" class="image-overlay-file" data-name="image file" accept="image/*,.heic,.heif">
          </label>
          <span class="image-overlay-filename">No file chosen</span>
          <input type="hidden" class="image-overlay-uploaded-name">
        </div>
        <div class="setting-row">
          <div class="setting-group">
            <label for="${uid}-image-overlay-x">X Position</label>
            <input type="text" id="${uid}-image-overlay-x" data-name="X position" class="image-overlay-x" value="0" placeholder="px or %">
          </div>
          <div class="setting-group">
            <label for="${uid}-image-overlay-y">Y Position</label>
            <input type="text" id="${uid}-image-overlay-y" data-name="Y position" class="image-overlay-y" value="0" placeholder="px or %">
          </div>
          <div class="setting-group">
            <label for="${uid}-image-overlay-width">Width</label>
            <input type="text" id="${uid}-image-overlay-width" data-name="width" class="image-overlay-width" placeholder="auto" title="px or % (e.g. 200 or 25%)">
          </div>
          <div class="setting-group">
            <label for="${uid}-image-overlay-height">Height</label>
            <input type="text" id="${uid}-image-overlay-height" data-name="height" class="image-overlay-height" placeholder="auto" title="px or % (e.g. 150 or 25%)">
          </div>
          <div class="setting-group">
            <label for="${uid}-image-overlay-opacity">Opacity</label>
            <div class="strength-control">
              <input type="range" id="${uid}-image-overlay-opacity" data-name="opacity" class="image-overlay-opacity" min="0" max="100" value="100">
              <span class="image-overlay-opacity-value">100%</span>
            </div>
          </div>
        </div>
      </div>`;
    imageOverlaysContainer.appendChild(div);
    nameRows(imageOverlaysContainer, '.image-overlay-item', 'Image');

    div.querySelector('[data-action="remove-image-overlay"]').addEventListener('click', () => {
      removeRow(div, imageOverlaysContainer, '.image-overlay-item', 'Image', addImageOverlayBtn);
    });

    // File upload handler
    const fileInput = div.querySelector('.image-overlay-file');
    const filenameSpan = div.querySelector('.image-overlay-filename');
    const hiddenInput = div.querySelector('.image-overlay-uploaded-name');

    fileInput.addEventListener('change', async (e) => {
      if (e.target.files.length === 0) return;
      const file = e.target.files[0];
      filenameSpan.textContent = 'Uploading...';

      const formData = new FormData();
      formData.append('file', file);

      const reply = await callEwok('/api/upload', { body: formData });
      if (reply.ok) {
        hiddenInput.value = reply.body.filename;
        filenameSpan.textContent = file.name;
        schedulePreview();
      } else {
        filenameSpan.textContent = 'Not uploaded';
        showToast('Overlay not uploaded: ' + reply.error, 'error');
      }
    });
  }

  function getImageOverlays() {
    const overlays = [];
    $$('.image-overlay-item').forEach((item) => {
      const filename = item.querySelector('.image-overlay-uploaded-name').value;
      if (!filename) return;

      const overlay = {
        filename,
        x: item.querySelector('.image-overlay-x').value,
        y: item.querySelector('.image-overlay-y').value,
        opacity: parseInt(item.querySelector('.image-overlay-opacity').value, 10),
      };

      const w = item.querySelector('.image-overlay-width').value.trim();
      const h = item.querySelector('.image-overlay-height').value.trim();
      if (w) overlay.width = w.endsWith('%') ? w : parseInt(w, 10);
      if (h) overlay.height = h.endsWith('%') ? h : parseInt(h, 10);

      overlays.push(overlay);
    });
    return overlays;
  }

  // ── Background Config ───────────────────────

  function getBackgroundConfig() {
    if (!$('#enableBackground').checked) return null;

    const bgType = $('#backgroundType').value;
    if (bgType === 'color') {
      return { type: 'color', color: $('#backgroundColor').value };
    }
    if (bgType === 'gradient') {
      return {
        type: 'gradient',
        start_color: $('#gradientStart').value,
        end_color: $('#gradientEnd').value,
        direction: $('#gradientDirection').value,
      };
    }
    if (bgType === 'pattern') {
      return {
        type: 'pattern',
        pattern: $('#patternType').value,
        color1: $('#patternColor1').value,
        color2: $('#patternColor2').value,
      };
    }
    return null;
  }

  // ── Watermark Config ────────────────────────

  function getWatermarkConfig() {
    const text = $('#watermarkText').value.trim();
    if (!text) return null;
    return {
      type: 'text',
      text,
      position: $('#watermarkPosition').value,
      // A share of the image width, so it looks the same at every size.
      size_percent: parseFloat($('#watermarkSize').value) || 2,
      color: $('#watermarkColor').value,
      opacity: parseInt($('#watermarkOpacity').value, 10),
    };
  }

  // ── Preview ─────────────────────────────────

  function showPreview() {
    let src;
    if (processedFilename) {
      src = '/api/preview/' + processedFilename;
    } else if (currentFilename) {
      src = '/api/original/' + currentFilename;
    } else {
      previewContainer.innerHTML = '<p>Upload an image to see preview</p>';
      return;
    }

    previewContainer.innerHTML = '';
    const wrapper = document.createElement('div');
    wrapper.className = 'preview-container click-to-place';

    const img = document.createElement('img');
    img.id = 'preview-image';
    img.alt = 'Preview';
    img.src = src;
    img.addEventListener('error', () => sayNotShown(img));
    img.addEventListener('load', () => showPicture(img, true));

    // Click-to-place handler
    img.addEventListener('click', handlePreviewClick);

    wrapper.appendChild(img);
    previewContainer.appendChild(wrapper);
  }

  // The picture, or the words that stand in its place in the same frame.
  function showPicture(img, shown, words = '') {
    const old = img.parentElement.querySelector('.preview-missing');
    if (old) old.remove();
    img.hidden = !shown;
    if (shown) return;
    const line = document.createElement('p');
    line.className = 'preview-missing';
    line.textContent = words;
    img.after(line);
  }

  // Why EWOK doesn't give this picture, or null when it does.
  async function askWhy(url) {
    try {
      const response = await fetch(url, { cache: 'no-store' });
      if (response.ok) {
        if (response.body) response.body.cancel();
        return null;
      }
      const body = await response.json().catch(() => null);
      return { gone: response.status === 404, error: (body && body.error) || UNEXPECTED };
    } catch (err) {
      return { gone: false, error: NOT_RUNNING };
    }
  }

  // An <img> only says that it failed, so ask EWOK why: the upload first,
  // since without it nothing can be made again.
  async function sayNotShown(img) {
    const src = img.getAttribute('src');
    const upload = await askWhy('/api/original/' + currentFilename);
    const why = upload || await askWhy(src)
      || { error: 'The picture did not load. Click Update preview to try again.' };
    // Another picture is on its way by now, and says so itself if it fails.
    if (!img.isConnected || img.getAttribute('src') !== src) return;
    const words = 'Not shown: ' + why.error;
    showPicture(img, false, words);
    showStatus(words, 'error');
    showToast(words, 'error');
    if (upload && upload.gone) forgetUpload();
  }

  // ── Compare with the original ───────────────
  // While the button is held (pointer, or Space or Enter), the preview shows
  // the original; the button's words say which image is on screen.

  function showOriginal(on) {
    const img = $('#preview-image');
    if (!img || !processedFilename || !currentFilename) return;
    const src = (on ? '/api/original/' + currentFilename : '/api/preview/' + processedFilename);
    // The same address again would load the picture, or fail to, once more.
    if (img.getAttribute('src') !== src) img.src = src;
    $('#compareLabel').textContent = on ? 'Showing original' : 'Hold to see original';
  }

  function bindCompare() {
    compareBtn.addEventListener('pointerdown', (e) => {
      compareBtn.setPointerCapture(e.pointerId);
      showOriginal(true);
    });
    ['pointerup', 'pointercancel', 'lostpointercapture', 'blur'].forEach((type) => {
      compareBtn.addEventListener(type, () => showOriginal(false));
    });
    compareBtn.addEventListener('keydown', (e) => {
      if (e.key !== ' ' && e.key !== 'Enter') return;
      e.preventDefault();
      if (!e.repeat) showOriginal(true);
    });
    compareBtn.addEventListener('keyup', (e) => {
      if (e.key === ' ' || e.key === 'Enter') showOriginal(false);
    });
  }

  function handlePreviewClick(e) {
    const img = e.target;
    const rect = img.getBoundingClientRect();
    const xPct = ((e.clientX - rect.left) / rect.width * 100).toFixed(1);
    const yPct = ((e.clientY - rect.top) / rect.height * 100).toFixed(1);

    // If no text overlays exist, create one
    let overlayItems = $$('.text-overlay-item');
    if (overlayItems.length === 0) {
      addTextOverlay();
      overlayItems = $$('.text-overlay-item');
    }

    // Set position on the last text overlay
    const lastOverlay = overlayItems[overlayItems.length - 1];
    lastOverlay.querySelector('.overlay-x').value = xPct + '%';
    lastOverlay.querySelector('.overlay-y').value = yPct + '%';
    if (lastOverlay.querySelector('.overlay-text').value.trim()) schedulePreview();

    // Visual indicator
    const wrapper = img.parentElement;
    const existing = wrapper.querySelector('.click-indicator');
    if (existing) existing.remove();

    const dot = document.createElement('div');
    dot.className = 'click-indicator';
    dot.style.left = xPct + '%';
    dot.style.top = yPct + '%';
    wrapper.appendChild(dot);
  }

  function showControls() {
    controlsGrid.style.display = 'grid';
  }

  // ── Status & Toast ──────────────────────────

  function showStatus(message, type) {
    // A roster alert; the ::before word ("Done:", "Error:") carries the kind.
    const kind = { success: 'ok', warning: 'warn', info: 'info' }[type];
    statusMessage.className = 'rb-alert ' + (kind ? 'rb-alert--' + kind + ' ' : '') + 'status-message status-' + type;
    statusMessage.textContent = message;
    statusMessage.setAttribute('aria-live', 'polite');
  }

  const TOAST_WORDS = { success: 'Done:', error: 'Error:', warning: 'Warning:', info: 'Note:' };

  function showToast(message, type) {
    // Remove existing toast
    const old = $('.toast');
    if (old) old.remove();

    const toast = document.createElement('div');
    toast.className = 'toast toast-' + type;
    toast.setAttribute('role', type === 'error' || type === 'warning' ? 'alert' : 'status');
    const word = document.createElement('strong');
    word.textContent = TOAST_WORDS[type] || '';
    const text = document.createElement('span');
    text.textContent = ' ' + message;
    toast.append(word, text);
    const dismiss = () => {
      toast.classList.remove('show');
      setTimeout(() => toast.remove(), 300);
    };
    // Problems stay until dismissed; confirmations leave on their own.
    if (type === 'error' || type === 'warning') {
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'toast-close';
      close.textContent = 'Dismiss';
      close.addEventListener('click', dismiss);
      toast.append(close);
    } else {
      setTimeout(dismiss, 4000);
    }
    document.body.appendChild(toast);

    // Trigger animation
    requestAnimationFrame(() => {
      toast.classList.add('show');
    });
  }

  // ── Loading State ───────────────────────────

  function setLoading(btn, loading) {
    if (loading) {
      btn.classList.add('loading');
      btn.disabled = true;
    } else {
      btn.classList.remove('loading');
      btn.disabled = false;
    }
  }

  // ── Boot ────────────────────────────────────
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
