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
    set: null, // a template set: { canvases: [{ id, label, canvas, background?, layers }], active }
    setFrames: null, // the other canvases' last renders, by canvas id
  };

  // ── Colour fields: the swatch and its hex, kept in step ──
  // hex-field.js, shared with the photo editor. Code that sets a swatch goes
  // through setSwatch(), so the text always matches; code that reads one uses
  // colorOf(), so a #RRGGBBAA colour keeps its alpha.
  const { attachHex, setSwatch, colorOf } = window.EwokHex;

  // ── Preview ────────────────────────────────────────

  let previewTimer = null;
  let previewController = null;

  // ── Drafts ─────────────────────────────────────────
  // Each design is kept in this browser under its own key after every edit,
  // so a reload or a closed tab does not lose it, and New template or Open
  // starts another draft instead of writing over this one (newest first, in
  // DRAFTS_KEY). sessionStorage holds which draft this
  // tab is on and what it last wrote there, so a reload comes back to this
  // tab's design and says so when another tab changed it since. Leaving with
  // edits not downloaded asks first. The shelf (below) is the one list of
  // templates; past DRAFTS_MAX, drafts it has confirmed leave the browser, and
  // one it has not stays. A design that is only here and is removed waits in
  // REMOVED_KEY for KEEP_DAYS with its design under the same key.

  const LEGACY_DRAFT_KEY = 'ewok-template-draft'; // the one draft every tab shared, before drafts had ids
  const DRAFTS_KEY = 'ewok-drafts';
  const DRAFT_PREFIX = 'ewok-draft:';
  const REMOVED_KEY = 'ewok-drafts-removed';
  const TAB_KEY = 'ewok-draft-tab';
  const DRAFTS_MAX = 10;
  const DAY_MS = 24 * 3600 * 1000;
  const KEEP_DAYS = 30;
  let dirty = false;
  let draftId = null; // this tab's draft; null for a new template not edited yet
  let draftRev = null; // what this tab last wrote to it
  let theirs = null; // another tab's newer version of this draft, waiting on Load or Keep mine
  const ownRevs = new Set(); // every rev this tab wrote or loaded: a stored draft with another is another tab's

  // Also the template's folder on the shelf: lower-case letters and digits around one hyphen.
  const newDraftId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8) || '0'}`;
  const draftKey = (id) => DRAFT_PREFIX + id;

  function parseJson(text) {
    try {
      return JSON.parse(text);
    } catch (err) {
      return null;
    }
  }

  function readStored(store, key) {
    try {
      return parseJson(store.getItem(key));
    } catch (err) {
      return null; // storage blocked
    }
  }

  function readEntries(key) {
    const list = readStored(localStorage, key);
    return Array.isArray(list) ? list.filter((d) => d && typeof d.id === 'string') : [];
  }

  // Newest first: { id, name, at, thumb }, plus removedAt for a removed one
  // (and full, from before the shelf, when ten newer designs pushed it out).
  const readRemoved = () => readEntries(REMOVED_KEY);
  const isRemoved = (id) => readRemoved().some((d) => d.id === id);

  // A design in both lists (a write cut short) counts as removed.
  function readDraftList() {
    const gone = new Set(readRemoved().map((d) => d.id));
    return readEntries(DRAFTS_KEY).filter((d) => !gone.has(d.id));
  }

  // A stored draft in the shape loadTemplate takes, or null.
  function parseDraft(draft) {
    if (draft && Array.isArray(draft.layers)) draft = { template: draft, roleLabels: {} }; // the oldest shape
    if (!draft || typeof draft !== 'object' || !draft.template || !Array.isArray(draft.template.layers)) return null;
    const labels = draft.roleLabels;
    const canvases = Array.isArray(draft.canvases) && draft.canvases.length > 1 ? draft.canvases : null;
    return { template: draft.template, roleLabels: labels && typeof labels === 'object' ? labels : {},
      canvases, active: Number.isInteger(draft.active) ? draft.active : 0, rev: draft.rev || null };
  }

  const readDraft = (id) => parseDraft(readStored(localStorage, draftKey(id)));

  function rememberTab() {
    if (draftRev) ownRevs.add(draftRev);
    try {
      sessionStorage.setItem(TAB_KEY, JSON.stringify({ id: draftId, rev: draftRev }));
    } catch (err) { /* storage blocked */ }
  }

  // Role labels ride with the draft, not the template: wallrender has no field for them.
  const draftBody = () => ({ template: state.template, roleLabels: state.roleLabels,
    canvases: state.set ? state.set.canvases : null, active: state.set ? state.set.active : 0 });

  // The design as it is now and its draft: what a download holds, for its
  // version on the shelf. A copy, since an edit changes state in place.
  const downloadOf = () => ({ id: draftId, body: JSON.parse(JSON.stringify(draftBody())) });

  // The same design, whichever tab wrote it.
  const sameDesign = (a, b) => JSON.stringify([a.template, a.canvases || null, a.roleLabels || {}])
    === JSON.stringify([b.template, b.canvases || null, b.roleLabels || {}]);

  // An untouched new template has nothing to lose or keep.
  const untouched = () => !state.set && JSON.stringify(state.template) === JSON.stringify(newTemplate());

  function put(key, value) {
    const text = JSON.stringify(value);
    if (localStorage.getItem(key) !== text) localStorage.setItem(key, text);
  }

  // True when the shelf confirmed the design this browser holds: the disk has it.
  function confirmed(id) {
    const d = readDraft(id);
    return Boolean(d) && shelfEntry(id).rev === (d.rev || FIRST_REV);
  }

  // Put an entry in a list, newest first, by when it was last edited.
  function placeByDate(list, entry) {
    const before = list.findIndex((d) => !(d.at > entry.at));
    list.splice(before < 0 ? list.length : before, 0, entry);
  }

  // Write both lists; past DRAFTS_MAX the oldest drafts the shelf has leave
  // this browser (never this tab's, nor keep). Whatever moves from one list to
  // the other is in both in between, never in neither. Throws when the browser
  // will not keep it.
  function writeLists(list, removed, letGo = new Set(), keep = null) {
    for (let i = list.length - 1; i >= 0 && list.length > DRAFTS_MAX; i -= 1) {
      const { id } = list[i];
      if (id !== draftId && id !== keep && confirmed(id)) {
        list.splice(i, 1);
        localStorage.removeItem(draftKey(id));
      }
    }
    const leaving = readRemoved().filter((d) => !letGo.has(d.id) && !removed.some((r) => r.id === d.id));
    put(REMOVED_KEY, [...removed, ...leaving]);
    put(DRAFTS_KEY, list);
    if (leaving.length) put(REMOVED_KEY, removed);
    if (!removed.length) localStorage.removeItem(REMOVED_KEY);
  }

  // Write this tab's draft: an edit puts it at the front of the list, and
  // anything else leaves its place and time. Storage full: let go of drafts the
  // shelf has, which loses nothing; then of removed designs, the oldest first,
  // then of the older half of the drafts, and say so.
  function storeDraft(body, edited) {
    const list = readDraftList();
    const removed = readRemoved().filter((d) => d.id !== draftId);
    const at = list.findIndex((d) => d.id === draftId);
    const was = at < 0 ? readRemoved().find((d) => d.id === draftId) : list[at];
    const entry = { id: draftId, name: state.template.name || '', at: edited || !was ? Date.now() : was.at,
      thumb: (was && was.thumb) || (shownDrawing === drawing() ? previewThumb() : '') };
    if (at >= 0) list.splice(at, 1);
    list.splice(edited || at < 0 ? 0 : at, 0, entry);
    const least = Math.max(1, Math.ceil(list.length / 2));
    const letGo = [];
    for (;;) {
      try {
        put(draftKey(draftId), { ...body, at: entry.at });
        writeLists(list, removed, new Set(letGo.map((d) => d.id)));
        break;
      } catch (err) {
        const last = list.filter((d) => d.id !== draftId).pop(); // never the design on screen
        const safe = list.filter((d) => d.id !== draftId && confirmed(d.id)).pop();
        const out = safe || removed.pop() || (list.length > least && last);
        if (!out) return; // storage blocked, or full of other things: the tab still works
        if (list.includes(out)) list.splice(list.indexOf(out), 1);
        if (out !== safe) letGo.push(out);
        try {
          localStorage.removeItem(draftKey(out.id));
        } catch (blocked) {
          return;
        }
      }
    }
    if (letGo.length) {
      ioStatus(`This browser's storage is full, so EWOK let go of ${inWords(letGo.map(draftName))} to keep this design.`);
    }
  }

  const draftName = (d) => d.name || 'Untitled template';

  function saveDraft() {
    if (theirs) return; // held until Load or Keep mine, so neither tab's design is lost
    if (!draftId) {
      if (untouched()) return;
      draftId = newDraftId();
    }
    const body = draftBody();
    const kept = readDraft(draftId);
    const same = Boolean(kept) && sameDesign(kept, body);
    // Opening or reloading a design is not an edit: its place and time stay,
    // and one removed in another tab stays removed.
    if (same && (kept.active === body.active || isRemoved(draftId))) {
      draftRev = kept.rev;
    } else {
      draftRev = newDraftId();
      storeDraft({ ...body, rev: draftRev }, !same);
    }
    rememberTab();
    queueShelf(); // and to disk, a moment after the last edit
  }

  // What the preview draws, to tell whether the image shown is this design.
  let shownDrawing = null;
  const drawing = (t = previewable()) => JSON.stringify({ ...t, name: '' });

  // The preview shows a new render: it is the design's thumbnail, unless the
  // design changed meanwhile (its own render is on the way).
  function keepThumb(rendered) {
    shownDrawing = drawing(rendered);
    if (!draftId || theirs || shownDrawing !== drawing()) return;
    const list = readDraftList();
    const entry = list.find((d) => d.id === draftId);
    if (!entry) return;
    entry.thumb = previewThumb();
    try {
      put(DRAFTS_KEY, list);
    } catch (err) { /* storage full: the last thumbnail stays */ }
  }

  // Removed designs go for good after KEEP_DAYS, by their own date; one with
  // no date stays. Nothing goes while the clock is over a day ahead of where
  // it was when the page opened: a clock set wrong would take them all.
  function sweepRemoved() {
    if (Date.now() - (performance.timeOrigin + performance.now()) > DAY_MS) return;
    const past = (d) => Number.isFinite(d.removedAt) && Date.now() - d.removedAt > KEEP_DAYS * DAY_MS;
    dropForGood(readRemoved().filter(past).map((d) => d.id));
  }

  // Off the list first, then the design itself: only those still removed, since
  // another tab may have restored one while this tab asked.
  function dropForGood(wanted) {
    const ids = wanted.filter(isRemoved);
    if (!ids.length) return true;
    try {
      writeLists(readDraftList(), readRemoved().filter((d) => !ids.includes(d.id)));
      ids.forEach((id) => localStorage.removeItem(draftKey(id)));
      return true;
    } catch (err) {
      return false;
    }
  }

  // The one draft every tab shared before drafts had ids becomes the newest draft.
  function adoptLegacyDraft() {
    try {
      const old = parseDraft(parseJson(localStorage.getItem(LEGACY_DRAFT_KEY)));
      if (!old) return;
      const id = newDraftId();
      const list = readDraftList();
      list.unshift({ id, name: old.template.name || '', at: Date.now(), thumb: '' });
      localStorage.setItem(draftKey(id), JSON.stringify({ ...old, rev: null }));
      writeLists(list, readRemoved());
      localStorage.removeItem(LEGACY_DRAFT_KEY);
    } catch (err) { /* storage full or blocked: the old draft stays where it was */ }
  }

  // Before the shelf, ten were kept and the eleventh moved to the removed
  // ones. Nobody removed those, so they go back on the list, and from there to disk.
  function takeBackPushedOut() {
    const removed = readRemoved();
    const back = removed.filter((d) => d.full && readDraft(d.id));
    if (!back.length) return;
    const list = readDraftList();
    back.forEach(({ removedAt, full, ...entry }) => placeByDate(list, entry));
    try {
      writeLists(list, removed.filter((d) => !back.includes(d)));
    } catch (err) { /* storage full or blocked: they stay under Recently removed */ }
  }

  // forkDraft() in another tab gives a design another id and leaves its rev,
  // which no other design has: that is how a tab finds its own again.
  function forkedTo(id, rev) {
    const now = rev && readDraftList().find((d) => d.id !== id && (readDraft(d.id) || {}).rev === rev);
    return now ? now.id : null;
  }

  // The design a reloaded tab was on, when this browser holds it.
  function ownDraft(tab) {
    if (!tab || typeof tab.id !== 'string') return null;
    const kept = isRemoved(tab.id) ? null : readDraft(tab.id);
    const now = kept && kept.rev === tab.rev ? null : forkedTo(tab.id, tab.rev);
    if (now) return { id: now, draft: readDraft(now) };
    return kept && { id: tab.id, draft: kept, elsewhere: kept.rev === tab.rev ? null : 'another tab' };
  }

  // What the shelf answers within SHELF_RETRY, or null when it does not. A 404 is { gone: true }.
  async function askShelf(url) {
    try {
      const resp = await fetch(url, { signal: AbortSignal.timeout(SHELF_RETRY) });
      if (resp.status === 404) return { gone: true };
      return resp.ok ? await readJson(resp) : null;
    } catch (err) {
      return null;
    }
  }

  // The draft for a tab whose own is not in this browser: that one from the
  // shelf after a reload, else the newest here that no other browser removed.
  // { draft, say }: draft null for a new template, say what is to be told.
  async function seekDraft(tab) {
    const own = tab && typeof tab.id === 'string' ? tab.id : null;
    if (own && !isRemoved(own)) {
      const doc = await askShelf(cardUrl(own));
      const kept = doc && doc.body && parseDraft({ ...doc.body, rev: doc.rev });
      if (kept) {
        keepLocal(own, kept, doc.at);
        return { draft: { id: own, draft: kept, elsewhere: kept.rev === tab.rev ? null : 'another tab or browser' } };
      }
      // The tab stays on its design until an edit, so the next reload asks again.
      if (!doc || !doc.gone) {
        return { draft: null, say: "This tab's design could not be read from the shelf. Reload to try again, "
          + 'or look for it under Open.' };
      }
    }
    const shelf = await askShelf(SHELF_URL);
    const read = Boolean(shelf) && Array.isArray(shelf.templates);
    if (read) takeShelf(shelf);
    const there = new Set(read ? shelfData.templates.map((c) => c.id) : []);
    const gone = new Set(read ? shelfData.removed.map((r) => r.id).filter((id) => !there.has(id)) : []);
    // Edits the shelf never got are not in its trash, so a design with some still opens.
    const newest = readDraftList().find((d) => readDraft(d.id) && !(gone.has(d.id) && confirmed(d.id)));
    const say = own ? `This tab's design was removed, so this is ${newest ? 'your newest one' : 'a new template'}. `
      + 'Removed designs wait 30 days under Open, Recently removed.' : '';
    return { draft: newest ? { id: newest.id, draft: readDraft(newest.id) } : null, say };
  }

  // Start on this tab's own design after a reload, the newest in a new tab,
  // or a new template: when this browser holds none, or this tab's last New
  // template was not edited yet.
  function startDraft() {
    adoptLegacyDraft();
    takeBackPushedOut(); // before the sweep, so none of them is swept
    sweepRemoved();
    const tab = readStored(sessionStorage, TAB_KEY);
    const own = ownDraft(tab);
    const seek = !own && (tab && typeof tab === 'object' ? tab.id !== null : readDraftList().length > 0);
    // A new tab with no design in this browser opens on the shelf; a
    // reload after New template stays on the new template.
    const photo = photoWaiting();
    const blank = () => {
      resetHistory();
      renderPreview();
      startShelf(tab === null && !photo);
    };
    if (!own && !seek) {
      const library = loadAssets();
      blank();
      if (photo) library.catch(() => {}).then(() => takePhoto(photo));
      return;
    }
    const found = own ? { draft: own } : seekDraft(tab);
    // Assets first, so a background or image asset shows in its select.
    loadAssets().catch(() => {}).then(() => found).then(({ draft, say }) => {
      if (draftId || !untouched()) { // edited while the shelf was read: that design stays
        startShelf(false);
        takePhoto(photo);
        return;
      }
      if (draft) {
        restoreDraft(draft);
        startShelf(false);
      } else {
        blank();
      }
      if (say) ioStatus(say);
      takePhoto(photo);
    });
  }

  // elsewhere: who changed it since this tab last wrote it, if anyone.
  function restoreDraft({ id, draft, elsewhere }) {
    if (!showDraft(id, draft)) return;
    const what = draft.canvases ? `Restored your last draft: a set of ${draft.canvases.length} canvases.`
      : 'Restored your last draft.';
    ioStatus(elsewhere ? `${what.slice(0, -1)}, as ${elsewhere} last changed it.` : what);
  }

  // Another tab found that the shelf's copy of this tab's design was changed
  // by someone else, and gave this one a card of its own: go on with that
  // card. One waiting on Load or Keep mine still waits.
  function followFork() {
    const now = theirs ? null : forkedTo(draftId, draftRev);
    if (!now) return false;
    draftId = now;
    rememberTab();
    queueShelf();
    ioStatus('This template was also changed in another tab or browser, so yours is now a separate template. '
      + 'Both are under Open.');
    return true;
  }

  // Put a kept design in the form. False when it could not be shown.
  function showDraft(id, draft) {
    draftId = id;
    if (draft.rev) ownRevs.add(draft.rev);
    let shown = true;
    try {
      loadTemplate(draft.template, draft.roleLabels, draft.canvases, draft.active);
    } catch (err) {
      shown = false;
      draftId = null;
      loadTemplate(newTemplate());
      ioStatus('That draft could not be opened, so this is a new template.');
    }
    dirty = false; // it is kept in this browser; nothing new to lose yet
    resetHistory();
    return shown;
  }

  // New template and Open ask first. The design is safe when its draft holds
  // all of it; it is not while another tab's change waits, or when this
  // browser would not keep it.
  const currentKept = () => {
    const kept = draftId && !theirs && !isRemoved(draftId) && readDraft(draftId);
    return Boolean(kept) && sameDesign(kept, draftBody());
  };
  const replaceConfirm = () => confirm(currentKept()
    ? 'Start a new template? The current design is kept: find it under Open.'
    : 'Start a new template? The current design is not saved unless you downloaded it.');

  // The form moves to another design (New template, Open): this one stays a
  // draft of its own, and the next edit starts a new one. An edit still
  // waiting for its save goes to the shelf now.
  function leaveDraft() {
    if (currentKept() && unsaved(draftId)) left.add(draftId);
    draftId = null;
    draftRev = null;
    settleTheirs();
    rememberTab();
    queueShelf();
    sendLeft();
  }

  function settleTheirs() {
    theirs = null;
    $('#draftConflict').hidden = true;
  }

  function keepMine() {
    settleTheirs();
    draftId = newDraftId();
    saveDraft();
  }

  // This tab's draft left the list in another tab: removed, or only let go
  // because the shelf has it, which needs no words.
  async function sayRemovedElsewhere(id) {
    if (!isRemoved(id)) {
      try {
        if ((await fetch(cardUrl(id))).status !== 404) return;
      } catch (err) {
        return;
      }
    }
    if (id === draftId) ioStatus('This design was removed in another tab. Your next edit puts it back.');
  }

  // Another tab wrote this tab's draft. The same design needs nothing;
  // a different one waits on Load or Keep mine.
  function bindDrafts() {
    window.addEventListener('storage', (e) => {
      if (e.key === DRAFTS_KEY || e.key === REMOVED_KEY) {
        if ($('#shelfDialog').open && (shelfAway || e.key === REMOVED_KEY)) {
          const at = document.activeElement;
          drawShelf($('#shelfDialog').contains(at) && at.getAttribute('aria-label'));
        }
        const had = (text) => { const l = parseJson(text); return Array.isArray(l) && l.some((d) => d && d.id === draftId); };
        if (e.key === DRAFTS_KEY && draftId && had(e.oldValue) && !had(e.newValue) && !followFork()) {
          sayRemovedElsewhere(draftId);
        }
        return;
      }
      if (!draftId || e.key !== draftKey(draftId)) return;
      const other = parseDraft(parseJson(e.newValue));
      if (!other) return;
      if (sameDesign(other, draftBody())) {
        settleTheirs();
        draftRev = other.rev;
        rememberTab();
        return;
      }
      theirs = other;
      showConflict(false);
    });
    $('#draftLoad').addEventListener('click', async () => {
      const t = theirs;
      if (!t) {
        settleTheirs();
        return;
      }
      // The shelf's copy replaces this tab's design, so that is filed as a
      // version of the card first; while it can't be, nothing is loaded.
      if (t.disk && !await setAside()) {
        ioStatus('Not loaded: EWOK is not answering, so your design could not be set aside first. Try again, or Keep mine.');
        return;
      }
      settleTheirs();
      if (t.disk) keepLocal(draftId, t, t.at);
      loadTemplate(t.template, t.roleLabels, t.canvases, t.active);
      dirty = false;
      resetHistory();
      ioStatus(t.disk ? 'Loaded the template from the shelf. Yours is kept in its Versions, as “Set aside”.'
        : 'Loaded the design from the other tab.');
      $('#tplName').focus();
    });
    $('#draftKeep').addEventListener('click', () => {
      const t = theirs;
      const old = draftId;
      keepMine();
      // This browser's draft of the old card becomes the shelf's copy, so it is not sent again.
      if (t && t.disk) keepLocal(old, t, t.at);
      ioStatus(t && t.disk ? 'Kept your design as a separate template. The other one is on the shelf too.'
        : "Kept your design as a separate draft. The other tab's design is kept too.");
      $('#tplName').focus();
    });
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
    return JSON.stringify({ template: state.template, canvases: state.set ? state.set.canvases : null });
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
    const was = JSON.parse(shown);
    const active = state.set ? state.set.active : 0;
    const open = art; // the background being worked on is no step: it stays open while the one under it does
    const under = JSON.stringify([activeIndex(), editedBackground()]);
    // Labels are not in the snapshot; keep them. Stay on the same canvas when it is still there.
    loadTemplate(was.template, state.roleLabels, was.canvases, active);
    if (open && under === JSON.stringify([activeIndex(), editedBackground()])) showArt(open);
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
      if (!$('#proofSheet').hidden) return; // the design is out of sight
      // In a field, Cmd/Ctrl+Z is the browser's own undo of the typing.
      const el = e.target;
      if (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return;
      e.preventDefault();
      if (e.shiftKey) redo(); else undo();
    });
  }

  window.addEventListener('beforeunload', (e) => {
    if (!dirty && !(art && art.changed)) return;
    e.preventDefault();
    e.returnValue = '';
  });

  function schedulePreview() {
    markEdited();
    queuePreview();
  }

  // A new preview without marking the template edited (hiding a layer).
  function queuePreview() {
    if (trial && !trying()) endTrial(); // another sample device or value was picked
    drawMissing(); // an edit can add or drop a use of a missing asset
    $('.tpl-preview').classList.add('is-stale');
    stripOutcome('busy');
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

  // A response body as JSON. A body that is not JSON (Flask's HTML 500
  // page, say), or a server error with no words of its own, becomes an error
  // object in plain words, so a handler can always show a message and never
  // a bare status code. Callers put what was not done in front of it.
  const SERVER_TROUBLE = 'EWOK had a problem with that. Try again; if it keeps happening, restart EWOK.';
  async function readJson(resp) {
    let body = null;
    try {
      body = await resp.json();
    } catch (err) {
      body = null;
    }
    if (!body || typeof body !== 'object' || Array.isArray(body)) return { error: SERVER_TROUBLE };
    if (resp.status >= 500 && !body.error && !(body.problems && body.problems.length)) {
      return { ...body, error: SERVER_TROUBLE };
    }
    return body;
  }

  // What the stage renders: the canvas being edited.
  function previewable() {
    return canvasTemplate(previewBase(), activeIndex());
  }

  function previewBase() {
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

  // live: one of many while a background slider moves. Only the stage is drawn:
  // nothing else has changed.
  async function renderPreview(live = false) {
    if (previewController) previewController.abort();
    previewController = new AbortController();
    if (!live) {
      setStatus('Rendering…');
      renderSetFrames();
      checkTrial();
    }
    const sent = { template: previewable(), values: previewValues(), ...artBody() };
    try {
      const resp = await fetch('/api/template/preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...sent, stress: state.stress && !live, devices: pickedDevices(), screen: state.guide.screen,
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
      if (resp.status >= 500) {
        // EWOK itself failed (its details are in its own log): not the
        // template's fault, and worth another go.
        notRendered('EWOK had a problem making the preview, so this design was not checked.');
        setStatus('Not rendered: EWOK had a problem making the preview. Choose Try again; if it keeps happening, restart EWOK.');
        announcePreview('Preview not rendered: EWOK had a problem making the preview. Try again is next to the status.');
        state.preflight = { rendered: false, failed: true };
        drawPreflight();
        return;
      }
      if (!resp.ok) {
        showRetry(false);
        $('#downloadPreview').disabled = true; // the image shown is out of date
        state.contrastFixes = [];
        state.preflight = { rendered: false };
        showWarnings(body.problems || [body.error || 'The preview failed.'], null, null, true);
        setWarningCount(1, 'Not rendered', true);
        stripOutcome('done');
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
      shownDrawing = null; // until it is decoded
      img.decode().then(() => { if (!sent.adjust) keepThumb(sent.template); }, () => {}); // replaced by a newer render: that one keeps its own
      $('.tpl-preview').classList.remove('is-stale');
      showRetry(false);
      state.contrastFixes = render.contrast || [];
      state.preflight = { rendered: true, target: body.target, warnings: render.warnings, kinds: render.kinds || [] };
      showWarnings(render.warnings, null, inSet() ? `No warnings on ${activeEntry().label}.` : null);
      if (!live) showStress(body.renders.slice(1));
      if (body.adjust) $('#bgArt').classList.toggle('is-covered', !body.adjust.shown);
      state.lastImage = render.image;
      state.lastRendered = sent;
      $('#downloadPreview').disabled = false;
      img.onload = () => {
        drawStrip();
        drawSafeAreas();
        drawDeviceGrid();
        layoutView(); // another canvas has another size
      };
      showWarnings(render.device_warnings, $('#deviceWarnings'),
        pickedDevices().length ? 'Fits every selected device.' : 'No devices selected.');
      showIconNotes(render.icon_notes);
      drawSetWarnings();
      drawWarningTotals();
      stripOutcome('done');
      const nd = render.device_warnings.length;
      $('#tabDevices').textContent = nd ? `Devices and safe areas (${nd})` : 'Devices and safe areas';
      const shownSize = canvasSize(activeIndex());
      const size = shownSize ? `${shownSize[0]}×${shownSize[1]} ` : '';
      setStatus(`Rendered ${size}with ${previewSubject()}.`);
      drawPreflight();
    } catch (err) {
      if (err.name !== 'AbortError') {
        notRendered('EWOK is not running, so this design was not checked.');
        const cmd = document.createElement('code');
        cmd.textContent = 'uv run ewok';
        $('#previewStatus').replaceChildren('Not rendered: EWOK is not running. Start it with ', cmd,
          ' in a terminal, then choose Try again. The last preview stays below, dimmed.');
        announcePreview('Preview not rendered: EWOK is not running. Start it with uv run ewok, then choose Try again.');
        state.preflight = { rendered: false, offline: true };
        drawPreflight();
      }
    }
  }

  // A render EWOK could not answer: the last picture stays, dimmed, and
  // the badge and the Warnings tab say it was not rendered rather than
  // keeping the last render's "No warnings".
  function notRendered(why) {
    $('#downloadPreview').disabled = true; // the image shown is out of date
    $('.tpl-preview').classList.add('is-stale');
    state.contrastFixes = [];
    showWarnings([why], null, null, true);
    setWarningCount(1, 'Not rendered', true);
    stripOutcome('offline');
    showRetry(true);
  }

  // Try again beside the status line: shown when EWOK did not answer or
  // failed, hidden once a render gets an answer. Focus on it moves to the
  // status line, so it is not dropped on the page.
  function showRetry(show) {
    const btn = $('#previewRetry');
    if (!show && !btn.hidden && document.activeElement === btn) $('#previewStatus').focus();
    btn.hidden = !show;
  }

  function retryPreview() {
    clearTimeout(previewTimer);
    renderPreview();
  }

  // Back on a tab that last found EWOK stopped: try once, as Try again would.
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.preflight && (state.preflight.offline || state.preflight.failed)) retryPreview();
  });

  // What the preview shows: the picked sample device and role, in words.
  function previewSubject() {
    const preset = pickedSample($('#samplePreset').value);
    let text = preset ? `${preset.name} (${preset.values.device_name || 'no device name'})` : 'custom values';
    if (trying()) text = `the name "${trial.name}" on ${preset ? preset.name : 'custom values'}`;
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
    el.classList.toggle('rb-badge--ok', n === 0 && !blocked);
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
      appendWarning(li, w);
      const fixFrom = fix || (!target && !blocked ? sampleFix() : null);
      if (fixFrom) li.append(...contrastFixButtons(w, fixFrom));
      const alike = cvdNamed(w);
      if (alike) {
        const box = el('span', 'tpl-warn-fixes');
        box.append(fixButton('fa-eye', 'See it that way', () => {
          setCvd(alike.dataset.cvdPick);
          $('.tpl-segment [data-cvd-pick]').scrollIntoView({ block: 'nearest' });
        }));
        li.append(box);
      }
      ul.append(li);
    });
  }

  // Layers that app icons may cover on the home screen. Notes, not warnings:
  // no badge, tab or check counts them.
  function showIconNotes(notes) {
    $('#iconNotes').replaceChildren(...notes.map((note) => {
      const li = el('li', 'rb-alert rb-alert--info is-note');
      appendWarning(li, note);
      return li;
    }));
  }

  // wallrender counts layers from 0; this page numbers them from 1.
  // Each "layer N" becomes a button that selects that layer's box.
  function appendWarning(li, w) {
    // Two roles that look alike: named as typed, as on their cards.
    if (/^roles '/.test(w)) w = w.replace(/'([a-z0-9_-]+)'/g, (m, key) => `'${state.roleLabels[key] || key}'`);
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
  }

  // ── Warnings on the other canvases of a set ──
  // The stage renders the canvas being edited; set-preview renders the
  // others (renderSetFrames) and lints each, so a name cut off on the iPad
  // shows here while the iPhone is open, named by its canvas.

  // [{ k, entry, warnings, kinds }] for every other canvas rendered so far.
  function otherCanvasWarnings() {
    if (!inSet() || !state.setFrames) return [];
    return state.set.canvases.map((entry, k) => ({ k, entry, got: state.setFrames[entry.id] }))
      .filter(({ k, got }) => k !== state.set.active && got && Array.isArray(got.warnings))
      .map(({ k, entry, got }) => ({ k, entry, warnings: got.warnings, kinds: got.kinds || got.warnings.map(() => 'other') }));
  }

  // Whether an other canvas has not answered yet (just added, or switched to).
  const otherCanvasesPending = () => inSet()
    && otherCanvasWarnings().length < state.set.canvases.length - 1;

  function drawSetWarnings() {
    const ul = $('#setWarningList');
    const others = otherCanvasWarnings().filter((o) => o.warnings.length);
    ul.hidden = !others.length;
    ul.replaceChildren(...others.flatMap(({ k, entry, warnings }) => warnings.map((w) => {
      const li = el('li', 'rb-alert rb-alert--warn tpl-set-warning');
      li.append(el('strong', '', `${entry.label}: `));
      appendWarning(li, w);
      const m = /\blayer (\d+)/.exec(w);
      const go = el('button', 'tpl-warn-layer tpl-set-warning-go', `Edit on ${shortLabel(entry.label)}`);
      go.type = 'button';
      go.addEventListener('click', () => {
        pickCanvas(k);
        if (m) focusLayer(Number(m[1]));
      });
      li.append(' ', go);
      return li;
    })));
  }

  // The badge, the tab and the spoken outcome count every canvas.
  function drawWarningTotals() {
    const p = state.preflight;
    if (!p || !p.rendered) return;
    const others = otherCanvasWarnings().reduce((n, o) => n + o.warnings.length, 0);
    const n = p.warnings.length + others;
    setWarningCount(n);
    announcePreview(n ? `Preview: ${n} warning${n > 1 ? 's' : ''}${others ? `, ${others} on other canvases` : ''}.`
      : 'Preview: no warnings.');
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
        body: JSON.stringify({ template: previewable(), values: from.values(), index: i, ...artBody() }),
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
      // Worked out on the canvas being edited: on another canvas of a set,
      // its box goes back to the first canvas, so the backdrop stays linked.
      // A text placed on this canvas only gets its backdrop here only too.
      const k = activeIndex();
      let ownBox = null;
      if (k && ownField(i, 'box', k)) {
        ownBox = body.panel.box;
        body.panel.box = panelAround(state.template.layers[i].box);
      } else if (k) {
        body.panel.box = toFirstBox(body.panel.box, k);
      }
      state.template.layers.splice(i, 0, body.panel);
      insertedAt(i);
      if (ownBox) state.set.canvases[k].layers[i] = { box: ownBox };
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
    if (view.mode !== 'design') setView('design'); // the boxes are on the design
    select(i);
    const frame = $(`#overlay .tpl-boxframe[data-index="${i}"]`);
    $('#stageView').scrollIntoView({ block: 'nearest' });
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
      drawArt();
      schedulePreview();
    });
    ['#canvasWidth', '#canvasHeight'].forEach((sel) => {
      $(sel).addEventListener('input', () => {
        const w = parseInt($('#canvasWidth').value, 10);
        const h = parseInt($('#canvasHeight').value, 10);
        if (w > 0 && h > 0) {
          state.template.canvas = { width: w, height: h };
          drawArt();
          schedulePreview();
        }
      });
    });
    $$('input[name="bgKind"]').forEach((radio) => {
      radio.addEventListener('change', () => {
        const kind = $('input[name="bgKind"]:checked').value;
        $('#bgColorRow').hidden = kind !== 'color';
        $('#bgAssetRow').hidden = kind !== 'asset';
        bgStatus('');
        endArt(); // says so when changes are lost
        setEditedBackground(kind === 'same' ? null : kind === 'color'
          ? { color: colorOf($('#bgColor')) }
          : { asset: $('#bgAsset').value });
        drawArt();
        if (kind === 'asset' && !$('#bgAsset').value) return;
        schedulePreview();
      });
    });
    $('#bgColor').addEventListener('input', (e) => {
      setEditedBackground({ color: colorOf(e.target) });
      schedulePreview();
    });
    $('#bgAsset').addEventListener('change', (e) => {
      endArt();
      setEditedBackground({ asset: e.target.value });
      drawArt();
      schedulePreview();
    });
  }

  // The background the Canvas section edits: the first canvas's (the
  // template's own), or on another canvas of a set that canvas's own, where
  // none means "the same as the first canvas".
  function editedBackground() {
    const k = activeIndex();
    return k ? state.set.canvases[k].background || null : state.template.background;
  }

  function setEditedBackground(bg) {
    const k = activeIndex();
    if (!k) {
      state.template.background = bg;
      return;
    }
    const entry = state.set.canvases[k];
    if (bg) entry.background = bg; else delete entry.background;
  }

  // The Background fieldset for the canvas being edited.
  function drawBackground() {
    const k = activeIndex();
    $('#bgLegend').textContent = k ? `Background on ${activeEntry().label}` : 'Background';
    $('#bgSameLabel').hidden = !k;
    const bg = editedBackground();
    const kind = !bg ? 'same' : 'asset' in bg ? 'asset' : 'color';
    $(`input[name="bgKind"][value="${kind}"]`).checked = true;
    $('#bgColorRow').hidden = kind !== 'color';
    $('#bgAssetRow').hidden = kind !== 'asset';
    // "Same as iPhone" starts Color and Image from the first canvas's.
    const shown = bg || state.template.background || {};
    setAssetSelect($('#bgAsset'), shown.asset || '');
    setSwatch($('#bgColor'), shown.color || '#000000');
    endArt();
    drawArt();
  }

  // ── Background art: crop, darken, blur and tint ────
  // The background picture, worked on behind the layers. `art` is never in
  // the template: every render sends it beside the template (`adjust`), and
  // Save has EWOK keep the result as an ordinary asset, which then is the
  // background. EWOK notes what each was made from and how (`made` in the
  // library), so Crop and adjust starts again from the original photo.

  const ART_PLAIN = { x: 0.5, y: 0.5, zoom: 1, darken: 0, blur: 0, tint: { color: '#0B2545', strength: 0 } };
  const ART_PERCENT = { artX: 'x', artY: 'y', artZoom: 'zoom' }; // shares, shown as percent
  let art = null; // { source, settings, over, note, changed }: the one being worked on
  let artBusy = false; // one live render at a time
  let artAgain = false; // moved during it

  const assetOf = (id) => state.assets.find((a) => a.id === id);
  const artBody = () => (art ? { adjust: { source: art.source, settings: art.settings } } : {});

  const bgStatus = (text, action) => statusLine($('#bgStatus'), text, action);

  // Start on the background picture: on the photo it was made from, when that
  // is still in the library, else on the picture as it is.
  function openArt() {
    const { asset: id } = editedBackground() || {};
    const asset = assetOf(id);
    if (!asset || !canvasSize(activeIndex())) return;
    const made = asset.made;
    const again = made && assetOf(made.source) && made.original !== 'gone';
    showArt({
      source: again ? made.source : id,
      settings: clone(again ? made.settings : ART_PLAIN),
      // Only when nothing else here draws it: the same picture on another canvas keeps its look.
      over: again && assetUses(id).length < 2 ? id : null,
      note: !made || made.original === 'there' ? ''
        : again ? `${made.source} has been replaced since ${id} was made, so this is the new one.`
          : `The original, ${made.source}, is no longer in the library, so this starts from ${id} as it is.`,
      changed: Boolean(again && made.original === 'changed'),
    });
    queuePreview();
    $('#bgCropFrame').focus({ preventScroll: true });
  }

  function showArt(next) {
    art = next;
    bgStatus('');
    const img = $('#bgCropImage');
    img.onload = drawArt;
    img.src = `/api/template/assets/${art.source}/view`;
    drawArt();
  }

  // Leave it unsaved. Whoever calls this renders again.
  function endArt() {
    if (!art) return;
    const lost = art.changed;
    art = null;
    drawArt();
    markFleetStale();
    bgStatus(lost ? 'The background changes were not saved.' : '');
  }

  // The crop, as shares of the photo: utils/background_art.py's crop_box().
  function artCrop() {
    const { naturalWidth: w, naturalHeight: h } = $('#bgCropImage');
    const [cw, ch] = canvasSize(activeIndex());
    const across = Math.min(w, (h * cw) / ch) / art.settings.zoom;
    const down = (across * ch) / cw;
    return { w: across / w, h: down / h, x: (1 - across / w) * art.settings.x, y: (1 - down / h) * art.settings.y };
  }

  function drawArt() {
    const { asset: id } = editedBackground() || {};
    const size = canvasSize(activeIndex());
    $('#bgAdjust').disabled = !assetOf(id) || !size;
    $('#bgAdjust').setAttribute('aria-expanded', String(Boolean(art)));
    if (art && !size) art = null; // nothing to crop to
    $('#bgArt').hidden = !art;
    if (!art) return;
    const { settings } = art;
    $('#bgArtTitle').textContent = `Adjusting ${art.source}`;
    const shared = artShared().map((c) => shortLabel(c.label));
    const note = [art.note, shared.length ? `${inWords(shared)} ${shared.length > 1 ? 'show' : 'shows'} this same picture, cropped from its center. `
      + 'To crop the photo again there, edit that canvas and choose Image.' : ''].filter(Boolean).join(' ');
    $('#bgArtNote').textContent = note;
    $('#bgArtNote').hidden = !note;
    const percent = { artDarken: settings.darken, artBlur: settings.blur, artTint: settings.tint.strength };
    Object.entries(ART_PERCENT).forEach(([slider, key]) => { percent[slider] = settings[key] * 100; });
    Object.entries(percent).forEach(([slider, n]) => {
      const text = `${Math.round(n)}%`;
      const input = $(`#${slider}`);
      input.value = String(Math.round(n));
      input.setAttribute('aria-valuetext', text);
      $(`output[for="${slider}"]`).textContent = text;
    });
    if (colorOf($('#artTintColor')) !== settings.tint.color) setSwatch($('#artTintColor'), settings.tint.color);
    $('#artSaveText').textContent = art.over ? `Save over ${art.over}` : 'Save background';
    $('#artSaveNew').hidden = !art.over;
    drawCrop();
  }

  function drawCrop() {
    const img = $('#bgCropImage');
    const frame = $('#bgCropFrame');
    frame.hidden = !img.naturalWidth;
    if (frame.hidden) return;
    const crop = artCrop();
    Object.assign(frame.style, { left: `${crop.x * 100}%`, top: `${crop.y * 100}%`,
      width: `${crop.w * 100}%`, height: `${crop.h * 100}%` });
    // A slider whose crop has no room to move that way is off, and says so.
    [['artX', crop.w], ['artY', crop.h]].forEach(([slider, size]) => {
      $(`#${slider}`).disabled = size > 0.999;
      if (size > 0.999) $(`output[for="${slider}"]`).textContent = 'No room';
    });
    const source = assetOf(art.source);
    const [cw] = canvasSize(activeIndex());
    const real = source ? Math.max(source.width, source.height) / Math.max(img.naturalWidth, img.naturalHeight) : 1;
    const larger = cw / (crop.w * img.naturalWidth * real);
    const say = 'Drag the frame to choose the part that shows.'
      + (larger > 1.25 ? ` This part is enlarged ${larger.toFixed(1)} times, so it may look soft.` : '');
    if ($('#bgCropSay').textContent !== say) $('#bgCropSay').textContent = say;
  }

  function changeArt(change) {
    if (!art) return;
    Object.assign(art.settings, change);
    art.changed = true;
    drawArt();
    markFleetStale(); // the device check is of the background as it was
    scheduleFleetAuto();
    bgStatus('');
    liveArt();
  }

  // Render while it moves, one at a time, and always the last move.
  async function liveArt() {
    if (artBusy) {
      artAgain = true;
      return;
    }
    artBusy = true;
    $('#bgArt').dataset.busy = 'yes';
    do {
      artAgain = false;
      await renderPreview(true);
    } while (artAgain && art);
    artBusy = false;
    delete $('#bgArt').dataset.busy;
    if (!art) return;
    if (state.stress) queuePreview(); // the stress renders, once it rests
    else if (artShared().length) renderSetFrames(); // and the canvases that show the same picture
  }

  // The other canvases that show the picture being worked on: on the first
  // canvas, those with no background of their own.
  const artShared = () => (art && inSet() && !activeIndex()
    ? previewSet().canvases.slice(1).filter((c) => !c.background) : []);

  // Move the crop by a share of the photo. Where it has no room, it stays.
  function moveCrop(dx, dy, from = { ...art.settings }) {
    const crop = artCrop();
    const to = (key, size, by) => (size > 0.999 ? from[key] : Math.min(Math.max(from[key] + by / (1 - size), 0), 1));
    changeArt({ x: to('x', crop.w, dx), y: to('y', crop.h, dy) });
  }

  function dragCrop(event) {
    if (event.button !== 0 || !art) return;
    const frame = event.currentTarget;
    const from = { ...art.settings };
    const { width, height } = $('#bgCropImage').getBoundingClientRect();
    frame.setPointerCapture(event.pointerId);
    event.preventDefault(); // no text selection while dragging
    frame.focus({ preventScroll: true });
    const move = (e) => art && moveCrop((e.clientX - event.clientX) / width, (e.clientY - event.clientY) / height, from);
    const end = () => {
      frame.removeEventListener('pointermove', move);
      frame.removeEventListener('pointerup', end);
      frame.removeEventListener('pointercancel', end);
    };
    frame.addEventListener('pointermove', move);
    frame.addEventListener('pointerup', end);
    frame.addEventListener('pointercancel', end);
  }

  function cropKey(event) {
    if (!art || event.metaKey || event.ctrlKey) return;
    const dir = KEYS[event.key];
    const zoom = { '+': 0.1, '=': 0.1, '-': -0.1 }[event.key];
    if (!dir && !zoom) return;
    event.preventDefault();
    const step = event.shiftKey ? 0.05 : 0.01;
    if (dir) moveCrop(dir[0] * step, dir[1] * step);
    else changeArt({ zoom: Math.min(Math.max(art.settings.zoom + zoom, 1), 4) });
  }

  async function saveArt(asNew) {
    const [width, height] = canvasSize(activeIndex());
    const panel = $('#bgArt');
    const pressed = asNew ? $('#artSaveNew') : $('#artSave');
    const mine = art;
    const failed = (why) => {
      panel.inert = false;
      bgStatus(`Not saved: ${why}`);
      if (art === mine) pressed.focus();
    };
    panel.inert = true; // what is saved is what the sliders say
    bgStatus('Saving…');
    let body;
    try {
      const resp = await fetch('/api/template/backgrounds', jsonPost({
        source: mine.source, canvas: { width, height }, settings: mine.settings, over: asNew ? null : mine.over }));
      body = await readJson(resp);
      if (!resp.ok) {
        failed(body.error || SERVER_TROUBLE);
        return;
      }
    } catch (err) {
      failed('could not reach EWOK.');
      return;
    }
    panel.inert = false;
    state.assets = [...state.assets.filter((a) => a.id !== body.id), body];
    if (art !== mine) { // another template was opened meanwhile
      bgStatus(`Kept in the library as ${body.id}.`);
      await loadAssets();
      return;
    }
    art = null;
    setEditedBackground({ asset: body.id });
    drawBackground();
    schedulePreview();
    drawPreflight();
    $('#bgAdjust').focus();
    if (body.replaced) {
      bgStatus(`Saved over ${body.id}.`, { text: 'Undo', label: `Put the older ${body.id} back`, run: () => undoSaveOver(body.id) });
    } else {
      bgStatus(`Saved as ${body.id}. Crop and adjust changes it again, from the original photo.`);
    }
    await loadAssets();
  }

  async function undoSaveOver(id) {
    try {
      const gone = await fetch(`/api/template/assets/${id}`, { method: 'DELETE' });
      const back = gone.ok && await fetch(`/api/template/assets/${id}/restore`, { method: 'POST' });
      await loadAssets();
      schedulePreview();
      bgStatus(back && back.ok ? `The older ${id} is back.` : `Not undone: look for ${id} under Assets, Recently deleted.`);
    } catch (err) {
      bgStatus('Not undone: could not reach EWOK.');
    }
  }

  // A download holds the saved background, not the one on screen: say so
  // rather than hand over something else than the preview shows.
  function artWaits() {
    if (!art || !art.changed) return false;
    ioStatus('Not downloaded: the background changes are not saved yet. Save or cancel them first.');
    showArtPanel();
    return true;
  }

  function showArtPanel() {
    $('#canvasSection').open = true;
    $('#artSave').focus();
  }

  async function uploadBackground(file) {
    const id = await uploadAsset(file, bgStatus);
    if (!id) return;
    endArt();
    setEditedBackground({ asset: id });
    drawBackground();
    schedulePreview();
    openArt();
  }

  // The photo editor's Use as template background leaves the asset's id here
  // and opens this page, in the same tab.
  const PHOTO_KEY = 'ewok-use-background';

  function photoWaiting() {
    const id = readStored(sessionStorage, PHOTO_KEY);
    return typeof id === 'string' ? id : null;
  }

  async function takePhoto(id) {
    if (!id) return;
    try { sessionStorage.removeItem(PHOTO_KEY); } catch (err) { /* asked once more on the next load */ }
    if (!assetOf(id)) await loadAssets().catch(() => {});
    if (!assetOf(id)) {
      ioStatus(`${id} is not in the library any more, so the background is as it was.`);
      return;
    }
    recordHistory();
    setEditedBackground({ asset: id });
    drawBackground();
    schedulePreview();
    recordHistory(); // one step, so Undo takes it back
    $('#canvasSection').open = true;
    const where = inSet() ? ` on ${activeEntry().label}` : '';
    ioStatus(`${id} is now the background of ${draftName(state.template)}${where}.`,
      { text: 'Undo', label: `Undo using ${id} as the background`, run: undo });
  }

  function bindArt() {
    $('#bgAdjust').addEventListener('click', () => { if (!art) openArt(); });
    $('#bgFile').addEventListener('change', (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (file) uploadBackground(file);
    });
    Object.entries(ART_PERCENT).forEach(([slider, key]) => {
      $(`#${slider}`).addEventListener('input', (e) => changeArt({ [key]: Number(e.target.value) / 100 }));
    });
    $('#artDarken').addEventListener('input', (e) => changeArt({ darken: Number(e.target.value) }));
    $('#artBlur').addEventListener('input', (e) => changeArt({ blur: Number(e.target.value) }));
    $('#artTint').addEventListener('input', (e) => art
      && changeArt({ tint: { ...art.settings.tint, strength: Number(e.target.value) } }));
    $('#artTintColor').addEventListener('input', (e) => art
      && changeArt({ tint: { ...art.settings.tint, color: colorOf(e.target).slice(0, 7) } }));
    $('#bgCropFrame').addEventListener('pointerdown', dragCrop);
    $('#bgCropFrame').addEventListener('keydown', cropKey);
    // A click beside the frame brings its middle there.
    $('#bgCrop').addEventListener('click', (e) => {
      if (!art || e.target !== $('#bgCropImage')) return;
      const r = e.target.getBoundingClientRect();
      const crop = artCrop();
      moveCrop((e.clientX - r.left) / r.width - crop.x - crop.w / 2, (e.clientY - r.top) / r.height - crop.y - crop.h / 2);
    });
    $('#artSave').addEventListener('click', () => saveArt(false));
    $('#artSaveNew').addEventListener('click', () => saveArt(true));
    $('#artReset').addEventListener('click', () => changeArt(clone(ART_PLAIN)));
    $('#artCancel').addEventListener('click', () => {
      art.changed = false; // asked for, so nothing was lost
      endArt();
      queuePreview();
      $('#bgAdjust').focus();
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
    await loadAssetTrash();
  }

  // What was deleted or replaced, and the day each copy goes for good.
  async function loadAssetTrash() {
    loadPlaces(); // on its own: a first look reads every file, and nothing waits for it
    const resp = await fetch('/api/template/trash').catch(() => null);
    if (!resp || !resp.ok) return; // the library itself loaded; the list stays as it was
    const items = (await readJson(resp)).items || [];
    const box = $('#assetTrash');
    box.hidden = !items.length;
    $('#assetTrashCount').textContent = items.length;
    $('#assetTrashList').replaceChildren(...items.map((item) => removedRow({
      thumb: rowThumb(`/api/template/trash/${item.key}/thumb`),
      name: item.id,
      how: [`${item.slot === 'replaced' ? 'Replaced' : 'Deleted'}${item.at ? ` ${when(item.at)}` : ''}`,
        item.width && `${item.width}×${item.height}`, fileSize(item.bytes)].filter(Boolean).join(' · '),
      goes: item.goes,
      restore: () => restoreCopy(item),
      forget: () => forgetCopy(item),
    })));
  }

  // Pictures kept by an older EWOK that still say where they were taken.
  let places = { library: 0, deleted: 0 };
  let placesAsked = 0;

  async function loadPlaces() {
    const asked = ++placesAsked;
    const resp = await fetch('/api/template/positions').catch(() => null);
    if (!resp || !resp.ok || asked !== placesAsked) return; // a newer look is on its way
    places = await readJson(resp);
    const { library, deleted } = places;
    const total = library + deleted;
    const one = total === 1;
    $('#assetPlaces').hidden = !total;
    $('#assetPlacesBadge').hidden = !total;
    $('#assetPlacesBadge').textContent = `Warning: ${total} with a position`;
    $('#assetPlacesText').textContent = `${pictures(total)} still ${one ? 'says where it was' : 'say where they were'} taken${
      deleted ? ` (${library ? `${library} in the library, ${deleted}` : one ? 'it is' : 'all'} in Recently deleted)` : ''}.`;
  }

  const pictures = (n) => `${n} ${n === 1 ? 'picture' : 'pictures'}`;

  // The files are the only copies, so ask first. The server replaces one only
  // when the picture stays the same to the pixel.
  async function cleanPlaces() {
    const total = places.library + places.deleted;
    if (!confirm(`Remove the position from ${pictures(total)}? The date, the phone's name and any comments go with it. `
      + "The pictures look the same. This can't be undone.")) return;
    const button = $('#cleanPlaces');
    button.disabled = true;
    try {
      const resp = await fetch('/api/template/positions', { method: 'POST' });
      const body = await readJson(resp);
      if (!resp.ok) {
        assetStatus(`Not removed: ${body.error || SERVER_TROUBLE}`);
        return;
      }
      const left = body.failed ? ` ${pictures(body.failed)} could not be changed safely and ${body.failed === 1 ? 'is' : 'are'} as before.` : '';
      assetStatus(`Removed the position from ${pictures(body.cleaned)}.${left}`);
      await loadPlaces();
      if ($('#assetPlaces').hidden) $('#assetsSection > summary').focus(); // the button is gone
    } catch (err) {
      assetStatus('Not removed: could not reach EWOK.');
    } finally {
      button.disabled = false;
    }
  }

  const fileSize = (bytes) => (bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1e3))} KB` : `${(bytes / 1e6).toFixed(1)} MB`);

  // After a row of the list is gone: its heading, or the section's when the
  // list is empty.
  function focusAssetTrash() {
    $($('#assetTrash').hidden ? '#assetsSection > summary' : '#assetTrash > summary').focus();
  }

  // Put one copy back. An asset with the same id now goes to the list
  // itself, so ask: every template that uses the id changes.
  async function restoreCopy(item) {
    const { id } = item;
    const there = state.assets.some((a) => a.id === id);
    if (there) {
      const uses = assetUses(id);
      if (!confirm(`Put this older ${id} back${uses.length ? `, used by ${inWords(uses)}` : ''}? `
        + 'The one in the library now moves to Recently deleted.')) return;
    }
    try {
      const resp = await fetch(`/api/template/trash/${item.key}/restore${there ? '?swap=yes' : ''}`, { method: 'POST' });
      assetStatus(resp.ok ? `Restored ${id}.` : `Not restored: ${(await readJson(resp)).error}`);
      await loadAssets();
      focusAssetTrash();
      queuePreview(); // the template itself did not change
    } catch (err) {
      assetStatus('Not restored: could not reach EWOK.');
    }
  }

  async function forgetCopy(item) {
    if (!confirm(`Delete ${item.id} forever? EWOK keeps the only copy, so it can't be brought back.`)) return;
    try {
      const resp = await fetch(`/api/template/trash/${item.key}`, { method: 'DELETE' });
      assetStatus(resp.ok ? `Deleted ${item.id} forever.` : `Not deleted: ${(await readJson(resp)).error}`);
      await loadAssetTrash();
      focusAssetTrash();
    } catch (err) {
      assetStatus('Not deleted: could not reach EWOK.');
    }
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
      ...(state.set ? state.set.canvases.map((c) => (c.background || {}).asset) : []),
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
      input.accept = 'image/png,image/jpeg,.heic,.heif';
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
    const gone = (l) => l.type === 'image' && l.asset === id;
    let n = 0;
    const map = t.layers.map((l) => (gone(l) ? -1 : n++));
    t.layers = t.layers.filter((l) => !gone(l));
    remapOwn((j) => map[j]); // a set's own positions follow their layers
    if (state.set) {
      state.set.canvases.forEach((c) => {
        if (c.background && c.background.asset === id) delete c.background; // back to the first canvas's
      });
    }
    if (t.background && t.background.asset === id) {
      t.background = { color: t.background.color || '#0B2545' };
      if (!t.canvas) t.canvas = { width: 1290, height: 2796 }; // a color background needs a size
    }
    const roles = t.roles || {};
    [...Object.values(roles.variants || {}), roles.empty, roles.default].forEach((v) => {
      if (v && v.background && v.background.asset === id) delete v.background;
    });
    loadTemplate(t, state.roleLabels, state.set ? state.set.canvases : null, state.set ? state.set.active : 0);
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
    const bg = editedBackground() || {};
    setAssetSelect($('#bgAsset'), bg.asset || $('#bgAsset').value);
    if (art && state.assetsKnown && !assetOf(art.source)) {
      endArt();
      queuePreview();
    }
    drawArt();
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
    if (state.set) {
      state.set.canvases.forEach((c) => {
        if (c.background && c.background.asset === id) uses.push(`the ${c.label} background`);
      });
    }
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

  // A deleted asset waits 30 days in EWOK's trash, so Delete can be undone.
  async function undoDelete(id) {
    try {
      const resp = await fetch(`/api/template/assets/${id}/restore?from=deleted`, { method: 'POST' });
      if (!resp.ok) {
        assetStatus(`Not restored: ${(await readJson(resp)).error || SERVER_TROUBLE}`);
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
    const from = state.assets.filter((a) => a.made && a.made.source === id).map((a) => a.id);
    const why = [uses.length && `${id} is used by ${inWords(uses)}.`,
      from.length && `${inWords(from)} ${from.length > 1 ? 'were' : 'was'} made from ${id}, and can't be cropped again without it.`].filter(Boolean);
    if (why.length && !confirm(`${why.join(' ')} Delete it anyway?`)) return;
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

  // The new asset's id, or null. say: the line that tells how it went.
  async function uploadAsset(file, say = assetStatus) {
    const id = assetIdFromName(file.name);
    if (id && !confirmReplace(id)) {
      say(`Not uploaded: kept the existing asset ${id}.`);
      return null;
    }
    const replacing = Boolean(id) && state.assets.some((a) => a.id === id);
    const form = new FormData();
    form.append('file', file);
    try {
      const resp = await fetch('/api/template/assets', { method: 'POST', body: form });
      const body = await readJson(resp);
      if (!resp.ok) {
        say(`Upload failed: ${body.error}`);
        return null;
      }
      // Known at once, so a second upload of the same id asks before the library has reloaded.
      state.assets = [...state.assets.filter((a) => a.id !== body.id), body];
      say(replacing ? `Replaced asset ${body.id}.` : `Uploaded asset ${body.id}.`);
      await loadAssets();
      if (replacing) schedulePreview();
      return body.id;
    } catch (err) {
      say('Upload failed: could not reach EWOK.');
      return null;
    }
  }

  // A picture dropped anywhere on the page goes to the library. Without this
  // the browser would leave the designer to show the file. A picture dragged
  // from the page itself is not a file from outside, and a file field takes
  // its own drops.
  function bindAssetDrop() {
    const section = $('#assetsSection');
    let ours = false;
    const files = (e) => !ours && e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files')
      && !(e.target instanceof Element && e.target.matches('input[type="file"]'));
    document.addEventListener('dragstart', () => { ours = true; });
    document.addEventListener('dragend', () => { ours = false; });
    document.addEventListener('pointermove', () => { ours = false; }); // no dragend when what was dragged is gone
    document.addEventListener('dragover', (e) => {
      if (!files(e)) return;
      e.preventDefault();
      const busy = Boolean($('dialog[open]')); // a dialog covers the library
      e.dataTransfer.dropEffect = busy ? 'none' : 'copy';
      section.classList.toggle('is-dropping', !busy);
    });
    document.addEventListener('dragleave', (e) => {
      if (!e.relatedTarget) section.classList.remove('is-dropping'); // out of the window
    });
    document.addEventListener('drop', (e) => {
      section.classList.remove('is-dropping');
      if (!files(e)) return;
      e.preventDefault();
      if ($('dialog[open]')) return;
      const dropped = Array.from(e.dataTransfer.files);
      if (!dropped.length) return;
      section.open = true;
      section.scrollIntoView({ block: 'nearest' });
      if (dropped.length > 1) assetStatus('Not uploaded: drop one picture at a time.');
      else if (/\.(json|zip)$/i.test(dropped[0].name)) assetStatus('Not uploaded: that is a template file. Choose Open, then Open a file.');
      else uploadAsset(dropped[0]);
    });
  }

  function bindAssets() {
    bindAssetDrop();
    $('#cleanPlaces').addEventListener('click', cleanPlaces);
    $('#assetFile').addEventListener('change', (e) => {
      const file = e.target.files[0];
      if (!file) return;
      e.target.value = '';
      uploadAsset(file);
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
      const link = el('span', 'layer-link');
      li.append(pick, link, hide,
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
    drawLinkChip(li.querySelector('.layer-link'), i);
  }

  // On another canvas of a set: whether the layer follows the first canvas
  // (Linked) or sits somewhere of its own here, with Relink to undo that.
  // A word and a mark each, never the colour alone.
  function drawLinkChip(span, i) {
    const k = activeIndex();
    span.hidden = !k;
    if (!k) {
      span.replaceChildren();
      return;
    }
    const own = ownOn(i, k);
    const short = shortLabel(activeEntry().label);
    const what = own ? ownWhat(i, k) : '';
    const wanted = own ? `own:${short}:${what}` : `linked:${firstShort()}`;
    if (span.dataset.shows === wanted) return; // keep a focused Relink in place
    span.dataset.shows = wanted;
    if (!own) {
      const chip = el('span', 'rb-badge rb-badge--info tpl-link-chip');
      chip.append(icon('fa-link'), ` Linked`);
      chip.title = `Follows the ${firstShort()} layout`;
      span.replaceChildren(chip);
      return;
    }
    const chip = el('span', 'rb-badge rb-badge--warn tpl-link-chip', `◆ ${short} ${what}`);
    chip.title = what === 'size' ? `Sized on the ${short} only` : `Placed on the ${short} only`;
    const again = iconButton('Relink', `Relink layer ${i + 1} to the ${firstShort()} layout`, false, () => relink(i));
    again.classList.add('layer-relink');
    span.replaceChildren(chip, again);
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
  const ROW_ICONS = { Up: 'fa-arrow-up', Down: 'fa-arrow-down', Delete: 'fa-trash', Relink: 'fa-link' };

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
    revealBox(i);
  }

  function move(i, delta) {
    const layers = state.template.layers;
    const [layer] = layers.splice(i, 1);
    layers.splice(i + delta, 0, layer);
    remapOwn((j) => (j === i ? i + delta : j === i + delta ? i : j));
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
    insertedAt(i + 1);
    // Placed on this canvas only: the copy goes just below it here too.
    const k = activeIndex();
    if (ownOn(i, k)) {
      const own = clone(state.set.canvases[k].layers[i]); // its own size comes too
      const o = own.box;
      if (o) own.box = clampBox({ ...o, y: o.y + o.h + 0.02 });
      state.set.canvases[k].layers[i + 1] = own;
    }
    select(i + 1);
    schedulePreview();
    focusRow(i + 1);
  }

  function remove(i) {
    state.template.layers.splice(i, 1);
    remapOwn((j) => (j === i ? -1 : j > i ? j - 1 : j));
    state.selected = Math.min(state.selected, state.template.layers.length - 1);
    drawLayers();
    drawProperties();
    schedulePreview();
    // The layer that took its place, or the new last one.
    focusRow(Math.min(i, state.template.layers.length - 1));
  }

  // A panel's box behind a layer's box, a margin larger.
  function panelAround(b) {
    const x = Math.max(0, b.x - PANEL_MARGIN);
    const y = Math.max(0, b.y - PANEL_MARGIN);
    return { x: round(x), y: round(y),
      w: round(Math.min(1, b.x + b.w + PANEL_MARGIN) - x),
      h: round(Math.min(1, b.y + b.h + PANEL_MARGIN) - y) };
  }

  function bindLayerButtons() {
    $$('[data-add]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const layer = NEW_LAYERS[btn.dataset.add]();
        const under = current();
        if (layer.type === 'panel' && under) {
          // Behind the selected layer, a margin larger than it.
          layer.box = panelAround(under.box);
          const at = state.selected;
          const k = activeIndex();
          const own = ownField(at, 'box', k) ? panelAround(boxAt(at)) : null; // behind it here, where it sits on this canvas
          state.template.layers.splice(at, 0, layer);
          insertedAt(at);
          if (own) state.set.canvases[k].layers[at] = { box: own };
          select(at);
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
    const box = boxAt(state.selected);
    fillBox(box);
    drawBoxLegend();
    const panel = $(`#propsSection [data-kind="${layer.type}"]`);
    panel.querySelectorAll('[data-prop]').forEach((input) => {
      const value = SIZE_KEYS.includes(input.dataset.prop) ? sizeOn(state.selected, input.dataset.prop)
        : layer[input.dataset.prop];
      if (input.classList.contains('asset-select')) setAssetSelect(input, value || '');
      else if (input.type === 'checkbox') input.checked = Boolean(value);
      else if (input.type === 'color') setSwatch(input, value || defaultColor(input));
      else input.value = value === undefined ? (PROP_DEFAULTS[input.dataset.prop] ?? '') : value;
    });
  }

  function fillBox(box) {
    $$('[data-box]').forEach((input) => {
      input.value = box[input.dataset.box];
    });
    $('#boxNote').textContent = '';
  }

  // Whose box the X, Y, W and H fields edit, redrawn as soon as an edit
  // gives the layer a position of its own.
  function drawBoxLegend() {
    const k = activeIndex();
    $('#boxLegend').textContent = !k ? (inSet() ? `Box on ${state.set.canvases[0].label}, and every linked canvas` : 'Box')
      : `Box on ${activeEntry().label}${ownField(state.selected, 'box', k) ? ', its own position' : ' (changing it unlinks it)'}`;
  }

  function defaultColor(input) {
    if (input.dataset.prop === 'background') return '#ffffff';
    return current().type === 'qr' || current().type === 'panel' ? '#000000' : '#ffffff';
  }

  function bindProperties() {
    $$('[data-box]').forEach((input) => {
      const key = input.dataset.box;
      input.addEventListener('input', () => {
        const n = parseFloat(input.value);
        if (Number.isFinite(n)) {
          const i = state.selected;
          const held = heldInside(boxAt(i), key, n);
          setBox(i, { ...boxAt(i), [key]: held.value });
          // A value too small may be the first digits of one that fits: said on leaving the field.
          $('#boxNote').textContent = held.value < n ? held.words : '';
          drawBoxLegend();
          drawLayers();
          schedulePreview();
        }
      });
      // Leaving the field shows the value in use.
      input.addEventListener('change', () => {
        if (!current()) return;
        const box = boxAt(state.selected);
        const n = parseFloat(input.value);
        if (Number.isFinite(n)) $('#boxNote').textContent = heldInside(box, key, n).words;
        input.value = box[key];
      });
    });
    $$('#propsSection [data-prop]').forEach((input) => {
      const event = input.tagName === 'SELECT' || input.type === 'checkbox' ? 'change' : 'input';
      input.addEventListener(event, () => {
        const layer = current();
        const key = input.dataset.prop;
        if (activeIndex() && SIZE_KEYS.includes(key)) {
          const n = parseFloat(input.value);
          if (Number.isFinite(n)) setOwnSize(state.selected, key, n);
          else if (input.dataset.optional !== undefined) setOwnSize(state.selected, key, null);
          return;
        }
        if (input.type === 'checkbox') {
          if (input.checked) layer[key] = true; else delete layer[key];
        } else if (input.dataset.type === 'number') {
          const n = parseFloat(input.value);
          if (Number.isFinite(n)) layer[key] = n;
          else if (input.dataset.optional !== undefined) delete layer[key];
          else return;
        } else if (input.type === 'color') {
          layer[key] = colorOf(input);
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

  // A typed X, Y, W or H, held inside the canvas by changing that value only:
  // a drag may push the layer along, typing never moves what was not typed.
  // words says what happened, empty when n fits.
  function heldInside(box, key, n) {
    const other = { x: 'w', y: 'h', w: 'x', h: 'y' }[key];
    const least = key === 'w' || key === 'h' ? MIN_SIDE : 0;
    const most = Math.max(least, Math.floor((1 - box[other]) * 10000 + 1e-6) / 10000);
    const [name, beside] = [key.toUpperCase(), other.toUpperCase()];
    if (n > most) {
      const why = box[other] > 0 ? ` while ${beside} is ${box[other]}` : '';
      return { value: most, words: `${name} can be at most ${most}${why}, so ${most} is used.` };
    }
    if (n < least) return { value: least, words: `${name} can't be less than ${least}, so ${least} is used.` };
    return { value: n, words: '' };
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
      const b = boxAt(j);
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
    const b = boxAt(i);
    const k = activeIndex();
    const placed = ownField(i, 'box', k);
    const where = !k ? '' : placed ? `, ${shortLabel(activeEntry().label)} position` : `, linked to ${firstShort()}`;
    frame.classList.toggle('is-own', placed);
    Object.assign(frame.style, {
      left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%`,
    });
    frame.classList.toggle('selected', i === state.selected);
    frame.classList.toggle('tag-inside', b.y < 0.02); // no room for the tag above the box
    frame.classList.toggle('is-hidden', state.hidden.has(layer));
    frame.querySelector('.tpl-boxlabel').textContent = state.hidden.has(layer) ? `${i + 1} hidden`
      : `${i + 1}${placed ? ' ◆' : ''}`;
    frame.setAttribute('aria-label', `Layer ${i + 1} box (${layer.type}${state.hidden.has(layer) ? ', hidden' : ''}${where}): `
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
    const linked = activeIndex() && !ownField(i, 'box');
    setBox(i, box);
    if (i === state.selected) fillBox(box);
    if (linked) {
      // It just left the first canvas's layout: say so on its row and box.
      drawLayers();
      drawProperties();
      sayStatus(`Layer ${i + 1} now has its own ${shortLabel(activeEntry().label)} position. Relink puts it back on the ${firstShort()} layout.`);
    } else {
      drawOverlay();
    }
    schedulePreview();
  }

  function startDrag(event) {
    if (event.button !== 0) return;
    // Zoomed in, a box can fill a phone's view, so a finger pans there (the
    // browser scrolls) and a tap still selects.
    if (view.zoom !== 'fit' && event.pointerType !== 'mouse') return;
    const frame = event.currentTarget;
    const i = Number(frame.dataset.index);
    if (i !== state.selected) select(i);
    const stage = $('#stage').getBoundingClientRect();
    const start = { ...boxAt(i) };
    const resizing = event.target.classList.contains('tpl-resize');
    const sx = event.clientX - stage.left;
    const sy = event.clientY - stage.top;
    frame.setPointerCapture(event.pointerId);
    event.preventDefault(); // no text selection while dragging
    frame.focus({ preventScroll: true });

    function move(e) {
      const now = $('#stage').getBoundingClientRect(); // the wheel can scroll it under the pointer
      const dx = (e.clientX - now.left - sx) / stage.width;
      const dy = (e.clientY - now.top - sy) / stage.height;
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
    const b = boxAt(i);
    const box = event.altKey
      ? clampBox({ ...b, w: b.w + dir[0] * step, h: b.h + dir[1] * step })
      : clampBox(snapBox(clampBox({ ...b, x: b.x + dir[0] * step, y: b.y + dir[1] * step })));
    commitBox(i, box);
    clearTimeout(nudge.guideTimer);
    nudge.guideTimer = setTimeout(hideGuides, 800);
  }

  // ── Template sets: one design on several canvases ──
  // A set keeps the design once (state.template, laid out on the first
  // canvas) and, for each other canvas, only the boxes placed there by hand
  // (wallrender.sets). A layer with no box of its own on a canvas is linked:
  // it is laid out from the first canvas, so moving it there moves it here.
  // Dragging a box on another canvas gives it a position of its own there;
  // Relink takes that away. The stage shows the canvas being edited and
  // the other canvases are drawn beside it.

  const SET_CANVASES = JSON.parse(document.getElementById('setCanvases').textContent);
  const SET_KIND = 'wallrender-set';
  const MAX_TEXT_SIZE = 0.5; // wallrender.schema
  const SIZE_KEYS = ['size', 'min_size']; // what a canvas may size on its own (wallrender.sets.LAYOUT_FIELDS)
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const round5 = (n) => Math.round(n * 100000) / 100000;

  const inSet = () => Boolean(state.set && state.set.canvases.length > 1);
  const activeIndex = () => (inSet() ? state.set.active : 0);
  const activeEntry = () => (inSet() ? state.set.canvases[state.set.active] : null);
  // "iPad (square)" → "iPad": the words a chip and a button use.
  const shortLabel = (label) => label.replace(/\s*\(.*\)\s*$/, '') || label;
  const firstShort = () => shortLabel(state.set.canvases[0].label);

  // The first canvas's id and label, from its size, as wallrender's _wrap names it.
  function firstCanvasEntry(canvas) {
    const known = SET_CANVASES.canvases.find((c) => c.width === canvas.width && c.height === canvas.height);
    return known ? { id: known.id, label: known.label, canvas: { ...canvas }, layers: {} }
      : { id: 'canvas', label: `${canvas.width}×${canvas.height}`, canvas: { ...canvas }, layers: {} };
  }

  function canvasSize(k) {
    const c = k ? state.set.canvases[k].canvas : state.template.canvas;
    return c ? [c.width, c.height] : null;
  }

  // wallrender.sets._relayout: the same center (as fractions) and the same
  // shape in pixels, scaled so the first canvas fits inside this one.
  function relayout(layer, src, dst) {
    const [w1, h1] = src;
    const [w2, h2] = dst;
    const scale = Math.min(w2 / w1, h2 / h1);
    const b = layer.box;
    const w = Math.min(round(b.w * w1 * scale / w2), 1);
    const h = Math.min(round(b.h * h1 * scale / h2), 1);
    const clamp = (start, length) => round(Math.min(Math.max(start, 0), 1 - length));
    const out = { box: { x: clamp(b.x + b.w / 2 - w / 2, w), y: clamp(b.y + b.h / 2 - h / 2, h), w, h } };
    ['size', 'min_size'].forEach((key) => {
      if (key in layer) out[key] = Math.min(round5(layer[key] * h1 * scale / h2), MAX_TEXT_SIZE);
    });
    if ('min_size' in out && 'size' in out) out.min_size = Math.min(out.min_size, out.size);
    return out;
  }

  // How much text sizes scale from the first canvas to canvas k.
  function sizeFactor(k) {
    const [w1, h1] = canvasSize(0);
    const [w2, h2] = canvasSize(k);
    return (h1 * Math.min(w2 / w1, h2 / h1)) / h2;
  }

  // A box on canvas k back on the first canvas: the inverse of relayout, so
  // a layer added there stays linked and lands where it was placed.
  function toFirstBox(box, k) {
    const [w1, h1] = canvasSize(0);
    const [w2, h2] = canvasSize(k);
    const scale = Math.min(w2 / w1, h2 / h1);
    const w = Math.min(round(box.w * w2 / (w1 * scale)), 1);
    const h = Math.min(round(box.h * h2 / (h1 * scale)), 1);
    return clampBox({ x: box.x + box.w / 2 - w / 2, y: box.y + box.h / 2 - h / 2, w, h });
  }

  // The plain template for canvas k (wallrender.sets._merged), from a base
  // with the same layers as state.template (previewBase()).
  function canvasTemplate(base, k) {
    if (!inSet() || !k) return base;
    const entry = state.set.canvases[k];
    const t = clone(base);
    const src = canvasSize(0);
    t.canvas = { ...entry.canvas };
    if (usableBackground(entry.background)) t.background = clone(entry.background);
    t.layers.forEach((l) => Object.assign(l, relayout(l, src, canvasSize(k))));
    Object.entries(entry.layers).forEach(([i, fields]) => {
      if (t.layers[i]) Object.assign(t.layers[i], clone(fields));
    });
    return t;
  }

  // A canvas's own background that can be drawn: a color, or an image
  // that is picked and in the library. Anything else falls back to the first
  // canvas's, as wallrender draws a canvas with no background of its own.
  const usableBackground = (bg) => Boolean(bg && (bg.color || (bg.asset && !isMissing(bg.asset))));

  const ownOn = (i, k = activeIndex()) => Boolean(k && state.set.canvases[k].layers[i]);

  // Whether layer i has its own `box`, `size` or `min_size` on canvas k.
  const ownField = (i, key, k = activeIndex()) => Boolean(k && state.set.canvases[k].layers[i]
    && key in state.set.canvases[k].layers[i]);

  // What a canvas gives a layer of its own, in words: "position", "size", or both.
  function ownWhat(i, k = activeIndex()) {
    const own = (k && state.set.canvases[k].layers[i]) || {};
    const parts = [];
    if ('box' in own) parts.push('position');
    if (SIZE_KEYS.some((key) => key in own)) parts.push('size');
    return parts.join(' and ');
  }

  // A text size as the canvas being edited draws it: its own, or the first
  // canvas's scaled the way wallrender lays a linked layer out.
  function sizeOn(i, key) {
    const k = activeIndex();
    const layer = state.template.layers[i];
    if (!k) return layer[key];
    const own = state.set.canvases[k].layers[i];
    if (own && key in own) return own[key];
    return relayout(layer, canvasSize(0), canvasSize(k))[key];
  }

  // Typing a size on another canvas gives the layer a size of its own
  // there (null takes an own smallest size away). The smallest size never
  // ends above the size, so the canvas stays valid for wallrender.
  function setOwnSize(i, key, n) {
    const k = activeIndex();
    const entry = state.set.canvases[k];
    const first = !SIZE_KEYS.some((s) => ownField(i, s, k));
    const own = { ...(entry.layers[i] || {}) };
    if (n === null) delete own[key]; else own[key] = n;
    const size = 'size' in own ? own.size : sizeOn(i, 'size');
    const min = 'min_size' in own ? own.min_size : sizeOn(i, 'min_size');
    if (size !== undefined && min !== undefined && min > size) {
      if (key === 'min_size') own.min_size = size; else own.min_size = n;
    }
    if (Object.keys(own).length) entry.layers[i] = own; else delete entry.layers[i];
    drawLayers();
    schedulePreview();
    if (first && n !== null) {
      sayStatus(`Layer ${i + 1} now has its own ${shortLabel(activeEntry().label)} size. `
        + `Relink puts it back on the ${firstShort()} layout.`);
    }
  }

  // Where layer i sits on the canvas being edited.
  function boxAt(i) {
    const k = activeIndex();
    const layer = state.template.layers[i];
    if (!k) return layer.box;
    const own = state.set.canvases[k].layers[i];
    if (own && own.box) return own.box;
    return relayout(layer, canvasSize(0), canvasSize(k)).box;
  }

  // Moving a layer on the first canvas moves it everywhere it is linked;
  // on another canvas it gives the layer a position of its own there.
  function setBox(i, box) {
    const k = activeIndex();
    if (!k) {
      state.template.layers[i].box = box;
      return;
    }
    const entry = state.set.canvases[k];
    entry.layers[i] = { ...(entry.layers[i] || {}), box };
  }

  // After the layer list changes order: map(old index) → new index, or -1.
  function remapOwn(map) {
    if (!state.set) return;
    state.set.canvases.forEach((entry) => {
      const out = {};
      Object.entries(entry.layers).forEach(([i, fields]) => {
        const n = map(Number(i));
        if (n >= 0) out[n] = fields;
      });
      entry.layers = out;
    });
  }

  const insertedAt = (at) => remapOwn((j) => (j >= at ? j + 1 : j));

  // The set file for these layers (base: previewBase() or the export's).
  function setFile(base, keep = null) {
    const canvases = state.set.canvases.map((entry, k) => {
      const out = { id: entry.id, label: entry.label, canvas: { ...(k ? entry.canvas : base.canvas) }, layers: {} };
      if (k && entry.background && (entry.background.color || entry.background.asset)) out.background = clone(entry.background);
      if (k) {
        Object.entries(entry.layers).forEach(([i, fields]) => {
          const n = keep ? keep.indexOf(Number(i)) : Number(i);
          if (n >= 0) out.layers[String(n)] = clone(fields);
        });
      }
      return out;
    });
    return { kind: SET_KIND, set_version: 1, name: base.name || 'Untitled template', template: base, canvases };
  }

  // The set to download: image layers with no asset yet are left out, as
  // exportable() leaves them out, and the boxes of the rest keep their layers.
  function exportableSet() {
    const keep = state.template.layers.map((l, i) => (l.type !== 'image' || l.asset ? i : -1)).filter((i) => i >= 0);
    return setFile(exportable(), keep);
  }

  function canAdd() {
    if (!state.template.canvas) return 'Pick a canvas size first: a set lays each canvas out from it.';
    if (state.set && state.set.canvases.length >= SET_CANVASES.max) return `A set holds at most ${SET_CANVASES.max} canvases.`;
    return '';
  }

  function addCanvas(id) {
    const why = canAdd();
    if (why) {
      sayStatus(`Not added: ${why}`);
      return;
    }
    const c = SET_CANVASES.canvases.find((x) => x.id === id);
    recordHistory();
    if (!state.set) state.set = { canvases: [firstCanvasEntry(state.template.canvas)], active: 0 };
    state.set.canvases.push({ id: c.id, label: c.label, canvas: { width: c.width, height: c.height }, layers: {} });
    state.set.active = state.set.canvases.length - 1;
    afterCanvasChange();
    recordHistory();
    $('#addCanvas').open = false;
    sayStatus(`Added ${c.label}, laid out from ${state.set.canvases[0].label}. Every layer is linked: `
      + `drag one here to give it a ${shortLabel(c.label)} position.`);
    const pick = $(`#canvasPicks [data-canvas="${c.id}"]`);
    if (pick) pick.focus();
  }

  function removeCanvas() {
    const entry = activeEntry();
    if (!entry || !state.set.active) return;
    recordHistory();
    state.set.canvases.splice(state.set.active, 1);
    state.set.active = 0;
    if (state.set.canvases.length < 2) state.set = null;
    afterCanvasChange();
    recordHistory();
    sayStatus(`Removed ${entry.label}. Undo puts it back.`);
    $('#addCanvas summary').focus();
  }

  function pickCanvas(k) {
    if (!inSet() || k === state.set.active) return;
    state.set.active = k;
    saveDraft();
    afterCanvasChange(false);
  }

  // Redraw everything a canvas switch or a set change touches.
  function afterCanvasChange(edited = true) {
    applyCanvasDevices();
    drawSet();
    drawBackground();
    drawLayers();
    drawProperties();
    if (edited) schedulePreview(); else queuePreview();
  }

  function relink(i) {
    const k = activeIndex();
    if (!ownOn(i, k)) return;
    delete state.set.canvases[k].layers[i];
    drawLayers();
    drawProperties();
    schedulePreview();
    sayStatus(`Layer ${i + 1} is linked again: it follows the ${firstShort()} layout.`);
    focusRow(i);
  }

  // The tabs, the Add canvas menu and the legend, in the Layers card.
  function drawSet() {
    const set = inSet();
    const picks = $('#canvasPicks');
    picks.hidden = !set;
    $('#canvasBarLabel').hidden = !set;
    $('#setLegend').hidden = !set;
    $('#setHint').hidden = set;
    if (set) {
      picks.replaceChildren(...state.set.canvases.map((entry, k) => {
        const b = el('button', 'tpl-canvas-pick');
        b.type = 'button';
        b.dataset.canvas = entry.id;
        const on = k === state.set.active;
        b.setAttribute('aria-pressed', String(on));
        b.textContent = `${on ? '✎ ' : ''}${entry.label}`;
        b.addEventListener('click', () => pickCanvas(k));
        return b;
      }));
      const short = shortLabel(activeEntry().label);
      $$('[data-set-short]').forEach((s) => { s.textContent = state.set.active ? short : shortLabel(state.set.canvases[1].label); });
      $$('[data-set-first]').forEach((s) => { s.textContent = firstShort(); });
    }
    const removable = set && state.set.active > 0;
    $('#removeCanvas').hidden = !removable;
    if (removable) $('#removeCanvasText').textContent = `Remove ${activeEntry().label}`;
    const taken = new Set(state.set ? state.set.canvases.map((c) => c.id) : []);
    const size = state.template.canvas;
    const offered = SET_CANVASES.canvases.filter((c) => !taken.has(c.id)
      && !(size && c.width === size.width && c.height === size.height));
    const why = canAdd();
    $('#addCanvasMenu').replaceChildren(...(offered.length ? offered.map((c) => {
      const b = el('button', '', `${c.label} (${c.width}×${c.height})`);
      b.type = 'button';
      b.disabled = Boolean(why);
      if (why) b.title = why;
      b.addEventListener('click', () => addCanvas(c.id));
      return b;
    }) : [el('p', 'tpl-hint', 'Every canvas EWOK offers is in this set.')]));
    if (why && offered.length) $('#addCanvasMenu').append(el('p', 'tpl-hint', why));
    // Each canvas keeps its size while it is in a set.
    $('#canvasPreset').disabled = set;
    $('#canvasWidth').disabled = set;
    $('#canvasHeight').disabled = set;
    $('#canvasSetNote').hidden = !set;
    if (set) $('#canvasSetNote').textContent = `This template is a set of ${state.set.canvases.length} canvases: `
      + `${state.set.canvases.map((c) => c.label).join(', ')}. Each keeps its size; remove the others to change this one.`;
    drawFrames();
    drawSetSummary();
    drawExportLabels();
  }

  // The stage is the canvas being edited; the others sit beside it in set
  // order, each a button that switches to it. The stage itself never moves
  // in the page unless the order changes, so a box being dragged or focused
  // keeps its pointer and focus while the other frames update.
  function drawFrames() {
    const frames = $('#frames');
    const stageFrame = $('#stageFrame');
    const set = inSet();
    frames.classList.toggle('is-set', set);
    $('#stageCaption').hidden = !set;
    const others = set ? state.set.canvases.filter((_, k) => k !== state.set.active) : [];
    $$('#frames .tpl-frame:not(#stageFrame)').forEach((f) => {
      if (!others.some((e) => e.id === f.dataset.canvas)) f.remove();
    });
    if (!set) {
      stageFrame.style.flexGrow = '';
      return;
    }
    const ratio = (c) => (c ? c.width / c.height : 1);
    const shown = state.setFrames || {};
    const order = state.set.canvases.map((entry, k) => {
      const c = k ? entry.canvas : state.template.canvas;
      if (k === state.set.active) {
        $('#stageCaption').textContent = `✎ Editing · ${entry.label}`;
        stageFrame.style.flexGrow = String(ratio(c));
        return stageFrame;
      }
      let fig = frames.querySelector(`.tpl-frame[data-canvas="${entry.id}"]`);
      if (!fig) {
        fig = el('figure', 'tpl-frame');
        fig.dataset.canvas = entry.id;
        const pick = el('button', 'tpl-frame-pick');
        pick.type = 'button';
        pick.append(el('img'));
        pick.addEventListener('click', () => pickCanvas(state.set.canvases.findIndex((e) => e.id === entry.id)));
        fig.append(el('figcaption', 'tpl-frame-cap'), pick);
      }
      fig.style.flexGrow = String(ratio(c));
      fig.querySelector('figcaption').textContent = entry.label;
      fig.querySelector('.tpl-frame-pick').setAttribute('aria-label', `Edit positions on ${entry.label}`);
      const img = fig.querySelector('img');
      const got = shown[entry.id];
      img.classList.toggle('is-waiting', !(got && got.image));
      if (got && got.image) {
        if (img.getAttribute('src') !== got.image) img.src = got.image;
        img.alt = `${entry.label}: ${got.description}`;
        img.removeAttribute('width');
        img.removeAttribute('height');
      } else {
        img.removeAttribute('src');
        img.alt = `${entry.label}: rendering…`;
        img.width = 120;
        img.height = Math.round(120 / ratio(c));
      }
      return fig;
    });
    const now = Array.from(frames.children);
    if (order.some((f, n) => now[n] !== f)) {
      // Put the other frames around the stage without moving the stage.
      const at = order.indexOf(stageFrame);
      order.slice(0, at).forEach((f) => stageFrame.before(f));
      order.slice(at + 1).forEach((f) => frames.append(f));
    }
  }

  // Under the frames: what is shared, and what each other canvas places itself.
  function drawSetSummary() {
    $('#setFoot').hidden = !inSet();
    if (!inSet()) return;
    const n = state.template.layers.length;
    const parts = state.set.canvases.slice(1).map((entry) => {
      const owns = Object.values(entry.layers);
      const placed = owns.filter((f) => 'box' in f).length;
      const sized = owns.filter((f) => SIZE_KEYS.some((key) => key in f)).length;
      return `${entry.label}: ${placed} own position${placed === 1 ? '' : 's'}`
        + `${sized ? `, ${sized} own size${sized === 1 ? '' : 's'}` : ''}, ${n - owns.length} linked`;
    });
    $('#setSummary').textContent = `✓ Words, colours and QR data shared by every canvas · ${parts.join(' · ')}`;
  }

  // The download buttons say what a set gives: one .zip, a template per canvas.
  function drawExportLabels() {
    const n = inSet() ? state.set.canvases.length : 0;
    $('#downloadSetText').textContent = `Download set (.zip, ${n} templates)`;
    $('#downloadBundleText').textContent = n ? `Download set for Brander's assets folder (.zip, ${n} templates)`
      : "Download for Brander's assets folder (.zip)";
    $('#downloadJsonText').textContent = n ? 'Set JSON only' : 'Template JSON only';
  }

  let setController = null;

  // The set the frames render: like previewBase(), a canvas background
  // missing from the library is left out (that canvas shows the first's).
  function previewSet() {
    const tset = setFile(previewBase());
    tset.canvases.forEach((c) => {
      if (c.background && !usableBackground(c.background)) delete c.background;
    });
    return tset;
  }

  // The canvases beside the stage, rendered by wallrender from the set
  // itself (sets.expand), so they show what each device gets.
  async function renderSetFrames() {
    if (!inSet()) return;
    if (setController) setController.abort();
    setController = new AbortController();
    const active = activeEntry().id;
    try {
      const resp = await fetch('/api/template/set-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          set: previewSet(), values: previewValues(), skip: [active], ...(artShared().length ? artBody() : {}),
        }),
        signal: setController.signal,
      });
      const body = await readJson(resp);
      if (!resp.ok) {
        $('#setSummary').textContent = `✕ Not rendered: ${(body.problems || [body.error]).join('; ')}`;
        return;
      }
      state.setFrames = Object.fromEntries(body.canvases.map((c) => [c.id, c]));
      drawFrames();
      drawSetSummary();
      drawSetWarnings();
      drawWarningTotals();
      drawPreflight();
    } catch (err) {
      if (err.name !== 'AbortError') $('#setSummary').textContent = '✕ Not rendered: could not reach EWOK.';
    }
  }

  function bindSet() {
    const menu = $('#addCanvas');
    menu.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && menu.open) {
        menu.open = false;
        menu.querySelector('summary').focus();
      }
    });
    $('#removeCanvas').addEventListener('click', removeCanvas);
  }

  // ── Devices: safe-area guides and the device grid ──

  function pickedDevices() {
    return $$('.device-pick:checked').map((c) => c.value);
  }

  // The picks follow the canvas preset (its data-devices) until the user
  // ticks or unticks a device; after that their choice is kept.
  let devicesTouched = false;

  function applyCanvasDevices() {
    const size = inSet() ? canvasSize(activeIndex()) : null;
    const option = size ? $(`#canvasPreset option[value="${size[0]}x${size[1]}"]`) : $('#canvasPreset').selectedOptions[0];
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
    drawMock(); // the same device, orientation and screen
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
      if (state.guide.device) view.device = null; // On device follows this pick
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

  // ── How the preview is shown: zoom, and On device ──
  // Only the way it looks on this page: none of it is in the template, a
  // draft, a render or a download. The design (the stage with its boxes) or
  // the device drawing sits in #stageView, which scrolls when zoomed in. At
  // 100% one pixel of the render is one CSS pixel, as in a browser showing
  // the PNG; the boxes are placed in percent, so they follow every size.

  const view = { mode: 'design', zoom: 'fit', device: null }; // device: picked On device; null follows the guide
  const ZOOMS = ['fit', '50', '100'];

  const zoomScale = () => (view.zoom === 'fit' ? 0 : Number(view.zoom) / 100);
  const wallpaper = () => (view.mode === 'device' ? $('.tpl-mock-wall') : $('#stage'));

  // The point of the wallpaper in the middle of the view, as fractions.
  function viewMiddle() {
    const v = $('#stageView').getBoundingClientRect();
    const w = wallpaper().getBoundingClientRect();
    return [(v.left + v.width / 2 - w.left) / w.width, (v.top + v.height / 2 - w.top) / w.height];
  }

  function centerView([x, y]) {
    const box = $('#stageView');
    const [nowX, nowY] = viewMiddle();
    const w = wallpaper().getBoundingClientRect();
    box.scrollLeft += (x - nowX) * w.width;
    box.scrollTop += (y - nowY) * w.height;
  }

  function selectedMiddle() {
    if (!current()) return [0.5, 0.5];
    const b = boxAt(state.selected);
    return [b.x + b.w / 2, b.y + b.h / 2];
  }

  function layoutView() {
    const scale = zoomScale();
    const device = view.mode === 'device';
    const box = $('#stageView');
    const img = $('#previewImage');
    $('#frames').classList.toggle('is-solo', device || scale > 0);
    box.classList.toggle('is-zoomed', scale > 0);
    box.classList.toggle('is-device', device);
    $('#stage').hidden = device;
    $('#mock').hidden = !device;
    $('#mockPicks').hidden = !device;
    const sized = scale > 0 && img.naturalWidth > 0;
    img.style.width = sized ? `${img.naturalWidth * scale}px` : '';
    img.style.height = sized ? `${img.naturalHeight * scale}px` : '';
    if (device) $('#mock').style.width = scale ? `${mockBody().width * scale}px` : '';
    if (scale) {
      // A stop for the keyboard, whose arrows scroll it.
      box.tabIndex = 0;
      box.setAttribute('role', 'group');
      box.setAttribute('aria-label', `Preview at ${view.zoom}%. Arrow keys pan.`);
    } else {
      ['tabindex', 'role', 'aria-label'].forEach((name) => box.removeAttribute(name));
    }
    $$('[data-view]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.view === view.mode)));
    $$('[data-zoom]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.zoom === view.zoom)));
    measureRoom(); // the pickers push the picture down
    drawZoomNote();
  }

  function drawZoomNote() {
    const device = view.mode === 'device';
    const img = $('#previewImage');
    const touch = window.matchMedia('(pointer: coarse)').matches;
    const whose = device ? 'the device’s pixels' : 'the real pixels';
    let text = '';
    const more = [];
    if (view.zoom !== 'fit') {
      const size = view.zoom === '50' ? `Half of ${whose}.` : device ? 'The device’s real pixels.' : 'The real pixels.';
      text = `${size} ${touch ? 'Swipe' : 'Drag or scroll'} to pan.`;
      if (!touch) more.push('Click the preview, then the arrow keys pan it; + and − zoom, 0 fits.');
      else if (!device) more.push('Go back to Fit to drag a box.');
      if (/^data:image\/jpeg/.test(img.getAttribute('src') || '')) more.push('Over a photo this preview is a JPEG; Download preview PNG is exact.');
    } else if (img.naturalWidth) {
      const part = device ? $('.tpl-mock-screen').clientWidth / mockBody().screen[0] : img.clientWidth / img.naturalWidth;
      if (part) text = `${Math.round(part * 100)}% of ${whose}`;
    }
    if (device) more.push('The frame, clock and icons are EWOK’s drawing. They are never in a download.');
    $('#viewHint').textContent = more.join(' ');
    $('#viewHint').hidden = !more.length;
    if ($('#zoomNote').textContent !== text) $('#zoomNote').textContent = text;
  }

  // Zooming in from Fit starts at the selected layer; after that the middle stays.
  function setZoom(zoom) {
    if (zoom === view.zoom) return;
    const at = view.zoom === 'fit' ? selectedMiddle() : viewMiddle();
    const onView = document.activeElement === $('#stageView');
    view.zoom = zoom;
    layoutView();
    if (zoom === 'fit') {
      if (onView) $('[data-zoom="fit"]').focus({ preventScroll: true });
    } else {
      centerView(at);
    }
  }

  function setView(mode) {
    if (mode === view.mode) return;
    view.mode = mode;
    drawMock();
    layoutView();
    if (view.zoom !== 'fit') centerView(selectedMiddle());
  }

  // A layer picked in the list comes into a zoomed view it is outside of.
  function revealBox(i) {
    const frame = $(`#overlay .tpl-boxframe[data-index="${i}"]`);
    if (view.zoom === 'fit' || view.mode !== 'design' || !frame) return;
    const v = $('#stageView').getBoundingClientRect();
    const r = frame.getBoundingClientRect();
    if (r.right <= v.left || r.left >= v.right || r.bottom <= v.top || r.top >= v.bottom) centerView(selectedMiddle());
  }

  // Hold and drag the wallpaper itself. A finger scrolls by the browser.
  function startPan(event) {
    const box = $('#stageView');
    if (view.zoom === 'fit' || event.button !== 0 || event.pointerType !== 'mouse') return;
    if (event.target === box || event.target.closest('.tpl-boxframe')) return; // a scrollbar, or a layer's box
    const from = { x: event.clientX + box.scrollLeft, y: event.clientY + box.scrollTop };
    box.setPointerCapture(event.pointerId);
    box.classList.add('is-panning');
    const pan = (e) => {
      box.scrollLeft = from.x - e.clientX;
      box.scrollTop = from.y - e.clientY;
    };
    const end = () => {
      box.classList.remove('is-panning');
      box.removeEventListener('pointermove', pan);
      ['pointerup', 'pointercancel'].forEach((type) => box.removeEventListener(type, end));
    };
    box.addEventListener('pointermove', pan);
    ['pointerup', 'pointercancel'].forEach((type) => box.addEventListener(type, end));
  }

  function zoomKey(event) {
    if (event.ctrlKey || event.metaKey || event.altKey) return; // the browser's own zoom
    const step = { '+': 1, '=': 1, '-': -1 }[event.key];
    if (!step && event.key !== '0') return;
    event.preventDefault();
    const at = ZOOMS.indexOf(view.zoom) + (step || -ZOOMS.length);
    setZoom(ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, at))]);
  }

  // The red-green colour-blind view: a filter over the preview's pictures
  // (template.css), so nothing renders again. Like the zoom, it is only how
  // this page shows the wallpaper: never in the template, a draft or a download.
  function setCvd(kind) {
    $('#templateEditor').dataset.cvd = kind;
    $$('[data-cvd-pick]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.cvdPick === kind)));
    const { name, about } = $(`[data-cvd-pick="${kind}"]`).dataset;
    const note = $('#cvdNote');
    note.hidden = !name;
    note.textContent = name ? `About how it looks with ${name} (${about}), by the simulation of Machado and others, 2009. Most people with red-green color blindness see a little more than this. The template and its downloads keep their true colors.` : '';
  }

  // The kind a "look alike" warning names, for its "See it that way" button.
  const cvdNamed = (w) => (/red-green color blindness/.test(w)
    ? $$('[data-cvd-pick][data-name]').find((b) => w.includes(b.dataset.name)) : null);

  function bindView() {
    const box = $('#stageView');
    $$('[data-cvd-pick]').forEach((b) => b.addEventListener('click', () => setCvd(b.dataset.cvdPick)));
    $$('[data-zoom]').forEach((b) => {
      b.addEventListener('click', () => setZoom(b.dataset.zoom));
      b.addEventListener('keydown', zoomKey);
    });
    $$('[data-view]').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
    box.addEventListener('keydown', zoomKey);
    box.addEventListener('pointerdown', startPan);
    box.addEventListener('dragstart', (e) => e.preventDefault()); // the picture is panned, not dragged out
    $('#mockDevice').addEventListener('change', (e) => {
      view.device = e.target.value;
      drawMock();
      layoutView();
    });
    $('#mockTurn').addEventListener('change', (e) => {
      state.guide.orientation = e.target.value;
      $('#guideOrientation').value = e.target.value;
      drawSafeAreas();
      layoutView();
    });
    $('#mockScreen').addEventListener('change', (e) => {
      $('#guideScreen').value = e.target.value;
      $('#guideScreen').dispatchEvent(new Event('change')); // the one Screen picker, shown twice
    });
    if (window.ResizeObserver) {
      const sizes = new ResizeObserver(drawZoomNote);
      sizes.observe($('#previewImage'));
      sizes.observe($('#mock'));
    }
    setInterval(tickMock, 1000);
    layoutView();
  }

  // The device drawing: a frame, the wallpaper cropped as iOS crops it, and a
  // lock or home screen of EWOK's own shapes (no Apple artwork) laid out
  // inside the profile's zones. Sizes are in units of the screen (template.css).

  const SVG = 'http://www.w3.org/2000/svg';
  const SHAPES = {
    torch: 'M8 2h8v3l-2 4v11a2 2 0 0 1-4 0V9L8 5z',
    camera: 'M4 7h4l1.5-2h5L16 7h4a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 20 19H4a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 4 7zm8 2.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z',
    signal: 'M2 15h4v4H2zM8 12h4v7H8zM14 9h4v10h-4zM20 5h4v14h-4z',
    battery: 'M1 7h19v10H1zM21.5 10H23v4h-1.5z',
  };

  function shape(name) {
    const svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    const path = document.createElementNS(SVG, 'path');
    path.setAttribute('d', SHAPES[name]);
    path.setAttribute('fill-rule', 'evenodd');
    svg.append(path);
    return svg;
  }

  function mockPick() {
    const p = profile(view.device || state.guide.device || pickedDevices()[0]) || DEVICES[0];
    const turn = p.rotates ? state.guide.orientation : 'portrait';
    const [w, h] = screenSize(p, turn);
    // A phone this short has a home button under its screen.
    const kind = p.family === 'ipad' ? 'tablet' : h / w < 2 ? 'button' : 'phone';
    return { p, turn, w, h, kind, screen: state.guide.screen };
  }

  // The frame around the screen, in the screen's own pixels.
  function mockBody() {
    const { w, h, kind } = mockPick();
    const side = Math.min(w, h) * { phone: 0.04, tablet: 0.045, button: 0.055 }[kind];
    const end = kind === 'button' ? w * 0.24 : side;
    return { width: w + 2 * side, height: h + 2 * end, side, end, screen: [w, h] };
  }

  const mockParts = {
    status: () => {
      const bar = el('div', 'tpl-mock-status');
      const right = el('span', 'tpl-mock-signs');
      right.append(shape('signal'), shape('battery'));
      bar.append(el('span', 'tpl-mock-now'), right);
      return bar;
    },
    icons: (n) => Array.from({ length: n }, () => el('span', 'tpl-mock-icon')),
    button: (name) => {
      const b = el('span', 'tpl-mock-button');
      b.append(shape(name));
      return b;
    },
  };

  const MOCK_ZONES = {
    Clock: () => [mockParts.status(), el('span', 'tpl-mock-date'), el('span', 'tpl-mock-time')],
    'Status bar': () => [mockParts.status()],
    Controls: (kind) => (kind === 'button' ? [el('span', 'tpl-mock-hint', 'Press home to open')]
      : [mockParts.button('torch'), el('span', 'tpl-mock-line'), mockParts.button('camera')]),
    Dock: (kind) => {
      const dock = el('div', 'tpl-mock-dock');
      dock.append(...mockParts.icons(kind === 'tablet' ? 7 : 4));
      return [dock];
    },
  };

  function mockArea(cls, [x0, y0, x1, y1]) {
    const area = el('div', cls);
    Object.assign(area.style, {
      left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%`,
    });
    return area;
  }

  function buildMock({ p, turn, kind, screen }) {
    const { width, height, side, end } = mockBody();
    const glass = mockArea('tpl-mock-screen', [side / width, end / height, 1 - side / width, 1 - end / height]);
    const wall = el('img', 'tpl-mock-wall');
    wall.alt = '';
    glass.append(wall);
    const zones = p.zones[turn][screen];
    zones.forEach((z) => {
      const area = mockArea('tpl-mock-zone', z.box);
      area.dataset.zone = z.label;
      area.append(...(MOCK_ZONES[z.label] ? MOCK_ZONES[z.label](kind) : []));
      glass.append(area);
    });
    if (screen === 'home') {
      // A full page of icons, between the status bar and the dock.
      const [cols, rows] = kind !== 'tablet' ? [4, 6] : turn === 'portrait' ? [5, 6] : [6, 5];
      const top = Math.max(...zones.filter((z) => z.box[1] === 0).map((z) => z.box[3]));
      const bottom = Math.min(...zones.filter((z) => z.box[1] > 0).map((z) => z.box[1]));
      const grid = mockArea('tpl-mock-grid', [0, top, 1, bottom]);
      grid.style.gridTemplateColumns = `repeat(${cols}, auto)`;
      grid.append(...mockParts.icons(cols * rows));
      glass.append(grid);
    }
    const body = el('div', 'tpl-mock-body');
    if (kind === 'phone') glass.append(el('span', 'tpl-mock-eye'));
    body.append(glass);
    if (kind === 'button') body.append(el('span', 'tpl-mock-home'));
    const mock = $('#mock');
    mock.dataset.kind = kind;
    mock.style.setProperty('--mock-ratio', String(width / height));
    mock.replaceChildren(body);
  }

  let mockShown = ''; // the device, orientation and screen drawn now

  function drawMock() {
    if (view.mode !== 'device') return;
    const pick = mockPick();
    const { p, turn, screen } = pick;
    $('#mockDevice').value = p.id;
    $('#mockTurn').value = turn;
    $('#mockTurn').disabled = !p.rotates;
    $('#mockScreen').value = screen;
    const key = [p.id, turn, screen].join();
    if (key !== mockShown) {
      buildMock(pick);
      mockShown = key;
      layoutView();
    }
    const img = $('#previewImage');
    const src = img.getAttribute('src');
    const wall = $('.tpl-mock-wall');
    if (img.naturalWidth) {
      // What iOS does: fill the screen, center, crop the rest.
      const [x0, y0, x1, y1] = visibleRegion(img.naturalWidth, img.naturalHeight, pick.w, pick.h);
      Object.assign(wall.style, {
        width: `${100 / (x1 - x0)}%`, height: `${100 / (y1 - y0)}%`,
        left: `${(-100 * x0) / (x1 - x0)}%`, top: `${(-100 * y0) / (y1 - y0)}%`,
      });
    }
    if (src && wall.getAttribute('src') !== src) {
      wall.src = src;
      wall.decode().then(inkMock, () => {}); // replaced by a newer render: that one inks it
    }
    $('#mock').setAttribute('aria-label', `${p.name}${p.rotates ? ` (${turn})` : ''}, ${screen} screen. ${img.alt}`);
    tickMock();
  }

  // Dark words where the wallpaper behind a zone is light, as iOS does.
  function inkMock() {
    const wall = $('.tpl-mock-wall');
    if (!wall || !wall.naturalWidth) return;
    const { p, turn, w, h, screen } = mockPick();
    const [vx0, vy0, vx1, vy1] = visibleRegion(wall.naturalWidth, wall.naturalHeight, w, h);
    const dot = document.createElement('canvas');
    dot.width = 8;
    dot.height = 8;
    const ctx = dot.getContext('2d', { willReadFrequently: true });
    p.zones[turn][screen].forEach((z) => {
      const [x0, y0, x1, y1] = z.box;
      const area = $(`.tpl-mock-zone[data-zone="${z.label}"]`);
      if (!area) return;
      ctx.drawImage(wall, (vx0 + x0 * (vx1 - vx0)) * wall.naturalWidth, (vy0 + y0 * (vy1 - vy0)) * wall.naturalHeight,
        (x1 - x0) * (vx1 - vx0) * wall.naturalWidth, (y1 - y0) * (vy1 - vy0) * wall.naturalHeight, 0, 0, 8, 8);
      const px = ctx.getImageData(0, 0, 8, 8).data;
      let light = 0;
      for (let n = 0; n < px.length; n += 4) light += 0.2126 * px[n] + 0.7152 * px[n + 1] + 0.0722 * px[n + 2];
      area.classList.toggle('is-light', light / 64 > 170);
    });
  }

  function tickMock() {
    if (view.mode !== 'device') return;
    const now = new Date();
    const time = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).formatToParts(now)
      .filter((part) => part.type !== 'dayPeriod').map((part) => part.value).join('').trim();
    const date = now.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' });
    const say = (sel, text) => $$(sel).forEach((e) => { if (e.textContent !== text) e.textContent = text; });
    say('.tpl-mock-time', time);
    say('[data-zone="Status bar"] .tpl-mock-now', time);
    say('.tpl-mock-date', date);
  }

  // ── Role variants ──────────────────────────────────

  // Same rule as wallrender.roles.normalize_role and Brander's role images.
  const roleKey = (text) => String(text || '').replace(/\s+/g, '').toLowerCase();

  function previewValues() {
    const values = trying() ? { ...state.values, device_name: trial.name } : state.values;
    if (!state.template.roles || state.previewRole === null) return values;
    return { ...values, role: state.previewRole };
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
    setAssetSelect(asset, b.asset || '');
    const colorField = attachHex(color, `${title} background color`, { alpha: true });
    setSwatch(color, b.color || '#0b2545');
    const showBg = () => {
      colorField.hidden = bg.value !== 'color';
      asset.hidden = bg.value !== 'asset';
    };
    showBg();
    const applyBg = () => {
      showBg();
      if (bg.value === 'color') variant.background = { color: colorOf(color) };
      else if (bg.value === 'asset' && asset.value) variant.background = { asset: asset.value };
      else delete variant.background;
      onChange();
    };
    [bg, color, asset].forEach((el) => el.addEventListener('change', applyBg));
    color.addEventListener('input', applyBg);
    bgLabel.append(bg);
    li.append(bgLabel, colorField, asset);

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
  // Remove moves a device here with removedAt, for KEEP_DAYS, the same as
  // removed designs.
  const SAMPLES_REMOVED_KEY = 'ewok-sample-devices-removed';
  const SAMPLES_MAX = 30;
  let savedSamples = readSavedSamples();

  function readSampleList(key) {
    const list = readStored(localStorage, key);
    return Array.isArray(list) ? list.filter((d) => d && typeof d.name === 'string' && d.name.trim()
      && d.values && typeof d.values === 'object' && !Array.isArray(d.values)) : [];
  }

  // Each has a number, n, that it keeps while removed: the list is in that
  // order, so each comes back to its own place. An older EWOK gave none.
  function readSavedSamples() {
    let last = 0;
    return readSampleList(SAMPLES_KEY).slice(0, SAMPLES_MAX).map((d) => {
      last = Number.isInteger(d.n) && d.n > last ? d.n : last + 1;
      return { ...d, n: last };
    });
  }

  // The last removed first. One that is in both lists (a write cut short) is
  // saved, not removed. Those past KEEP_DAYS go, by the rules of sweepRemoved().
  function readRemovedSamples() {
    const all = readSampleList(SAMPLES_REMOVED_KEY);
    const ahead = Date.now() - (performance.timeOrigin + performance.now()) > DAY_MS;
    const left = all.filter((d) => ahead || !(Number.isFinite(d.removedAt) && Date.now() - d.removedAt > KEEP_DAYS * DAY_MS));
    if (left.length !== all.length) writeRemovedSamples(left);
    const same = (a, b) => a.n === b.n && JSON.stringify(a.values) === JSON.stringify(b.values);
    return left.filter((d) => !savedSamples.some((s) => same(s, d)));
  }

  function writeRemovedSamples(list) {
    try {
      if (list.length) localStorage.setItem(SAMPLES_REMOVED_KEY, JSON.stringify(list));
      else localStorage.removeItem(SAMPLES_REMOVED_KEY);
      return true;
    } catch (err) {
      return false;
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
    const removed = readRemovedSamples();
    $('#samplesRemoved').hidden = !removed.length;
    $('#samplesRemovedCount').textContent = removed.length;
    $('#samplesRemovedList').replaceChildren(...removed.map((d) => {
      const dated = Number.isFinite(d.removedAt);
      return removedRow({
        name: d.name,
        how: [`Removed${dated ? ` ${when(d.removedAt)}` : ''}`, d.values.device_name].filter(Boolean).join(' · '),
        goes: dated ? d.removedAt + KEEP_DAYS * DAY_MS : null,
        restore: () => restoreSample(d),
        forget: () => forgetSample(d),
      });
    }));
  }

  // The list changed: the pick stays on the same device, or becomes Custom
  // (the preview keeps its values) when that one is gone.
  function redrawSamples(before) {
    const pick = $('#samplePreset').value;
    if (!pick.startsWith('saved-')) {
      drawSavedSamples(pick);
      return;
    }
    const { n } = before[Number(pick.slice(6))] || {};
    const at = savedSamples.findIndex((d) => d.n === n);
    drawSavedSamples(at < 0 ? 'custom' : `saved-${at}`);
  }

  const focusSample = (label) => [...$$('.tpl-saved-samples button')].find((b) => b.getAttribute('aria-label') === label)?.focus();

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

  // On the removed list first, then off this one: in both for a moment, never in neither.
  function removeSample(i) {
    const before = savedSamples;
    const sample = before[i];
    const waiting = readRemovedSamples();
    if (!writeRemovedSamples([{ ...sample, removedAt: Date.now() }, ...waiting])
      || !writeSavedSamples(before.filter((_, j) => j !== i))) {
      savedSay('Not removed: this browser does not allow EWOK to change it.');
      return;
    }
    redrawSamples(before);
    statusLine($('#savedSampleStatus'), `Removed "${sample.name}". It can be restored for ${KEEP_DAYS} days.`,
      { text: 'Undo', label: `Undo removing ${sample.name}`, run: () => restoreSample(sample) });
    focusSample(`Undo removing ${sample.name}`);
  }

  // Back in its own place, by its number.
  function restoreSample({ n, name }) {
    const waiting = readRemovedSamples();
    const found = waiting.find((d) => d.n === n && d.name === name);
    if (!found) { // restored or deleted in another tab
      drawSavedSamples();
      return;
    }
    if (savedSamples.some((d) => d.name === name)) {
      savedSay(`Not restored: "${name}" is the name of another saved device. Rename that one first.`);
      return;
    }
    if (savedSamples.length >= SAMPLES_MAX) {
      savedSay(`Not restored: ${SAMPLES_MAX} devices are saved already. Remove one first.`);
      return;
    }
    const before = savedSamples;
    const { removedAt, ...sample } = found;
    if (!writeSavedSamples([...before, sample].sort((a, b) => a.n - b.n))) {
      savedSay('Not restored: this browser does not allow EWOK to keep it.');
      return;
    }
    writeRemovedSamples(waiting.filter((d) => d !== found));
    redrawSamples(before);
    savedSay(`Restored "${name}".`);
    focusSample(`Rename ${name}`);
  }

  function forgetSample({ n, name }) {
    if (!confirm(`Delete ${name} forever? It can't be brought back.`)) return;
    const gone = (d) => d.n === n && d.name === name;
    const waiting = readRemovedSamples(); // as it is now: another tab may have restored it meanwhile
    if (!waiting.some(gone)) savedSay(`Not deleted: "${name}" was restored or deleted in another tab.`);
    else if (!writeRemovedSamples(waiting.filter((d) => !gone(d)))) savedSay('Not deleted: this browser does not allow EWOK to change it.');
    else savedSay(`Deleted "${name}" forever.`);
    drawSavedSamples();
    ($('#samplesRemoved').hidden ? $('#saveSample') : $('#samplesRemoved > summary')).focus();
  }

  function saveSample(name) {
    const values = JSON.parse(JSON.stringify(state.values));
    const at = savedSamples.findIndex((d) => d.name === name);
    const list = savedSamples.slice();
    if (at >= 0) list[at] = { ...list[at], values };
    else if (list.length >= SAMPLES_MAX) {
      savedSay(`Not saved: ${SAMPLES_MAX} devices are saved already. Remove one first.`);
      return false;
    } else list.push({ name, values, n: Math.max(0, ...[...list, ...readRemovedSamples()].map((d) => d.n || 0)) + 1 });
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
    window.addEventListener('storage', (e) => { // saved or removed in another tab
      if (e.key !== SAMPLES_KEY && e.key !== SAMPLES_REMOVED_KEY) return;
      const before = savedSamples;
      savedSamples = readSavedSamples();
      redrawSamples(before);
    });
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

  const FLEET_MAX = 300;
  const FLEET_KEY = 'ewok-fleet';
  let fleet = [];
  let fleetLines = []; // the line each device starts on in its file
  let fleetFileName = '';
  let fleetNote = ''; // said before each result, such as rows left out

  // The rows of a CSV that are not blank, each { line, fields } with the line
  // it starts on in the file. A quoted field may hold commas, quotes ("") and
  // newlines; a quote inside an unquoted field (Lobby 55" TV) is a character.
  // openLine: where a quoted field starts that never ends, or that ends in the
  // middle of a later line's text. The rows after it can't be told apart.
  function parseCsv(text) {
    const rows = [];
    let fields = [];
    let field = '';
    let line = 1;
    let rowLine = 1;
    let quoteLine = 1;
    let quoted = false;
    let closed = false; // this field's quotes have ended
    let openLine = null;
    const endField = () => { fields.push(field); field = ''; closed = false; };
    const endRow = () => {
      endField();
      if (fields.some((f) => f.trim())) rows.push({ line: rowLine, fields });
      fields = [];
    };
    for (let i = 0; i < text.length; i += 1) {
      const ch = text[i];
      const newline = ch === '\n' || (ch === '\r' && text[i + 1] !== '\n');
      if (quoted) {
        if (ch !== '"') field += ch;
        else if (text[i + 1] === '"') { field += '"'; i += 1; } else { quoted = false; closed = true; }
      } else if (ch === '"' && !closed && !field.trim()) {
        quoted = true;
        quoteLine = line;
      } else if (ch === ',') endField();
      else if (newline) {
        endRow();
        rowLine = line + 1;
      } else if (ch !== '\r') {
        if (closed && ch.trim() && line > quoteLine && !openLine) openLine = quoteLine;
        field += ch;
      }
      if (newline) line += 1;
    }
    if (quoted && !openLine) openLine = quoteLine;
    endRow();
    return { rows, openLine };
  }

  // Value objects from CSV text, each with its line in the file: the header
  // row gives the keys, and a dotted key ("location.building") becomes a
  // nested value.
  function csvDevices(text) {
    const { rows: [header, ...rows], openLine } = parseCsv(text.replace(/^﻿/, ''));
    const keys = (header ? header.fields : []).map((k) => k.trim());
    const devices = rows.map(({ fields }) => {
      const values = {};
      keys.forEach((k, i) => {
        if (!k) return;
        const v = (fields[i] || '').trim();
        setPath(values, k, k === 'jss_id' && /^\d+$/.test(v) ? Number(v) : v);
      });
      return values;
    });
    return { devices, lines: rows.map((r) => r.line), openLine };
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
  // For words that also go in the proof sheet's PDF, whose one font has no
  // Japanese, Chinese or Arabic: the reader's own English, or plain English.
  const ENGLISH = [...navigator.languages.filter((lang) => /^en\b/i.test(lang)), 'en'];
  const plural = (n, word) => `${n.toLocaleString(ENGLISH)} ${word}${n === 1 ? '' : 's'}`;
  let fleetResults = [];
  let fleetFilter = 'all';
  let fleetSignature = null; // the template as last checked, to tell when the results go out of date
  let fleetCanvases = null; // a set's canvases as last checked ([{ label }]), or null for one template

  // What the check sees: in a set, every canvas (so switching canvases does
  // not make the results out of date); otherwise the template. The name is
  // not drawn, so renaming does not make the results out of date either.
  // A background being worked on goes along once it is changed, as the stage
  // shows it; until then it looks like the one in the template.
  function fleetTemplate() {
    const adjusting = art && art.changed ? artBody() : {};
    if (inSet()) {
      const tset = previewSet();
      delete tset.name;
      delete tset.template.name;
      return JSON.stringify({ set: tset, ...adjusting, ...(adjusting.adjust ? { adjust_canvas: activeIndex() } : {}) });
    }
    const t = previewable();
    delete t.name;
    return JSON.stringify({ template: t, ...adjusting });
  }

  // "iPad: " before a warning from a set's check; nothing for one template.
  const fleetWhere = (k) => (fleetCanvases && k !== null ? `${shortLabel(fleetCanvases[k].label)}: ` : '');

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
  // "Need attention" at each complete check of one list this session, for the
  // sparkline: the newest TREND_MAX, each { n (which check), attention }.
  const TREND_MAX = 20;
  let fleetTrend = { listId: null, checks: [] };
  let trendAt = null; // the point pointed at or moved to; null is the latest
  let fleetResultsListId = null; // the list the results on screen are from
  let fleetLeftOut = 0; // rows past FLEET_MAX, never checked
  let readySeen = false; // the banner has made its entrance for this run of good checks
  let readyAsked = false; // a download was started from the banner
  let fleetChecked = null; // the template as last checked, for layer names
  let fleetShown = null; // the list the results are from: { asked, note, at, name, unsaved }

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
      if (m) issues.push({ layer: Number(m[1]), kind: r.kinds[j] || 'other', canvas: r.where[j] });
    });
    return issues;
  }

  // One device's answer as the page keeps it: a set's per-canvas warnings
  // become one list, with the canvas of each in `where` (null for one template).
  function fleetResult(r) {
    if (!r.canvases) return { ...r, kinds: r.kinds || [], where: r.warnings.map(() => null) };
    const out = { ...r, warnings: [], kinds: [], where: [] };
    r.canvases.forEach((c, k) => c.warnings.forEach((w, j) => {
      out.warnings.push(w);
      out.kinds.push(c.kinds[j] || 'other');
      out.where.push(k);
    }));
    return out;
  }

  async function checkFleet() {
    if (!fleet.length) return;
    if (fleetRun) fleetRun.controller.abort(); // a newer check takes over
    const run = { controller: new AbortController(), stopped: false };
    fleetRun = run;
    const devices = fleet;
    const lines = fleetLines;
    const listId = fleetListId;
    const note = fleetNote.trim();
    const name = state.template.name;
    const signature = fleetTemplate();
    const subject = JSON.parse(signature);
    const template = subject.set ? subject.set.template : subject.template;
    let canvases = subject.set ? subject.set.canvases : null;
    const results = [];
    let readablePx = null;
    let failure = null;
    $('#fleetRecheck').disabled = true;
    $('#fleetStaleRecheck').disabled = true;
    $('#fleetProof').disabled = true;
    const onCanvases = canvases ? ` on ${canvases.length} canvases` : '';
    fleetStatus(`${fleetNote}Checking ${plural(devices.length, 'device')}${onCanvases}…`);
    showFleetProgress(0, devices.length);
    drawPreflight(); // a check is running: takes the "ready" banner down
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
            body: JSON.stringify({ ...subject, devices: devices.slice(start, start + FLEET_CHUNK),
              first: start + 1, lines: lines.slice(start, start + FLEET_CHUNK) }),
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
          if (body.canvases) canvases = body.canvases;
          body.results.forEach((r, i) => {
            const result = { ...fleetResult(r), values: devices[start + i], row: lines[start + i] };
            result.issues = fleetIssues(result);
            results.push(result);
          });
          showFleetProgress(results.length, devices.length);
          fleetShown = { asked: devices.length, note, at: Date.now(), name, unsaved: Boolean(subject.adjust) };
          fleetResultsListId = listId;
          showFleetResults(results, template, signature, readablePx, null, canvases);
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
        $('#fleetProof').disabled = false;
        if (!$('#proofSheet').hidden) drawProof(); // a check after an edit, answered with the sheet open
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
    fleetResultsListId = listId;
    if (fleetTrend.listId !== listId) fleetTrend = { listId, checks: [] };
    const last = fleetTrend.checks[fleetTrend.checks.length - 1];
    fleetTrend.checks = [...fleetTrend.checks, { n: last ? last.n + 1 : 1, attention: counts.attention }].slice(-TREND_MAX);
    trendAt = null;
    showFleetResults(results, template, signature, readablePx, previous, canvases);
    fleetLast = { listId, counts };
    const warned = counts.attention;
    fleetStatus(`${fleetNote}Checked ${plural(n, 'device')}${onCanvases}: ${warned ? `${warned} with warnings, listed first` : 'no warnings'}.`
      + ' Pick a device to preview it.');
  }

  function showFleetResults(results, template, signature, readablePx, previous, canvases = null) {
    fleetSignature = signature;
    fleetChecked = template;
    fleetCanvases = canvases && canvases.length > 1 ? canvases : null;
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

  // The canvases a problem shows on (of one layer, if given), in words:
  // "iPad", "iPhone and iPad". Empty for one template.
  function fleetKindCanvases(results, kind, layer = null) {
    if (!fleetCanvases) return '';
    const on = new Set();
    results.forEach((r) => {
      if (layer === null) r.kinds.forEach((k, j) => { if (k === kind) on.add(r.where[j]); });
      else r.issues.forEach((x) => { if (x.layer === layer && x.kind === kind) on.add(x.canvas); });
    });
    return inWords(fleetCanvases.map((c, k) => (on.has(k) ? shortLabel(c.label) : null)).filter(Boolean));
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

  // ── Trend: "need attention", check by check ──
  const needWords = (n) => `${n.toLocaleString()} ${n === 1 ? 'needs' : 'need'} attention`;
  const TREND = { width: 200, height: 44, pad: 7 };

  function trendX(i, count) {
    return TREND.pad + (i * (TREND.width - 2 * TREND.pad)) / (count - 1);
  }

  function drawFleetTrend() {
    const { checks, listId } = fleetTrend;
    const show = listId === fleetResultsListId && checks.length > 1;
    $('#fleetTrend').hidden = !show;
    if (!show) return;
    const count = checks.length;
    const at = trendAt === null ? count - 1 : Math.min(trendAt, count - 1);
    // Zero is the baseline, so the line reaching it means every device fits.
    const top = Math.max(1, ...checks.map((c) => c.attention));
    const floor = TREND.height - TREND.pad;
    const y = (n) => floor - (n / top) * (floor - TREND.pad);
    const xy = checks.map((c, i) => [trendX(i, count), y(c.attention)]);
    const mark = (tag, attrs) => {
      const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
      Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
      return node;
    };
    const svg = $('#fleetTrendPlot svg');
    svg.setAttribute('viewBox', `0 0 ${TREND.width} ${TREND.height}`);
    svg.replaceChildren(
      mark('line', { class: 'tpl-fleet-trend-zero', x1: TREND.pad, x2: TREND.width - TREND.pad, y1: floor, y2: floor }),
      mark('line', { class: 'tpl-fleet-trend-cursor', x1: xy[at][0], x2: xy[at][0], y1: 0, y2: TREND.height }),
      mark('polyline', { class: 'tpl-fleet-trend-line', points: xy.map((p) => p.join(',')).join(' ') }),
      ...xy.map(([cx, cy], i) => {
        const latest = i === count - 1;
        return mark('circle', { cx, cy, r: latest ? 4.5 : i === at ? 4 : 2.5,
          class: `tpl-fleet-trend-point${latest ? ' is-latest' : ''}${i === at ? ' is-at' : ''}` });
      }),
    );
    const said = (c) => `Check ${c.n}: ${needWords(c.attention)}`;
    $('#fleetTrendValue').textContent = needWords(checks[count - 1].attention);
    // The latest is already in the value; a point is named while it is picked.
    $('#fleetTrendSay').textContent = trendAt === null ? `over ${count} checks` : said(checks[at]);
    const plot = $('#fleetTrendPlot');
    plot.setAttribute('aria-valuemin', String(checks[0].n));
    plot.setAttribute('aria-valuemax', String(checks[count - 1].n));
    plot.setAttribute('aria-valuenow', String(checks[at].n));
    plot.setAttribute('aria-valuetext', said(checks[at]));
  }

  function bindFleetTrend() {
    const plot = $('#fleetTrendPlot');
    const pick = (i) => {
      const end = fleetTrend.checks.length - 1;
      trendAt = i === null ? null : Math.max(0, Math.min(end, i));
      drawFleetTrend();
    };
    // The whole plot is the target: the point nearest the pointer is picked.
    const near = (e) => {
      const box = plot.querySelector('svg').getBoundingClientRect();
      const x = ((e.clientX - box.left) / box.width) * TREND.width;
      const count = fleetTrend.checks.length;
      pick(Math.round(((x - TREND.pad) / (TREND.width - 2 * TREND.pad)) * (count - 1)));
    };
    plot.addEventListener('pointermove', near);
    plot.addEventListener('pointerdown', near);
    plot.addEventListener('pointerleave', (e) => {
      if (e.pointerType === 'mouse' && document.activeElement !== plot) pick(null);
    });
    plot.addEventListener('focus', () => { if (trendAt === null) pick(fleetTrend.checks.length - 1); });
    plot.addEventListener('blur', () => pick(null));
    plot.addEventListener('keydown', (e) => {
      const end = fleetTrend.checks.length - 1;
      const at = trendAt === null ? end : trendAt;
      const to = { ArrowLeft: at - 1, ArrowDown: at - 1, ArrowRight: at + 1, ArrowUp: at + 1, Home: 0, End: end }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      pick(to);
    });
  }

  // ── Ready for every device ──
  // The one moment the check pays off: every row of this list, checked against
  // this design, with no warnings. Anything less shows nothing here.
  function drawFleetReady(preflight) {
    const banner = $('#fleetReady');
    const n = fleetResults.length;
    const finished = !fleetRun && n > 0 && n === fleet.length && fleetResultsListId === fleetListId
      && fleetSignature === fleetTemplate();
    const ready = finished && !fleetLeftOut && fleetResults.every((r) => !r.warnings.length);
    // The entrance plays once: a re-check after an edit that stays good is quiet.
    if (finished && !ready) readySeen = false;
    if (ready && banner.hidden) {
      banner.classList.toggle('is-new', !readySeen);
      readySeen = true;
    }
    if (!ready) {
      readyAsked = false;
      $('#fleetReadySaid').textContent = '';
    }
    banner.hidden = !ready;
    if (!ready) return;
    const where = fleetCanvases ? ' on every canvas' : '';
    $('#fleetReadyDetail').textContent = n === 1 ? `Your 1 device fits${where} with no warnings.`
      : `All ${n.toLocaleString()} devices fit${where} with no warnings.`;
    // The devices fit, but JAWA may still refuse the design for another reason,
    // or the background they fit is not in it yet.
    const fail = preflight.find((l) => l.state === 'fail') || preflight.find((l) => l.unsaved);
    $('#fleetReadyBut').hidden = !fail;
    $('#fleetReadyBut').textContent = fail ? `⚠ Before you send it: ${fail.text}` : '';
    const set = inSet() ? state.set.canvases.length : 0;
    $('#fleetReadyDownloadText').textContent = set ? `Download set (${set} templates)` : "Download for JAWA's template store";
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
    $('#fleetFitOf').textContent = `of ${plural(total, 'device')} ${counts.fit === 1 ? 'fits' : 'fit'}`
      + `${fleetCanvases ? ' every canvas' : ''} with no warnings`;
    drawFleetTrend();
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
      const where = fleetKindCanvases(results, k);
      if (where) nameCell.append(el('span', 'tpl-fleet-kind-detail', `on ${where}`));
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
      const where = fleetKindCanvases(results, kind, index);
      nameCell.append(el('span', 'tpl-fleet-kind-detail', `Mostly: ${kindName}${where ? ` on ${where}` : ''}`));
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
    // In a set each canvas has its own readable size, so the smallest text
    // is the one furthest below its canvas's.
    const readableOf = (r) => r.smallest_text.readable_px || readablePx;
    const sized = results.filter((r) => r.smallest_text);
    if (sized.length) {
      const ratio = (r) => r.smallest_text.px / (readableOf(r) || 1);
      const smallest = sized.reduce((a, b) => (ratio(b) < ratio(a) ? b : a));
      const { px, layer, canvas } = smallest.smallest_text;
      const ok = !readableOf(smallest) || px >= readableOf(smallest);
      const on = fleetCanvases && canvas != null ? ` · ${shortLabel(fleetCanvases[canvas].label)}` : '';
      fact('Smallest text', `${px} px`,
        `${ok ? '✓ readable' : '⚠ too small to read'} · layer ${layer + 1} on ${smallest.label}${on}`, smallest);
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

  // The smallest a device's name prints at below its set size, as
  // { px, set_px, canvas }, or null when it prints at that size everywhere.
  function smallestName(r, nameLayers) {
    const smaller = (r.smaller_text || []).filter((t) => nameLayers.has(t.layer));
    return smaller.length ? smaller.reduce((a, b) => (b.px < a.px ? b : a)) : null;
  }
  // "on iPad" in a set; nothing for one template.
  const canvasOf = (t, canvases) => (canvases && canvases.length > 1 && t.canvas !== undefined
    ? `on ${shortLabel(canvases[t.canvas].label)}` : '');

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
  // shrank or print smaller than set print at the set size, applies it as one
  // undoable step, says what changed, and checks the list again.
  const FIT_MAX = 200; // the devices /api/template/fit-names takes (MAX_BATCH)
  const sizeText = (n) => n.toFixed(3);

  function fitSay(...parts) {
    $('#fleetFitSay').replaceChildren(...parts);
    $('#fleetFit').hidden = false;
  }

  async function fitLongestName() {
    const checked = fleetNameLayers();
    // The size is fitted on the canvas being edited, to the names that print
    // smaller there; a set's check knows the canvas of each.
    const k = activeIndex();
    const here = (x) => !fleetCanvases || x.canvas === k;
    // How much of its set size a name keeps on a layer, or 1 when it keeps
    // it all; a warning with no size (cut off) comes before any other.
    const keeps = (r, layer) => {
      const small = (r.smaller_text || []).find((t) => t.layer === layer && here(t));
      if (small) return small.px / small.set_px;
      return r.issues.some((x) => x.layer === layer && NAME_KINDS.has(x.kind) && here(x)) ? 0 : 1;
    };
    const named = fleetResults.filter((r) => typeof r.values.device_name === 'string' && r.values.device_name);
    // The tightest names of each layer, in all no more than EWOK takes at once.
    const shrinking = new Set([...checked].flatMap((layer) => named.filter((r) => keeps(r, layer) < 1)
      .sort((a, b) => keeps(a, layer) - keeps(b, layer) || nameLength(b) - nameLength(a))
      .slice(0, Math.floor(FIT_MAX / checked.size))));
    const template = previewable();
    delete template.name;
    const layers = [...fleetNameLayers(template)];
    if (!shrinking.size && fleetCanvases) {
      const warned = named.flatMap((r) => r.issues.filter((x) => NAME_KINDS.has(x.kind)));
      const smaller = named.flatMap((r) => r.smaller_text || []);
      const elsewhere = new Set([...warned, ...smaller].filter((x) => checked.has(x.layer)).map((x) => x.canvas));
      const names = fleetCanvases.map((c, i) => (elsewhere.has(i) ? shortLabel(c.label) : null)).filter(Boolean);
      if (names.length) {
        const onThis = shortLabel(activeEntry().label);
        fitSay((warned.some((x) => checked.has(x.layer)) ? `Names fit ${onThis}; they shrink on ${inWords(names)}. `
          : `Names print at the set size on ${onThis}; they print smaller on ${inWords(names)}. `)
          + `Open ${names[0]} above and fit them there.`);
      }
      return;
    }
    if (!shrinking.size || !layers.length) return;
    const devices = [...shrinking].map((r) => r.values);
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
    // Fitted on the canvas being edited: on another canvas of a set the
    // shared size is in the first canvas's terms, so it is scaled back.
    const own = (i) => (k ? state.set.canvases[k].layers[i] : null);
    const back = (i, n) => (k && !(own(i) && 'size' in own(i)) ? round5(n / sizeFactor(k)) : n);
    changed.forEach((l) => {
      const layer = own(l.index) && 'size' in own(l.index) ? own(l.index) : state.template.layers[l.index];
      layer.size = back(l.index, l.size);
      if (l.min_size !== undefined) layer.min_size = back(l.index, l.min_size);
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
    placeTry(section.hidden ? $('#fleetTryAlone') : section);
    if (section.hidden) {
      $('#fleetStrip').replaceChildren(); // no strip: a try is answered in words alone
      stripScale = null;
      drawTrial();
      return;
    }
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
    // Not a warning, which comes only below half the set size, but worth knowing.
    const smaller = marks.map((m) => smallestName(m.r, nameLayers)).filter(Boolean);
    if (smaller.length) {
      const least = smaller.reduce((a, b) => (b.px < a.px ? b : a));
      const on = canvasOf(least, fleetCanvases);
      say.append(` ↓ ${plural(smaller.length, 'name')} ${smaller.length === 1 ? 'prints' : 'print'} smaller than the set size: `
        + `${least.px} px at the smallest, not ${least.set_px} px${on && `, ${on}`}.`);
    }
    // The fix goes with the answer: shown while names shrink or print smaller
    // than set, or while the note of a fit just made (with its Undo) is there.
    const fitting = upTo !== null || smaller.length > 0;
    $('#fleetFit').hidden = !fitting && !$('#fleetFitSay').childNodes.length;
    $('#fleetFitButton').hidden = !fitting;

    // One mark per device on a characters axis, stacked where lengths match.
    const strip = $('#fleetStrip');
    strip.replaceChildren();
    const own = Math.max(longest + 1, (upTo || 0) + 2, 10);
    const max = Math.max(own, trial ? trial.len + 1 : 0);
    stripScale = { own, max, upTo };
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
      const small = smallestName(m.r, nameLayers);
      const said = (m.shrank ? '⚠ shrinks too far or is cut off' : '✓ fits')
        + (small ? `, prints at ${small.px} px, not ${small.set_px} px` : '');
      b.title = `${m.r.values.device_name}: ${plural(m.len, 'character')}, ${said}`;
      b.setAttribute('aria-label', `${b.title}. Preview it.`);
      b.addEventListener('click', () => {
        previewFleetDevice(m.r);
        $$('.tpl-fleet-mark[aria-current]').forEach((o) => o.removeAttribute('aria-current'));
        // Not b itself: ending a try can have drawn the marks anew.
        strip.querySelectorAll('.tpl-fleet-mark')[i].setAttribute('aria-current', 'true');
      });
      plot.append(b);
      return b;
    });
    // In one column the marks are too close for a finger: the whole plot is
    // the tap area, and a tap picks the mark nearest to it.
    plot.addEventListener('click', (e) => {
      if (!oneColumn.matches || buttons.includes(e.target)) return;
      const far = (b) => {
        const r = b.getBoundingClientRect();
        return Math.hypot(r.left + r.width / 2 - e.clientX, r.top + r.height / 2 - e.clientY);
      };
      buttons.reduce((near, b) => (far(b) < far(near) ? b : near)).click();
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
    drawTrial();
  }

  // ── Try a name: one no device has yet ──
  // The name stands in for the sample device's in the preview only
  // (previewValues()): the sample's own values never change, and nothing keeps
  // the name. Whether it fits comes from a render like the device check's, on
  // every canvas of a set, never from counting: "W" is wider than "i".
  let trial = null; // { name, len, base, verdict: { shape, lead, text, heard, signature } or null while checking }
  let trialController = null;
  let stripScale = null; // the strip as drawn: { own (the list's axis), max, upTo }

  // The field sits under the strip while there is one, and by itself without.
  // Moving it drops the focus, so a name being typed gets its caret back.
  function placeTry(home) {
    const group = $('#fleetTryGroup');
    if (group.parentElement === home) return;
    const input = $('#fleetTry');
    const typing = document.activeElement === input;
    const { selectionStart, selectionEnd } = input;
    home.append(group);
    if (typing) {
      input.focus();
      input.setSelectionRange(selectionStart, selectionEnd);
    }
  }

  // Over once the sample values it was tried on are replaced.
  const trying = () => trial !== null && trial.base === state.values;

  function endTrial() {
    trial = null;
    if (trialController) trialController.abort();
    $('#fleetTry').value = '';
    $('#fleetTryAnnounce').textContent = '';
    drawTrial();
  }

  function tryName() {
    const name = $('#fleetTry').value.trim();
    if (!name) {
      if (!trial) return;
      const typed = $('#fleetTry').value;
      endTrial();
      $('#fleetTry').value = typed; // a space before the first letter stays
    } else {
      if (trying() && trial.name === name) return;
      trial = { name, len: [...name].length, base: state.values, verdict: null };
      drawTrial();
    }
    queuePreview();
  }

  const TRY_KINDS = { cut_off: 'It is cut off', too_small: 'It is too small to read', shrank: 'It shrinks too far or is shortened' };

  async function checkTrial() {
    if (trialController) trialController.abort();
    if (!trying()) return;
    const mine = trial;
    const controller = new AbortController();
    trialController = controller;
    const signature = fleetTemplate();
    const subject = JSON.parse(signature);
    const nameLayers = fleetNameLayers(subject.set ? subject.set.template : subject.template);
    const answer = (shape, lead, text, heard) => {
      if (trial !== mine || trialController !== controller) return;
      mine.verdict = { shape, lead, text, heard, signature };
      drawTrial();
      const live = $('#fleetTryAnnounce');
      if (live.textContent !== heard) live.textContent = heard;
    };
    if (!nameLayers.size) {
      answer('unknown', '✕ Not checked', 'No text layer prints the device name now.', 'Not checked.');
      return;
    }
    try {
      const resp = await fetch('/api/template/preview-batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...subject, devices: [previewValues()] }),
        signal: controller.signal,
      });
      const body = await readJson(resp);
      if (!resp.ok) {
        answer('unknown', '✕ Not checked', (body.problems || [body.error]).join('; '), 'Not checked.');
        return;
      }
      const issues = fleetIssues(fleetResult(body.results[0]))
        .filter((x) => nameLayers.has(x.layer) && NAME_KINDS.has(x.kind));
      if (!issues.length) {
        // Text may shrink to half its size before wallrender warns, so say the size.
        const less = smallestName(body.results[0], nameLayers);
        const small = body.canvases ? null : body.results[0].smallest_text;
        let size = small && nameLayers.has(small.layer) ? `Prints at ${small.px} px.` : '';
        if (less) {
          const on = canvasOf(less, body.canvases);
          size = `Prints at ${less.px} px${on && ` ${on}`}, smaller than the ${less.set_px} px set.`;
        }
        answer('circle', '✓ fits', size, 'Fits.');
        return;
      }
      const kind = Object.keys(TRY_KINDS).find((k) => issues.some((x) => x.kind === k));
      const canvases = body.canvases && body.canvases.length > 1 ? body.canvases : null;
      const on = canvases ? inWords(canvases.filter((c, k) => issues.some((x) => x.canvas === k))
        .map((c) => shortLabel(c.label))) : '';
      answer('triangle', '⚠ past the break point', `${TRY_KINDS[kind]}${on ? ` on ${on}` : ''}.`, 'Past the break point.');
    } catch (err) {
      if (err.name !== 'AbortError') {
        answer('unknown', '✕ Not checked', 'Could not reach EWOK.', 'Not checked.');
      }
    }
  }

  // Hollow, so it is never taken for a device: a circle fits, a triangle is
  // past the break point, a dashed circle is not known (yet).
  function tryMark(shape) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('class', `tpl-fleet-try-mark${shape === 'unknown' ? ' is-unknown' : ''}`);
    svg.dataset.shape = shape;
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', shape === 'triangle' ? 'M8 2 L14.5 14 L1.5 14 Z' : 'M8 2 a6 6 0 1 0 0.01 0 Z');
    svg.append(path);
    return svg;
  }

  // Where the answer and the strip's break point seem to disagree, say so. The
  // break point is about the list and the template as last checked.
  function tryVersusList({ len, verdict }) {
    const upTo = verdict.signature === fleetSignature && stripScale ? stripScale.upTo : null;
    if (upTo === null) return '';
    if (verdict.shape === 'circle' && len > upTo) return " Longer than your list's break point, but it still fits.";
    if (verdict.shape === 'triangle' && len <= upTo) return ' Names this long in your list fit; this one has wider letters or other values.';
    return '';
  }

  function drawTrial() {
    const strip = $('#fleetStrip');
    const axis = strip.querySelector('.tpl-fleet-strip-axis');
    if (axis && stripScale.max !== Math.max(stripScale.own, trial ? trial.len + 1 : 0)) {
      // The axis grows for a name longer than any in the list, and shrinks back.
      const before = [...strip.querySelectorAll('.tpl-fleet-mark')];
      const picked = before.findIndex((b) => b.hasAttribute('aria-current'));
      const focused = before.indexOf(document.activeElement);
      drawFleetNames(fleetResults); // comes back here with the new scale
      const marks = strip.querySelectorAll('.tpl-fleet-mark');
      if (picked >= 0) marks[picked]?.setAttribute('aria-current', 'true');
      if (marks[focused]) {
        marks[0].tabIndex = -1;
        marks[focused].tabIndex = 0;
        marks[focused].focus();
      }
      return;
    }
    strip.querySelectorAll('.tpl-fleet-try-mark, .tpl-fleet-try-stem').forEach((n) => n.remove());
    const say = $('#fleetTrySay');
    $('#fleetTryClear').hidden = !trial;
    if (!trial) {
      say.replaceChildren();
      return;
    }
    const { len, verdict } = trial;
    if (axis) {
      const left = `${(100 * len) / stripScale.max}%`;
      const stem = el('span', 'tpl-fleet-try-stem');
      const mark = tryMark(verdict ? verdict.shape : 'unknown');
      stem.style.left = left;
      mark.style.left = left;
      strip.querySelector('.tpl-fleet-strip-plot').prepend(stem); // behind the devices
      axis.append(mark);
    }
    const count = plural(len, 'character');
    if (verdict) {
      say.replaceChildren(el('strong', '', verdict.lead),
        ` · ${count}. ${verdict.text}`.trimEnd() + tryVersusList(trial));
    }
    else say.replaceChildren(`${count}. Checking…`);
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
      r.row, // the line it starts on in the CSV: the header is line 1
      typeof r.values.device_name === 'string' && r.values.device_name ? r.values.device_name : r.label,
      fleetBuilding(r) === 'No building' ? '' : fleetBuilding(r),
      r.warnings.length ? 'Needs attention' : 'Fit',
      [...new Set(r.kinds)].map((k) => (FLEET_KINDS[k] || FLEET_KINDS.other)[0]).join('; '),
      r.warnings.map((w, j) => `${fleetWhere(r.where[j])}${w}`).join(' | '),
    ]);
    const text = [header, ...rows].map((row) => row.map(csvField).join(',')).join('\r\n') + '\r\n';
    const csvName = slug((fleetFileName || 'devices').replace(/\.csv$/i, ''));
    const name = `${slug(state.template.name)}-${csvName}-report.csv`;
    saveBlob(new Blob([text], { type: 'text/csv' }), name);
    fleetStatus(`Saved ${name}: ${plural(rows.length, 'device')}${$('#fleetStale').hidden ? '' : ', from the check before your last edit'}.`);
  }

  // ── Proof sheet: the check as a page to print or send ──
  // It takes the designer's place, so the page prints as the sheet alone and
  // the design is as it was on the way back. Its words are made once, in
  // proofModel(): the page draws them, and EWOK sets the same ones in the PDF.

  let proofBuilding = null; // the one building shown, or null for every one
  let proofFrom = 0; // how far down the designer was
  let proofAsked = null; // the sheet whose names EWOK was last asked about

  const fitWords = (n, warned) => {
    if (warned) return `${warned.toLocaleString(ENGLISH)} ${warned === 1 ? 'needs' : 'need'} attention`;
    return n === 1 ? 'fits' : 'all fit';
  };

  // What a device's caption says: the first problem a designer would fix.
  function proofState(r) {
    if (!r.warnings.length) return 'Fits';
    const kinds = Object.keys(FLEET_KINDS).filter((k) => r.kinds.includes(k));
    const more = kinds.length - 1;
    return FLEET_KINDS[kinds[0] || 'other'][0] + (more > 0 ? `, and ${more} more` : '');
  }

  // [name, its devices in file order], by name; those with no building last.
  function proofBuildings() {
    const groups = new Map();
    [...fleetResults].sort((a, b) => a.row - b.row).forEach((r) => {
      const name = fleetBuilding(r);
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(r);
    });
    const last = (name) => name === 'No building';
    return [...groups].sort(([a], [b]) => last(a) - last(b) || a.localeCompare(b, undefined, { numeric: true }));
  }

  // The design's name now, or as it was checked once the pictures are not of
  // the design on screen: New template or Open may have put another there.
  const proofTitle = () => ($('#fleetStale').hidden ? state.template.name : fleetShown.name) || 'Untitled template';

  function proofModel() {
    const every = proofBuildings();
    const shown = every.filter(([name]) => proofBuilding === null || name === proofBuilding);
    const sum = (rows) => {
      const warned = rows.filter((r) => r.warnings.length).length;
      return { count: plural(rows.length, 'device'), ok: !warned, summary: fitWords(rows.length, warned) };
    };
    const { asked, note, at, unsaved } = fleetShown;
    const notes = [];
    if (!$('#fleetStale').hidden) notes.push('Out of date: the template changed after this check.');
    if (fleetResults.length < asked) {
      notes.push(`${(asked - fleetResults.length).toLocaleString(ENGLISH)} of ${plural(asked, 'device')} are not here: the check stopped before them.`);
    }
    if (unsaved) notes.push('Checked with background changes that were not saved yet.');
    if (note) notes.push(note);
    const day = new Date(at).toLocaleDateString(ENGLISH, { year: 'numeric', month: 'long', day: 'numeric' });
    return {
      title: proofTitle(),
      ...sum(shown.flatMap(([, rows]) => rows)),
      facts: shown.length > 1 ? `${shown.length} buildings · checked ${day}` : `Checked ${day}`,
      notes,
      groups: shown.map(([name, rows]) => ({
        name: every.length === 1 && name === 'No building' ? 'All devices' : name,
        ...sum(rows),
        devices: rows.map((r) => ({
          name: r.label, ok: !r.warnings.length, state: proofState(r), thumb: r.thumb,
          on: fleetCanvases && r.thumb_canvas != null ? `Shown on ${shortLabel(fleetCanvases[r.thumb_canvas].label)}` : '',
        })),
      })),
    };
  }

  // "✓ Fits" or "⚠ Text cut off": the sign is never alone, and never only a colour.
  function proofMark(ok, words, className = '') {
    const line = el('span', className);
    const sign = el('span', `tpl-proof-sign ${ok ? 'is-fit' : 'is-warn'}`, ok ? '✓' : '⚠');
    sign.setAttribute('aria-hidden', 'true');
    line.append(sign, ` ${words}`);
    return line;
  }

  // The PDF has one font, and the browser has many: say which names it can't
  // print before anyone downloads it. EWOK knows, since it holds the font.
  async function sayUnprintable(sheet) {
    const line = $('#proofCant');
    line.textContent = '';
    proofAsked = sheet;
    const typed = [sheet.title, ...sheet.groups.flatMap((g) => [g.name, ...g.devices.flatMap((d) => [d.name, d.on])])];
    let cant;
    try {
      const resp = await fetch('/api/template/proof-sheet/unprintable', jsonPost({ texts: [...new Set(typed)] }));
      if (!resp.ok) return;
      cant = (await resp.json()).texts;
    } catch (err) {
      return; // EWOK is away: Download PDF says so
    }
    if (proofAsked !== sheet || !cant.length) return; // another building is shown by now
    const named = cant.length > 4 ? [...cant.slice(0, 3), `${cant.length - 3} more`] : cant;
    line.replaceChildren(proofMark(false,
      `The PDF can't print every character in ${inWords(named)}: it shows boxes there. Print shows them all.`));
  }

  function drawProof() {
    const every = proofBuildings();
    if (!every.some(([name]) => name === proofBuilding)) proofBuilding = null;
    const pick = $('#proofBuilding');
    pick.replaceChildren(new Option(`All buildings (${fleetResults.length.toLocaleString()})`, ''),
      ...every.map(([name, rows], i) => new Option(`${name} (${rows.length.toLocaleString()})`, String(i))));
    pick.selectedIndex = every.findIndex(([name]) => name === proofBuilding) + 1;
    $('#proofPick').hidden = every.length < 2;

    const sheet = proofModel();
    sayUnprintable(sheet);
    $('#proofHeading').textContent = sheet.title;
    $('#proofCount').replaceChildren(`${sheet.count} · `, proofMark(sheet.ok, sheet.summary));
    $('#proofFacts').textContent = sheet.facts;
    $('#proofNotes').hidden = !sheet.notes.length;
    $('#proofNotes').replaceChildren(...sheet.notes.map((text) => {
      const li = el('li');
      li.append(proofMark(false, text));
      return li;
    }));
    $('#proofWall').replaceChildren(...sheet.groups.map((g) => {
      const section = el('section', 'tpl-proof-site');
      const head = el('div', 'tpl-proof-head');
      const sum = el('p', '', `${g.count} · `);
      sum.append(proofMark(g.ok, g.summary));
      head.append(el('h2', '', g.name), sum);
      const wall = el('ul');
      wall.append(...g.devices.map((d) => {
        const li = el('li');
        const img = el('img');
        img.alt = ''; // the caption names the device and says how it did
        img.src = d.thumb;
        li.append(img, el('span', 'tpl-proof-name', d.name), proofMark(d.ok, d.state, 'tpl-proof-state'));
        if (d.on) li.append(el('span', 'tpl-proof-on', d.on));
        return li;
      }));
      section.append(head, wall);
      return section;
    }));
    // Wallpapers wider than tall get fewer in a row, here as in the PDF.
    const first = $('#proofWall img');
    first.decode().then(() => $('#proofWall').classList.toggle('is-wide', first.naturalWidth > first.naturalHeight), () => {});
  }

  function showProof() {
    if (fleetRun || !fleetResults.length) return;
    proofBuilding = fleetFilter.startsWith('building:') ? fleetFilter.slice(9) : null;
    $('#proofStatus').textContent = '';
    drawProof();
    proofFrom = window.scrollY;
    $('#proofSheet').hidden = false;
    document.body.classList.add('is-proof');
    window.scrollTo(0, 0);
    $('#proofHeading').focus({ preventScroll: true });
  }

  function hideProof() {
    $('#proofSheet').hidden = true;
    document.body.classList.remove('is-proof');
    $('#proofWall').replaceChildren(); // up to 300 pictures
    window.dispatchEvent(new Event('resize')); // the window may have changed size while the designer was away
    window.scrollTo(0, proofFrom);
    $('#fleetProof').focus({ preventScroll: true });
  }

  const proofName = () => [proofTitle(), proofBuilding, 'proof sheet'].filter(Boolean).map(slug).join('-');

  async function downloadProof() {
    const button = $('#proofDownload');
    const say = (text) => { $('#proofStatus').textContent = text; };
    const sheet = proofModel();
    const name = `${proofName()}.pdf`;
    button.disabled = true;
    say('Making the PDF…');
    try {
      const resp = await fetch('/api/template/proof-sheet.pdf', jsonPost(sheet));
      if (!resp.ok) {
        say(`Not saved: ${(await readJson(resp)).error || SERVER_TROUBLE}`);
        return;
      }
      saveBlob(await resp.blob(), name);
      say(`Saved ${name}: ${sheet.count} on ${plural(Number(resp.headers.get('X-Proof-Pages')), 'page')}.`);
    } catch (err) {
      say('Not saved: could not reach EWOK. Is it still running?');
    } finally {
      button.disabled = false;
    }
  }

  function bindProof() {
    $('#fleetProof').addEventListener('click', showProof);
    $('#proofBack').addEventListener('click', hideProof);
    $('#proofDownload').addEventListener('click', downloadProof);
    $('#proofBuilding').addEventListener('change', (e) => {
      proofBuilding = e.target.value === '' ? null : proofBuildings()[Number(e.target.value)][0];
      $('#proofStatus').textContent = '';
      drawProof();
    });
    $('#proofPrint').addEventListener('click', () => {
      const title = document.title;
      document.title = proofName(); // what the print window calls a PDF it saves
      window.addEventListener('afterprint', () => { document.title = title; }, { once: true });
      window.print();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !$('#proofSheet').hidden && e.target.tagName !== 'SELECT') hideProof();
    });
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
    if (fleetCanvases && r.thumb_canvas != null) img.title = fleetCanvases[r.thumb_canvas].label;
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
      if (fleetCanvases) {
        [...ul.children].forEach((item, j) => item.prepend(el('strong', '', fleetWhere(r.where[j]))));
      }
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
      if (on) localStorage.setItem(FLEET_KEY,
        JSON.stringify({ name: fleetFileName, devices: fleet, lines: fleetLines, leftOut: fleetLeftOut }));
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
    // A list kept before lines were: as if the file had no blank ones.
    fleetLines = Array.isArray(saved.lines) && saved.lines.length === saved.devices.length
      ? saved.lines.slice(0, FLEET_MAX) : fleet.map((_, i) => i + 2);
    fleetFileName = saved.name || 'a CSV';
    fleetNote = '';
    fleetLeftOut = saved.leftOut || 0;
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
      fleetLines = [];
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
      const { devices, lines, openLine } = csvDevices(await file.text());
      if (openLine) {
        fleetStatus(`Not loaded: ${file.name} has a quote mark on line ${openLine} that is not closed, so the rows after it `
          + "can't be told apart. Close it or take it out, then load the file again.");
        return;
      }
      if (!devices.length) {
        fleetStatus(`Not loaded: ${file.name} has no device rows under its header row.`);
        return;
      }
      fleet = devices.slice(0, FLEET_MAX);
      fleetLines = lines.slice(0, FLEET_MAX);
      fleetFileName = file.name;
      fleetListId += 1;
      fleetLeftOut = devices.length - fleet.length; // before setRemember() keeps it
      readySeen = false;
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
    $('#fleetTry').addEventListener('input', tryName);
    $('#fleetTryClear').addEventListener('click', () => {
      $('#fleetTry').value = '';
      tryName();
      $('#fleetTry').focus();
    });
    $('#fleetStaleRecheck').addEventListener('click', checkFleet);
    bindFleetTrend();
    $('#fleetReadyDownload').addEventListener('click', () => {
      readyAsked = true;
      $('#downloadPackage').click();
    });
    $('#fleetStop').addEventListener('click', stopFleet);
    $('#fleetReport').addEventListener('click', fleetReport);
    bindProof();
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
    // The page's status line is far above the banner's button; answer there too.
    if (readyAsked) $('#fleetReadySaid').textContent = text;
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
  // canvases: a set's canvases (the first one's layout is t's own), or null.
  function loadTemplate(t, roleLabels = {}, canvases = null, active = 0) {
    state.template = t;
    state.set = canvases && canvases.length > 1
      ? { canvases, active: Math.min(Math.max(active, 0), canvases.length - 1) } : null;
    state.setFrames = null;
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
    if (!art) bgStatus(''); // it was about the design that left
    drawBackground();
    state.roleLabels = roleLabels;
    drawSet();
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
    $('#previewRetry').addEventListener('click', retryPreview);
    $('#downloadPreview').addEventListener('click', async () => {
      if (!state.lastRendered || $('#downloadPreview').disabled) return;
      try {
        const resp = await fetch('/api/template/preview.png', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(state.lastRendered),
        });
        if (!resp.ok) throw new Error(String(resp.status));
        const on = inSet() ? `-${activeEntry().id}` : '';
        saveBlob(await resp.blob(), `${slug(state.template.name)}${on}-${slug(state.lastRendered.values.device_name || 'sample')}.png`);
      } catch (err) {
        sayStatus('Not downloaded: EWOK could not render the PNG. Try again after the next preview.');
      }
    });
    $('#newTemplate').addEventListener('click', () => {
      // An untouched new template has nothing to lose, so it needs no confirm.
      if (!untouched() && !replaceConfirm()) return;
      leaveDraft();
      loadTemplate(newTemplate());
      dirty = false;
      ioStatus('Started a new template.');
    });
    $('#openTemplate').addEventListener('change', async (e) => {
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      if ($('#shelfDialog').open) $('#shelfDialog').close('opened');
      // Asked before anything is posted, so Cancel changes nothing: not the
      // form, the draft or the asset library.
      if (!untouched() && !replaceConfirm()) return;
      let body;
      try {
        await flushShelf(); // the design on screen first, so the file is matched with its card as it is now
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
      leaveDraft();
      const card = takeCard(body);
      loadTemplate(body.design.template, {}, body.design.canvases, 0);
      const newIds = body.assets.filter((id) => !(body.replaced || []).includes(id));
      const added = newIds.length ? ` Added assets: ${newIds.join(', ')}.` : '';
      const replacedIds = body.replaced || [];
      const replaced = replacedIds.length
        ? ` Replaced library assets: ${replacedIds.join(', ')} (the old copies wait 30 days under Assets, Recently deleted).` : '';
      const kept = body.kept && body.kept.length ? ` Kept your library assets: ${body.kept.join(', ')}.` : '';
      const skipped = body.skipped && body.skipped.length ? ` Skipped: ${body.skipped.join('; ')}.` : '';
      const what = body.set ? ` A set of ${body.set.canvases.length} canvases: `
        + `${body.set.canvases.map((c) => c.label).join(', ')}.` : '';
      const there = card && card.there ? ' It is already on the shelf, so this is that template.' : '';
      ioStatus(`Opened ${file.name}.${what}${added}${replaced}${kept}${skipped}${there}`, replacedIds.length ? {
        text: 'Undo', label: `Put back the library's ${inWords(replacedIds)}`, run: () => undoReplace(replacedIds),
      } : null);
    });
    // Both server exports: the template goes to EWOK, a file comes back.
    // A failure, including EWOK no longer running, is said in words.
    const exportVia = (url, ext, done) => async () => {
      if (artWaits()) return;
      const t = exportable();
      const sent = downloadOf();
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
      keepDownload(file, sha256, sent);
      if (sha256) {
        rememberDownload(file, sha256);
        ioStatus(`Downloaded ${file} · sha256 ${sha256.slice(0, 12)} · ${clock(Date.now())}: ${done}`);
      } else {
        ioStatus(`Downloaded ${file}: ${done}`);
      }
    };
    const packageExport = exportVia('/api/template/package', 'brander.json',
      "upload it to JAWA's template store, which shows the same sha256.");
    const bundleExport = exportVia('/api/template/export', 'zip', "copy its files into Brander's assets folder.");
    // A set is one download: a template per canvas, the set to open again, and the assets.
    const setExport = async () => {
      if (artWaits()) return;
      const tset = exportableSet();
      const sent = downloadOf();
      const file = `${slug(tset.name)}-set.zip`;
      try {
        const resp = await fetch('/api/template/set-export', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ set: tset }),
        });
        if (!resp.ok) {
          const body = await readJson(resp);
          ioStatus(`Not exported: ${(body.problems || [body.error]).join('; ')}`);
          return;
        }
        saveBlob(await resp.blob(), file);
      } catch (err) {
        ioStatus('Not exported: could not reach EWOK. Is it still running?');
        return;
      }
      dirty = false;
      keepDownload(file, null, sent);
      ioStatus(`Downloaded ${file}: ${tset.canvases.length} templates (${tset.canvases.map((c) => c.label).join(', ')}). `
        + "Copy its files into Brander's assets folder, and pick each template by device model. Open the .zip here to change the set.");
    };
    $('#downloadPackage').addEventListener('click', () => (inSet() ? setExport() : packageExport()));
    $('#downloadBundle').addEventListener('click', () => (inSet() ? setExport() : bundleExport()));
    $('#downloadSet').addEventListener('click', setExport);
    $('#downloadJson').addEventListener('click', () => {
      if (artWaits()) return;
      if (inSet()) {
        const tset = exportableSet();
        saveBlob(new Blob([JSON.stringify(tset, null, 2) + '\n'], { type: 'application/json' }), `${slug(tset.name)}.set.json`);
        dirty = false;
        keepDownload(`${slug(tset.name)}.set.json`, null, downloadOf());
        return;
      }
      const t = exportable();
      saveBlob(new Blob([JSON.stringify(t, null, 2) + '\n'], { type: 'application/json' }), `${slug(t.name)}.json`);
      dirty = false;
      keepDownload(`${slug(t.name)}.json`, null, downloadOf());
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
    $('#stageView').scrollIntoView({ block: 'nearest' });
    const first = $('#warningList button') || $('#setWarningList button');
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
    // In a set the check renders every canvas.
    const where = fleetCanvases ? ' on every canvas' : '';
    return fit === n
      ? { state: 'ok', text: `${fit.toLocaleString()} of ${plural(n, 'device')} fit${where}` }
      : { state: 'warn', text: `${fit.toLocaleString()} of ${plural(n, 'device')} fit${where}`, action: ['Show', () => showFleet('attention')] };
  }

  // In a set it counts every canvas, and names the ones that warn.
  function warningLine(p) {
    const kinds = p.kinds.length === p.warnings.length ? p.kinds : p.warnings.map(() => 'other');
    const counts = {};
    const add = (k) => { counts[k] = (counts[k] || 0) + 1; };
    const mine = kinds.filter((k) => k !== 'target');
    mine.forEach(add);
    const others = otherCanvasWarnings();
    others.forEach((o) => o.kinds.forEach(add));
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    if (!total) {
      if (otherCanvasesPending()) return { state: 'info', text: 'Checking the other canvases…' };
      return { state: 'ok', text: inSet() ? `No warnings on any of the ${state.set.canvases.length} canvases`
        : 'No warnings on the sample device' };
    }
    const keys = Object.keys(counts);
    let text = keys.length === 1
      ? `${total} ${KIND_WORDS[keys[0]] || keys[0]} warning${total === 1 ? '' : 's'}`
      : `${plural(total, 'warning')}: ${keys.map((k) => `${counts[k]} ${KIND_WORDS[k] || k}`).join(', ')}`;
    if (inSet()) {
      const named = state.set.canvases.filter((entry, k) => (k === state.set.active ? mine.length
        : others.some((o) => o.k === k && o.warnings.length))).map((entry) => shortLabel(entry.label));
      text += ` on ${inWords(named)}`;
    }
    return { state: 'warn', text, action: ['Show', showWarningsTab] };
  }

  function preflightLines() {
    const p = state.preflight;
    const lines = [];
    if (!p) {
      lines.push({ state: 'info', text: 'Waiting for the first render' });
    } else if (!p.rendered) {
      lines.push({ state: 'fail',
        text: p.offline ? 'Not rendered: EWOK is not running (start it with uv run ewok)'
          : p.failed ? 'Not rendered: EWOK had a problem making the preview'
            : 'Not rendered: the template has problems',
        action: p.offline || p.failed ? ['Try again', retryPreview] : ['Show', showWarningsTab] });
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
    if (art && art.changed) {
      lines.push({ state: 'warn', unsaved: true, text: 'Background changes not saved yet',
        action: ['Show', () => { closePreflight(); showArtPanel(); }] });
    }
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
    const set = inSet() ? state.set.canvases.length : 0;
    $('#downloadPackageText').textContent = set ? `Download set (${set} templates)`
      : ready ? 'Ready: Download for JAWA' : "Download for JAWA's template store";
    $('#downloadPackage').classList.toggle('is-ready', ready && !set);
    $('#downloadPackage i').className = `fas ${set ? 'fa-file-archive' : ready ? 'fa-circle-check' : 'fa-file-export'}`;
    drawFleetReady(lines);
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
  // Clear the list moves the rows here, each with removedAt, so Undo can
  // bring them back for KEEP_DAYS, the same as removed designs.
  const CLEARED_KEY = 'ewok-downloads-cleared';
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

  // Cleared rows go for good after KEEP_DAYS, by their own date; one with no
  // date stays, and nothing goes while the clock has jumped ahead (as in
  // sweepRemoved()).
  function readCleared() {
    let rows;
    try {
      rows = JSON.parse(localStorage.getItem(CLEARED_KEY) || '[]');
    } catch (err) {
      return [];
    }
    if (!Array.isArray(rows)) return [];
    rows = rows.filter((d) => d && typeof d.sha256 === 'string');
    if (Date.now() - (performance.timeOrigin + performance.now()) > DAY_MS) return rows;
    const left = rows.filter((d) => !(Number.isFinite(d.removedAt) && Date.now() - d.removedAt > KEEP_DAYS * DAY_MS));
    if (left.length !== rows.length) {
      try {
        if (left.length) localStorage.setItem(CLEARED_KEY, JSON.stringify(left));
        else localStorage.removeItem(CLEARED_KEY);
      } catch (err) {
        // kept as it was; read again next time
      }
    }
    return left;
  }

  const rowsWord = (n) => (n === 1 ? '1 row' : `${n} rows`);
  const sameRow = (a, b) => a.sha256 === b.sha256 && a.at === b.at && a.file === b.file;

  // Every row to the cleared list first, then off the list: a row in both
  // for a moment is never lost.
  function clearDownloads() {
    const list = readDownloads();
    if (!list.length) return;
    const at = Date.now();
    const earlier = readCleared().filter((d) => !list.some((r) => sameRow(r, d)));
    try {
      localStorage.setItem(CLEARED_KEY, JSON.stringify([...list.map((d) => ({ ...d, removedAt: at })), ...earlier]));
      localStorage.removeItem(DOWNLOADS_KEY);
    } catch (err) {
      $('#downloadsCleared').textContent = 'Not cleared: this browser could not keep a copy to bring back.';
      return;
    }
    drawDownloads();
    const undo = $('#downloadsCleared button');
    if (undo) undo.focus();
  }

  // Every cleared row back in its place: newest first by the time it was
  // downloaded, so one downloaded since Clear stays at the top.
  function undoClear() {
    const back = readCleared().map(({ removedAt, ...d }) => d);
    if (!back.length) {
      drawDownloads();
      return;
    }
    const list = readDownloads();
    const merged = [...list, ...back.filter((d) => !list.some((r) => sameRow(r, d)))]
      .map((d, i) => [d, i])
      .sort(([a, i], [b, j]) => (b.at - a.at) || (i - j))
      .map(([d]) => d);
    try {
      localStorage.setItem(DOWNLOADS_KEY, JSON.stringify(merged));
      localStorage.removeItem(CLEARED_KEY);
    } catch (err) {
      $('#downloadsCleared').textContent = 'Not brought back: this browser could not save the list.';
      return;
    }
    drawDownloads(`Brought back ${rowsWord(back.length)}.`);
    $('#downloadsClear').focus();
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
    today.setDate(today.getDate() - 1);
    if (d.toDateString() === today.toDateString()) return `Yesterday, ${clock(at)}`;
    return `${day(at)}, ${clock(at)}`;
  }

  const day = (at) => new Date(at).toLocaleDateString([], { month: 'short', day: 'numeric' });

  // said: what the last action did, in place of the cleared rows' line.
  function drawDownloads(said) {
    const list = readDownloads();
    const ol = $('#downloadsList');
    $('#downloadsClear').hidden = !list.length;
    const cleared = said ? [] : readCleared();
    if (said) {
      $('#downloadsCleared').textContent = said;
    } else if (cleared.length) {
      const first = Math.min(...cleared.map((d) => (Number.isFinite(d.removedAt) ? d.removedAt : Date.now())));
      statusLine($('#downloadsCleared'),
        `Cleared ${rowsWord(cleared.length)} from the list. They can be brought back until ${day(first + KEEP_DAYS * DAY_MS)}.`,
        { text: 'Undo', label: 'Undo clearing the list', run: undoClear });
    } else {
      $('#downloadsCleared').textContent = '';
    }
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
    $('#downloadsClear').addEventListener('click', clearDownloads);
  }

  // ── Rows with buttons, for the shelf and the removed lists ──

  const rowButton = (kind, iconName, text, label, run) => {
    const b = el('button', `rb-btn rb-btn--sm ${kind}`);
    b.type = 'button';
    if (iconName) b.append(icon(iconName), ' ');
    b.append(el('span', '', text));
    b.setAttribute('aria-label', label);
    b.addEventListener('click', run);
    return b;
  };

  function rowThumb(src) {
    const thumb = el('div', 'tpl-download-thumb');
    if (src) {
      const img = el('img');
      img.src = src;
      img.alt = '';
      thumb.append(img);
    } else thumb.append(icon('fa-image'));
    return thumb;
  }

  // One row of a removed list, for designs and for assets: what it is, when
  // it goes for good, Restore, and Delete forever.
  function removedRow({ thumb, name, how, goes, restore, forget }) {
    const li = el('li', 'tpl-download');
    const what = el('div', 'tpl-download-what');
    what.append(el('strong', 'tpl-download-file', name), el('span', 'tpl-download-when', how),
      el('span', 'tpl-download-when', goes ? `Goes for good ${day(goes)}` : 'Kept until you delete it'));
    const acts = el('div', 'tpl-row-acts');
    acts.append(rowButton('rb-btn--outline ewok-btn--neutral', 'fa-rotate-left', 'Restore', `Restore ${name}`, restore),
      rowButton('rb-btn--outline ewok-btn--danger', 'fa-trash', 'Delete forever', `Delete ${name} forever`, forget));
    li.append(...(thumb ? [thumb] : []), what, acts);
    return li;
  }

  const count = (n, word) => `${n} ${word}${n === 1 ? '' : word.endsWith('s') ? 'es' : 's'}`;

  const NOT_KEPT = "this browser's storage is full or blocked.";

  // ── The shelf: every design saved to disk ──────────
  // The browser's draft comes first and stays; SHELF_DELAY after an edit the
  // design is also sent to EWOK's shelf (utils/shelf.py), one folder per
  // template under the draft's id. SHELF_KEY holds, per id, the rev the disk
  // confirmed and the revs sent (line): a save carries them as "seen", and
  // the shelf refuses one that does not descend from its copy (409), so two
  // editors of one template never write over each other. A design counts as
  // saved only when the answer was 200 for its rev; until then it is sent
  // again after an edit, every SHELF_RETRY while EWOK is away, and on the
  // next page load, which is also how drafts from before the shelf get there.

  const SHELF_URL = '/api/template/shelf';
  const SHELF_KEY = 'ewok-shelf';
  const SHELF_DELAY = 700;
  const SHELF_RETRY = 5000;
  const LINE_MAX = 20;
  const FIRST_REV = 'r0'; // for a draft from before drafts had revs
  const KEEPALIVE_MAX = 60 * 1024; // bytes; a browser drops a closing page's request past 64 KB
  const shelfMem = {}; // the same as SHELF_KEY, for a browser that keeps nothing
  // What the disk may hold of this tab's design, and of those in left, by id, as
  // [{ rev, text }]: the save it confirmed, then the ones sent since. A closing
  // tab sends its changes to these.
  const onDisk = new Map();
  const left = new Set(); // designs this tab moved on from before the shelf confirmed their last edit
  let leftTimer = null;
  let shelfSending = false; // a save of this tab's design has no answer yet
  let shelfTimer = null;
  let shelfBusy = Promise.resolve(); // one request to the shelf at a time
  let shelfOutcome = null;

  const cardUrl = (id, rest = '') => SHELF_URL + '/' + encodeURIComponent(id) + rest;
  const jsonPost = (body, method = 'POST') => ({ method, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body) });

  function readShelfMap() {
    const map = readStored(localStorage, SHELF_KEY);
    return map && typeof map === 'object' && !Array.isArray(map) ? map : {};
  }

  function shelfEntry(id) {
    const e = readShelfMap()[id] || shelfMem[id];
    return e && typeof e === 'object' ? { ...e, line: Array.isArray(e.line) ? e.line : [] } : { rev: null, line: [] };
  }

  function noteShelf(id, change) {
    const next = change(shelfEntry(id));
    if (next) shelfMem[id] = next; else delete shelfMem[id];
    try {
      const map = readShelfMap();
      if (next) map[id] = next; else delete map[id];
      Object.keys(map).forEach((k) => { if (k !== id && localStorage.getItem(draftKey(k)) === null) delete map[k]; });
      localStorage.setItem(SHELF_KEY, JSON.stringify(map));
    } catch (err) { /* storage blocked: this tab remembers */ }
  }

  // What to send for an id: this tab's design from the form, another from its draft.
  function shelfDesign(id) {
    if (id === draftId) return theirs ? null : { ...draftBody(), rev: draftRev || FIRST_REV };
    const d = readDraft(id);
    return d ? { template: d.template, roleLabels: d.roleLabels, canvases: d.canvases, active: d.active,
      rev: d.rev || FIRST_REV } : null;
  }

  function noteCopy(id, rev, body, isConfirmed) {
    [...onDisk.keys()].forEach((k) => { if (k !== draftId && !left.has(k)) onDisk.delete(k); });
    if (id !== draftId && !left.has(id)) return;
    const [first, ...later] = isConfirmed ? [] : (onDisk.get(id) || []).filter((c) => c.rev !== rev);
    onDisk.set(id, [...(first ? [first] : []), ...later.slice(-1), { rev, text: JSON.stringify(body) }]);
  }

  // The steps from one JSON value to another, for shelf.save_changes: set or
  // drop what is at a path, or put items in a list in place of others.
  function changesTo(was, now, path = [], out = []) {
    const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    const plain = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);
    if (same(was, now)) return out;
    if (Array.isArray(was) && Array.isArray(now)) {
      const least = Math.min(was.length, now.length);
      let at = 0;
      while (at < least && same(was[at], now[at])) at += 1;
      let end = 0;
      while (end < least - at && same(was[was.length - 1 - end], now[now.length - 1 - end])) end += 1;
      const cut = was.length - at - end;
      const items = now.slice(at, now.length - end);
      if (cut === items.length) items.forEach((v, i) => changesTo(was[at + i], v, [...path, at + i], out));
      else out.push({ path, of: was.length, at, cut, put: items });
    } else if (plain(was) && plain(now)) {
      Object.keys(was).filter((k) => !Object.hasOwn(now, k)).forEach((k) => out.push({ path: [...path, k], gone: true }));
      Object.keys(now).forEach((k) => {
        if (Object.hasOwn(was, k)) changesTo(was[k], now[k], [...path, k], out);
        else out.push({ path: [...path, k], value: now[k] });
      });
    } else {
      out.push({ path, value: now });
    }
    return out;
  }

  // The save of a closing tab: the whole design while it is small enough,
  // else only its changes since each copy the disk may hold. The shelf uses
  // those made from the copy it has, so an older tab never lands on a newer
  // save. Null when neither fits (queueShelf() and Open leave little room for
  // that): the draft is sent at the next page load.
  function lastSave(id, sent) {
    const fits = (post) => new Blob([post.body]).size <= KEEPALIVE_MAX;
    const whole = jsonPost(sent, 'PUT');
    if (fits(whole)) return whole;
    const now = JSON.parse(JSON.stringify(sent.body));
    const from = (onDisk.get(id) || [])
      .map((c) => ({ rev: c.rev, changes: changesTo(JSON.parse(c.text), now) }));
    const post = jsonPost({ rev: sent.rev, from }, 'PATCH');
    return from.length && fits(post) ? post : null;
  }

  function unsaved(id) {
    const d = shelfDesign(id);
    const e = shelfEntry(id);
    return Boolean(d) && e.rev !== d.rev && e.refused !== d.rev;
  }

  // Send one design. 'saved', 'offline' (EWOK away: try again), 'conflict'
  // (this tab must pick), 'forked' (kept as a card of its own), 'refused'
  // (the shelf will not take it: it stays in this browser) or 'none'.
  async function pushShelf(id, keepalive = false) {
    const d = shelfDesign(id);
    if (!d) return id === draftId && theirs ? 'conflict' : 'none';
    const { rev, ...body } = d;
    const entry = shelfEntry(id);
    if (entry.rev === rev) return 'saved';
    if (entry.refused === rev) return 'refused';
    // Another tab moved this design on and its news is not here yet: its revs
    // are in the shared line, so this tab's design would pass for a newer one.
    const kept = id === draftId ? readDraft(id) : null;
    if (kept && kept.rev && kept.rev !== rev && !ownRevs.has(kept.rev) && !sameDesign(kept, body)) {
      theirs = kept;
      showConflict(false);
      return 'conflict';
    }
    noteShelf(id, (e) => ({ ...e, line: [...e.line.filter((r) => r !== rev), rev].slice(-LINE_MAX) }));
    const listed = readDraftList().find((x) => x.id === id);
    // The save the shelf last confirmed is always named, however many revs since got no answer.
    const seen = [...new Set([entry.rev, ...entry.line].filter(Boolean))];
    const sent = { body, rev, seen, at: listed ? listed.at : null };
    const post = keepalive ? lastSave(id, sent) : jsonPost(sent, 'PUT');
    if (!post) return 'offline';
    noteCopy(id, rev, body, false);
    let resp;
    let answer;
    try {
      resp = await fetch(cardUrl(id), { ...post, keepalive });
      answer = await readJson(resp);
    } catch (err) {
      return 'offline';
    }
    if (resp.ok) {
      noteShelf(id, (e) => ({ rev, line: e.line }));
      noteCopy(id, rev, body, true);
      return 'saved';
    }
    if (resp.status === 409 && answer.current) return shelfConflict(id, answer.current);
    if (post.method === 'PUT' && [400, 404, 413].includes(resp.status)) { // changes alone may be refused where the whole is not
      noteShelf(id, (e) => ({ ...e, refused: rev }));
      return 'refused';
    }
    return 'offline';
  }

  // The shelf's copy is not one this design descends from. In this tab: Load
  // or Keep mine. Not open here: it becomes a card of its own, so both stay.
  function shelfConflict(id, current) {
    const other = current.body && parseDraft({ ...current.body, rev: current.rev });
    if (!other) return 'refused';
    if (id !== draftId) return forkDraft(id) ? 'forked' : 'refused';
    theirs = { ...other, disk: true, at: current.at };
    showConflict(true);
    return 'conflict';
  }

  function forkDraft(id) {
    const mine = readStored(localStorage, draftKey(id));
    if (!mine) return false;
    const fresh = newDraftId();
    try {
      put(draftKey(fresh), mine);
      const renamed = (list) => list.map((d) => (d.id === id ? { ...d, id: fresh } : d));
      writeLists(renamed(readDraftList()), renamed(readRemoved()), new Set([id]));
      localStorage.removeItem(draftKey(id));
    } catch (err) {
      return false;
    }
    noteShelf(id, () => null);
    return true;
  }

  // Make this browser's draft of an id the shelf's copy (d: a parsed draft with its rev).
  function keepLocal(id, d, at) {
    try {
      put(draftKey(id), { template: d.template, roleLabels: d.roleLabels, canvases: d.canvases, active: d.active,
        rev: d.rev, at });
      const list = readDraftList();
      const i = list.findIndex((x) => x.id === id);
      const entry = { id, name: d.template.name || '', at, thumb: i >= 0 ? list[i].thumb : '' };
      if (i >= 0) list[i] = entry;
      else placeByDate(list, entry);
      writeLists(list, readRemoved().filter((x) => x.id !== id), undefined, id);
    } catch (err) { /* storage full or blocked: the shelf has it */ }
    noteShelf(id, () => ({ rev: d.rev || FIRST_REV, line: [d.rev || FIRST_REV] }));
  }

  const SHELF_WORDS = {
    saved: ['fa-check', 'Saved to the shelf'],
    saving: ['fa-rotate', 'Saving…'],
    offline: ['fa-triangle-exclamation', 'Not saved to the shelf yet: EWOK is not answering. '
      + 'The design is kept in this browser, and EWOK takes it when it is back.'],
    conflict: ['fa-triangle-exclamation', 'Not saved: this template was changed somewhere else. Pick Load or Keep mine.'],
    refused: ['fa-triangle-exclamation', 'Not on the shelf: this design is kept in this browser only.'],
  };
  const SHELF_LATE = ['offline', 'conflict', 'refused'];

  // By the name: where this design is. The line is rewritten at each edit,
  // so only a change for the worse, or back, is spoken.
  function sayShelfState(outcome) {
    const words = SHELF_WORDS[outcome];
    const line = $('#shelfState');
    const wasLate = SHELF_LATE.includes(shelfOutcome);
    const late = SHELF_LATE.includes(outcome);
    shelfOutcome = words ? outcome : null;
    line.classList.toggle('is-late', late);
    if (words) line.replaceChildren(icon(words[0]), ' ' + words[1]);
    else line.replaceChildren();
    if (late && (!wasLate || $('#shelfAnnounce').textContent !== words[1])) $('#shelfAnnounce').textContent = words[1];
    else if (!late && wasLate) $('#shelfAnnounce').textContent = outcome === 'saved' ? 'Saved to the shelf.' : '';
  }

  // After an edit, or when the form shows another design.
  function queueShelf() {
    clearTimeout(shelfTimer);
    shelfTimer = null;
    if (!draftId) {
      sayShelfState(null);
      return;
    }
    if (theirs) return;
    const e = shelfEntry(draftId);
    const rev = draftRev || FIRST_REV;
    if (e.rev === rev || e.refused === rev) {
      if (e.rev === rev) {
        noteCopy(draftId, rev, draftBody(), true);
        shelfMem[draftId] = e; // another tab may let go of this browser's copy, and of this note with it
      }
      sayShelfState(e.rev === rev ? 'saved' : 'refused');
      return;
    }
    sayShelfState(shelfOutcome === 'offline' ? 'offline' : 'saving');
    // A closing tab could send neither the whole of a large design nor changes
    // to a copy never sent, so the first save of one doesn't wait. (A letter
    // is up to three bytes, and the revs go along: hence the quarter.)
    const sentBefore = onDisk.has(draftId);
    const wait = sentBefore || JSON.stringify(draftBody()).length < KEEPALIVE_MAX / 4;
    shelfTimer = setTimeout(flushShelf, wait ? SHELF_DELAY : 0);
  }

  // Send this tab's design now. Resolves when the shelf has answered.
  function flushShelf() {
    clearTimeout(shelfTimer);
    shelfTimer = null;
    const id = draftId;
    shelfBusy = shelfBusy.then(async () => {
      if (!id) return;
      shelfSending = true;
      const outcome = await pushShelf(id).finally(() => { shelfSending = false; });
      if (id !== draftId) return;
      if (outcome === 'saved' && unsaved(id)) return; // edited meanwhile: its own save is queued
      sayShelfState(outcome);
      if (outcome === 'offline' && !shelfTimer) shelfTimer = setTimeout(flushShelf, SHELF_RETRY);
    }).catch(() => {});
    return shelfBusy;
  }

  // A design left before its last edit was confirmed, and not removed or opened here again since.
  const leftUnsaved = (id) => id !== draftId && readDraftList().some((d) => d.id === id) && unsaved(id);

  // Send those, one at a time behind any save on its way, until EWOK has answered for each.
  function sendLeft() {
    clearTimeout(leftTimer);
    leftTimer = null;
    if (!left.size) return;
    shelfBusy = shelfBusy.then(async () => {
      for (const id of [...left]) {
        if (leftUnsaved(id) && await pushShelf(id) === 'offline') {
          clearTimeout(leftTimer);
          leftTimer = setTimeout(sendLeft, SHELF_RETRY);
          return;
        }
        left.delete(id);
      }
    }).catch(() => {});
  }

  // Every other design this browser holds that the shelf has not confirmed.
  function syncShelf() {
    shelfBusy = shelfBusy.then(async () => {
      const tried = new Set();
      for (;;) {
        const next = readDraftList().find((d) => !tried.has(d.id) && d.id !== draftId && unsaved(d.id));
        if (!next) break;
        tried.add(next.id);
        if (await pushShelf(next.id) === 'offline') break;
      }
    }).catch(() => {});
    return shelfBusy;
  }

  const CONFLICT_WORDS = {
    tab: "Another tab changed this design. This tab's edits wait until you pick: Load shows the other tab's version, "
      + 'Keep mine keeps yours as a separate draft.',
    disk: "Another tab or browser changed this template on the shelf. This tab's edits wait until you pick: "
      + 'Load shows that version and keeps yours in its Versions, Keep mine keeps yours as a separate template.',
  };

  function showConflict(disk) {
    $('#draftConflictText').textContent = disk ? CONFLICT_WORDS.disk : CONFLICT_WORDS.tab;
    $('#draftConflict').hidden = false;
    if (disk) sayShelfState('conflict');
  }

  // This tab's design, kept as a version of the card before the shelf's copy is loaded over it.
  async function setAside() {
    try {
      const resp = await fetch(cardUrl(draftId, '/versions'), jsonPost({ body: draftBody(), why: 'set-aside' }));
      return resp.ok;
    } catch (err) {
      return false;
    }
  }

  // What was just downloaded becomes a numbered version of its card.
  async function keepDownload(file, sha256, { id, body }) {
    if (!id || (id === draftId && theirs)) return;
    await flushShelf();
    try {
      await fetch(cardUrl(id, '/versions'), jsonPost({ body, why: 'download', file, sha256 }));
    } catch (err) { /* the download itself worked; the shelf keeps the design either way */ }
  }

  // EWOK put an opened file on the shelf as it read it, or found the card that
  // already holds the design: this tab's design is that card from the start.
  // Null when there is none, and the design begins a draft of its own.
  function takeCard({ card, design }) {
    if (!card) return null;
    // A copy here that the shelf has not taken gets a card of its own, so this one is not written over it.
    if (readDraft(card.id) && !confirmed(card.id) && !forkDraft(card.id)) return null;
    draftId = card.id;
    draftRev = card.rev;
    keepLocal(card.id, { ...design, rev: card.rev }, card.at);
    rememberTab();
    return card;
  }

  // ── The shelf, as cards: Open ──────────────────────

  let shelfData = null; // { templates, removed } as last read; null while reading or when it failed
  let shelfAway = false; // the last read failed: the list is what this browser holds
  let versionData = null; // { card, current, versions, shown }: one card's versions; shown null is the present

  const shelfLine = (text, action) => statusLine($('#shelfStatus'), text, action);

  function canvasWords(c) {
    if (c.canvases > 1) return 'Set of ' + count(c.canvases, 'canvas');
    const { width, height } = c.canvas || {};
    if (!width || !height) return 'No canvas size';
    const option = Array.from($('#canvasPreset').options).find((o) => o.value === width + 'x' + height);
    return option ? option.textContent.trim().replace(' — ', ' · ') : 'Custom · ' + width + '×' + height;
  }

  function cardPicture(src) {
    const box = el('div', 'tpl-card-thumb');
    if (!src) { // a design of this browser that was never drawn here
      box.classList.add('is-blank');
      box.append(icon('fa-image'), el('span', '', 'No picture yet'));
      return box;
    }
    const img = el('img');
    img.alt = '';
    img.loading = 'lazy'; // each picture not made yet costs a render: only the cards in view
    img.addEventListener('error', () => {
      box.classList.add('is-blank');
      box.replaceChildren(icon('fa-image'), el('span', '', "No picture: this design can't be drawn yet"));
    });
    img.src = src;
    box.append(img);
    return box;
  }

  const cardThumb = (c, size = 'thumb') => cardUrl(c.id, '/thumb?size=' + size + '&rev=' + encodeURIComponent(c.rev));

  // The designs that are only in this browser, as cards: all it holds while the
  // shelf can't be read, else those with no card there, and newer edits of a
  // card that the shelf would not take.
  function browserCards() {
    if (!shelfData && !shelfAway) return [];
    const there = new Set((shelfData ? shelfData.templates : []).map((c) => c.id));
    return readDraftList().map((d) => ({ ...d, draft: readDraft(d.id) })).filter(({ id, draft }) => {
      if (!draft) return false;
      return !there.has(id) || (id !== draftId && refused(id, draft));
    }).map(({ id, name, at, thumb, draft }) => ({ id, name, at, thumb, local: true, twin: there.has(id),
      refused: refused(id, draft), canvas: draft.template.canvas, canvases: (draft.canvases || []).length }));
  }

  const refused = (id, draft) => shelfEntry(id).refused === (draft.rev || FIRST_REV);

  // Designs removed here that never were on the shelf, or differ from its copy.
  function browserRemoved() {
    if (!shelfData && !shelfAway) return [];
    const disk = shelfData ? [...shelfData.templates, ...shelfData.removed] : [];
    return readRemoved().filter((d) => {
      const draft = readDraft(d.id);
      return draft && !disk.some((c) => c.id === d.id && c.rev === (draft.rev || FIRST_REV));
    }).map((d) => ({ ...d, local: true }));
  }

  function shelfCardRow(c) {
    const name = draftName(c);
    const current = c.id === draftId;
    const li = el('li', 'tpl-card');
    const what = el('div', 'tpl-card-what');
    what.append(el('strong', 'tpl-card-name', name), el('span', 'tpl-download-when', canvasWords(c)),
      el('span', 'tpl-download-when', 'Edited ' + when(c.at)));
    const badge = c.download ? el('span', 'rb-badge rb-badge--info') : null;
    if (badge) {
      badge.append(icon('fa-download'), ' v' + c.download.n + ' downloaded' + (c.download.at ? ' ' + day(c.download.at) : ''));
    }
    if (c.local) {
      const where = el('span', 'tpl-card-tag');
      where.append(icon('fa-triangle-exclamation'), ' ' + (shelfAway ? 'Kept in this browser'
        : 'Only in this browser' + (c.refused ? ': the shelf did not take it' : '')));
      what.append(where);
    }
    const acts = el('div', 'tpl-row-acts');
    const versions = c.local ? null : rowButton('rb-btn--outline ewok-btn--neutral', 'fa-clock-rotate-left',
      'Versions (' + c.versions + ')', 'Versions of ' + name, () => showVersions(c));
    if (current) {
      li.classList.add('is-current');
      li.setAttribute('aria-current', 'true');
      const tag = el('span', 'tpl-card-tag');
      tag.append(icon('fa-pen'), ' Editing now in this tab');
      what.append(tag);
      if (versions) acts.append(versions);
    } else {
      const which = name + (c.twin ? ", this browser's copy" : ''); // two cards of one template
      const open = rowButton('rb-btn--outline ewok-btn--neutral', null, 'Open', 'Open ' + which,
        () => (c.local ? openLocal(c) : openCard(c)));
      const remove = rowButton('rb-btn--ghost tpl-card-remove', 'fa-trash', 'Remove', 'Remove ' + which,
        () => (c.local ? removeLocal(c) : removeCard(c)));
      remove.title = 'Remove';
      // While the shelf can't be read, a design here may have a card there too: Remove waits.
      acts.append(open, ...(versions ? [versions] : []), ...(shelfAway ? [] : [remove]));
    }
    const picture = cardPicture(c.local ? c.thumb : cardThumb(c));
    if (c.local) picture.classList.add('is-local');
    li.append(picture, what, ...(badge ? [badge] : []), acts); // the badge has a row of its own on a phone
    return li;
  }

  function removedCardRow(r) {
    const name = draftName(r);
    if (r.local) {
      const dated = Number.isFinite(r.removedAt);
      return removedRow({ name, how: 'Removed' + (dated ? ' ' + when(r.removedAt) : '') + ' · Only in this browser',
        goes: dated ? r.removedAt + KEEP_DAYS * DAY_MS : null,
        restore: () => restoreLocal(r.id), forget: () => forgetLocal(r.id) });
    }
    return removedRow({ name, how: 'Removed ' + when(r.removed) + ' · ' + count(r.layers, 'layer'), goes: r.goes,
      restore: () => restoreCard(r.key, name), forget: () => forgetCard(r.key, name) });
  }

  // focus: the aria-label of the button to land on after a redraw.
  function drawShelf(focus) {
    const mine = browserCards();
    const all = [...(shelfData ? shelfData.templates : []), ...mine].sort((a, b) => b.at - a.at);
    const goneAt = (r) => (r.local ? r.removedAt : r.removed) || 0;
    const removed = [...(shelfData ? shelfData.removed : []), ...browserRemoved()].sort((a, b) => goneAt(b) - goneAt(a));
    const typed = $('#shelfSearch').value.trim();
    const q = typed.toLowerCase();
    const shown = all.filter((c) => !q || (draftName(c) + ' ' + canvasWords(c)).toLowerCase().includes(q));
    $('#shelfList').replaceChildren(...shown.map(shelfCardRow));
    $('#shelfEmpty').hidden = !shelfData || all.length > 0;
    const total = count(all.length, 'template');
    const only = mine.length ? ' ' + mine.length + (mine.length === 1 ? ' is' : ' are') + ' only in this browser.' : '';
    $('#shelfCount').textContent = !all.length ? ''
      : !shown.length ? 'No template has “' + typed + '” in its name or canvas. ' + total + ' in the list.'
        : q ? 'Showing ' + shown.length + ' of ' + total + '.'
          : shelfAway ? total + ' kept in this browser, the last edited first.'
            : total + ', the last edited first. EWOK saves each one to this computer as you work.' + only;
    $('#shelfRemoved').hidden = !removed.length;
    $('#shelfRemovedCount').textContent = removed.length;
    $('#shelfRemovedList').replaceChildren(...removed.map(removedCardRow));
    if (!focus) return;
    const to = [...$('#shelfDialog').querySelectorAll('button[aria-label]')].find((b) => b.getAttribute('aria-label') === focus);
    (to || $('#shelfSearch')).focus();
  }

  // Read the shelf again. False, with the reason on the line, when it could not be.
  async function loadShelf() {
    try {
      const resp = await fetch(SHELF_URL);
      const body = await readJson(resp);
      if (!resp.ok || !Array.isArray(body.templates)) throw new Error(body.error);
      takeShelf(body);
      return true;
    } catch (err) {
      shelfData = null;
      shelfAway = true;
      drawShelf();
      shelfLine('The shelf could not be read: EWOK is not answering. Is it still running? '
        + 'Designs edited here are kept in this browser meanwhile.');
      return false;
    }
  }

  // The shelf as just read. A design removed in another browser leaves this one
  // too: the shelf's trash holds the same copy.
  function takeShelf(body) {
    shelfData = { templates: body.templates, removed: Array.isArray(body.removed) ? body.removed : [] };
    shelfAway = false;
    const there = new Set(shelfData.templates.map((c) => c.id));
    dropLocal(shelfData.removed.filter((r) => r.id !== draftId && !there.has(r.id) && confirmed(r.id)
      && shelfEntry(r.id).rev === r.rev && !isRemoved(r.id)).map((r) => r.id));
  }

  // Let go of this browser's copy of designs the shelf, or its trash, holds.
  function dropLocal(ids) {
    if (!ids.length) return;
    try {
      writeLists(readDraftList().filter((d) => !ids.includes(d.id)), readRemoved());
      ids.forEach((id) => localStorage.removeItem(draftKey(id)));
    } catch (err) { /* storage blocked: there is no copy */ }
    ids.forEach((id) => noteShelf(id, () => null));
  }

  function shelfView(versions) {
    $('#shelfMain').hidden = versions;
    $('#shelfVersions').hidden = !versions;
  }

  // read: the page opened on the shelf as just read, else it is read now.
  async function showShelf(read = false) {
    const dialog = $('#shelfDialog');
    sweepRemoved();
    shelfView(false);
    shelfLine('');
    $('#shelfSearch').value = '';
    if (!read) {
      shelfData = null;
      shelfAway = false;
    }
    drawShelf();
    dialog.returnValue = '';
    if (!dialog.open) dialog.showModal();
    if (read) return;
    await flushShelf(); // so the card of the design on screen is as it is now
    await syncShelf();
    if (await loadShelf()) drawShelf();
  }

  async function openCard(c) {
    if (theirs) keepMine(); // edits held for Load or Keep mine
    const kept = currentKept();
    if (!kept && !untouched() && !replaceConfirm()) return;
    let doc;
    try {
      if (!isRemoved(c.id) && unsaved(c.id) && await pushShelf(c.id) === 'offline') throw new Error('offline');
      // A copy here that the shelf has not taken gets a card of its own, so this one is not written over it.
      if (readDraft(c.id) && !confirmed(c.id) && !forkDraft(c.id)) {
        shelfLine('Not opened: newer edits of it are only in this browser, and ' + NOT_KEPT);
        return;
      }
      const resp = await fetch(cardUrl(c.id));
      doc = await readJson(resp);
      if (!resp.ok) {
        shelfLine('Not opened: ' + doc.error);
        if (await loadShelf()) drawShelf();
        return;
      }
    } catch (err) {
      shelfLine('Not opened: could not reach EWOK. Is it still running?');
      return;
    }
    const draft = doc.body && parseDraft({ ...doc.body, rev: doc.rev });
    if (!draft) {
      shelfLine('Not opened: that template could not be read.');
      return;
    }
    // This browser's draft is the shelf's copy, so a reload comes back to it.
    moveTo(c.id, draft, kept, () => keepLocal(c.id, draft, doc.at));
  }

  // Close the shelf and show a design. kept: the one on screen is safe, and the line says where.
  function moveTo(id, draft, kept, ready) {
    const left = kept ? draftName(state.template) : null;
    $('#shelfDialog').close('opened');
    leaveDraft();
    ready();
    if (showDraft(id, draft)) ioStatus('Opened ' + draftName(draft.template) + '.' + (left ? ' ' + left + ' is kept under Open.' : ''));
  }

  // ── Cards of designs that are only in this browser ──

  function openLocal(c) {
    if (theirs) keepMine(); // edits held for Load or Keep mine
    const draft = readDraft(c.id);
    if (!draft) { // gone in another tab
      drawShelf();
      return;
    }
    const kept = currentKept();
    if (!kept && !untouched() && !replaceConfirm()) return;
    // With no card on the shelf, what it confirmed before does not count: the design is sent again.
    moveTo(c.id, draft, kept, () => { if (!shelfAway && !c.twin) noteShelf(c.id, (e) => ({ ...e, rev: null })); });
  }

  function removeLocal(c) {
    const name = draftName(c);
    const list = readDraftList();
    const entry = list.find((d) => d.id === c.id);
    if (!entry) {
      drawShelf();
      return;
    }
    try {
      writeLists(list.filter((d) => d !== entry), [{ ...entry, removedAt: Date.now() }, ...readRemoved()]);
    } catch (err) {
      shelfLine('Not removed: ' + NOT_KEPT);
      return;
    }
    drawShelf();
    sayRemoved(name, () => restoreLocal(c.id));
  }

  // Back among this browser's designs, and on to the shelf when it takes it.
  async function restoreLocal(id) {
    const gone = readRemoved();
    const found = gone.find((d) => d.id === id);
    if (!found) {
      drawShelf();
      return;
    }
    const { removedAt, full, ...entry } = found;
    const list = readDraftList();
    placeByDate(list, entry);
    try {
      writeLists(list, gone.filter((d) => d !== found), undefined, id);
    } catch (err) {
      shelfLine('Not restored: ' + NOT_KEPT);
      return;
    }
    noteShelf(id, (e) => ({ ...e, rev: null })); // sent again, whatever the shelf confirmed before
    await pushShelf(id);
    const read = await loadShelf();
    shelfLine('Restored ' + draftName(entry) + '.' + (read ? '' : ' EWOK is not answering, so it is in this browser only. '
      + 'The shelf could not be read.'));
    drawShelf('Open ' + draftName(entry));
  }

  function forgetLocal(id) {
    const d = readRemoved().find((r) => r.id === id);
    if (!d) {
      drawShelf();
      return;
    }
    const name = draftName(d);
    if (!confirm('Delete ' + name + " forever? It can't be brought back.")) return;
    if (!isRemoved(id) && readDraftList().some((r) => r.id === id)) {
      shelfLine('Not deleted: ' + name + ' was restored in another tab.');
    } else {
      shelfLine(dropForGood([id]) ? 'Deleted ' + name + ' forever.' : 'Not deleted: ' + NOT_KEPT);
    }
    drawShelf();
    focusRemoved();
  }

  // After a row of Recently removed is gone: its heading, or Search when that list is empty.
  function focusRemoved() {
    $($('#shelfRemoved').hidden ? '#shelfSearch' : '#shelfRemoved > summary').focus();
  }

  function sayRemoved(name, undo) {
    shelfLine('Removed ' + name + '. It waits 30 days under Recently removed.',
      { text: 'Undo', label: 'Undo removing ' + name, run: undo });
    $('#shelfStatus .tpl-status-action').focus();
  }

  async function removeCard(c) {
    const name = draftName(c);
    let key;
    try {
      // This browser's last edits go to disk first, so the trash holds them.
      if (!isRemoved(c.id) && unsaved(c.id) && await pushShelf(c.id) === 'offline') throw new Error('offline');
      const resp = await fetch(cardUrl(c.id), { method: 'DELETE' });
      const body = await readJson(resp);
      if (!resp.ok) {
        shelfLine('Not removed: ' + body.error);
        return;
      }
      key = body.key;
    } catch (err) {
      shelfLine('Not removed: could not reach EWOK.');
      return;
    }
    if (confirmed(c.id) && !isRemoved(c.id)) dropLocal([c.id]); // one design, one trash
    if (!await loadShelf()) return;
    drawShelf();
    sayRemoved(name, () => restoreCard(key, name));
  }

  async function restoreCard(key, name) {
    try {
      const resp = await fetch(SHELF_URL + '/removed/' + encodeURIComponent(key) + '/restore', { method: 'POST' });
      const body = await readJson(resp);
      if (!resp.ok) {
        shelfLine(resp.status === 409 ? body.error : 'Not restored: ' + body.error);
        return;
      }
    } catch (err) {
      shelfLine('Not restored: could not reach EWOK.');
      return;
    }
    if (!await loadShelf()) return;
    shelfLine('Restored ' + name + '.');
    drawShelf('Open ' + name);
  }

  // Delete one removed template, versions and all, before its 30 days are up.
  async function forgetCard(key, name) {
    if (!confirm('Delete ' + name + " and its versions forever? They can't be brought back.")) return;
    let said;
    try {
      const resp = await fetch(SHELF_URL + '/removed/' + encodeURIComponent(key), { method: 'DELETE' });
      said = resp.ok ? 'Deleted ' + name + ' forever.' : 'Not deleted: ' + (await readJson(resp)).error;
    } catch (err) {
      shelfLine('Not deleted: could not reach EWOK.');
      return;
    }
    if (!await loadShelf()) return;
    drawShelf();
    shelfLine(said);
    focusRemoved();
  }

  // ── One card's versions ────────────────────────────

  const VERSION_WORDS = {
    hour: ['fa-clock-rotate-left', 'Kept while editing'],
    'before-restore': ['fa-rotate-left', 'Kept before a restore'],
    'set-aside': ['fa-copy', "Set aside for another tab's"],
  };

  function versionWords(v) {
    if (!v) return ['fa-pen', 'Now'];
    if (v.why === 'download') return ['fa-download', v.n ? 'v' + v.n + ' downloaded' : 'Downloaded'];
    return VERSION_WORDS[v.why] || ['fa-clock-rotate-left', 'Kept'];
  }

  const versionContents = (v) => [count(v.layers, 'layer'), v.canvases > 1 && count(v.canvases, 'canvas')].filter(Boolean).join(', ');

  // A version keeps the design, not its pictures: what became of those since.
  function artWords({ changed, missing, unknown }) {
    const are = (ids, one, more) => inWords(ids) + (ids.length === 1 ? one : more);
    return [changed.length && are(changed, ' was replaced since', ' were replaced since'),
      missing.length && are(missing, ' is not in the library any more', ' are not in the library any more'),
      unknown.length && are(unknown, ' may be another picture now', ' may be other pictures now')
        + ': EWOK did not note it when it kept this version'].filter(Boolean).join('. ') + '.';
  }

  async function showVersions(c, said = '') {
    let body;
    try {
      const resp = await fetch(cardUrl(c.id, '/versions'));
      body = await readJson(resp);
      if (!resp.ok) {
        shelfLine('Versions not shown: ' + body.error);
        return;
      }
    } catch (err) {
      shelfLine('Versions not shown: could not reach EWOK.');
      return;
    }
    versionData = { card: { ...c, rev: body.current.rev }, current: body.current, versions: body.versions || [], shown: null };
    shelfView(true);
    $('#versionHeading').textContent = draftName(body.current) + ': versions';
    $('#versionStatus').textContent = said;
    drawVersions();
    $(said ? '#versionHeading' : '#shelfBack').focus();
  }

  function versionRow(v) {
    const { card, current, shown } = versionData;
    const [glyph, words] = versionWords(v);
    const at = v ? v.at : current.at;
    const showing = shown === (v ? v.id : null);
    const li = el('li', 'tpl-download' + (showing ? ' is-shown' : ''));
    const what = el('div', 'tpl-download-what');
    const why = el('strong', 'tpl-version-why');
    why.append(icon(glyph), ' ' + words);
    what.append(why, el('span', 'tpl-download-when', (v ? '' : 'Edited ') + when(at) + ' · ' + versionContents(v || current)));
    if (v && v.why === 'download' && (v.file || v.sha256)) {
      what.append(el('span', 'tpl-download-when tpl-download-file',
        [v.file, v.sha256 && 'sha256 ' + v.sha256.slice(0, 12)].filter(Boolean).join(' · ')));
    }
    if (v && v.art) {
      const art = el('span', 'tpl-card-tag');
      art.append(icon('fa-triangle-exclamation'), ' ' + artWords(v.art) + (v.art.changed.length ? " The picture shows today's." : ''));
      what.append(art);
    }
    const from = v ? words + ' from ' + when(at) : 'the design as it is now';
    const acts = el('div', 'tpl-row-acts');
    const show = rowButton('rb-btn--outline ewok-btn--neutral', showing ? 'fa-check' : 'fa-eye', showing ? 'Showing' : 'Preview',
      (showing ? 'Showing ' : 'Preview ') + from, () => {
        versionData.shown = v ? v.id : null;
        drawVersions('Showing ' + from);
      });
    show.setAttribute('aria-pressed', String(showing));
    acts.append(show);
    if (v) {
      acts.append(rowButton('rb-btn--outline ewok-btn--neutral', 'fa-rotate-left', 'Restore', 'Restore ' + from,
        () => restoreVersion(v, from)));
    }
    li.append(rowThumb(v ? cardUrl(card.id, '/versions/' + v.id + '/thumb') : cardThumb(card)), what, acts);
    return li;
  }

  function drawVersions(focus) {
    const { card, current, versions, shown } = versionData;
    const picked = versions.find((v) => v.id === shown) || null;
    $('#versionList').replaceChildren(versionRow(null), ...versions.map(versionRow));
    const img = $('#versionImage');
    const src = picked ? cardUrl(card.id, '/versions/' + picked.id + '/thumb?size=large') : cardThumb(card, 'large');
    const caption = versionWords(picked)[1] + ' · ' + (picked ? '' : 'Edited ') + when(picked ? picked.at : current.at)
      + (picked && picked.art ? ' · ' + artWords(picked.art).slice(0, -1) : '');
    img.hidden = false;
    img.onerror = () => {
      img.hidden = true;
      $('#versionCaption').textContent = caption + ". No picture: this design can't be drawn.";
    };
    if (img.getAttribute('src') !== src) img.src = src;
    $('#versionCaption').textContent = caption;
    if (!focus) return;
    const to = [...$('#versionList').querySelectorAll('button[aria-label]')].find((b) => b.getAttribute('aria-label') === focus);
    if (to) to.focus();
  }

  // today: the person was told which pictures differ, and said to go ahead.
  async function restoreVersion(v, from, today = false) {
    const { card } = versionData;
    const say = (text) => { $('#versionStatus').textContent = text; };
    let doc;
    try {
      const resp = await fetch(cardUrl(card.id, '/versions/' + v.id + '/restore' + (today ? '?art=today' : '')), { method: 'POST' });
      doc = await readJson(resp);
      if (resp.status === 409 && doc.art) {
        if (confirm('Restore ' + from + '? ' + artWords(doc.art) + " The design comes back with the library's pictures as "
          + "they are, today's. A replaced or deleted one waits 30 days under Assets, Recently deleted.")) {
          await restoreVersion(v, from, true);
        } else say('Not restored: the template is as it was.');
        return;
      }
      if (!resp.ok) {
        say('Not restored: ' + doc.error);
        return;
      }
    } catch (err) {
      say('Not restored: could not reach EWOK.');
      return;
    }
    const draft = doc.body && parseDraft({ ...doc.body, rev: doc.rev });
    const here = card.id === draftId;
    if (draft && (here || readDraft(card.id))) keepLocal(card.id, draft, doc.at);
    if (draft && here) {
      settleTheirs();
      loadTemplate(draft.template, draft.roleLabels, draft.canvases, draft.active);
      dirty = false;
      resetHistory();
    }
    await loadShelf();
    const now = (shelfData ? shelfData.templates : []).find((c) => c.id === card.id) || card;
    await showVersions(now, 'Restored ' + from + '.' + (doc.kept
      ? ' The design as it was a moment ago is kept here too, as “Kept before a restore”.' : ''));
  }

  // The page opens on the shelf in a new tab when this browser holds no design.
  async function startShelf(fresh) {
    await syncShelf();
    if (!fresh) return;
    try {
      const resp = await fetch(SHELF_URL);
      const body = resp.ok ? await readJson(resp) : {};
      if (Array.isArray(body.templates) && body.templates.length && !draftId && untouched()) {
        takeShelf(body);
        showShelf(true);
      }
    } catch (err) { /* EWOK away: the new template is on screen */ }
  }

  function bindShelf() {
    const dialog = $('#shelfDialog');
    $('#openShelf').addEventListener('click', () => showShelf());
    $('#shelfClose').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', (e) => { if (e.target === dialog) dialog.close(); }); // the backdrop
    dialog.addEventListener('close', () => $(dialog.returnValue === 'opened' ? '#tplName' : '#openShelf').focus());
    $('#shelfSearch').addEventListener('input', () => drawShelf());
    $('#shelfBack').addEventListener('click', async () => {
      shelfView(false);
      const name = versionData ? 'Versions of ' + draftName(versionData.current) : null;
      if (await loadShelf()) drawShelf(name);
    });
    $('#shelfNew').addEventListener('click', () => {
      dialog.close('opened');
      $('#newTemplate').click();
    });
    // A tab closed inside SHELF_DELAY of its last edit, or before the answer
    // to a save that closing cuts off: send it on the way out, and that of a
    // design left just before.
    // The draft holds it either way, and the next page load sends what is not confirmed.
    window.addEventListener('pagehide', () => {
      if ((shelfTimer || shelfSending) && draftId && shelfOutcome !== 'offline') pushShelf(draftId, true);
      left.forEach((id) => { if (leftUnsaved(id)) pushShelf(id, true); });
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
    const set = () => {
      document.documentElement.style.setProperty('--tpl-bar-h', `${bar.offsetHeight}px`);
      // A missing-asset warning already lets the bar go on a phone (template.css).
      bar.classList.toggle('is-tall', oneColumn.matches && $('#missingAssets').hidden
        && bar.offsetHeight > window.innerHeight * 0.4);
    };
    set();
    window.addEventListener('resize', set);
    if (window.ResizeObserver) new ResizeObserver(set).observe(bar);
  }

  // Before the page scrolls, the title sits above the action bar and pushes
  // the stage down, so the CSS size (which assumes the stuck position) would
  // run past the window. Cap the image by the room actually left under the
  // stage's top; once stuck, the cap is larger than the CSS size and does nothing.
  let measureRoom = () => {};
  function trackStageRoom() {
    const stage = $('#stageView');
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
    measureRoom = set;
    set();
    window.addEventListener('scroll', queue, { passive: true });
    window.addEventListener('resize', queue);
  }

  // ── The live strip: the preview beside the field, on a phone ──
  // In one column the preview is thousands of pixels below the fields. While
  // a field is edited and the stage is off the screen, a strip at the top
  // shows the last render, the edited layer close up, and how it went in
  // words. It covers the action bar, which comes back when the field is left.

  const oneColumn = window.matchMedia('(max-width: 900px)'); // as in template.css
  const STRIP_FIELDS = '.tpl-controls :is(input:not([type="file"]), select, textarea, .tpl-crop-frame)';
  let stripState = 'busy';

  // The part of the window a person can see: with the keyboard up it is
  // shorter, and iPhone Safari also moves it down the page.
  function seenArea() {
    const vv = window.visualViewport;
    return vv ? { top: vv.offsetTop, height: vv.height } : { top: 0, height: window.innerHeight };
  }

  function stripField() {
    const field = document.activeElement;
    return oneColumn.matches && field && field.matches(STRIP_FIELDS) ? field : null;
  }

  function stageInView() {
    const r = $('#stageView').getBoundingClientRect();
    const { top, height } = seenArea();
    return Math.min(r.bottom, top + height) - Math.max(r.top, top) > r.height / 2;
  }

  function placeStrip() {
    const strip = $('#liveStrip');
    if (document.activeElement === strip) return;
    const on = Boolean(stripField()) && !stageInView();
    if (on) {
      const { top, height } = seenArea();
      const root = document.documentElement.style;
      root.setProperty('--strip-top', `${top}px`);
      root.setProperty('--strip-h', `${Math.round(Math.max(100, Math.min(176, height * 0.34)))}px`);
    }
    strip.hidden = !on;
    document.documentElement.classList.toggle('has-strip', on);
    drawStrip();
  }

  function stripOutcome(outcome) {
    stripState = outcome;
    drawStrip();
  }

  function drawStrip() {
    if ($('#liveStrip').hidden) return;
    const src = $('#previewImage').getAttribute('src');
    [$('#stripImage'), $('#stripZoomImage')].forEach((img) => {
      if (src && img.getAttribute('src') !== src) img.src = src;
      img.hidden = !src;
    });
    if (stripState === 'done') {
      $('#stripSay').replaceChildren(...Array.from($('#warningCount').childNodes, (n) => n.cloneNode(true)));
    } else {
      const icon = el('i', stripState === 'busy' ? 'fas fa-rotate' : 'fas fa-circle-xmark');
      icon.setAttribute('aria-hidden', 'true');
      $('#stripSay').replaceChildren(icon, stripState === 'busy' ? ' Updating…' : ' Not rendered: EWOK is not running');
    }
    drawStripZoom();
  }

  // The edited layer's box, as large as the strip allows.
  function drawStripZoom() {
    const zoom = $('#stripZoom');
    const field = stripField();
    const { naturalWidth: w, naturalHeight: h } = $('#previewImage');
    zoom.hidden = !(field && field.closest('#propsSection') && current() && w);
    if (zoom.hidden) return;
    const b = boxAt(state.selected);
    const scale = Math.min((0.94 * zoom.clientWidth) / (b.w * w), (0.94 * zoom.clientHeight) / (b.h * h), 1);
    Object.assign($('#stripZoomImage').style, {
      width: `${w * scale}px`,
      height: `${h * scale}px`,
      left: `${zoom.clientWidth / 2 - (b.x + b.w / 2) * w * scale}px`,
      top: `${zoom.clientHeight / 2 - (b.y + b.h / 2) * h * scale}px`,
    });
  }

  // Bring the field, with its label, out from under the strip or the keyboard.
  function revealField() {
    const field = stripField();
    if (!field || $('#liveStrip').hidden) return;
    const r = field.getBoundingClientRect();
    const label = field.labels && field.labels[0] && field.labels[0].getBoundingClientRect();
    const from = label && label.height && label.top < r.top && r.top - label.top < 80 ? label.top : r.top;
    const { top, height } = seenArea();
    const over = from - ($('#liveStrip').getBoundingClientRect().bottom + 8);
    const under = r.bottom - (top + height - 8);
    if (over < 0) window.scrollBy(0, over);
    else if (under > 0) window.scrollBy(0, Math.min(under, over));
  }

  function bindStrip() {
    let pressed = false;
    let reveal = false;
    let queued = false;
    const run = () => {
      queued = false;
      if (pressed) return; // the release queues it again
      placeStrip();
      if (reveal) revealField();
      reveal = false;
    };
    const queue = (andReveal) => {
      reveal = reveal || andReveal;
      if (!queued) { queued = true; requestAnimationFrame(run); }
    };
    // Nothing moves between a press and its release, or the click would miss.
    document.addEventListener('pointerdown', () => { pressed = true; }, true);
    ['pointerup', 'pointercancel'].forEach((type) => document.addEventListener(type, () => {
      pressed = false;
      queue(false);
    }, true));
    document.addEventListener('focusin', () => queue(true));
    document.addEventListener('focusout', () => queue(false));
    window.addEventListener('scroll', () => queue(false), { passive: true });
    window.addEventListener('resize', () => queue(true));
    if (window.visualViewport) {
      window.visualViewport.addEventListener('resize', () => queue(true)); // the keyboard opened or closed
      window.visualViewport.addEventListener('scroll', () => queue(false));
    }
    const strip = $('#liveStrip');
    strip.addEventListener('mousedown', (e) => e.preventDefault()); // the field keeps focus until the click
    strip.addEventListener('click', () => {
      document.activeElement.blur();
      placeStrip();
      const bar = $('.tpl-actionbar');
      const under = getComputedStyle(bar).position === 'sticky' ? bar.offsetHeight : 0;
      window.scrollBy(0, $('#stageView').getBoundingClientRect().top - under - 8);
    });
  }

  // ── Start ──────────────────────────────────────────

  function init() {
    $$('input[type="color"][data-hex-name]').forEach((swatch) => attachHex(swatch, swatch.dataset.hexName, { alpha: true }));
    bindCanvas();
    bindArt();
    bindAssets();
    bindLayerButtons();
    bindProperties();
    bindValues();
    bindSavedSamples();
    bindExport();
    bindDevices();
    bindView();
    bindRoles();
    bindEaNames();
    bindPersonFields();
    bindTemplateScreen();
    bindHistory();
    bindSet();
    bindFleet();
    bindPreflight();
    bindDownloads();
    bindShelf();
    bindDrafts();
    bindTabs();
    trackBarHeight();
    trackStageRoom();
    bindStrip();
    drawVariants();
    drawSet();
    drawLayers();
    drawProperties();
    startDraft();
  }

  document.addEventListener('DOMContentLoaded', init);
})();
