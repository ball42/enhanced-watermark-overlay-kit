/* EWOK template designer: edits a wallrender template (schema v1) and
   previews it through /api/template/preview. No framework; the template
   object is the single source of truth and the form is redrawn from it. */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  // Preset sample devices come from the server (config.SAMPLE_DEVICES).
  const PRESETS = JSON.parse(document.getElementById('sampleDevices').textContent);
  const SAMPLE = PRESETS[0].values;
  // Device profiles come from wallrender (device_profiles.json).
  const DEVICES = JSON.parse(document.getElementById('deviceProfiles').textContent);

  const NEW_LAYERS = {
    text: () => ({ type: 'text', text: '{{device_name}}', box: { x: 0.1, y: 0.6, w: 0.8, h: 0.05 },
      size: 0.028, color: '#FFFFFF', align: 'center' }),
    qr: () => ({ type: 'qr', data: 'jamf-device:{{jss_id}}', box: { x: 0.35, y: 0.66, w: 0.3, h: 0.14 } }),
    image: () => ({ type: 'image', asset: '', box: { x: 0.35, y: 0.3, w: 0.3, h: 0.14 } }),
    panel: () => ({ type: 'panel', box: { x: 0.05, y: 0.45, w: 0.9, h: 0.2 },
      color: '#0B2545', opacity: 0.6, radius: 0.12 }),
  };
  // What the renderer assumes when a property is absent.
  const PROP_DEFAULTS = { overflow: 'shrink', align: 'center', opacity: 1, radius: 0, weight: 'regular' };
  const PANEL_MARGIN = 0.015; // of the canvas, around the layer a new panel sits behind

  // The template a first visit and "New template" start from.
  function newTemplate() {
    return {
      schema_version: 1,
      name: 'Untitled template',
      canvas: { width: 1290, height: 2796 },
      background: { color: '#0B2545' },
      layers: [NEW_LAYERS.text(), NEW_LAYERS.qr()],
    };
  }

  const state = {
    template: newTemplate(),
    selected: 0,
    assets: [],
    assetsKnown: false, // the library loaded, so a missing asset can be named
    values: SAMPLE,
    stress: false,
    guide: { device: '', orientation: 'portrait', screen: 'lock' },
    previewRole: null, // null: use the sample device's own values
    roleLabels: {}, // variant key -> the role as typed, for display
    lastImage: null, // the preview shown (a JPEG over a photo background)
    lastRendered: null, // the template and values it shows, for the lossless download
    hidden: new Set(), // layer objects left out of the preview (editor only, never exported)
    contrastFixes: [], // the sample render's low-contrast text layers and the colour that passes
    preflight: null, // the last preview, for "Ready for JAWA?": { rendered, target, warnings, kinds }
    safeLines: { x: [], y: [] }, // safe-area and crop edges of the guide device, for snapping
  };

  // ── Preview ────────────────────────────────────────

  let previewTimer = null;
  let previewController = null;

  // ── Draft ──────────────────────────────────────────
  // The template is kept in this browser after every edit, so a reload or a
  // closed tab does not lose it. Leaving with edits not downloaded asks first.

  const DRAFT_KEY = 'ewok-template-draft';
  let dirty = false;

  function saveDraft() {
    try {
      // Role labels ride with the draft, not the template: wallrender has no field for them.
      localStorage.setItem(DRAFT_KEY, JSON.stringify({ template: state.template, roleLabels: state.roleLabels }));
    } catch (err) { /* storage full or blocked: the tab still works */ }
  }

  function readDraft() {
    try {
      let draft = JSON.parse(localStorage.getItem(DRAFT_KEY));
      if (draft && Array.isArray(draft.layers)) draft = { template: draft, roleLabels: {} }; // the old shape
      if (!draft || typeof draft !== 'object' || !draft.template || !Array.isArray(draft.template.layers)) return null;
      const labels = draft.roleLabels;
      return { template: draft.template, roleLabels: labels && typeof labels === 'object' ? labels : {} };
    } catch (err) {
      return null;
    }
  }

  function restoreDraft(draft) {
    try {
      loadTemplate(draft.template, draft.roleLabels);
      ioStatus('Restored your last draft.');
    } catch (err) {
      loadTemplate(newTemplate());
      ioStatus('Your last draft could not be opened, so this is a new template.');
    }
    dirty = false; // it is kept in this browser; nothing new to lose yet
    resetHistory();
  }

  function markEdited() {
    dirty = true;
    saveDraft();
    scheduleHistory();
  }

  // ── Undo and redo ──────────────────────────────────
  // Snapshots of the template, taken 300 ms after the last change, so one
  // drag or one burst of typing is one step.

  const HISTORY_LIMIT = 50;
  const history = [];
  const future = [];
  let shown = null; // the snapshot the form shows now
  let historyTimer = null;

  function snapshot() {
    return JSON.stringify(state.template);
  }

  function recordHistory() {
    clearTimeout(historyTimer);
    historyTimer = null;
    const now = snapshot();
    if (now === shown) return;
    if (shown !== null) {
      history.push(shown);
      if (history.length > HISTORY_LIMIT) history.shift();
    }
    future.length = 0;
    shown = now;
    drawHistoryButtons();
  }

  function scheduleHistory() {
    clearTimeout(historyTimer);
    historyTimer = setTimeout(recordHistory, 300);
  }

  // Start a fresh history from what the form shows (first load, draft).
  function resetHistory() {
    clearTimeout(historyTimer);
    historyTimer = null;
    history.length = 0;
    future.length = 0;
    shown = snapshot();
    drawHistoryButtons();
  }

  function stepHistory(from, to) {
    if (historyTimer) recordHistory(); // a change still waiting is a step of its own
    if (!from.length) return;
    to.push(shown);
    shown = from.pop();
    const selected = state.selected;
    loadTemplate(JSON.parse(shown), state.roleLabels); // labels are not in the snapshot; keep them
    clearTimeout(historyTimer); // loadTemplate's own change is this step
    historyTimer = null;
    state.selected = Math.min(Math.max(selected, 0), state.template.layers.length - 1);
    drawLayers();
    drawProperties();
    drawHistoryButtons();
  }

  const undo = () => stepHistory(history, future);
  const redo = () => stepHistory(future, history);

  function drawHistoryButtons() {
    $('#undoButton').disabled = !history.length;
    $('#redoButton').disabled = !future.length;
  }

  function bindHistory() {
    $('#undoButton').addEventListener('click', undo);
    $('#redoButton').addEventListener('click', redo);
    document.addEventListener('keydown', (e) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== 'z') return;
      // In a field, Cmd/Ctrl+Z is the browser's own undo of the typing.
      const el = e.target;
      if (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return;
      e.preventDefault();
      if (e.shiftKey) redo(); else undo();
    });
  }

  window.addEventListener('beforeunload', (e) => {
    if (!dirty) return;
    e.preventDefault();
    e.returnValue = '';
  });

  function schedulePreview() {
    markEdited();
    queuePreview();
  }

  // A new preview without marking the template edited (hiding a layer).
  function queuePreview() {
    drawMissing(); // an edit can add or drop a use of a missing asset
    $('.tpl-preview').classList.add('is-stale');
    markFleetStale();
    scheduleFleetAuto();
    clearTimeout(previewTimer);
    previewTimer = setTimeout(renderPreview, 300);
  }

  function exportable() {
    // Drop editor-only blanks: an image layer with no asset yet is skipped.
    const t = JSON.parse(JSON.stringify(state.template));
    t.layers = t.layers.filter((l) => l.type !== 'image' || l.asset);
    if (t.roles) {
      ['empty', 'default'].forEach((k) => {
        if (t.roles[k] && !Object.keys(t.roles[k]).length) delete t.roles[k];
      });
    }
    return t;
  }

  // A response body as JSON. A body that is not JSON (an HTML error page,
  // say) becomes an error object, so a handler can always show a message.
  async function readJson(resp) {
    try {
      return await resp.json();
    } catch (err) {
      return { error: `EWOK answered ${resp.status}` };
    }
  }

  function previewable() {
    // Like exportable(), but an image layer with no asset yet becomes an
    // invisible panel instead of being dropped, so wallrender's layer
    // numbers in warnings match this page's layer list.
    // A hidden layer becomes an invisible panel the same way.
    // An asset missing from the library is left out the same way, so the
    // rest of the template still renders: its image layers become invisible
    // panels, a background image falls back to a color, and a role's
    // background to the template's.
    const t = exportable();
    t.layers = state.template.layers.map((l) => ((l.type === 'image' && (!l.asset || isMissing(l.asset)))
      || state.hidden.has(l)
      ? { type: 'panel', box: { ...l.box }, opacity: 0 }
      : JSON.parse(JSON.stringify(l))));
    if (t.background && isMissing(t.background.asset)) {
      t.background = { color: t.background.color || '#000000' };
      if (!t.canvas) t.canvas = { width: 1290, height: 2796 };
    }
    const roles = t.roles || {};
    [...Object.values(roles.variants || {}), roles.empty, roles.default].forEach((v) => {
      if (v && v.background && isMissing(v.background.asset)) delete v.background;
    });
    return t;
  }

  // wallrender's words for an asset it could not load.
  const goneAsset = (problems) => problems.map((p) => /^asset '([^']+)' not found$/.exec(p))
    .filter(Boolean).map((m) => m[1]);
  let recheckedLibrary = false;

  async function renderPreview() {
    if (previewController) previewController.abort();
    previewController = new AbortController();
    setStatus('Rendering…');
    const sent = { template: previewable(), values: previewValues() };
    try {
      const resp = await fetch('/api/template/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...sent, stress: state.stress, devices: pickedDevices(), screen: state.guide.screen,
        }),
        signal: previewController.signal,
      });
      const body = await readJson(resp);
      // An asset the library listed has gone since (deleted in another tab,
      // or its file removed): reload the library once, so it is named as
      // missing and left out, and render again.
      const gone = resp.status === 422 ? goneAsset(body.problems || []) : [];
      if (gone.length && !recheckedLibrary && gone.some((id) => !isMissing(id))) {
        recheckedLibrary = true;
        await loadAssets();
        queuePreview();
        return;
      }
      if (resp.ok) recheckedLibrary = false;
      if (!resp.ok) {
        $('#downloadPreview').disabled = true; // the image shown is out of date
        state.contrastFixes = [];
        state.preflight = { rendered: false };
        showWarnings(body.problems || [body.error || 'The preview failed.'], null, null, true);
        setWarningCount(1, 'Not rendered', true);
        drawPreflight();
        setStatus(resp.status === 400 ? 'Not rendered: the template has problems (listed below).'
          : 'Not rendered: an asset or value could not be used (listed below).');
        announcePreview(resp.status === 400 ? 'Preview not rendered: the template has problems.'
          : 'Preview not rendered: an asset or value could not be used.');
        return;
      }
      const render = body.renders[0];
      const img = $('#previewImage');
      img.src = render.image;
      img.alt = render.description || 'Rendered wallpaper preview';
      img.hidden = false;
      $('.tpl-preview').classList.remove('is-stale');
      state.contrastFixes = render.contrast || [];
      state.preflight = { rendered: true, target: body.target, warnings: render.warnings, kinds: render.kinds || [] };
      showWarnings(render.warnings);
      showStress(body.renders.slice(1));
      state.lastImage = render.image;
      state.lastRendered = sent;
      $('#downloadPreview').disabled = false;
      img.onload = () => {
        drawSafeAreas();
        drawDeviceGrid();
      };
      showWarnings(render.device_warnings, $('#deviceWarnings'),
        pickedDevices().length ? 'Fits every selected device.' : 'No devices selected.');
      setWarningCount(render.warnings.length);
      const nd = render.device_warnings.length;
      $('#tabDevices').textContent = nd ? `Devices and safe areas (${nd})` : 'Devices and safe areas';
      const size = state.template.canvas ? `${state.template.canvas.width}×${state.template.canvas.height} ` : '';
      setStatus(`Rendered ${size}with ${previewSubject()}.`);
      const n = render.warnings.length;
      announcePreview(n ? `Preview: ${n} warning${n > 1 ? 's' : ''}.` : 'Preview: no warnings.');
      drawPreflight();
    } catch (err) {
      if (err.name !== 'AbortError') {
        $('#downloadPreview').disabled = true;
        setStatus('Not rendered: could not reach EWOK.');
        announcePreview('Preview not rendered: could not reach EWOK.');
        state.preflight = { rendered: false, offline: true };
        drawPreflight();
      }
    }
  }

  // What the preview shows: the picked sample device and role, in words.
  function previewSubject() {
    const preset = pickedSample($('#samplePreset').value);
    let text = preset ? `${preset.name} (${preset.values.device_name || 'no device name'})` : 'custom values';
    if (state.template.roles && state.previewRole !== null) {
      text += state.previewRole === '' ? ', no role set'
        : `, as ${$('#previewRole').selectedOptions[0].textContent}`;
    }
    return text;
  }

  function setStatus(text) {
    $('#previewStatus').textContent = text;
  }

  // A message about something the user just did: shown and spoken.
  function sayStatus(text) {
    setStatus(text);
    announcePreview(text);
  }

  // The preview re-renders 300 ms after each keystroke. Only a change of
  // outcome (rendered or not, how many warnings) is spoken, so a screen
  // reader does not talk over the typing; the visible status, badge and
  // lists update silently.
  function announcePreview(text) {
    const live = $('#previewAnnounce');
    if (live.textContent !== text) live.textContent = text;
  }

  // "2 warnings" beside the Preview heading, with an icon; never color alone.
  // A blocked render ("Not rendered") gets the ✕ icon and the danger badge.
  function setWarningCount(n, text, blocked = false) {
    const icon = document.createElement('i');
    icon.className = blocked ? 'fas fa-circle-xmark'
      : n ? 'fas fa-triangle-exclamation' : 'fas fa-circle-check';
    icon.setAttribute('aria-hidden', 'true');
    const el = $('#warningCount');
    el.classList.toggle('warn', n > 0 && !blocked);
    el.classList.toggle('rb-badge--warn', n > 0 && !blocked);
    el.classList.toggle('rb-badge--danger', blocked);
    el.classList.toggle('rb-badge--ok', n === 0);
    el.replaceChildren(icon, ` ${text || (n ? `${n} warning${n > 1 ? 's' : ''}` : 'No warnings')}`);
    $('#tabWarnings').textContent = n ? `Warnings (${n})` : 'Warnings';
  }

  const STRESS_CAPTIONS = { long: 'Every value long', empty: 'Every value empty' };

  function stressCaption(label) {
    if (STRESS_CAPTIONS[label]) return STRESS_CAPTIONS[label];
    // "role <key>": a role variant with the sample device's values.
    const key = label.startsWith('role ') ? label.slice(5) : null;
    return key === null ? label : `Role: ${state.roleLabels[key] || key}`;
  }

  function showStress(renders) {
    const box = $('#stressRenders');
    box.hidden = !renders.length;
    box.replaceChildren();
    if (!renders.length) contrastSay($('#stressSay')); // stress off: its last fix message goes too
    renders.forEach((r) => {
      const fig = document.createElement('figure');
      const cap = document.createElement('figcaption');
      cap.textContent = stressCaption(r.label);
      const img = document.createElement('img');
      img.src = r.image;
      img.alt = STRESS_CAPTIONS[r.label] ? `Preview with ${STRESS_CAPTIONS[r.label].toLowerCase()}`
        : `Preview as ${stressCaption(r.label)}`;
      if (r.description) img.alt += `. ${r.description}`;
      const ul = document.createElement('ul');
      ul.className = 'tpl-warnings';
      fig.append(cap, img, ul);
      box.append(fig);
      // A low-contrast warning here carries the fix worked out against this
      // render's background (a role's own colour or photo), with its values.
      showWarnings(r.warnings, ul, null, false,
        { fixes: r.contrast || [], values: () => r.values || {}, say: $('#stressSay'), where: stressCaption(r.label) });
    });
  }

  // blocked: the list says why the preview could not render at all, so each
  // item reads "✕ Not rendered:" on a danger alert instead of "⚠ Warning:".
  // fix: where a low-contrast warning's fix buttons come from. The main list
  // gets the sample render's; a stress render passes its own.
  function showWarnings(list, target, okText, blocked = false, fix = null) {
    const ul = target || $('#warningList');
    ul.replaceChildren();
    if (!list.length) {
      const li = document.createElement('li');
      li.className = 'rb-alert rb-alert--ok ok';
      li.textContent = okText || 'No warnings.';
      ul.append(li);
      return;
    }
    list.forEach((w) => {
      const li = document.createElement('li');
      li.className = blocked ? 'rb-alert is-blocked' : 'rb-alert rb-alert--warn';
      // wallrender counts layers from 0; this page numbers them from 1.
      // Each "layer N" becomes a button that selects that layer's box.
      let at = 0;
      w.replace(/\blayer (\d+)/g, (m, n, offset) => {
        li.append(w.slice(at, offset));
        const i = Number(n);
        const layer = state.template.layers[i];
        li.append(layer ? warnLayerButton(i, layer) : `layer ${i + 1}`);
        at = offset + m.length;
        return m;
      });
      li.append(w.slice(at));
      const fixFrom = fix || (!target && !blocked ? sampleFix() : null);
      if (fixFrom) li.append(...contrastFixButtons(w, fixFrom));
      ul.append(li);
    });
  }

  // ── Contrast: a low-contrast warning carries its fix ──
  // "Use white text" (or dark, whichever passes; the preview worked it out)
  // and "Add a backdrop" (EWOK works out the panel). Either is one undoable
  // step, and says the ratio before and after.

  const ratioText = (r) => `${r.toFixed(1)}:1`;

  // The sample render's fixes, for the main warning list.
  const sampleFix = () => ({ fixes: state.contrastFixes, values: previewValues, say: $('#contrastSay') });

  function contrastSay(say, ...parts) {
    say.replaceChildren(...parts);
    say.hidden = !parts.length;
  }

  function fixButton(iconName, text, run) {
    const b = el('button', 'rb-btn rb-btn--outline rb-btn--sm ewok-btn--neutral');
    b.type = 'button';
    b.append(icon(iconName), ` ${text}`);
    b.addEventListener('click', () => run(b));
    return b;
  }

  function contrastFixButtons(warning, from) {
    const m = /^layer (\d+): low contrast/.exec(warning);
    if (!m) return [];
    const i = Number(m[1]);
    const fix = from.fixes.find((f) => f.index === i);
    const layer = state.template.layers[i];
    if (!fix || !layer || layer.type !== 'text') return [];
    const box = el('span', 'tpl-warn-fixes');
    if (fix.text) box.append(fixButton('fa-palette', `Use ${fix.text.name} text`, () => useTextColor(i, fix, from)));
    box.append(fixButton('fa-square', 'Add a backdrop', (b) => addBackdrop(i, b, from)));
    return [box];
  }

  function applyContrastFix(say, change, from, to, what) {
    recordHistory(); // an edit still waiting is a step of its own
    change();
    drawLayers();
    drawProperties();
    schedulePreview();
    recordHistory(); // the fix is one step, so Undo takes it back
    const undoFix = el('button', 'rb-btn rb-btn--ghost rb-btn--sm', 'Undo');
    undoFix.type = 'button';
    undoFix.addEventListener('click', () => {
      undo();
      contrastSay(say, `Undone: the contrast is back to ${ratioText(from)}.`);
    });
    contrastSay(say, el('strong', '', `✓ Contrast ${ratioText(from)} → ${ratioText(to)}.`), ` ${what}. `, undoFix);
  }

  // "… on Role: Lobby": which render a stress fix was worked out against.
  const fixWhere = (from) => (from.where ? ` (on ${from.where})` : '');

  function useTextColor(i, fix, from) {
    const layer = state.template.layers[i];
    if (!layer) return;
    applyContrastFix(from.say, () => { layer.color = fix.text.color; }, fix.ratio, fix.text.ratio,
      `Layer ${i + 1} is now ${fix.text.name} text${fixWhere(from)}`);
  }

  async function addBackdrop(i, button, from) {
    const { say } = from;
    button.disabled = true;
    contrastSay(say, 'Working out the backdrop…');
    let body;
    try {
      const resp = await fetch('/api/template/backdrop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ template: previewable(), values: from.values(), index: i }),
      });
      body = await readJson(resp);
      if (!resp.ok) {
        contrastSay(say, `Not changed: ${(body.problems || [body.error || 'EWOK could not work out a backdrop.']).join('; ')}`);
        return;
      }
    } catch (err) {
      contrastSay(say, 'Not changed: could not reach EWOK.');
      return;
    } finally {
      button.disabled = false;
    }
    if (!body.panel) {
      contrastSay(say, body.error ? `Not changed: ${body.error}` : `Layer ${i + 1} already reaches ${ratioText(body.to)}.`);
      return;
    }
    const shade = body.panel.color === '#000000' ? 'dark' : 'light';
    applyContrastFix(say, () => {
      state.template.layers.splice(i, 0, body.panel);
      if (state.selected >= i) state.selected += 1;
    }, body.from, body.to, `Added a ${shade} backdrop at ${Math.round(body.panel.opacity * 100)}% opacity as layer ${i + 1}, `
      + `just behind the text (now layer ${i + 2})${fixWhere(from)}`);
  }

  function warnLayerButton(i, layer) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tpl-warn-layer';
    b.textContent = `Layer ${i + 1} (${describe(layer)})`;
    b.addEventListener('click', () => focusLayer(i));
    return b;
  }

  // Select a layer and give its box on the preview keyboard focus, so the
  // arrow keys move it straight away.
  function focusLayer(i) {
    if (!state.template.layers[i]) return;
    select(i);
    const frame = $(`#overlay .tpl-boxframe[data-index="${i}"]`);
    $('#stage').scrollIntoView({ block: 'nearest' });
    if (frame) frame.focus({ preventScroll: true });
  }

  // ── Canvas and background ──────────────────────────

  function bindCanvas() {
    $('#tplName').addEventListener('input', (e) => {
      state.template.name = e.target.value;
      markEdited(); // the name is not drawn, so there is no preview to schedule
    });
    $('#canvasPreset').addEventListener('change', (e) => {
      const custom = e.target.value === 'custom';
      $('#customSize').hidden = !custom;
      if (custom) {
        // A template without a canvas takes its size from its background image.
        $('#canvasWidth').value = (state.template.canvas || {}).width || '';
        $('#canvasHeight').value = (state.template.canvas || {}).height || '';
        return;
      }
      const [w, h] = e.target.value.split('x').map(Number);
      state.template.canvas = { width: w, height: h };
      applyCanvasDevices();
      schedulePreview();
    });
    ['#canvasWidth', '#canvasHeight'].forEach((sel) => {
      $(sel).addEventListener('input', () => {
        const w = parseInt($('#canvasWidth').value, 10);
        const h = parseInt($('#canvasHeight').value, 10);
        if (w > 0 && h > 0) {
          state.template.canvas = { width: w, height: h };
          schedulePreview();
        }
      });
    });
    $$('input[name="bgKind"]').forEach((radio) => {
      radio.addEventListener('change', () => {
        const kind = $('input[name="bgKind"]:checked').value;
        $('#bgColorRow').hidden = kind !== 'color';
        $('#bgAssetRow').hidden = kind !== 'asset';
        state.template.background = kind === 'color'
          ? { color: $('#bgColor').value.toUpperCase() }
          : { asset: $('#bgAsset').value };
        if (kind === 'asset' && !$('#bgAsset').value) return;
        schedulePreview();
      });
    });
    $('#bgColor').addEventListener('input', (e) => {
      state.template.background = { color: e.target.value.toUpperCase() };
      schedulePreview();
    });
    $('#bgAsset').addEventListener('change', (e) => {
      state.template.background = { asset: e.target.value };
      schedulePreview();
    });
  }

  // ── Assets ─────────────────────────────────────────

  async function loadAssets() {
    const resp = await fetch('/api/template/assets');
    const body = await readJson(resp);
    state.assets = body.assets || [];
    // Only a library that really loaded can say an asset is missing.
    state.assetsKnown = resp.ok && Array.isArray(body.assets);
    drawAssets();
  }

  // An asset id the template names that is not in the library (a new
  // machine, a wiped folder, a delete in another tab).
  function isMissing(id) {
    return Boolean(id) && state.assetsKnown && !state.assets.some((a) => a.id === id);
  }

  // Every asset id the open template uses, in the order assetUses() reads them.
  function usedAssetIds() {
    const t = state.template;
    const roles = t.roles || {};
    const ids = [
      t.background && t.background.asset,
      ...t.layers.map((l) => l.type === 'image' && l.asset),
      ...Object.values(roles.variants || {}).map((v) => v.background && v.background.asset),
      ...['empty', 'default'].map((k) => ((roles[k] || {}).background || {}).asset),
    ];
    return [...new Set(ids.filter((id) => typeof id === 'string' && id))];
  }

  const missingAssetIds = () => usedAssetIds().filter(isMissing);

  // Fill an asset select with the library, plus "<id> (missing)" when the
  // template names an asset the library no longer has, so it never shows blank.
  function setAssetSelect(select, id) {
    select.replaceChildren(new Option('Choose an asset…', ''));
    state.assets.forEach((a) => select.append(new Option(a.id, a.id)));
    if (id && !state.assets.some((a) => a.id === id)) {
      select.append(new Option(isMissing(id) ? `${id} (missing)` : id, id));
    }
    select.value = id || '';
  }

  // In the template bar: which assets are missing, where each is used, and
  // a way back for each (upload it again, or take it out of the template).
  function drawMissing() {
    drawPreflight();
    const ids = missingAssetIds();
    const box = $('#missingAssets');
    box.hidden = !ids.length;
    const list = $('#missingAssetList');
    list.replaceChildren();
    if (!ids.length) return;
    $('#missingAssetsText').textContent = `${ids.length === 1 ? '1 asset is' : `${ids.length} assets are`} missing: `
      + `${ids.join(', ')}. The preview leaves ${ids.length === 1 ? 'it' : 'them'} out, and export needs `
      + `${ids.length === 1 ? 'it' : 'them'} back or removed.`;
    ids.forEach((id) => {
      const li = document.createElement('li');
      const what = document.createElement('span');
      what.className = 'tpl-missing-what';
      const name = document.createElement('strong');
      name.textContent = `${id}:`;
      what.append(name, ` used by ${inWords(assetUses(id))}`);
      const upload = document.createElement('label');
      upload.className = 'rb-btn rb-btn--outline rb-btn--sm ewok-btn--neutral tpl-file-btn';
      const icon = document.createElement('i');
      icon.className = 'fas fa-upload';
      icon.setAttribute('aria-hidden', 'true');
      const input = document.createElement('input');
      input.type = 'file';
      input.accept = 'image/png,image/jpeg';
      input.setAttribute('aria-label', `Upload ${id}`);
      input.addEventListener('change', () => {
        const file = input.files[0];
        input.value = '';
        if (file) uploadMissing(id, file);
      });
      upload.append(icon, ` Upload ${id}`, input);
      const remove = iconButton('Remove from template', `Remove ${id} from the template`, false,
        () => removeAssetFromTemplate(id));
      li.append(what, upload, remove);
      list.append(li);
    });
  }

  // Upload a file as the missing asset's own id, whatever the file is called.
  async function uploadMissing(id, file) {
    const form = new FormData();
    form.append('id', id);
    form.append('file', file);
    try {
      const resp = await fetch('/api/template/assets', { method: 'POST', body: form });
      const body = await readJson(resp);
      if (!resp.ok) {
        ioStatus(`Not uploaded: ${body.error}`);
        return;
      }
      await loadAssets();
      ioStatus(`Uploaded ${id}. The preview shows it again.`);
      queuePreview(); // the template itself did not change
    } catch (err) {
      ioStatus(`Not uploaded: could not reach EWOK.`);
    }
  }

  // Take an asset out of the template: its image layers go, and each
  // background that used it falls back (the template's to a color, a role's
  // to the template's). Undo puts it all back.
  function removeAssetFromTemplate(id) {
    const uses = assetUses(id);
    const t = state.template;
    t.layers = t.layers.filter((l) => !(l.type === 'image' && l.asset === id));
    if (t.background && t.background.asset === id) {
      t.background = { color: t.background.color || '#0B2545' };
      if (!t.canvas) t.canvas = { width: 1290, height: 2796 }; // a color background needs a size
    }
    const roles = t.roles || {};
    [...Object.values(roles.variants || {}), roles.empty, roles.default].forEach((v) => {
      if (v && v.background && v.background.asset === id) delete v.background;
    });
    loadTemplate(t, state.roleLabels);
    ioStatus(`Removed ${id} from the template (${inWords(uses)}). Undo puts it back.`);
  }

  function drawAssets() {
    const ul = $('#assetList');
    ul.replaceChildren();
    if (!state.assets.length) {
      const li = document.createElement('li');
      li.textContent = 'No assets yet.';
      ul.append(li);
    }
    // A copy of the whole library, to keep somewhere other than this Mac.
    $('#downloadLibrary').hidden = !state.assets.length;
    state.assets.forEach((a) => {
      const li = document.createElement('li');
      const img = document.createElement('img');
      img.src = `/api/template/assets/${a.id}/thumb`; // small; the original only renders
      img.alt = '';
      const name = document.createElement('span');
      name.className = 'asset-name';
      name.textContent = `${a.id} (${a.width}×${a.height})`;
      const del = iconButton('Delete', `Delete asset ${a.id}`, false, () => deleteAsset(a.id), 'delete');
      li.append(img, name, del);
      ul.append(li);
    });
    // The template's own background is drawn from the template, not the
    // select, so a missing id survives a library reload.
    const bg = state.template.background || {};
    setAssetSelect($('#bgAsset'), bg.asset || $('#bgAsset').value);
    drawLayers();
    drawProperties();
    if (state.template.roles) drawVariants();
    drawMissing();
  }

  // Where the open template uses an asset, in words: the same places as
  // asset_ids() in views/template_api.py.
  function assetUses(id) {
    const t = state.template;
    const uses = [];
    if (t.background && t.background.asset === id) uses.push('the background');
    t.layers.forEach((l, i) => {
      if (l.type === 'image' && l.asset === id) uses.push(`layer ${i + 1}`);
    });
    const roles = t.roles || {};
    Object.entries(roles.variants || {}).forEach(([key, v]) => {
      if (v.background && v.background.asset === id) uses.push(`the ${state.roleLabels[key] || key} role background`);
    });
    [['empty', 'No role set'], ['default', 'Any other role']].forEach(([k, card]) => {
      const bg = (roles[k] || {}).background;
      if (bg && bg.asset === id) uses.push(`the background for "${card}"`);
    });
    return uses;
  }

  const inWords = (items) => (items.length < 2 ? items.join('')
    : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`);

  // Asset results have their own line in the Assets section: the preview
  // status line is rewritten by the render that follows.
  // The asset message line; an optional action (Undo) follows the words.
  function assetStatus(text, action) {
    statusLine($('#assetStatus'), text, action);
  }

  function statusLine(line, text, action) {
    line.textContent = text;
    if (!action) return;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'rb-btn rb-btn--ghost rb-btn--sm tpl-status-action';
    b.textContent = action.text;
    b.setAttribute('aria-label', action.label);
    b.addEventListener('click', action.run, { once: true });
    line.append(' ', b);
  }

  // A deleted asset waits a day in EWOK's trash, so Delete can be undone.
  async function undoDelete(id) {
    try {
      const resp = await fetch(`/api/template/assets/${id}/restore?from=deleted`, { method: 'POST' });
      if (!resp.ok) {
        assetStatus((await readJson(resp)).error || `Not restored: EWOK answered ${resp.status}.`);
        return;
      }
      assetStatus(`Restored ${id}.`);
      await loadAssets();
      schedulePreview();
    } catch (err) {
      assetStatus('Not restored: could not reach EWOK.');
    }
  }

  async function deleteAsset(id) {
    const uses = assetUses(id);
    if (uses.length && !confirm(`${id} is used by ${inWords(uses)}. Delete it anyway?`)) return;
    try {
      const resp = await fetch(`/api/template/assets/${id}`, { method: 'DELETE' });
      if (resp.status === 404) {
        // Already gone, from another tab say: show the library as it is.
        assetStatus(`Asset ${id} was already deleted.`);
        await loadAssets();
        schedulePreview();
        return;
      }
      if (!resp.ok) {
        assetStatus(`Not deleted: ${(await readJson(resp)).error}`);
        return;
      }
      assetStatus(`Deleted ${id}.`, {
        text: 'Undo', label: `Undo deleting ${id}`, run: () => undoDelete(id),
      });
      await loadAssets();
      schedulePreview();
    } catch (err) {
      assetStatus('Not deleted: could not reach EWOK.');
    }
  }

  // Letters that Unicode does not split into a base letter and a mark.
  const ID_FOLD = { 'ß': 'ss', 'æ': 'ae', 'œ': 'oe', 'ø': 'o', 'đ': 'd', 'ð': 'd', 'ł': 'l', 'þ': 'th', 'ı': 'i' };

  // The asset id the server derives from a file name: the same rule as
  // _id_from_filename() in views/template_api.py. Accents fold to their
  // base letter (Ñandú.png is nandu). Empty when nothing usable is left:
  // the server then gives the next free asset-N, which is never a replace.
  function assetIdFromName(name) {
    const stem = name.replace(/^.*[\\/]/, '').replace(/\.[^.]*$/, '').toLowerCase()
      .replace(/[ßæœøđðłþı]/g, (c) => ID_FOLD[c])
      .normalize('NFKD').replace(/\p{M}/gu, '');
    return stem.replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 64).replace(/-+$/, '');
  }

  // Uploading a file whose id is already in the library replaces that
  // asset for every template on this computer, so ask first.
  function confirmReplace(id) {
    if (!state.assets.some((a) => a.id === id)) return true;
    const uses = assetUses(id);
    const where = uses.length ? ` and is used by ${inWords(uses)}` : '';
    return confirm(`${id} is already in the library${where}. Replace it?`);
  }

  function bindAssets() {
    $('#assetFile').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      e.target.value = '';
      const id = assetIdFromName(file.name);
      if (id && !confirmReplace(id)) {
        assetStatus(`Not uploaded: kept the existing asset ${id}.`);
        return;
      }
      const replacing = Boolean(id) && state.assets.some((a) => a.id === id);
      const form = new FormData();
      form.append('file', file);
      try {
        const resp = await fetch('/api/template/assets', { method: 'POST', body: form });
        const body = await readJson(resp);
        if (!resp.ok) {
          assetStatus(`Upload failed: ${body.error}`);
          return;
        }
        assetStatus(replacing ? `Replaced asset ${body.id}.` : `Uploaded asset ${body.id}.`);
        await loadAssets();
        if (replacing) schedulePreview();
      } catch (err) {
        assetStatus('Upload failed: could not reach EWOK.');
      }
    });
  }

  // ── Layers ─────────────────────────────────────────

  function describe(layer) {
    if (layer.type === 'text') return `Text: ${layer.text || '(empty)'}`;
    if (layer.type === 'qr') return `QR: ${layer.data || '(empty)'}`;
    if (layer.type === 'panel') return `Panel: ${Math.round((layer.opacity ?? 1) * 100)}% ${layer.color || '#000000'}`;
    if (!layer.asset) return 'Image: (choose an asset)';
    return `Image: ${layer.asset}${isMissing(layer.asset) ? ' (missing)' : ''}`;
  }

  // The selected layer's properties sit right under it in the list. When
  // only the names changed (typing in a field), the rows are updated in
  // place, so the field being typed in keeps its focus.
  function drawLayers() {
    const ol = $('#layerList');
    const props = $('#propsSection');
    const rows = Array.from(ol.children);
    const layers = state.template.layers;
    if (rows.length === layers.length && props.parentElement === rows[state.selected]) {
      rows.forEach((li, i) => drawLayerRow(li, layers[i], i));
      drawOverlay();
      drawHiddenNote();
      return;
    }
    $('#propsHome').append(props); // out of the rows before they are replaced
    ol.replaceChildren();
    state.template.layers.forEach((layer, i) => {
      const li = document.createElement('li');
      li.classList.toggle('selected', i === state.selected);
      const pick = document.createElement('button');
      pick.type = 'button';
      pick.className = 'layer-select';
      pick.textContent = `${i + 1}. ${describe(layer)}`;
      pick.setAttribute('aria-pressed', String(i === state.selected));
      pick.addEventListener('click', () => select(i));
      const hide = iconButton('Hide', `Hide layer ${i + 1}`, false, () => toggleHidden(i));
      hide.classList.add('layer-hide');
      li.append(pick, hide,
        iconButton('Up', `Move layer ${i + 1} up`, i === 0, () => move(i, -1), 'icon'),
        iconButton('Down', `Move layer ${i + 1} down`, i === state.template.layers.length - 1, () => move(i, 1), 'icon'),
        iconButton('Copy', `Copy layer ${i + 1}`, false, () => copy(i)),
        iconButton('Delete', `Delete layer ${i + 1}`, false, () => remove(i), 'delete'));
      drawLayerRow(li, layer, i);
      ol.append(li);
    });
    if (ol.children[state.selected]) ol.children[state.selected].append(props);
    drawOverlay();
    drawHiddenNote();
  }

  // A row's text and Hide toggle. "(hidden)" carries the state in words; the
  // dimming only adds weight.
  function drawLayerRow(li, layer, i) {
    const hidden = state.hidden.has(layer);
    li.classList.toggle('is-hidden', hidden);
    li.querySelector('.layer-select').textContent = `${i + 1}. ${describe(layer)}${hidden ? ' (hidden)' : ''}`;
    const toggle = li.querySelector('.layer-hide');
    toggle.textContent = hidden ? 'Show' : 'Hide';
    toggle.setAttribute('aria-pressed', String(hidden));
  }

  function toggleHidden(i) {
    const layer = state.template.layers[i];
    if (state.hidden.has(layer)) state.hidden.delete(layer); else state.hidden.add(layer);
    drawLayers();
    queuePreview();
  }

  let hiddenNote = '';

  // Under the export buttons: hidden layers are still exported.
  function drawHiddenNote() {
    const n = state.template.layers.filter((l) => state.hidden.has(l)).length;
    const note = !n ? '' : n === 1 ? '1 layer is hidden in the preview; it is still exported.'
      : `${n} layers are hidden in the preview; they are still exported.`;
    const el = $('#ioStatus');
    if (note) el.textContent = note;
    else if (hiddenNote && el.textContent === hiddenNote) el.textContent = '';
    hiddenNote = note;
  }

  // Roster button weights for row tools: ghost by default; Up and Down are
  // icon-only ghosts (the aria-label names them); Delete is an error outline
  // with a trash icon and the word, never hue alone.
  const ROW_BUTTONS = {
    ghost: 'rb-btn rb-btn--ghost rb-btn--sm',
    icon: 'rb-btn rb-btn--ghost rb-btn--sm ewok-btn--icon',
    delete: 'rb-btn rb-btn--outline rb-btn--sm ewok-btn--danger',
  };
  const ROW_ICONS = { Up: 'fa-arrow-up', Down: 'fa-arrow-down', Delete: 'fa-trash' };

  function iconButton(text, label, disabled, onClick, kind = 'ghost') {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `${ROW_BUTTONS[kind]} tpl-icon-btn`;
    if (ROW_ICONS[text]) {
      const icon = document.createElement('i');
      icon.className = `fas ${ROW_ICONS[text]}`;
      icon.setAttribute('aria-hidden', 'true');
      b.append(icon);
    }
    if (kind !== 'icon') b.append(text);
    b.setAttribute('aria-label', label);
    b.disabled = disabled;
    b.addEventListener('click', onClick);
    return b;
  }

  function select(i) {
    state.selected = i;
    $('#propsHome').append($('#propsSection'));
    drawLayers();
    drawProperties();
  }

  function move(i, delta) {
    const layers = state.template.layers;
    const [layer] = layers.splice(i, 1);
    layers.splice(i + delta, 0, layer);
    state.selected = i + delta;
    drawLayers();
    drawProperties();
    schedulePreview();
    // The same button in the layer's new row, or its other arrow when this
    // one is now disabled (moved to the top or bottom).
    const dir = delta < 0 ? 'up' : 'down';
    const other = delta < 0 ? 'down' : 'up';
    focusRow(i + delta, `[aria-label$=" ${dir}"]:not(:disabled)`, `[aria-label$=" ${other}"]:not(:disabled)`);
  }

  // Rebuilding the list drops focus to the page; put it back in a row so a
  // keyboard user keeps their place. Falls back to the row's select button,
  // then to Add text when no layers are left.
  function focusRow(i, ...selectors) {
    const li = $('#layerList').children[i];
    const target = li && [...selectors, '.layer-select'].map((sel) => li.querySelector(sel)).find(Boolean);
    (target || $('[data-add="text"]')).focus();
  }

  // A matching layer right after the original, placed just below it.
  function copy(i) {
    const layer = JSON.parse(JSON.stringify(state.template.layers[i]));
    const b = layer.box;
    layer.box = clampBox({ ...b, y: b.y + b.h + 0.02 });
    state.template.layers.splice(i + 1, 0, layer);
    select(i + 1);
    schedulePreview();
    focusRow(i + 1);
  }

  function remove(i) {
    state.template.layers.splice(i, 1);
    state.selected = Math.min(state.selected, state.template.layers.length - 1);
    drawLayers();
    drawProperties();
    schedulePreview();
    // The layer that took its place, or the new last one.
    focusRow(Math.min(i, state.template.layers.length - 1));
  }

  function bindLayerButtons() {
    $$('[data-add]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const layer = NEW_LAYERS[btn.dataset.add]();
        const under = current();
        if (layer.type === 'panel' && under) {
          // Behind the selected layer, a margin larger than it.
          const b = under.box;
          const x = Math.max(0, b.x - PANEL_MARGIN);
          const y = Math.max(0, b.y - PANEL_MARGIN);
          layer.box = { x: round(x), y: round(y),
            w: round(Math.min(1, b.x + b.w + PANEL_MARGIN) - x),
            h: round(Math.min(1, b.y + b.h + PANEL_MARGIN) - y) };
          state.template.layers.splice(state.selected, 0, layer);
          select(state.selected);
        } else {
          state.template.layers.push(layer);
          select(state.template.layers.length - 1);
        }
        schedulePreview();
      });
    });
  }

  // ── Properties of the selected layer ───────────────

  function current() {
    return state.template.layers[state.selected];
  }

  function drawProperties() {
    const layer = current();
    $('#propsSection').hidden = !layer;
    if (!layer) return;
    $('#propsTitle').textContent = `Layer ${state.selected + 1}: ${layer.type === 'qr' ? 'QR code' : layer.type}`;
    $$('#propsSection [data-kind]').forEach((el) => {
      el.hidden = el.dataset.kind !== layer.type;
    });
    $$('[data-box]').forEach((input) => {
      input.value = layer.box[input.dataset.box];
    });
    const panel = $(`#propsSection [data-kind="${layer.type}"]`);
    panel.querySelectorAll('[data-prop]').forEach((input) => {
      const value = layer[input.dataset.prop];
      if (input.classList.contains('asset-select')) setAssetSelect(input, value || '');
      else if (input.type === 'checkbox') input.checked = Boolean(value);
      else if (input.type === 'color') input.value = (value || defaultColor(input)).slice(0, 7);
      else input.value = value === undefined ? (PROP_DEFAULTS[input.dataset.prop] ?? '') : value;
    });
  }

  function defaultColor(input) {
    if (input.dataset.prop === 'background') return '#ffffff';
    return current().type === 'qr' || current().type === 'panel' ? '#000000' : '#ffffff';
  }

  function bindProperties() {
    $$('[data-box]').forEach((input) => {
      input.addEventListener('input', () => {
        const n = parseFloat(input.value);
        if (Number.isFinite(n)) {
          current().box[input.dataset.box] = n;
          drawOverlay();
          schedulePreview();
        }
      });
    });
    $$('#propsSection [data-prop]').forEach((input) => {
      const event = input.tagName === 'SELECT' || input.type === 'checkbox' ? 'change' : 'input';
      input.addEventListener(event, () => {
        const layer = current();
        const key = input.dataset.prop;
        if (input.type === 'checkbox') {
          if (input.checked) layer[key] = true; else delete layer[key];
        } else if (input.dataset.type === 'number') {
          const n = parseFloat(input.value);
          if (Number.isFinite(n)) layer[key] = n;
          else if (input.dataset.optional !== undefined) delete layer[key];
          else return;
        } else if (input.type === 'color') {
          layer[key] = input.value.toUpperCase();
        } else if (key === 'weight' && input.value === PROP_DEFAULTS.weight) {
          // Regular is the default: leave it out, so older wallrender renders it the same.
          delete layer[key];
        } else {
          layer[key] = input.value;
        }
        drawLayers();
        schedulePreview();
      });
    });
    $$('[data-insert]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = document.getElementById(btn.dataset.insert);
        const variable = `{{${btn.previousElementSibling.value}}}`;
        const at = target.selectionStart ?? target.value.length;
        target.value = target.value.slice(0, at) + variable + target.value.slice(target.selectionEnd ?? at);
        target.dispatchEvent(new Event('input'));
        target.focus();
        target.setSelectionRange(at + variable.length, at + variable.length);
      });
    });
  }

  // ── Boxes over the preview (drag, resize, keys) ────

  const MIN_SIDE = 0.01;
  const SNAP = 0.01; // snap when the center is within 1% of the canvas
  const round = (n) => Math.round(n * 10000) / 10000;

  function clampBox(box) {
    const w = Math.min(1, Math.max(MIN_SIDE, box.w));
    const h = Math.min(1, Math.max(MIN_SIDE, box.h));
    return {
      x: round(Math.min(1 - w, Math.max(0, box.x))),
      y: round(Math.min(1 - h, Math.max(0, box.y))),
      w: round(w),
      h: round(h),
    };
  }

  // Keyboard nudges snap to the center lines only.
  function snapBox(box) {
    const snapped = { ...box };
    const v = Math.abs(box.x + box.w / 2 - 0.5) < SNAP;
    const h = Math.abs(box.y + box.h / 2 - 0.5) < SNAP;
    if (v) snapped.x = round(0.5 - box.w / 2);
    if (h) snapped.y = round(0.5 - box.h / 2);
    showGuide('v', v && { at: 0.5, label: 'center' });
    showGuide('h', h && { at: 0.5, label: 'center' });
    return snapped;
  }

  // Dragging snaps an edge or the middle of the box to the canvas center
  // lines, the guide device's safe-area and crop edges, and the edges and
  // middles of the other shown layers, within SNAP_PX on screen (one screen
  // pixel is about five device pixels). Option (Alt) drags freely.
  const SNAP_PX = 6;

  function snapTargets(i) {
    const xs = [{ at: 0.5, label: 'center' }];
    const ys = [{ at: 0.5, label: 'center' }];
    xs.push(...state.safeLines.x);
    ys.push(...state.safeLines.y);
    state.template.layers.forEach((l, j) => {
      if (j === i || state.hidden.has(l)) return;
      const b = l.box;
      const label = `aligns with Layer ${j + 1}`;
      [b.x, b.x + b.w / 2, b.x + b.w].forEach((at) => xs.push({ at, label }));
      [b.y, b.y + b.h / 2, b.y + b.h].forEach((at) => ys.push({ at, label }));
    });
    return { xs, ys };
  }

  // The closest target to the box's start, middle or end, if one is near.
  function nearestSnap(start, size, targets, tolerance) {
    let best = null;
    [start, start + size / 2, start + size].forEach((pos) => targets.forEach((t) => {
      const d = Math.abs(pos - t.at);
      if (d <= tolerance && (!best || d < best.d - 1e-9)) best = { d, shift: t.at - pos, ...t };
    }));
    return best;
  }

  function snapDrag(box, stage, i) {
    const { xs, ys } = snapTargets(i);
    const sx = nearestSnap(box.x, box.w, xs, SNAP_PX / stage.width);
    const sy = nearestSnap(box.y, box.h, ys, SNAP_PX / stage.height);
    const snapped = { ...box };
    if (sx) snapped.x = round(box.x + sx.shift);
    if (sy) snapped.y = round(box.y + sy.shift);
    showGuide('v', sx);
    showGuide('h', sy);
    return snapped;
  }

  // A dashed line where the box snapped, labelled with what it lines up with.
  function showGuide(axis, snap) {
    const guide = $(`.tpl-guide-${axis}`);
    guide.hidden = !snap;
    if (!snap) return;
    guide.style[axis === 'v' ? 'left' : 'top'] = `${snap.at * 100}%`;
    guide.querySelector('span').textContent = snap.label;
    guide.classList.toggle('is-far', snap.at > 0.75); // keep the label inside the stage
  }

  function hideGuides() {
    showGuide('v', null);
    showGuide('h', null);
  }

  function placeFrame(frame, layer, i) {
    const b = layer.box;
    Object.assign(frame.style, {
      left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%`,
    });
    frame.classList.toggle('selected', i === state.selected);
    frame.classList.toggle('tag-inside', b.y < 0.02); // no room for the tag above the box
    frame.classList.toggle('is-hidden', state.hidden.has(layer));
    frame.querySelector('.tpl-boxlabel').textContent = state.hidden.has(layer) ? `${i + 1} hidden` : String(i + 1);
    frame.setAttribute('aria-label', `Layer ${i + 1} box (${layer.type}${state.hidden.has(layer) ? ', hidden' : ''}): `
      + `x ${b.x}, y ${b.y}, width ${b.w}, height ${b.h}${i === state.selected ? ', editing' : ''}`);
  }

  function drawOverlay() {
    const overlay = $('#overlay');
    const layers = state.template.layers;
    let frames = $$('#overlay .tpl-boxframe');
    // Rebuild only when the count changes, so a focused or dragged box keeps
    // its element (and focus or pointer capture) while it is updated.
    if (frames.length !== layers.length) {
      frames.forEach((f) => f.remove());
      frames = layers.map((_, i) => makeFrame(i));
      frames.forEach((f) => overlay.append(f));
    }
    frames.forEach((frame, i) => placeFrame(frame, layers[i], i));
  }

  function makeFrame(i) {
    const frame = document.createElement('div');
    frame.className = 'tpl-boxframe';
    frame.tabIndex = 0;
    frame.dataset.index = String(i);
    const label = document.createElement('span');
    label.className = 'tpl-boxlabel';
    const handle = document.createElement('div');
    handle.className = 'tpl-resize';
    handle.setAttribute('aria-hidden', 'true');
    frame.append(label, handle);
    frame.addEventListener('pointerdown', startDrag);
    frame.addEventListener('keydown', nudge);
    frame.addEventListener('focus', () => {
      const index = Number(frame.dataset.index);
      if (index !== state.selected) select(index);
    });
    return frame;
  }

  function commitBox(i, box) {
    state.template.layers[i].box = box;
    if (i === state.selected) {
      $$('[data-box]').forEach((input) => {
        input.value = box[input.dataset.box];
      });
    }
    drawOverlay();
    schedulePreview();
  }

  function startDrag(event) {
    if (event.button !== 0) return;
    const frame = event.currentTarget;
    const i = Number(frame.dataset.index);
    if (i !== state.selected) select(i);
    const stage = $('#stage').getBoundingClientRect();
    const start = { ...state.template.layers[i].box };
    const resizing = event.target.classList.contains('tpl-resize');
    const sx = event.clientX;
    const sy = event.clientY;
    frame.setPointerCapture(event.pointerId);
    event.preventDefault(); // no text selection while dragging
    frame.focus({ preventScroll: true });

    function move(e) {
      const dx = (e.clientX - sx) / stage.width;
      const dy = (e.clientY - sy) / stage.height;
      let box = resizing
        ? clampBox({ ...start, w: start.w + dx, h: start.h + dy })
        : clampBox({ ...start, x: start.x + dx, y: start.y + dy });
      if (!resizing && !e.altKey) box = clampBox(snapDrag(box, stage, i));
      else hideGuides();
      commitBox(i, box);
    }

    function end(e) {
      frame.releasePointerCapture(e.pointerId);
      frame.removeEventListener('pointermove', move);
      frame.removeEventListener('pointerup', end);
      frame.removeEventListener('pointercancel', end);
      hideGuides();
    }

    frame.addEventListener('pointermove', move);
    frame.addEventListener('pointerup', end);
    frame.addEventListener('pointercancel', end);
  }

  const KEYS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

  function nudge(event) {
    const dir = KEYS[event.key];
    if (!dir) return;
    event.preventDefault();
    const i = Number(event.currentTarget.dataset.index);
    const step = event.shiftKey ? 0.05 : 0.005;
    const b = state.template.layers[i].box;
    const box = event.altKey
      ? clampBox({ ...b, w: b.w + dir[0] * step, h: b.h + dir[1] * step })
      : clampBox(snapBox(clampBox({ ...b, x: b.x + dir[0] * step, y: b.y + dir[1] * step })));
    commitBox(i, box);
    clearTimeout(nudge.guideTimer);
    nudge.guideTimer = setTimeout(hideGuides, 800);
  }

  // ── Devices: safe-area guides and the device grid ──

  function pickedDevices() {
    return $$('.device-pick:checked').map((c) => c.value);
  }

  // The picks follow the canvas preset (its data-devices) until the user
  // ticks or unticks a device; after that their choice is kept.
  let devicesTouched = false;

  function applyCanvasDevices() {
    const option = $('#canvasPreset').selectedOptions[0];
    if (devicesTouched || !option || !option.dataset.devices) return;
    const ids = option.dataset.devices.split(',');
    $$('.device-pick').forEach((c) => { c.checked = ids.includes(c.value); });
  }

  function profile(id) {
    return DEVICES.find((p) => p.id === id);
  }

  function screenSize(p, orientation) {
    const [w, h] = p.screen;
    return orientation === 'landscape' ? [h, w] : [w, h];
  }

  // Mirrors wallrender.devices.visible_region: cover-scale, then center.
  function visibleRegion(cw, ch, sw, sh) {
    const scale = Math.max(sw / cw, sh / ch);
    const vw = Math.min(1, sw / scale / cw);
    const vh = Math.min(1, sh / scale / ch);
    return [(1 - vw) / 2, (1 - vh) / 2, (1 + vw) / 2, (1 + vh) / 2];
  }

  function hatch(cls, label, [x0, y0, x1, y1]) {
    const el = document.createElement('div');
    el.className = cls;
    Object.assign(el.style, {
      left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%`,
    });
    const span = document.createElement('span');
    span.textContent = label;
    el.append(span);
    return el;
  }

  function drawSafeAreas() {
    const layer = $('#safeAreas');
    layer.replaceChildren();
    state.safeLines = { x: [], y: [] };
    const img = $('#previewImage');
    const p = profile(state.guide.device);
    $('#guideOrientation').disabled = !p || !p.rotates;
    if (!p || !img.naturalWidth) return;
    const orientation = p.rotates ? state.guide.orientation : 'portrait';
    const [sw, sh] = screenSize(p, orientation);
    const [vx0, vy0, vx1, vy1] = visibleRegion(img.naturalWidth, img.naturalHeight, sw, sh);
    const cut = 'Cropped off';
    if (vy0 > 0) layer.append(hatch('tpl-cropped', cut, [0, 0, 1, vy0]), hatch('tpl-cropped', cut, [0, vy1, 1, 1]));
    if (vx0 > 0) layer.append(hatch('tpl-cropped', cut, [0, vy0, vx0, vy1]), hatch('tpl-cropped', cut, [vx1, vy0, 1, vy1]));
    const edge = `${p.name} visible edge`;
    if (vx0 > 0) state.safeLines.x.push({ at: vx0, label: edge }, { at: vx1, label: edge });
    if (vy0 > 0) state.safeLines.y.push({ at: vy0, label: edge }, { at: vy1, label: edge });
    p.zones[orientation][state.guide.screen].forEach((z) => {
      const [x0, y0, x1, y1] = z.box;
      const box = [vx0 + x0 * (vx1 - vx0), vy0 + y0 * (vy1 - vy0), vx0 + x1 * (vx1 - vx0), vy0 + y1 * (vy1 - vy0)];
      layer.append(hatch('tpl-zone', z.label, box));
      const label = `safe area: ${z.label}`;
      [box[0], box[2]].filter((at) => at > 0 && at < 1).forEach((at) => state.safeLines.x.push({ at, label }));
      [box[1], box[3]].filter((at) => at > 0 && at < 1).forEach((at) => state.safeLines.y.push({ at, label }));
    });
  }

  function drawDeviceGrid() {
    const grid = $('#deviceGrid');
    grid.replaceChildren();
    if (!state.lastImage) return;
    pickedDevices().forEach((id) => {
      const p = profile(id);
      (p.rotates ? ['portrait', 'landscape'] : ['portrait']).forEach((orientation) => {
        const [sw, sh] = screenSize(p, orientation);
        const fig = document.createElement('figure');
        const screen = document.createElement('div');
        screen.className = 'tpl-screen';
        const width = orientation === 'landscape' ? 200 : 120;
        screen.style.width = `${width}px`;
        screen.style.height = `${Math.round(width * sh / sw)}px`;
        screen.style.backgroundImage = `url(${state.lastImage})`;
        screen.setAttribute('role', 'img');
        screen.setAttribute('aria-label', `${p.name}, ${orientation}, ${state.guide.screen} screen`);
        p.zones[orientation][state.guide.screen].forEach((z) => screen.append(hatch('tpl-zone', z.label, z.box)));
        const cap = document.createElement('figcaption');
        cap.textContent = p.rotates ? `${p.name} (${orientation})` : p.name;
        fig.append(screen, cap);
        grid.append(fig);
      });
    });
  }

  function bindDevices() {
    $('#guideDevice').addEventListener('change', (e) => {
      state.guide.device = e.target.value;
      drawSafeAreas();
    });
    $('#guideOrientation').addEventListener('change', (e) => {
      state.guide.orientation = e.target.value;
      drawSafeAreas();
    });
    $('#guideScreen').addEventListener('change', (e) => {
      state.guide.screen = e.target.value;
      drawSafeAreas();
      schedulePreview(); // device warnings depend on the screen
    });
    $$('.device-pick').forEach((c) => c.addEventListener('change', () => {
      devicesTouched = true;
      schedulePreview();
    }));
    $('#guideOrientation').disabled = true;
  }

  // ── Role variants ──────────────────────────────────

  // Same rule as wallrender.roles.normalize_role and Brander's role images.
  const roleKey = (text) => String(text || '').replace(/\s+/g, '').toLowerCase();

  function previewValues() {
    if (!state.template.roles || state.previewRole === null) return state.values;
    return { ...state.values, role: state.previewRole };
  }

  function parseValues(text) {
    const out = {};
    text.split('\n').forEach((line) => {
      const at = line.indexOf('=');
      if (at > 0) out[line.slice(0, at).trim()] = line.slice(at + 1).trim();
    });
    return out;
  }

  const formatValues = (values) => Object.entries(values || {}).map(([k, v]) => `${k} = ${v}`).join('\n');

  function variantCard(title, variant, onChange, extras) {
    const li = document.createElement('li');
    const h = document.createElement('h3');
    h.textContent = title;
    li.append(h);
    if (extras) extras(li);

    const bgLabel = document.createElement('label');
    bgLabel.textContent = 'Background';
    const bg = document.createElement('select');
    [['', 'Template background'], ['color', 'Color'], ['asset', 'Image asset']].forEach(([v, t]) => bg.append(new Option(t, v)));
    const color = document.createElement('input');
    color.type = 'color';
    color.setAttribute('aria-label', `${title} background color`);
    const asset = document.createElement('select');
    asset.className = 'asset-select';
    asset.setAttribute('aria-label', `${title} background image`);
    const b = variant.background || {};
    bg.value = b.asset !== undefined ? 'asset' : b.color ? 'color' : '';
    color.value = (b.color || '#0b2545').slice(0, 7);
    setAssetSelect(asset, b.asset || '');
    const showBg = () => {
      color.hidden = bg.value !== 'color';
      asset.hidden = bg.value !== 'asset';
    };
    showBg();
    const applyBg = () => {
      showBg();
      if (bg.value === 'color') variant.background = { color: color.value.toUpperCase() };
      else if (bg.value === 'asset' && asset.value) variant.background = { asset: asset.value };
      else delete variant.background;
      onChange();
    };
    [bg, color, asset].forEach((el) => el.addEventListener('change', applyBg));
    color.addEventListener('input', applyBg);
    bgLabel.append(bg);
    li.append(bgLabel, color, asset);

    const valuesLabel = document.createElement('label');
    valuesLabel.textContent = 'Text values, one per line: name = text';
    const values = document.createElement('textarea');
    values.rows = 2;
    values.value = formatValues(variant.values);
    values.addEventListener('input', () => {
      variant.values = parseValues(values.value);
      if (!Object.keys(variant.values).length) delete variant.values;
      onChange();
    });
    valuesLabel.append(values);
    li.append(valuesLabel);
    return li;
  }

  function rolesChanged() {
    drawRoleOptions();
    schedulePreview();
  }

  function drawVariants() {
    const roles = state.template.roles;
    $('#rolesOn').checked = Boolean(roles);
    $('#rolesBody').hidden = !roles;
    $('#previewRoleGroup').hidden = !roles;
    const list = $('#variantList');
    list.replaceChildren();
    if (!roles) {
      drawRoleOptions();
      return;
    }
    $('#roleAttribute').value = roles.attribute || '';
    roles.variants = roles.variants || {};
    Object.keys(roles.variants).forEach((key) => {
      list.append(variantCard(`Role: ${state.roleLabels[key] || key}`, roles.variants[key], rolesChanged, (li) => {
        const label = document.createElement('label');
        label.textContent = 'Role, as written in Jamf';
        const input = document.createElement('input');
        input.type = 'text';
        input.value = state.roleLabels[key] || key;
        const shown = document.createElement('span');
        shown.className = 'tpl-variant-key';
        shown.textContent = `matches "${key}"`;
        input.addEventListener('change', () => {
          const next = roleKey(input.value);
          if (!next || (next !== key && roles.variants[next])) {
            input.value = state.roleLabels[key] || key;
            sayStatus(next ? `There is already a variant for "${next}".` : 'A role needs a name.');
            return;
          }
          const variant = roles.variants[key];
          delete roles.variants[key];
          roles.variants[next] = variant;
          delete state.roleLabels[key];
          state.roleLabels[next] = input.value.trim();
          drawVariants();
          rolesChanged();
        });
        const remove = iconButton('Delete', `Delete the variant for ${key}`, false, () => {
          delete roles.variants[key];
          drawVariants();
          rolesChanged();
        }, 'delete');
        label.append(input);
        li.append(label, shown, remove);
      }));
    });
    roles.empty = roles.empty || {};
    roles.default = roles.default || {};
    list.append(variantCard('No role set', roles.empty, rolesChanged));
    list.append(variantCard('Any other role', roles.default, rolesChanged));
    drawRoleOptions();
  }

  function roleValueNames() {
    const roles = state.template.roles;
    if (!roles) return [];
    const names = new Set(['name']);
    [...Object.values(roles.variants || {}), roles.empty || {}, roles.default || {}].forEach((v) => {
      Object.keys(v.values || {}).forEach((k) => names.add(k));
    });
    return [...names].map((n) => `role.${n}`);
  }

  function drawRoleOptions() {
    // Preview-as picker.
    const pick = $('#previewRole');
    const keep = state.previewRole === null ? '__sample__' : state.previewRole;
    pick.replaceChildren(new Option("The sample device's values", '__sample__'), new Option('No role set', ''));
    const roles = state.template.roles;
    Object.keys((roles && roles.variants) || {}).forEach((key) => pick.append(new Option(state.roleLabels[key] || key, state.roleLabels[key] || key)));
    pick.append(new Option('Any other role', 'Another role'));
    pick.value = Array.from(pick.options).some((o) => o.value === keep) ? keep : '__sample__';
    state.previewRole = pick.value === '__sample__' ? null : pick.value;
    // Variable insert lists gain role.* names, and user.* when the
    // template opts in to personal fields (never for QR data).
    const userNames = state.template.person_fields ? ['user.real_name', 'user.username', 'user.email'] : [];
    $$('.variable-select').forEach((select) => {
      Array.from(select.options).filter((o) => o.value.startsWith('role.') || o.value.startsWith('user.'))
        .forEach((o) => o.remove());
      const extra = select.id === 'variableData' ? roleValueNames() : [...roleValueNames(), ...userNames];
      extra.forEach((n) => select.append(new Option(`{{${n}}}`, n)));
    });
  }

  // Which screen the template is for. "both" checks the lock screen's
  // safe areas, the stricter of the two.
  function applyTemplateScreen() {
    const screen = state.template.screen;
    if (screen) {
      state.guide.screen = screen === 'home' ? 'home' : 'lock';
      $('#guideScreen').value = state.guide.screen;
    }
  }

  function bindTemplateScreen() {
    $('#templateScreen').addEventListener('change', (e) => {
      if (e.target.value) state.template.screen = e.target.value;
      else delete state.template.screen;
      applyTemplateScreen();
      drawSafeAreas();
      schedulePreview();
    });
  }

  function bindPersonFields() {
    $('#personFields').addEventListener('change', (e) => {
      if (e.target.checked) state.template.person_fields = true;
      else delete state.template.person_fields;
      drawRoleOptions();
      drawSampleFields();
      schedulePreview();
    });
  }

  // Extension attribute names exported by JAWA (/brander/ea-names.json):
  // offered as suggestions for the role attribute. Names only, read here.
  function bindEaNames() {
    $('#eaNamesFile').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      try {
        const data = JSON.parse(await file.text());
        if (data.kind !== 'jamf-ea-names' || !Array.isArray(data.names)) throw new Error('not a JAWA attribute names file');
        const names = data.names.filter((n) => typeof n === 'string' && n.length <= 100).slice(0, 500);
        $('#eaNames').replaceChildren(...names.map((n) => new Option(n, n)));
        $('#eaNamesStatus').textContent = `Loaded ${names.length} attribute names; pick one above.`;
      } catch (err) {
        $('#eaNamesStatus').textContent = `Not loaded: ${err.message}.`;
      }
    });
  }

  function bindRoles() {
    $('#rolesOn').addEventListener('change', (e) => {
      if (e.target.checked) state.template.roles = { variants: {}, empty: {}, default: {} };
      else delete state.template.roles;
      drawVariants();
      schedulePreview();
    });
    $('#roleAttribute').addEventListener('input', (e) => {
      if (e.target.value.trim()) state.template.roles.attribute = e.target.value.trim();
      else delete state.template.roles.attribute;
    });
    $('#addVariant').addEventListener('click', () => {
      const roles = state.template.roles;
      let n = 1;
      while (roles.variants[`role${n}`]) n += 1;
      roles.variants[`role${n}`] = { values: { title: `Role ${n}` } };
      state.roleLabels[`role${n}`] = `Role ${n}`;
      drawVariants();
      rolesChanged();
    });
    $('#previewRole').addEventListener('change', (e) => {
      state.previewRole = e.target.value === '__sample__' ? null : e.target.value;
      schedulePreview();
    });
  }

  // ── Sample values and export ───────────────────────

  // A value by dotted path ("location.building"), or '' when absent.
  function getPath(values, path) {
    const v = path.split('.').reduce((node, k) => (node && typeof node === 'object' ? node[k] : undefined), values);
    return v === undefined || v === null ? '' : String(v);
  }

  function setPath(values, path, value) {
    const [leaf, ...parents] = path.split('.').reverse();
    let node = values;
    parents.reverse().forEach((k) => {
      if (!node[k] || typeof node[k] !== 'object') node[k] = {};
      node = node[k];
    });
    node[leaf] = value;
  }

  function showSampleError(message) {
    const icon = document.createElement('i');
    icon.className = 'fas fa-circle-exclamation';
    icon.setAttribute('aria-hidden', 'true');
    $('#sampleError').replaceChildren(icon, ` ${message}`);
    $('#sampleError').hidden = false;
  }

  // The labelled fields and the JSON view both show state.values.
  function drawSampleFields() {
    $$('.sample-field').forEach((input) => {
      if (document.activeElement !== input) input.value = getPath(state.values, input.dataset.value);
    });
    $$('[data-person-field]').forEach((el) => { el.hidden = state.template.person_fields !== true; });
  }

  function bindValues() {
    const area = $('#sampleValues');
    area.value = JSON.stringify(SAMPLE, null, 2);
    drawSampleFields();
    $('#samplePreset').addEventListener('change', (e) => {
      if (e.target.value === 'custom') {
        $('#valuesSection').open = true;
        $('.sample-field').focus();
        return;
      }
      state.values = JSON.parse(JSON.stringify(pickedSample(e.target.value).values));
      area.value = JSON.stringify(state.values, null, 2);
      $('#sampleError').hidden = true;
      drawSampleFields();
      schedulePreview();
    });
    $('#stressToggle').addEventListener('change', (e) => {
      state.stress = e.target.checked;
      schedulePreview();
    });
    $$('.sample-field').forEach((input) => {
      input.addEventListener('input', () => {
        const values = JSON.parse(JSON.stringify(state.values));
        // Jamf IDs are numbers in Brander's values.
        const typed = input.dataset.value === 'jss_id' && /^\d+$/.test(input.value) ? Number(input.value) : input.value;
        setPath(values, input.dataset.value, typed);
        state.values = values;
        $('#samplePreset').value = 'custom';
        area.value = JSON.stringify(values, null, 2);
        $('#sampleError').hidden = true;
        schedulePreview();
      });
    });
    $$('[data-empty]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const input = $(`.sample-field[data-value="${btn.dataset.empty}"]`);
        input.value = '';
        input.dispatchEvent(new Event('input'));
      });
    });
    area.addEventListener('input', () => {
      $('#samplePreset').value = 'custom';
      try {
        const parsed = JSON.parse(area.value);
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Values must be a JSON object.');
        state.values = parsed;
        $('#sampleError').hidden = true;
        drawSampleFields();
        schedulePreview();
      } catch (err) {
        showSampleError(err.message);
      }
    });
  }

  // ── Saved sample devices ───────────────────────────
  // The designer's own test devices, named and kept in this browser only.
  // They join "Preview with" below the built-ins. Values here never go into
  // the template, the draft or a download.

  const SAMPLES_KEY = 'ewok-sample-devices';
  const SAMPLES_MAX = 30;
  let savedSamples = readSavedSamples();
  let removedSample = null; // { sample, index } for Undo

  function readSavedSamples() {
    try {
      const list = JSON.parse(localStorage.getItem(SAMPLES_KEY) || '[]');
      if (!Array.isArray(list)) return [];
      return list.filter((d) => d && typeof d.name === 'string' && d.name.trim()
        && d.values && typeof d.values === 'object' && !Array.isArray(d.values)).slice(0, SAMPLES_MAX);
    } catch (err) {
      return [];
    }
  }

  // Returns false when the browser will not keep it.
  function writeSavedSamples(list) {
    try {
      if (list.length) localStorage.setItem(SAMPLES_KEY, JSON.stringify(list));
      else localStorage.removeItem(SAMPLES_KEY);
      savedSamples = list;
      return true;
    } catch (err) {
      return false;
    }
  }

  // "0", "1", … are the built-ins; "saved-N" a saved device; "custom" neither.
  function pickedSample(pick) {
    if (pick === 'custom') return null;
    if (pick.startsWith('saved-')) return savedSamples[Number(pick.slice(6))] || null;
    return PRESETS[Number(pick)] || null;
  }

  function savedSay(...parts) {
    $('#savedSampleStatus').replaceChildren(...parts);
  }

  // Redraw the "Preview with" group and the list under Sample device.
  function drawSavedSamples(select) {
    const picker = $('#samplePreset');
    picker.querySelector('optgroup[data-saved]')?.remove();
    if (savedSamples.length) {
      const group = document.createElement('optgroup');
      group.label = 'Saved in this browser';
      group.dataset.saved = '';
      savedSamples.forEach((d, i) => {
        const opt = el('option', '', d.name);
        opt.value = `saved-${i}`;
        group.append(opt);
      });
      picker.insertBefore(group, picker.querySelector('option[value="custom"]'));
    }
    if (select !== undefined) picker.value = select;
    const list = $('#savedSampleList');
    list.replaceChildren(...savedSamples.map((d, i) => savedSampleRow(d, i)));
    list.hidden = !savedSamples.length;
  }

  function savedSampleRow(d, i) {
    const li = el('li', 'tpl-saved-item');
    const text = el('span', 'tpl-saved-text');
    text.append(icon('fa-bookmark'), ' ', el('strong', 'tpl-saved-name', d.name));
    const sub = el('span', 'tpl-saved-sub', d.values.device_name ? String(d.values.device_name) : 'no device name');
    text.append(sub);
    const actions = el('span', 'tpl-saved-actions');
    const rename = el('button', 'rb-btn rb-btn--ghost rb-btn--sm tpl-icon-btn');
    rename.type = 'button';
    rename.append(icon('fa-pen'), ' Rename');
    rename.setAttribute('aria-label', `Rename ${d.name}`);
    rename.addEventListener('click', () => startRename(li, i));
    const remove = el('button', 'rb-btn rb-btn--outline rb-btn--sm ewok-btn--danger tpl-icon-btn');
    remove.type = 'button';
    remove.append(icon('fa-trash'), ' Remove');
    remove.setAttribute('aria-label', `Remove ${d.name}`);
    remove.addEventListener('click', () => removeSample(i));
    actions.append(rename, remove);
    li.append(text, actions);
    return li;
  }

  function startRename(li, i) {
    const form = el('form', 'tpl-sample-field tpl-saved-rename');
    const input = el('input');
    input.type = 'text';
    input.maxLength = 60;
    input.value = savedSamples[i].name;
    input.setAttribute('aria-label', `New name for ${savedSamples[i].name}`);
    const ok = el('button', 'rb-btn rb-btn--outline rb-btn--sm ewok-btn--neutral');
    ok.type = 'submit';
    ok.append(icon('fa-check'), ' Save');
    const cancel = el('button', 'rb-btn rb-btn--ghost rb-btn--sm', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => drawSavedSamples());
    form.append(input, ok, cancel);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const name = input.value.trim();
      const old = savedSamples[i].name;
      if (!name) { savedSay('Not renamed: a saved device needs a name.'); return; }
      if (savedSamples.some((d, j) => j !== i && d.name === name)) {
        savedSay(`Not renamed: "${name}" is already saved.`);
        return;
      }
      const pick = $('#samplePreset').value;
      const list = savedSamples.map((d, j) => (j === i ? { ...d, name } : d));
      if (!writeSavedSamples(list)) { savedSay('Not renamed: this browser does not allow EWOK to keep it.'); return; }
      drawSavedSamples(pick);
      savedSay(`Renamed "${old}" to "${name}".`);
      schedulePreview(); // the status line names it
    });
    li.replaceChildren(form);
    input.focus();
    input.select();
  }

  function removeSample(i) {
    const pick = $('#samplePreset').value;
    const sample = savedSamples[i];
    if (!writeSavedSamples(savedSamples.filter((_, j) => j !== i))) {
      savedSay('Not removed: this browser does not allow EWOK to change it.');
      return;
    }
    removedSample = { sample, index: i };
    // Keep the preview on the same values; a removed pick becomes Custom.
    let next = pick;
    if (pick === `saved-${i}`) next = 'custom';
    else if (pick.startsWith('saved-') && Number(pick.slice(6)) > i) next = `saved-${Number(pick.slice(6)) - 1}`;
    drawSavedSamples(next);
    const undoBtn = el('button', 'rb-btn rb-btn--ghost rb-btn--sm tpl-status-action', 'Undo');
    undoBtn.type = 'button';
    undoBtn.setAttribute('aria-label', `Undo removing ${sample.name}`);
    undoBtn.addEventListener('click', undoRemoveSample);
    savedSay(`Removed "${sample.name}" from this browser.`, undoBtn);
  }

  function undoRemoveSample() {
    if (!removedSample) return;
    const { sample, index } = removedSample;
    const list = savedSamples.slice();
    list.splice(Math.min(index, list.length), 0, sample);
    if (!writeSavedSamples(list)) { savedSay('Not restored: this browser does not allow EWOK to keep it.'); return; }
    removedSample = null;
    const pick = $('#samplePreset').value;
    const next = pick.startsWith('saved-') && Number(pick.slice(6)) >= index
      ? `saved-${Number(pick.slice(6)) + 1}` : pick;
    drawSavedSamples(next);
    savedSay(`Restored "${sample.name}".`);
  }

  function saveSample(name) {
    const values = JSON.parse(JSON.stringify(state.values));
    const at = savedSamples.findIndex((d) => d.name === name);
    const list = savedSamples.slice();
    if (at >= 0) list[at] = { name, values };
    else if (list.length >= SAMPLES_MAX) {
      savedSay(`Not saved: ${SAMPLES_MAX} devices are saved already. Remove one first.`);
      return false;
    } else list.push({ name, values });
    if (!writeSavedSamples(list)) {
      savedSay('Not saved: this browser does not allow EWOK to keep it.');
      return false;
    }
    const index = at >= 0 ? at : list.length - 1;
    drawSavedSamples(`saved-${index}`);
    savedSay(el('strong', '', at >= 0 ? `✓ Updated "${name}".` : `✓ Saved "${name}".`),
      ' It is in Preview with, under Saved in this browser.');
    schedulePreview(); // the status line now names it
    return true;
  }

  function bindSavedSamples() {
    drawSavedSamples();
    const form = $('#saveSampleForm');
    const input = $('#saveSampleName');
    const open = (on) => {
      form.hidden = !on;
      $('#saveSample').hidden = on;
      if (on) {
        const picked = pickedSample($('#samplePreset').value);
        input.value = picked && $('#samplePreset').value.startsWith('saved-')
          ? picked.name : String(state.values.device_name || '').slice(0, 60);
        input.focus();
        input.select();
      } else {
        $('#saveSample').focus();
      }
    };
    $('#saveSample').addEventListener('click', () => open(true));
    $('#saveSampleCancel').addEventListener('click', () => open(false));
    form.addEventListener('keydown', (e) => { if (e.key === 'Escape') open(false); });
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const name = input.value.trim();
      if (!name) {
        savedSay('Not saved: give the device a name.');
        input.focus();
        return;
      }
      if (saveSample(name)) open(false);
    });
  }

  // ── Devices from a CSV ─────────────────────────────
  // The file is parsed here; its rows go to /api/template/preview-batch for
  // this check only. Devices with warnings are listed first.

  const FLEET_MAX = 200;
  const FLEET_KEY = 'ewok-fleet';
  let fleet = [];
  let fleetFileName = '';
  let fleetNote = ''; // said before each result, such as rows left out

  // Rows of fields; quoted fields may hold commas, quotes ("") and newlines.
  function parseCsv(text) {
    const rows = [];
    let row = [];
    let field = '';
    let quoted = false;
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      if (quoted) {
        if (ch === '"' && text[i + 1] === '"') { field += '"'; i += 1; } else if (ch === '"') quoted = false;
        else field += ch;
      } else if (ch === '"') quoted = true;
      else if (ch === ',') { row.push(field); field = ''; } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i += 1;
        row.push(field); rows.push(row); row = []; field = '';
      } else field += ch;
    }
    if (field || row.length) { row.push(field); rows.push(row); }
    return rows.filter((r) => r.some((f) => f.trim()));
  }

  // Value objects from CSV text: the header row gives the keys, and a dotted
  // key ("location.building") becomes a nested value.
  function csvDevices(text) {
    const [header, ...rows] = parseCsv(text.replace(/^﻿/, ''));
    const keys = (header || []).map((k) => k.trim());
    return rows.map((r) => {
      const values = {};
      keys.forEach((k, i) => {
        if (!k) return;
        const v = (r[i] || '').trim();
        setPath(values, k, k === 'jss_id' && /^\d+$/.test(v) ? Number(v) : v);
      });
      return values;
    });
  }

  function fleetStatus(text) {
    $('#fleetStatus').textContent = text;
  }

  // What each warning kind from /api/template/preview-batch is called, with
  // its icon, in the order a designer would fix them.
  const FLEET_KINDS = {
    cut_off: ['Text cut off', 'fa-scissors'],
    too_small: ['Text too small to read', 'fa-text-height'],
    shrank: ['Text shrank or shortened', 'fa-compress'],
    missing: ['Missing value', 'fa-circle-question'],
    contrast: ['Low contrast', 'fa-circle-half-stroke'],
    qr: ['QR hard to scan', 'fa-qrcode'],
    glyph: ['Character the font lacks', 'fa-font'],
    role: ['No role variant', 'fa-user-tag'],
    other: ['Other', 'fa-circle-info'],
  };
  const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;
  let fleetResults = [];
  let fleetFilter = 'all';
  let fleetSignature = null; // the template as last checked, to tell when the results go out of date

  // The template as the check sees it. The name is not drawn, so renaming
  // does not make the results out of date.
  function fleetTemplate() {
    const t = previewable();
    delete t.name;
    return JSON.stringify(t);
  }

  // Called on every preview: marks the results out of date once the template
  // differs from the one they were checked against (and clears it after an undo).
  function markFleetStale() {
    drawPreflight();
    if (fleetSignature === null) return;
    const stale = fleetTemplate() !== fleetSignature;
    $('#fleetStale').hidden = !stale;
    $('#fleetFitStale').hidden = !stale;
    $('#fleetSummary').classList.toggle('is-stale', stale);
    $('#fleetSheet').classList.toggle('is-stale', stale);
  }

  // The check runs in chunks, so the summary and sheet fill in as answers
  // arrive and Stop keeps what was checked. Each CSV loaded is a new list;
  // a re-check of the same list is compared with the last complete one.
  const FLEET_CHUNK = 10;
  // Chunks in flight at once. The server is threaded, so two overlap the
  // render of one chunk with the transfer and drawing of another; a live
  // preview sent meanwhile still answers promptly.
  const FLEET_PARALLEL = 2;
  let fleetRun = null; // the check in progress: { controller, stopped }
  let fleetListId = 0;
  let fleetLast = null; // { listId, counts } of the last complete check
  let fleetChecked = null; // the template as last checked, for layer names

  function showFleetProgress(done, total) {
    const bar = $('#fleetProgressBar');
    $('#fleetProgress').hidden = false;
    bar.setAttribute('aria-valuemax', String(total));
    bar.setAttribute('aria-valuenow', String(done));
    const text = `Checked ${done.toLocaleString()} of ${plural(total, 'device')}`;
    bar.setAttribute('aria-valuetext', text);
    $('#fleetProgressFill').style.width = `${(100 * done) / total}%`;
    $('#fleetProgressText').textContent = text;
  }

  function stopFleet() {
    if (!fleetRun) return;
    fleetRun.stopped = true;
    fleetRun.controller.abort();
  }

  // Which layers a device warns on, and the kind of each warning there.
  function fleetIssues(r) {
    const issues = [];
    r.warnings.forEach((w, j) => {
      const m = /\blayer (\d+)/.exec(w);
      if (m) issues.push({ layer: Number(m[1]), kind: r.kinds[j] || 'other' });
    });
    return issues;
  }

  async function checkFleet() {
    if (!fleet.length) return;
    if (fleetRun) fleetRun.controller.abort(); // a newer check takes over
    const run = { controller: new AbortController(), stopped: false };
    fleetRun = run;
    const devices = fleet;
    const listId = fleetListId;
    const signature = fleetTemplate();
    const template = JSON.parse(signature);
    const results = [];
    let readablePx = null;
    let failure = null;
    $('#fleetRecheck').disabled = true;
    $('#fleetStaleRecheck').disabled = true;
    fleetStatus(`${fleetNote}Checking ${plural(devices.length, 'device')}…`);
    showFleetProgress(0, devices.length);
    // Each worker takes the next chunk until none are left. One abort
    // (Stop, a newer check, a failure) cancels every chunk in flight.
    let next = 0;
    let lost = false;
    const worker = async () => {
      try {
        while (next < devices.length && !failure) {
          const start = next;
          next += FLEET_CHUNK;
          const resp = await fetch('/api/template/preview-batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ template, devices: devices.slice(start, start + FLEET_CHUNK), first: start + 1 }),
            signal: run.controller.signal,
          });
          const body = await readJson(resp);
          if (fleetRun !== run || failure) return;
          if (!resp.ok) {
            failure = `Not checked: ${(body.problems || [body.error]).join('; ')}`;
            run.controller.abort();
            return;
          }
          readablePx = body.readable_px;
          body.results.forEach((r, i) => {
            const result = { ...r, kinds: r.kinds || [], values: devices[start + i], row: start + i };
            result.issues = fleetIssues(result);
            results.push(result);
          });
          showFleetProgress(results.length, devices.length);
          showFleetResults(results, template, signature, readablePx, null);
        }
      } catch (err) {
        lost = true;
        run.controller.abort();
      }
    };
    try {
      await Promise.all(Array.from({ length: FLEET_PARALLEL }, worker));
      if (fleetRun !== run) return;
      if (lost && !run.stopped && !failure) failure = 'Not checked: could not reach EWOK.';
    } finally {
      if (fleetRun === run) {
        fleetRun = null;
        $('#fleetProgress').hidden = true;
        $('#fleetRecheck').disabled = false;
        $('#fleetStaleRecheck').disabled = false;
        drawPreflight();
      }
    }
    const n = results.length;
    const total = devices.length;
    if (failure) {
      fleetStatus(n ? `${failure} The summary shows the ${plural(n, 'device')} checked before that.` : failure);
      return;
    }
    if (run.stopped) {
      fleetStatus(n ? `Stopped after ${n.toLocaleString()} of ${plural(total, 'device')}; the summary shows those. `
        + 'Check again to check them all.' : 'Stopped before any device was checked.');
      return;
    }
    // Complete: compare with the last complete check of the same list.
    const counts = fleetCounts(results);
    const previous = fleetLast && fleetLast.listId === listId ? fleetLast.counts : null;
    showFleetResults(results, template, signature, readablePx, previous);
    fleetLast = { listId, counts };
    const warned = counts.attention;
    fleetStatus(`${fleetNote}Checked ${plural(n, 'device')}: ${warned ? `${warned} with warnings, listed first` : 'no warnings'}.`
      + ' Pick a device to preview it.');
  }

  function showFleetResults(results, template, signature, readablePx, previous) {
    fleetSignature = signature;
    fleetChecked = template;
    // The most warnings first, otherwise in file order.
    const sorted = [...results].sort((a, b) => b.warnings.length - a.warnings.length || a.row - b.row);
    fleetResults = sorted;
    $('#fleetSheet').replaceChildren(...sorted.map(fleetItem));
    drawFleetSummary(sorted, readablePx, previous);
    setFleetFilter(fleetFilter in fleetCounts(sorted) ? fleetFilter : 'all');
    markFleetStale();
    drawPreflight();
  }

  // Devices per filter: all, fit (no warnings), attention, and each kind.
  function fleetCounts(results) {
    const counts = { all: results.length, fit: 0, attention: 0 };
    results.forEach((r) => {
      if (!r.warnings.length) counts.fit += 1; else counts.attention += 1;
      new Set(r.kinds).forEach((k) => { counts[k] = (counts[k] || 0) + 1; });
      new Set(r.issues.map((x) => `layer:${x.layer}`)).forEach((k) => { counts[k] = (counts[k] || 0) + 1; });
      const b = `building:${fleetBuilding(r)}`;
      counts[b] = (counts[b] || 0) + 1;
    });
    return counts;
  }

  function fleetMatches(r, filter) {
    if (filter === 'all') return true;
    if (filter === 'fit') return !r.warnings.length;
    if (filter === 'attention') return r.warnings.length > 0;
    if (filter.startsWith('layer:')) return r.issues.some((x) => `layer:${x.layer}` === filter);
    if (filter.startsWith('building:')) return `building:${fleetBuilding(r)}` === filter;
    return r.kinds.includes(filter);
  }

  function filterLabel(filter) {
    if (filter.startsWith('layer:')) return `Layer ${Number(filter.slice(6)) + 1}`;
    if (filter.startsWith('building:')) return filter.slice(9);
    return { fit: 'Fit', attention: 'Need attention' }[filter] || FLEET_KINDS[filter]?.[0] || filter;
  }

  function setFleetFilter(filter) {
    fleetFilter = filter;
    $$('[data-fleet-filter]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.fleetFilter === filter)));
    const items = $('#fleetSheet').children;
    let shown = 0;
    fleetResults.forEach((r, i) => {
      const match = fleetMatches(r, filter);
      items[i].hidden = !match;
      if (match) shown += 1;
    });
    $('#fleetSheet').setAttribute('aria-label', filter === 'all' ? 'All devices'
      : `${filterLabel(filter)}: ${plural(shown, 'device')}`);
  }

  function fleetFilterButton(filter, content, className, onPick) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.fleetFilter = filter;
    b.className = className;
    b.setAttribute('aria-pressed', 'false');
    b.append(...content);
    b.addEventListener('click', () => {
      setFleetFilter(fleetFilter === filter && filter !== 'all' ? 'all' : filter);
      if (onPick) onPick();
    });
    return b;
  }

  // The change since the last check, in words and an arrow: blue when
  // fewer devices have the problem, orange when more.
  function fleetChange(now, before, noun) {
    const d = now - before;
    if (!d) return el('span', 'tpl-fleet-change is-same', noun ? '= No change since the last check' : '= same');
    const better = d < 0;
    const text = `${better ? '▼' : '▲'} ${Math.abs(d).toLocaleString()} ${better ? 'fewer' : 'more'}${noun ? ` ${noun}` : ''}`;
    const span = el('span', `tpl-fleet-change ${better ? 'is-better' : 'is-worse'}`, text);
    span.title = `${before.toLocaleString()} at the last check, ${now.toLocaleString()} now`;
    return span;
  }

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = (name) => {
    const i = el('i', `fas ${name}`);
    i.setAttribute('aria-hidden', 'true');
    return i;
  };

  const LAYER_ICONS = { text: 'fa-font', qr: 'fa-qrcode', image: 'fa-image', panel: 'fa-square' };

  function fleetMeter(n, total) {
    const meter = el('span', 'tpl-fleet-meter');
    const fill = el('span', 'tpl-fleet-meter-fill');
    fill.style.width = `${(100 * n) / total}%`;
    fill.hidden = !n;
    meter.append(fill);
    return meter;
  }

  // Layers that warn on any device, most devices first, each with the
  // problem that most of those devices have there.
  function fleetLayers(results) {
    const byLayer = new Map();
    results.forEach((r) => {
      const seen = new Set();
      r.issues.forEach(({ layer, kind }) => {
        if (!byLayer.has(layer)) byLayer.set(layer, { index: layer, devices: 0, kinds: {} });
        const entry = byLayer.get(layer);
        if (!seen.has(layer)) entry.devices += 1;
        if (!seen.has(`${layer}:${kind}`)) entry.kinds[kind] = (entry.kinds[kind] || 0) + 1;
        seen.add(layer);
        seen.add(`${layer}:${kind}`);
      });
    });
    const order = Object.keys(FLEET_KINDS);
    return [...byLayer.values()].map((e) => ({
      ...e,
      // Ties go to the kind a designer would fix first.
      kind: Object.keys(e.kinds).sort((a, b) => e.kinds[b] - e.kinds[a] || order.indexOf(a) - order.indexOf(b))[0],
    })).sort((a, b) => b.devices - a.devices || a.index - b.index);
  }

  function drawFleetSummary(results, readablePx, previous) {
    const counts = fleetCounts(results);
    const total = results.length;
    // The two shares always add up to 100.
    const fitShare = Math.round((100 * counts.fit) / total);
    const share = (n) => (n === counts.fit ? fitShare : 100 - fitShare);
    $('#fleetSummary').hidden = false;

    // Hero: how many fit, of how many.
    $('#fleetFitCount').textContent = counts.fit.toLocaleString();
    $('#fleetFitOf').textContent = `of ${plural(total, 'device')} ${counts.fit === 1 ? 'fits' : 'fit'} with no warnings`;
    const delta = $('#fleetDelta');
    delta.hidden = !previous;
    delta.replaceChildren(...(previous ? [fleetChange(counts.attention, previous.attention, 'need attention')] : []));

    // One whole, two parts: a tall segmented bar with its share printed in each block.
    const bar = $('#fleetBar');
    bar.replaceChildren();
    [['fit', counts.fit, 'Fit'], ['attention', counts.attention, 'Need attention']].forEach(([key, n, name]) => {
      if (!n) return;
      const block = el('span', `tpl-fleet-block tpl-fleet-block--${key}`);
      block.style.flexGrow = String(n);
      block.title = `${name}: ${plural(n, 'device')} (${share(n)}%)`;
      if (n / total >= 0.12) block.textContent = `${share(n)}%`;
      bar.append(block);
    });
    bar.setAttribute('aria-label', `${counts.fit} fit (${share(counts.fit)}%), `
      + `${counts.attention} need attention (${share(counts.attention)}%)`);

    // The legend names the parts and filters the sheet.
    const swatch = (key) => el('span', `tpl-fleet-swatch tpl-fleet-block--${key}`);
    $('#fleetFilters').replaceChildren(
      fleetFilterButton('all', [`All ${total.toLocaleString()}`], 'tpl-fleet-filter'),
      ...(counts.fit && counts.attention ? [
        fleetFilterButton('fit', [swatch('fit'), icon('fa-check'), ` Fit ${counts.fit.toLocaleString()}`], 'tpl-fleet-filter'),
        fleetFilterButton('attention', [swatch('attention'), icon('fa-triangle-exclamation'),
          ` Need attention ${counts.attention.toLocaleString()}`], 'tpl-fleet-filter'),
      ] : []),
    );

    // By problem: a meter list, most devices first; each row filters the sheet.
    // After a re-check, a problem that is gone stays as a row at 0, so the fix shows.
    const kinds = Object.keys(FLEET_KINDS).filter((k) => counts[k] || previous?.[k])
      .sort((a, b) => (counts[b] || 0) - (counts[a] || 0) || (previous?.[b] || 0) - (previous?.[a] || 0));
    $('#fleetKindsHeading').hidden = !kinds.length;
    $('#fleetKinds').replaceChildren(...kinds.map((k) => {
      const [name, iconName] = FLEET_KINDS[k];
      const n = counts[k] || 0;
      const count = el('span', 'tpl-fleet-kind-count', plural(n, 'device'));
      if (previous) count.append(fleetChange(n, previous[k] || 0));
      const nameCell = el('span', 'tpl-fleet-kind-name');
      nameCell.append(icon(iconName), ` ${name}`);
      const li = document.createElement('li');
      const row = fleetFilterButton(k, [nameCell, fleetMeter(n, total), count], 'tpl-fleet-kind');
      row.disabled = !n;
      li.append(row);
      return li;
    }));

    // By layer: which layer causes the warnings, and its most common problem.
    // A row selects that layer for editing and filters the sheet.
    const layers = fleetLayers(results);
    $('#fleetLayersHeading').hidden = !layers.length;
    $('#fleetLayers').replaceChildren(...layers.map(({ index, devices, kind }) => {
      const layer = fleetChecked?.layers?.[index];
      const nameCell = el('span', 'tpl-fleet-kind-name');
      nameCell.append(icon(LAYER_ICONS[layer?.type] || 'fa-layer-group'),
        ` ${index + 1}. ${layer ? describe(layer) : 'Layer'}`);
      const [kindName] = FLEET_KINDS[kind] || FLEET_KINDS.other;
      nameCell.append(el('span', 'tpl-fleet-kind-detail', `Mostly: ${kindName}`));
      const li = document.createElement('li');
      li.append(fleetFilterButton(`layer:${index}`, [nameCell, fleetMeter(devices, total),
        el('span', 'tpl-fleet-kind-count', plural(devices, 'device'))], 'tpl-fleet-kind tpl-fleet-layer',
      () => { if (state.template.layers[index]) select(index); }));
      return li;
    }));

    drawFleetNames(results);
    drawFleetBuildings(results, total);

    // Two facts a template lives or dies by: the longest name and the smallest text.
    const facts = $('#fleetFacts');
    facts.replaceChildren();
    const fact = (label, value, detail, r) => {
      const div = el('div', 'tpl-fleet-fact');
      const dd = el('dd');
      const v = r ? el('button', 'tpl-fleet-fact-value tpl-fleet-fact-link', value) : el('span', 'tpl-fleet-fact-value', value);
      if (r) {
        v.type = 'button';
        v.setAttribute('aria-label', `${value}: preview ${r.label}`);
        v.addEventListener('click', () => previewFleetDevice(r));
      }
      dd.append(v, el('span', 'tpl-fleet-fact-detail', detail));
      div.append(el('dt', '', label), dd);
      facts.append(div);
    };
    const named = results.filter((r) => typeof r.values.device_name === 'string' && r.values.device_name);
    if (named.length) {
      const longest = named.reduce((a, b) => (b.values.device_name.length > a.values.device_name.length ? b : a));
      const len = [...longest.values.device_name].length;
      fact('Longest name', longest.values.device_name,
        `${plural(len, 'character')} · ${longest.warnings.length ? `⚠ ${plural(longest.warnings.length, 'warning')}` : '✓ fits'}`,
        longest);
    }
    const sized = results.filter((r) => r.smallest_text);
    if (sized.length) {
      const smallest = sized.reduce((a, b) => (b.smallest_text.px < a.smallest_text.px ? b : a));
      const { px, layer } = smallest.smallest_text;
      const ok = !readablePx || px >= readablePx;
      fact('Smallest text', `${px} px`,
        `${ok ? '✓ readable' : '⚠ too small to read'} · layer ${layer + 1} on ${smallest.label}`, smallest);
    }
    facts.hidden = !facts.children.length;
  }

  // ── Name length: where names start to shrink ──
  // Layers that print the device name, and the warnings that mean a name
  // is too long for its box.
  const NAME_KINDS = new Set(['shrank', 'cut_off', 'too_small']);
  const nameLength = (r) => [...r.values.device_name].length;

  function fleetNameLayers(template = fleetChecked) {
    const layers = template?.layers || [];
    return new Set(layers.map((l, i) => (l.type === 'text' && /\{\{\s*device_name\s*\}\}/.test(l.text || '') ? i : -1))
      .filter((i) => i >= 0));
  }

  // The break point from the results alone: the longest name that fits,
  // below the shortest name that shrinks. Returns null without both.
  function fleetHeadroom(named, nameLayers) {
    const shrinks = (r) => r.issues.some((x) => nameLayers.has(x.layer) && NAME_KINDS.has(x.kind));
    const marks = named.map((r) => ({ r, len: nameLength(r), shrank: shrinks(r) }));
    const shrunk = marks.filter((m) => m.shrank).map((m) => m.len);
    const fits = marks.filter((m) => !m.shrank).map((m) => m.len);
    const shortestShrunk = shrunk.length ? Math.min(...shrunk) : null;
    let upTo = null;
    if (shortestShrunk !== null) {
      const below = fits.filter((n) => n < shortestShrunk);
      upTo = below.length ? Math.max(...below) : shortestShrunk - 1;
    }
    return { marks, upTo, shortestShrunk, longest: Math.max(...marks.map((m) => m.len)) };
  }

  // ── Fit the longest name ──
  // Asks EWOK for the size each name layer needs so the devices whose names
  // shrank print at full size, applies it as one undoable step, says what
  // changed, and checks the list again.
  const sizeText = (n) => n.toFixed(3);

  function fitSay(...parts) {
    $('#fleetFitSay').replaceChildren(...parts);
    $('#fleetFit').hidden = false;
  }

  async function fitLongestName() {
    const checked = fleetNameLayers();
    const shrinking = fleetResults.filter((r) => r.issues.some((x) => checked.has(x.layer) && NAME_KINDS.has(x.kind))
      && typeof r.values.device_name === 'string');
    const template = JSON.parse(fleetTemplate());
    const layers = [...fleetNameLayers(template)];
    if (!shrinking.length || !layers.length) return;
    const devices = shrinking.sort((a, b) => nameLength(b) - nameLength(a)).slice(0, 200).map((r) => r.values);
    const button = $('#fleetFitButton');
    button.disabled = true;
    fitSay('Working out the size…');
    let body;
    try {
      const resp = await fetch('/api/template/fit-names', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ template, layers, devices }),
      });
      body = await readJson(resp);
      if (!resp.ok) {
        fitSay(`Not changed: ${(body.problems || [body.error || 'EWOK could not fit the names.']).join('; ')}`);
        return;
      }
    } catch (err) {
      fitSay('Not changed: could not reach EWOK.');
      return;
    } finally {
      button.disabled = false;
    }
    const changed = body.layers.filter((l) => l.changed && state.template.layers[l.index]);
    const stuck = body.layers.filter((l) => !l.fits);
    const notes = [];
    changed.forEach((l) => {
      const layer = state.template.layers[l.index];
      layer.size = l.size;
      if (l.min_size !== undefined) layer.min_size = l.min_size;
      notes.push(`Layer ${l.index + 1} size ${sizeText(l.from)} → ${sizeText(l.size)}`
        + (l.min_size !== undefined ? ', smallest size too' : ''));
    });
    const parts = [];
    const said = document.createTextNode(`${notes.join('; ')}. Checking again… `);
    if (changed.length) {
      parts.push(el('strong', '', '✓ Fitted. '), said);
      const undoFit = el('button', 'rb-btn rb-btn--ghost rb-btn--sm', 'Undo');
      undoFit.type = 'button';
      undoFit.addEventListener('click', () => {
        undo();
        fitSay('Undone: the size is back. ');
        checkFleet();
      });
      parts.push(undoFit);
    }
    stuck.forEach((l) => {
      parts.push(el('span', 'tpl-fleet-fit-stuck',
        `⚠ Layer ${l.index + 1}: the longest name only fits below the smallest readable size `
        + `(${l.readable_px}px). Make the box wider, or shorten the names.`));
    });
    if (!parts.length) parts.push('Every name already fits at this size.');
    fitSay(...parts);
    if (!changed.length) return;
    drawLayers();
    drawProperties();
    schedulePreview();
    recordHistory(); // the fit is one step of its own, so Undo takes it back
    await checkFleet();
    said.textContent = `${notes.join('; ')}. `; // detached (and unseen) once Undo or a newer fit replaced it
  }

  function drawFleetNames(results) {
    const section = $('#fleetNames');
    const nameLayers = fleetNameLayers();
    const named = results.filter((r) => typeof r.values.device_name === 'string' && r.values.device_name);
    section.hidden = !named.length || !nameLayers.size;
    if (section.hidden) return;
    const { marks, upTo, shortestShrunk, longest } = fleetHeadroom(named, nameLayers);
    const longer = upTo === null ? 0 : marks.filter((m) => m.len > upTo).length;

    // Say it in words first.
    const say = $('#fleetNamesSay');
    say.replaceChildren();
    if (upTo === null) {
      say.append(el('strong', '', `Every name fits.`), ` The longest is ${plural(longest, 'character')}.`);
    } else if (upTo <= 0) {
      say.append(el('strong', '', 'Every name shrinks.'), ` The shortest is ${plural(shortestShrunk, 'character')}.`);
    } else {
      say.append('Names fit up to ', el('strong', '', plural(upTo, 'character')), '. ',
        `⚠ ${plural(longer, 'device')} ${longer === 1 ? 'is' : 'are'} longer.`);
    }
    // The fix goes with the answer: shown while names shrink, or while the
    // note of a fit just made (with its Undo) is still there.
    $('#fleetFit').hidden = upTo === null && !$('#fleetFitSay').childNodes.length;
    $('#fleetFitButton').hidden = upTo === null;

    // One mark per device on a characters axis, stacked where lengths match.
    const strip = $('#fleetStrip');
    strip.replaceChildren();
    const max = Math.max(longest + 1, (upTo || 0) + 2, 10);
    const x = (n) => `${(100 * n) / max}%`;
    const plot = el('div', 'tpl-fleet-strip-plot');
    const stacks = new Map();
    marks.forEach((m) => stacks.set(m.len, (stacks.get(m.len) || 0) + 1));
    const tallest = Math.max(...stacks.values());
    const step = Math.min(12, 84 / Math.max(tallest, 1)); // stacks stay inside the plot
    plot.style.height = `${Math.max(36, Math.min(tallest * 12, 84) + 16)}px`;

    if (upTo !== null && upTo > 0) {
      const line = el('span', 'tpl-fleet-break');
      const at = shortestShrunk === null ? upTo : (upTo + shortestShrunk) / 2;
      line.style.left = x(at);
      line.classList.toggle('is-late', at / max > 0.6); // label on the left, inside the strip
      line.append(el('span', 'tpl-fleet-break-label', `fits up to ${upTo}`));
      plot.append(line);
    }
    const level = new Map();
    // Fits below shrinks inside a stack; then file order.
    const ordered = [...marks].sort((a, b) => a.len - b.len || a.shrank - b.shrank || a.r.row - b.r.row);
    const buttons = ordered.map((m, i) => {
      const k = level.get(m.len) || 0;
      level.set(m.len, k + 1);
      const b = el('button', `tpl-fleet-mark ${m.shrank ? 'is-shrank' : 'is-fit'}`);
      b.type = 'button';
      b.style.left = x(m.len);
      b.style.bottom = `${4 + k * step}px`;
      b.tabIndex = i === 0 ? 0 : -1;
      const said = m.shrank ? '⚠ shrinks or is cut off' : '✓ fits';
      b.title = `${m.r.values.device_name}: ${plural(m.len, 'character')}, ${said}`;
      b.setAttribute('aria-label', `${b.title}. Preview it.`);
      b.addEventListener('click', () => {
        previewFleetDevice(m.r);
        $$('.tpl-fleet-mark[aria-current]').forEach((o) => o.removeAttribute('aria-current'));
        b.setAttribute('aria-current', 'true');
      });
      plot.append(b);
      return b;
    });
    plot.addEventListener('keydown', (e) => {
      const i = buttons.indexOf(document.activeElement);
      if (i < 0) return;
      const to = { ArrowRight: i + 1, ArrowUp: i + 1, ArrowLeft: i - 1, ArrowDown: i - 1, Home: 0, End: buttons.length - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      const next = buttons[Math.max(0, Math.min(buttons.length - 1, to))];
      buttons[i].tabIndex = -1;
      next.tabIndex = 0;
      next.focus();
    });

    // A quiet axis: a baseline and a few character counts.
    const axis = el('div', 'tpl-fleet-strip-axis');
    const every = max > 60 ? 20 : max > 30 ? 10 : 5;
    for (let n = 0; n <= max; n += every) {
      const tick = el('span', 'tpl-fleet-tick', String(n));
      tick.style.left = x(n);
      axis.append(tick);
    }
    strip.append(plot, axis);
  }

  // ── By building: which site's devices are in trouble ──
  function fleetBuilding(r) {
    const b = r.values?.location?.building;
    return typeof b === 'string' && b.trim() ? b.trim() : 'No building';
  }

  function drawFleetBuildings(results, total) {
    const hasBuildings = results.some((r) => fleetBuilding(r) !== 'No building');
    const groups = new Map();
    if (hasBuildings) {
      results.forEach((r) => {
        const name = fleetBuilding(r);
        if (!groups.has(name)) groups.set(name, { name, devices: 0, attention: 0 });
        const g = groups.get(name);
        g.devices += 1;
        if (r.warnings.length) g.attention += 1;
      });
    }
    // Worst share first, then the bigger building, then by name.
    const rows = [...groups.values()].sort((a, b) => b.attention / b.devices - a.attention / a.devices
      || b.devices - a.devices || a.name.localeCompare(b.name));
    $('#fleetBuildingsHeading').hidden = !rows.length;
    $('#fleetBuildings').replaceChildren(...rows.map((g) => {
      const nameCell = el('span', 'tpl-fleet-kind-name');
      nameCell.append(icon('fa-building'), ` ${g.name}`);
      nameCell.append(el('span', 'tpl-fleet-kind-detail', plural(g.devices, 'device')));
      const count = el('span', 'tpl-fleet-kind-count',
        g.attention ? `⚠ ${g.attention.toLocaleString()} of ${g.devices.toLocaleString()} need attention` : '✓ all fit');
      const li = document.createElement('li');
      li.append(fleetFilterButton(`building:${g.name}`, [nameCell, fleetMeter(g.attention, g.devices), count],
        'tpl-fleet-kind tpl-fleet-building'));
      return li;
    }));
  }

  // ── Report: the check as a CSV, in file order ──
  function csvField(v) {
    // A leading = + - @ would run as a formula in a spreadsheet, so it gets a quote mark.
    let text = String(v ?? '');
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  }

  function fleetReport() {
    const header = ['row', 'device_name', 'building', 'result', 'problems', 'warnings'];
    const rows = [...fleetResults].sort((a, b) => a.row - b.row).map((r) => [
      r.row + 2, // the CSV's own line number: the header is line 1
      typeof r.values.device_name === 'string' && r.values.device_name ? r.values.device_name : r.label,
      fleetBuilding(r) === 'No building' ? '' : fleetBuilding(r),
      r.warnings.length ? 'Needs attention' : 'Fit',
      [...new Set(r.kinds)].map((k) => (FLEET_KINDS[k] || FLEET_KINDS.other)[0]).join('; '),
      r.warnings.join(' | '),
    ]);
    const text = [header, ...rows].map((row) => row.map(csvField).join(',')).join('\r\n') + '\r\n';
    const csvName = slug((fleetFileName || 'devices').replace(/\.csv$/i, ''));
    const name = `${slug(state.template.name)}-${csvName}-report.csv`;
    saveBlob(new Blob([text], { type: 'text/csv' }), name);
    fleetStatus(`Saved ${name}: ${plural(rows.length, 'device')}${$('#fleetStale').hidden ? '' : ', from the check before your last edit'}.`);
  }

  // ── Check after each edit ──
  const FLEET_AUTO_DELAY = 1500;
  let fleetAutoTimer = null;

  function setFleetAuto(on) {
    $('#fleetAuto').checked = on;
    $('#fleetAutoState').textContent = on ? 'On' : 'Off';
    if (!on) clearTimeout(fleetAutoTimer);
    else scheduleFleetAuto();
  }

  // Called on every preview: about 1.5 s after the last edit, check again.
  // checkFleet() takes over from any check still running.
  function scheduleFleetAuto() {
    clearTimeout(fleetAutoTimer);
    if (!$('#fleetAuto')?.checked || !fleet.length || fleetSignature === null) return;
    fleetAutoTimer = setTimeout(() => {
      if (fleetTemplate() !== fleetSignature) checkFleet();
    }, FLEET_AUTO_DELAY);
  }

  function previewFleetDevice(r) {
    $$('.tpl-fleet-pick[aria-current]').forEach((b) => b.removeAttribute('aria-current'));
    const i = fleetResults.indexOf(r);
    const pick = $('#fleetSheet').children[i]?.querySelector('.tpl-fleet-pick');
    if (pick) pick.setAttribute('aria-current', 'true');
    state.values = JSON.parse(JSON.stringify(r.values));
    $('#samplePreset').value = 'custom';
    $('#sampleValues').value = JSON.stringify(state.values, null, 2);
    $('#sampleError').hidden = true;
    drawSampleFields();
    schedulePreview();
  }

  function fleetItem(r) {
    const li = document.createElement('li');
    const pick = document.createElement('button');
    pick.type = 'button';
    pick.className = 'tpl-fleet-pick';
    const img = document.createElement('img');
    img.src = r.thumb;
    img.alt = '';
    const name = document.createElement('span');
    name.className = 'tpl-fleet-name';
    name.textContent = r.label;
    const count = document.createElement('span');
    count.className = r.warnings.length ? 'rb-badge rb-badge--warn tpl-fleet-count warn'
      : 'rb-badge rb-badge--ok tpl-fleet-count';
    count.textContent = r.warnings.length
      ? `${r.warnings.length} warning${r.warnings.length > 1 ? 's' : ''}` : 'No warnings';
    pick.append(img, name, count);
    pick.addEventListener('click', () => previewFleetDevice(r));
    li.append(pick);
    if (r.warnings.length) {
      const ul = document.createElement('ul');
      ul.className = 'tpl-warnings';
      li.append(ul);
      showWarnings(r.warnings, ul);
    }
    return li;
  }

  // A browser-only copy of the device list, kept only when the designer
  // turns the switch on. Storage can be blocked, so every use is guarded.
  function rememberedFleet() {
    try {
      const saved = JSON.parse(localStorage.getItem(FLEET_KEY));
      return saved && Array.isArray(saved.devices) && saved.devices.length ? saved : null;
    } catch (err) {
      return null;
    }
  }

  function setRemember(on) {
    $('#fleetRemember').checked = on;
    $('#fleetRememberState').textContent = on ? 'On' : 'Off';
    try {
      if (on) localStorage.setItem(FLEET_KEY, JSON.stringify({ name: fleetFileName, devices: fleet }));
      else localStorage.removeItem(FLEET_KEY);
    } catch (err) {
      if (on) {
        $('#fleetRemember').checked = false;
        $('#fleetRememberState').textContent = 'Off';
        fleetStatus('Not remembered: this browser does not allow EWOK to keep it.');
      }
    }
  }

  function restoreFleet() {
    const saved = rememberedFleet();
    if (!saved) return;
    fleet = saved.devices.slice(0, FLEET_MAX);
    fleetFileName = saved.name || 'a CSV';
    fleetNote = '';
    fleetListId += 1;
    $('#fleetFitSay').replaceChildren(); // a new list: the last fit note is not about it
    $('#fleetRememberedText').textContent = `${plural(fleet.length, 'device')} from ${fleetFileName}, remembered in this browser.`;
    $('#fleetRemembered').hidden = false;
    $('#fleetRememberRow').hidden = false;
    $('#fleetRemember').checked = true;
    $('#fleetRememberState').textContent = 'On';
  }

  function bindFleet() {
    $('#fleetRemember').addEventListener('change', (e) => setRemember(e.target.checked));
    $('#fleetRememberedCheck').addEventListener('click', () => {
      $('#fleetRemembered').hidden = true;
      $('#fleetAutoRow').hidden = false;
      $('#fleetRecheck').hidden = false;
      checkFleet();
    });
    $('#fleetForget').addEventListener('click', () => {
      setRemember(false);
      fleet = [];
      $('#fleetRemembered').hidden = true;
      $('#fleetRememberRow').hidden = true;
      $('#fleetAutoRow').hidden = true;
      setFleetAuto(false);
      $('#fleetRecheck').hidden = true;
      fleetStatus('Forgotten: this browser no longer keeps the device list.');
      drawPreflight();
    });
    restoreFleet();
    $('#fleetFile').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      const devices = csvDevices(await file.text());
      if (!devices.length) {
        fleetStatus(`Not loaded: ${file.name} has no device rows under its header row.`);
        return;
      }
      fleet = devices.slice(0, FLEET_MAX);
      fleetFileName = file.name;
      fleetListId += 1;
      $('#fleetFitSay').replaceChildren();
      $('#fleetRemembered').hidden = true;
      $('#fleetRememberRow').hidden = false;
      $('#fleetAutoRow').hidden = false;
      if ($('#fleetRemember').checked) setRemember(true); // keep the new list instead
      fleetLast = null; // a new list starts a new comparison
      $('#fleetRecheck').hidden = false;
      fleetNote = devices.length > FLEET_MAX
        ? `${file.name} has ${devices.length} devices; only the first ${FLEET_MAX} are used. ` : '';
      await checkFleet();
    });
    $('#fleetRecheck').addEventListener('click', checkFleet);
    $('#fleetFitButton').addEventListener('click', fitLongestName);
    $('#fleetStaleRecheck').addEventListener('click', checkFleet);
    $('#fleetStop').addEventListener('click', stopFleet);
    $('#fleetReport').addEventListener('click', fleetReport);
    $('#fleetAuto').addEventListener('change', (e) => setFleetAuto(e.target.checked));
  }

  function slug(name) {
    return (name || 'template').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'template';
  }

  function saveBlob(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function ioStatus(text, action) {
    statusLine($('#ioStatus'), text, action);
  }

  // Opening a template replaced library assets: their old copies wait in
  // EWOK's trash, so put them back (the opened ones go to the trash instead).
  async function undoReplace(ids) {
    try {
      for (const id of ids) {
        const gone = await fetch(`/api/template/assets/${id}`, { method: 'DELETE' });
        const back = gone.ok && await fetch(`/api/template/assets/${id}/restore`, { method: 'POST' });
        if (!back || !back.ok) {
          ioStatus(`Not restored: ${back ? (await readJson(back)).error : `could not move the opened ${id} aside.`}`);
          await loadAssets();
          return;
        }
      }
      ioStatus(`Restored your library ${ids.length > 1 ? 'assets' : 'asset'} ${inWords(ids)}.`);
      await loadAssets();
      schedulePreview();
    } catch (err) {
      ioStatus('Not restored: could not reach EWOK.');
    }
  }

  // Post an opened file. A 409 names library assets the file would replace:
  // ask, then post again saying whether to replace them or keep the library's.
  async function postImport(file) {
    const send = async (replace) => {
      const form = new FormData();
      form.append('file', file);
      if (replace) form.append('replace', replace);
      const resp = await fetch('/api/template/import', { method: 'POST', body: form });
      return { resp, body: await readJson(resp) };
    };
    let sent = await send(null);
    if (sent.resp.status === 409 && sent.body.conflicts) {
      const ids = sent.body.conflicts;
      const uses = ids.flatMap((id) => assetUses(id));
      const where = uses.length ? `, used by ${inWords(uses)},` : '';
      const many = ids.length > 1;
      const yes = confirm(`${file.name} has its own ${inWords(ids)}. Replace the library's ${inWords(ids)}${where} `
        + `for every template on this computer? Cancel keeps the library's ${many ? 'copies' : 'copy'}.`);
      sent = await send(yes ? 'yes' : 'no');
    }
    return sent;
  }

  // Put a loaded template into the form: name, canvas, background, layers.
  // roleLabels: the roles as typed, keyed by variant key (none for a new or opened template).
  function loadTemplate(t, roleLabels = {}) {
    state.template = t;
    state.selected = t.layers.length ? 0 : -1;
    $('#tplName').value = t.name || '';
    const preset = $('#canvasPreset');
    const key = t.canvas ? `${t.canvas.width}x${t.canvas.height}` : '';
    const known = Array.from(preset.options).some((o) => o.value === key);
    preset.value = known ? key : 'custom';
    $('#customSize').hidden = known;
    $('#canvasWidth').value = t.canvas ? t.canvas.width : '';
    $('#canvasHeight').value = t.canvas ? t.canvas.height : '';
    applyCanvasDevices();
    const isAsset = Boolean(t.background && t.background.asset);
    $(`input[name="bgKind"][value="${isAsset ? 'asset' : 'color'}"]`).checked = true;
    $('#bgColorRow').hidden = isAsset;
    $('#bgAssetRow').hidden = !isAsset;
    if (isAsset) setAssetSelect($('#bgAsset'), t.background.asset);
    else $('#bgColor').value = (t.background.color || '#000000').slice(0, 7).toLowerCase();
    state.roleLabels = roleLabels;
    $('#personFields').checked = t.person_fields === true;
    drawSampleFields();
    $('#templateScreen').value = t.screen || '';
    applyTemplateScreen();
    if (t.roles) $('#rolesSection').open = true;
    drawVariants();
    drawLayers();
    drawProperties();
    schedulePreview();
  }

  function bindExport() {
    // The More menu closes once an item is picked, or on Escape.
    const more = $('#moreActions');
    more.querySelectorAll('.tpl-more-menu button').forEach((b) => b.addEventListener('click', () => {
      more.open = false;
    }));
    more.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && more.open) {
        more.open = false;
        more.querySelector('summary').focus();
      }
    });
    // The full-size render as a lossless PNG (the preview shown over a photo
    // is a JPEG), without the boxes and safe areas drawn over it.
    $('#downloadPreview').addEventListener('click', async () => {
      if (!state.lastRendered || $('#downloadPreview').disabled) return;
      try {
        const resp = await fetch('/api/template/preview.png', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(state.lastRendered),
        });
        if (!resp.ok) throw new Error(String(resp.status));
        saveBlob(await resp.blob(), `${slug(state.template.name)}-${slug(state.values.device_name || 'sample')}.png`);
      } catch (err) {
        sayStatus('Not downloaded: EWOK could not render the PNG. Try again after the next preview.');
      }
    });
    $('#newTemplate').addEventListener('click', () => {
      // An untouched new template has nothing to lose, so it needs no confirm.
      const untouched = JSON.stringify(state.template) === JSON.stringify(newTemplate());
      if (!untouched
        && !confirm('Start a new template? The current design is not saved unless you downloaded it.')) return;
      loadTemplate(newTemplate());
      dirty = false;
      ioStatus('Started a new template.');
    });
    $('#openTemplate').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      let body;
      try {
        const sent = await postImport(file);
        const resp = sent.resp;
        body = sent.body;
        if (!resp.ok) {
          ioStatus(`Not opened: ${body.error}${body.problems ? ' ' + body.problems.join('; ') : ''}`);
          return;
        }
        await loadAssets();
      } catch (err) {
        ioStatus('Not opened: could not reach EWOK.');
        return;
      }
      loadTemplate(body.template);
      const newIds = body.assets.filter((id) => !(body.replaced || []).includes(id));
      const added = newIds.length ? ` Added assets: ${newIds.join(', ')}.` : '';
      const replacedIds = body.replaced || [];
      const replaced = replacedIds.length
        ? ` Replaced library assets: ${replacedIds.join(', ')} (the old copies stay in the trash for a day).` : '';
      const kept = body.kept && body.kept.length ? ` Kept your library assets: ${body.kept.join(', ')}.` : '';
      const skipped = body.skipped && body.skipped.length ? ` Skipped: ${body.skipped.join('; ')}.` : '';
      ioStatus(`Opened ${file.name}.${added}${replaced}${kept}${skipped}`, replacedIds.length ? {
        text: 'Undo', label: `Put back the library's ${inWords(replacedIds)}`, run: () => undoReplace(replacedIds),
      } : null);
    });
    // Both server exports: the template goes to EWOK, a file comes back.
    // A failure, including EWOK no longer running, is said in words.
    const exportVia = (url, ext, done) => async () => {
      const t = exportable();
      let resp;
      let sha256 = null;
      try {
        resp = await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ template: t }),
        });
        if (!resp.ok) {
          const body = await readJson(resp);
          ioStatus(`Not exported: ${(body.problems || [body.error]).join('; ')}`);
          return;
        }
        sha256 = resp.headers.get('X-Template-SHA256');
        saveBlob(await resp.blob(), `${slug(t.name)}.${ext}`);
      } catch (err) {
        ioStatus('Not exported: could not reach EWOK. Is it still running?');
        return;
      }
      dirty = false;
      const file = `${slug(t.name)}.${ext}`;
      if (sha256) {
        rememberDownload(file, sha256);
        ioStatus(`Downloaded ${file} · sha256 ${sha256.slice(0, 12)} · ${clock(Date.now())}: ${done}`);
      } else {
        ioStatus(`Downloaded ${file}: ${done}`);
      }
    };
    $('#downloadPackage').addEventListener('click', exportVia('/api/template/package', 'brander.json',
      "upload it to JAWA's template store, which shows the same sha256."));
    $('#downloadBundle').addEventListener('click', exportVia('/api/template/export', 'zip',
      "copy its files into Brander's assets folder."));
    $('#downloadJson').addEventListener('click', () => {
      const t = exportable();
      saveBlob(new Blob([JSON.stringify(t, null, 2) + '\n'], { type: 'application/json' }), `${slug(t.name)}.json`);
      dirty = false;
    });
  }

  // ── Ready for JAWA? ─────────────────────────────────
  // One look before the download: does JAWA's renderer draw it, do the
  // devices fit, what does the sample render warn about, are the assets
  // there. Each line is an icon and words, with the way to it. The download
  // works whatever the lines say.

  const PREFLIGHT_ICONS = {
    ok: ['fa-circle-check', '✓'], warn: ['fa-triangle-exclamation', '!'],
    fail: ['fa-circle-xmark', '✕'], info: ['fa-circle-info', 'ⓘ'],
  };
  const KIND_WORDS = {
    contrast: 'contrast', shrank: 'text shrank', cut_off: 'text cut off', too_small: 'text too small',
    missing: 'missing value', qr: 'QR', glyph: 'missing glyph', role: 'role', other: 'other',
  };

  function showWarningsTab() {
    $('#tabWarnings').click();
    $('#stage').scrollIntoView({ block: 'nearest' });
    const first = $('#warningList button');
    if (first) first.focus({ preventScroll: true });
    closePreflight();
  }

  function showFleet(filter) {
    $('#valuesSection').open = true;
    if (filter) setFleetFilter(filter);
    $('#fleetSummary').hidden ? $('#fleetFile').closest('label, .control-group, div').scrollIntoView({ block: 'center' })
      : $('#fleetSummary').scrollIntoView({ block: 'start' });
    closePreflight();
  }

  function fleetLine() {
    if (!fleet.length) {
      return { state: 'info', text: 'Not checked against your devices', action: ['Load CSV', () => {
        showFleet();
        $('#fleetFile').click();
      }] };
    }
    if (fleetRun) return { state: 'info', text: `Checking ${plural(fleet.length, 'device')}…` };
    const n = fleetResults.length;
    if (n < fleet.length) {
      return { state: 'info', text: `Checked ${n.toLocaleString()} of ${plural(fleet.length, 'device')}`,
        action: ['Check all', checkFleet] };
    }
    if (fleetSignature !== fleetTemplate()) {
      return { state: 'info', text: 'Device check is out of date', action: ['Check again', checkFleet] };
    }
    const fit = fleetResults.filter((r) => !r.warnings.length).length;
    return fit === n
      ? { state: 'ok', text: `${fit.toLocaleString()} of ${plural(n, 'device')} fit` }
      : { state: 'warn', text: `${fit.toLocaleString()} of ${plural(n, 'device')} fit`, action: ['Show', () => showFleet('attention')] };
  }

  function warningLine(p) {
    const kinds = p.kinds.length === p.warnings.length ? p.kinds : p.warnings.map(() => 'other');
    const counts = {};
    kinds.filter((k) => k !== 'target').forEach((k) => { counts[k] = (counts[k] || 0) + 1; });
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    if (!total) return { state: 'ok', text: 'No warnings on the sample device' };
    const keys = Object.keys(counts);
    const text = keys.length === 1
      ? `${total} ${KIND_WORDS[keys[0]] || keys[0]} warning${total === 1 ? '' : 's'}`
      : `${plural(total, 'warning')}: ${keys.map((k) => `${counts[k]} ${KIND_WORDS[k] || k}`).join(', ')}`;
    return { state: 'warn', text, action: ['Show', showWarningsTab] };
  }

  function preflightLines() {
    const p = state.preflight;
    const lines = [];
    if (!p) {
      lines.push({ state: 'info', text: 'Waiting for the first render' });
    } else if (!p.rendered) {
      lines.push({ state: 'fail', text: p.offline ? 'Not rendered: could not reach EWOK' : 'Not rendered: the template has problems',
        action: p.offline ? null : ['Show', showWarningsTab] });
    } else if (p.target.renders) {
      lines.push({ state: 'ok', text: `Renders on JAWA's wallrender ${p.target.version}` });
    } else {
      lines.push({ state: 'fail', text: `Uses features JAWA's wallrender ${p.target.version} does not draw`,
        action: ['Show', showWarningsTab] });
    }
    // Text fits follow Pillow's measurements, so another Pillow than JAWA's
    // can fit a name that devices cut off.
    const pillow = p && p.rendered && p.target.pillow;
    if (pillow) {
      lines.push(pillow.matches ? { state: 'ok', text: `Same Pillow as JAWA (${pillow.jawa})` }
        : { state: 'warn', text: pillow.warning });
    }
    lines.push(fleetLine());
    if (p && p.rendered) lines.push(warningLine(p));
    const missing = missingAssetIds();
    if (!state.assetsKnown) lines.push({ state: 'info', text: 'Asset library not loaded yet' });
    else if (missing.length) {
      lines.push({ state: 'fail', text: `${missing.length === 1 ? '1 asset' : `${missing.length} assets`} missing: ${missing.join(', ')}`,
        action: ['Show', () => { closePreflight(); $('#missingAssets').scrollIntoView({ block: 'nearest' }); }] });
    } else {
      lines.push({ state: 'ok', text: usedAssetIds().length ? 'All assets present' : 'No assets to include' });
    }
    return lines;
  }

  function drawPreflight() {
    const lines = preflightLines();
    const ready = lines.every((l) => l.state === 'ok');
    $('#downloadPackageText').textContent = ready ? 'Ready: Download for JAWA' : "Download for JAWA's template store";
    $('#downloadPackage').classList.toggle('is-ready', ready);
    $('#downloadPackage i').className = `fas ${ready ? 'fa-circle-check' : 'fa-file-export'}`;
    const passed = lines.filter((l) => l.state === 'ok').length;
    $('#preflightVerdict').textContent = ready ? '✓ Ready to send to JAWA.'
      : `${passed} of ${lines.length} checks pass. The download still works.`;
    $('#preflightList').replaceChildren(...lines.map((l) => {
      const li = el('li', `tpl-preflight-line is-${l.state}`);
      const [name, glyph] = PREFLIGHT_ICONS[l.state];
      const mark = icon(name);
      mark.title = glyph;
      li.append(mark, el('span', 'tpl-preflight-text', l.text));
      if (l.action) {
        const b = el('button', 'tpl-warn-layer tpl-preflight-action', l.action[0]);
        b.type = 'button';
        b.addEventListener('click', l.action[1]);
        li.append(b);
      }
      return li;
    }));
  }

  let preflightPinned = false;

  function openPreflight(pinned) {
    if (pinned) preflightPinned = true;
    drawPreflight();
    $('#preflight').hidden = false;
    $('#preflightToggle').setAttribute('aria-expanded', 'true');
  }

  function closePreflight() {
    preflightPinned = false;
    $('#preflight').hidden = true;
    $('#preflightToggle').setAttribute('aria-expanded', 'false');
  }

  function bindPreflight() {
    const group = $('#jawaGroup');
    $('#preflightToggle').addEventListener('click', () => {
      if (preflightPinned) closePreflight(); else openPreflight(true);
    });
    // Hovering the button shows it too, where there is a pointer that hovers.
    const hovers = window.matchMedia && window.matchMedia('(hover: hover)').matches;
    if (hovers) {
      group.addEventListener('mouseenter', () => openPreflight(false));
      group.addEventListener('mouseleave', () => { if (!preflightPinned) closePreflight(); });
    }
    group.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !$('#preflight').hidden) {
        closePreflight();
        $('#preflightToggle').focus();
      }
    });
    document.addEventListener('click', (e) => {
      if (preflightPinned && !group.contains(e.target)) closePreflight();
    });
    drawPreflight();
  }

  // ── Downloads: which package is which ───────────────
  // Each download for JAWA is kept in this browser with its sha256: the
  // digest JAWA's store shows for the upload, so the two can be matched.

  const DOWNLOADS_KEY = 'ewok-downloads';
  const DOWNLOADS_MAX = 20;
  const THUMB_PX = 64;

  function readDownloads() {
    try {
      const list = JSON.parse(localStorage.getItem(DOWNLOADS_KEY) || '[]');
      return Array.isArray(list) ? list.filter((d) => d && typeof d.sha256 === 'string') : [];
    } catch (err) {
      return [];
    }
  }

  function previewThumb() {
    const img = $('#previewImage');
    if (!img.naturalWidth) return '';
    try {
      const canvas = document.createElement('canvas');
      canvas.width = THUMB_PX;
      canvas.height = Math.round((THUMB_PX * img.naturalHeight) / img.naturalWidth);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', 0.7);
    } catch (err) {
      return '';
    }
  }

  function rememberDownload(file, sha256) {
    const list = readDownloads();
    list.unshift({ file, sha256, at: Date.now(), name: state.template.name || '', thumb: previewThumb() });
    try {
      localStorage.setItem(DOWNLOADS_KEY, JSON.stringify(list.slice(0, DOWNLOADS_MAX)));
    } catch (err) {
      // Storage full or blocked: the top bar still says the sha256.
    }
  }

  const clock = (at) => new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  function when(at) {
    const d = new Date(at);
    const today = new Date();
    if (d.toDateString() === today.toDateString()) return `Today ${clock(at)}`;
    return `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${clock(at)}`;
  }

  function drawDownloads() {
    const list = readDownloads();
    const ol = $('#downloadsList');
    $('#downloadsClear').hidden = !list.length;
    if (!list.length) {
      const empty = el('li', 'tpl-downloads-empty', "No packages downloaded in this browser yet. Download for JAWA's template store adds each one here.");
      ol.replaceChildren(empty);
      return;
    }
    ol.replaceChildren(...list.map((d) => {
      const li = el('li', 'tpl-download');
      const thumb = el('div', 'tpl-download-thumb');
      if (d.thumb) {
        const img = el('img');
        img.src = d.thumb;
        img.alt = '';
        thumb.append(img);
      } else thumb.append(icon('fa-file-export'));
      const what = el('div', 'tpl-download-what');
      what.append(el('strong', 'tpl-download-file', d.file), el('span', 'tpl-download-when', when(d.at)));
      const sha = el('code', 'tpl-download-sha', `sha256 ${d.sha256.slice(0, 12)}`);
      sha.title = d.sha256;
      const copy = el('button', 'rb-btn rb-btn--ghost rb-btn--sm tpl-download-copy');
      copy.type = 'button';
      copy.append(icon('fa-copy'), ' Copy');
      copy.setAttribute('aria-label', `Copy the sha256 of ${d.file}`);
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(d.sha256);
          copy.replaceChildren(icon('fa-check'), ' Copied');
        } catch (err) {
          copy.replaceChildren('Not copied');
        }
      });
      const shaRow = el('div', 'tpl-download-sharow');
      shaRow.append(sha, copy);
      what.append(shaRow);
      li.append(thumb, what);
      return li;
    }));
  }

  function bindDownloads() {
    const dialog = $('#downloadsDialog');
    $('#showDownloads').addEventListener('click', () => {
      drawDownloads();
      dialog.showModal();
    });
    $('#downloadsClose').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (e) => { if (e.target === dialog) dialog.close(); }); // the backdrop
    $('#downloadsClear').addEventListener('click', () => {
      try {
        localStorage.removeItem(DOWNLOADS_KEY);
      } catch (err) {
        // nothing kept, nothing to clear
      }
      drawDownloads();
    });
  }

  // ── Preview tabs and layout ─────────────────────────

  function bindTabs() {
    const tabs = $$('.tpl-tabs [role="tab"]');
    const show = (tab) => {
      tabs.forEach((t) => {
        const on = t === tab;
        t.setAttribute('aria-selected', String(on));
        t.tabIndex = on ? 0 : -1;
        document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
      });
    };
    tabs.forEach((tab, i) => {
      tab.addEventListener('click', () => show(tab));
      tab.addEventListener('keydown', (e) => {
        const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
        if (!step) return;
        e.preventDefault();
        const next = tabs[(i + step + tabs.length) % tabs.length];
        show(next);
        next.focus();
      });
    });
  }

  // The sticky preview sits just under the sticky action bar, whatever its height.
  function trackBarHeight() {
    const bar = $('.tpl-actionbar');
    const set = () => document.documentElement.style.setProperty('--tpl-bar-h', `${bar.offsetHeight}px`);
    set();
    if (window.ResizeObserver) new ResizeObserver(set).observe(bar);
  }

  // Before the page scrolls, the title sits above the action bar and pushes
  // the stage down, so the CSS size (which assumes the stuck position) would
  // run past the window. Cap the image by the room actually left under the
  // stage's top; once stuck, the cap is larger than the CSS size and does nothing.
  function trackStageRoom() {
    const stage = $('#stage');
    const frame = $('.tpl-preview-frame');
    let queued = false;
    const set = () => {
      queued = false;
      const below = parseFloat(getComputedStyle(frame).paddingBottom) || 0;
      const room = Math.floor(window.innerHeight - stage.getBoundingClientRect().top - below);
      document.documentElement.style.setProperty('--tpl-stage-room', `${Math.max(240, room)}px`);
    };
    const queue = () => {
      if (!queued) { queued = true; requestAnimationFrame(set); }
    };
    set();
    window.addEventListener('scroll', queue, { passive: true });
    window.addEventListener('resize', queue);
  }

  // ── Start ──────────────────────────────────────────

  function init() {
    bindCanvas();
    bindAssets();
    bindLayerButtons();
    bindProperties();
    bindValues();
    bindSavedSamples();
    bindExport();
    bindDevices();
    bindRoles();
    bindEaNames();
    bindPersonFields();
    bindTemplateScreen();
    bindHistory();
    bindFleet();
    bindPreflight();
    bindDownloads();
    bindTabs();
    trackBarHeight();
    trackStageRoom();
    drawVariants();
    drawLayers();
    drawProperties();
    const draft = readDraft();
    if (draft) {
      // Assets first, so a background or image asset shows in its select.
      loadAssets().catch(() => {}).finally(() => restoreDraft(draft));
    } else {
      resetHistory();
      loadAssets();
      renderPreview();
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
