/* A colour field, shared by the photo editor (app.js) and the template
   designer (template.js): every swatch gets its hex beside it as text. Hue
   alone can't tell a dark navy from a dark green for a red-green colour-blind
   user, and a brand guide gives colours as hex, so the field shows and takes
   "#RRGGBB", kept in step with the swatch both ways, with a line below that
   explains a bad entry in words. Its look is the "A colour field" block in
   style.css. Loaded before each page's own script, as window.EwokHex. */
(function () {
  'use strict';

  let hexIds = 0;

  // What a typed hex means: { hex: '#RRGGBB' }, { error: words }, or {} for
  // a 3-digit hex while still typing (allowShort is false until committed).
  function parseHex(typed, allowShort) {
    const t = typed.trim();
    const digits = t.replace(/^#/, '');
    if (!digits) return { error: 'Type a color as # and 6 hex digits, like #336699.' };
    const bad = digits.match(/[^0-9a-f]/i);
    if (bad) return { error: `"${bad[0]}" is not a hex digit: use 0 to 9 and A to F, like #336699.` };
    if (digits.length === 6) return { hex: `#${digits.toUpperCase()}` };
    if (digits.length === 3 && allowShort) return { hex: `#${[...digits.toUpperCase()].map((c) => c + c).join('')}` };
    if (digits.length === 3) return {};
    const tail = digits.length === 8 ? ' Transparency is not set here.' : '';
    return { error: `${t} has ${digits.length} hex digit${digits.length === 1 ? '' : 's'}; a color needs 6, like #336699.${tail}` };
  }

  // Wraps a swatch with its hex field and error line and returns the wrapper,
  // which callers hide and show in place of the swatch. name is the field's
  // spoken name; a swatch given none (a photo overlay row) takes its numbered
  // name from data-name, which the page's row naming fills in.
  function attachHex(swatch, name) {
    const field = document.createElement('div');
    field.className = 'color-field';
    const wrap = document.createElement('div');
    wrap.className = 'color-input';
    swatch.replaceWith(field);
    const text = document.createElement('input');
    text.type = 'text';
    text.className = 'color-hex';
    text.id = `${swatch.id || `swatch${++hexIds}`}Hex`;
    if (name) text.setAttribute('aria-label', `${name}, hex`);
    else text.dataset.name = `${swatch.dataset.name}, hex`;
    Object.assign(text, { autocomplete: 'off', spellcheck: false, maxLength: 9 });
    text.setAttribute('autocapitalize', 'characters');
    const error = document.createElement('small');
    error.className = 'color-hex-error';
    error.id = `${text.id}Error`;
    error.setAttribute('aria-live', 'polite'); // only a committed entry changes it
    text.setAttribute('aria-describedby', error.id);
    wrap.append(swatch, text);
    field.append(wrap, error);
    const clear = () => {
      error.textContent = '';
      text.removeAttribute('aria-invalid');
    };
    swatch.hexField = { show: () => { text.value = swatch.value.toUpperCase(); clear(); } };
    swatch.hexField.show();
    // A pick on the swatch writes the text.
    ['input', 'change'].forEach((ev) => swatch.addEventListener(ev, swatch.hexField.show));
    // Text writes the swatch as soon as it is a full colour, then tells the
    // swatch's own listeners, which update the design and the preview.
    const apply = (hex) => {
      if (hex.toLowerCase() === swatch.value) return;
      swatch.value = hex.toLowerCase();
      swatch.dispatchEvent(new Event('input', { bubbles: true }));
      swatch.dispatchEvent(new Event('change', { bubbles: true }));
    };
    text.addEventListener('input', () => {
      const { hex } = parseHex(text.value, false);
      if (!hex) return; // still typing: say nothing until Enter or Tab
      const [typed, at] = [text.value, text.selectionStart];
      apply(hex);
      text.value = typed; // the user's own spelling until they leave the field
      text.setSelectionRange(at, at);
      clear();
    });
    text.addEventListener('change', () => { // Enter, Tab or a click away
      const { hex, error: problem } = parseHex(text.value, true);
      if (hex) {
        apply(hex);
        swatch.hexField.show();
        return;
      }
      error.textContent = `Error: ${problem} Still using ${swatch.value.toUpperCase()}.`;
      text.setAttribute('aria-invalid', 'true');
    });
    return field;
  }

  // Sets a swatch from code (a redraw, Undo, a draft, Reset) and its hex with
  // it; never set a swatch's .value directly, or its hex goes stale.
  function setSwatch(swatch, color) {
    swatch.value = color.slice(0, 7).toLowerCase();
    if (swatch.hexField) swatch.hexField.show();
  }

  window.EwokHex = { parseHex, attachHex, setSwatch };
})();
