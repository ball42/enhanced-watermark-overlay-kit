/* A colour field, shared by the photo editor (app.js) and the template
   designer (template.js): every swatch gets its hex beside it as text. Hue
   alone can't tell a dark navy from a dark green for a red-green colour-blind
   user, and a brand guide gives colours as hex, so the field shows and takes
   "#RRGGBB", kept in step with the swatch both ways, with a line below that
   explains a bad entry in words. The template designer's fields also take an
   alpha ("#RRGGBBAA", { alpha: true }): a native swatch holds RGB only, so the
   field keeps the alpha itself, shows all 8 digits and says the opacity in
   words. Read a colour with colorOf(). Its look is the "A colour field" block in
   style.css. Loaded before each page's own script, as window.EwokHex. */
(function () {
  'use strict';

  let hexIds = 0;

  // What a typed hex means: { hex: '#RRGGBB' }, { error: words }, or {} for
  // a 3-digit hex while still typing (allowShort is false until committed).
  // allowAlpha also takes 8 digits, as { hex, alpha: 'AA' }.
  function parseHex(typed, allowShort, allowAlpha) {
    const t = typed.trim();
    const digits = t.replace(/^#/, '');
    if (!digits) return { error: 'Type a color as # and 6 hex digits, like #336699.' };
    const bad = digits.match(/[^0-9a-f]/i);
    if (bad) return { error: `"${bad[0]}" is not a hex digit: use 0 to 9 and A to F, like #336699.` };
    if (digits.length === 6) return { hex: `#${digits.toUpperCase()}` };
    if (digits.length === 8 && allowAlpha) {
      return { hex: `#${digits.slice(0, 6).toUpperCase()}`, alpha: digits.slice(6).toUpperCase() };
    }
    if (digits.length === 3 && allowShort) return { hex: `#${[...digits.toUpperCase()].map((c) => c + c).join('')}` };
    if (digits.length === 3) return {};
    const tail = digits.length === 8 ? ' Transparency is not set here.' : '';
    return { error: `${t} has ${digits.length} hex digit${digits.length === 1 ? '' : 's'}; a color needs 6${allowAlpha ? ' (or 8 with opacity)' : ''}, like #336699.${tail}` };
  }

  // A field's alpha as two hex digits, '' when solid: FF is solid too, and is
  // written as 6 digits.
  const alphaDigits = (aa) => (aa && aa.toUpperCase() !== 'FF' ? aa.toUpperCase() : '');

  // The whole colour a swatch stands for: "#RRGGBB", or "#RRGGBBAA" when its
  // field holds an alpha. Read this, not swatch.value, where alpha is kept.
  function colorOf(swatch) {
    return swatch.value.toUpperCase() + (swatch.hexField ? swatch.hexField.alpha : '');
  }

  // Wraps a swatch with its hex field and error line and returns the wrapper,
  // which callers hide and show in place of the swatch. name is the field's
  // spoken name; a swatch given none (a photo overlay row) takes its numbered
  // name from data-name, which the page's row naming fills in. With
  // { alpha: true } the field keeps an alpha: a pick or 6 typed digits change
  // the RGB only, and 8 digits set both.
  function attachHex(swatch, name, { alpha: takesAlpha = false } = {}) {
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
    const note = document.createElement('small'); // the opacity, in words
    note.className = 'color-hex-note';
    note.id = `${text.id}Note`;
    text.setAttribute('aria-describedby', takesAlpha ? `${note.id} ${error.id}` : error.id);
    wrap.append(swatch, text);
    field.append(wrap, ...(takesAlpha ? [note] : []), error);
    const clear = () => {
      error.textContent = '';
      text.removeAttribute('aria-invalid');
    };
    const show = () => {
      const { alpha } = swatch.hexField;
      text.value = colorOf(swatch);
      note.textContent = alpha
        ? `${Math.round((parseInt(alpha, 16) / 255) * 100)}% opacity, kept when you change the color. End the hex in FF for solid.`
        : '';
      clear();
    };
    swatch.hexField = { alpha: '', takesAlpha, show };
    show();
    // A pick on the swatch writes the text.
    ['input', 'change'].forEach((ev) => swatch.addEventListener(ev, show));
    // Text writes the swatch as soon as it is a full colour, then tells the
    // swatch's own listeners, which update the design and the preview.
    const apply = (hex, alpha) => {
      const before = colorOf(swatch);
      if (alpha !== undefined) swatch.hexField.alpha = alphaDigits(alpha); // 6 digits leave it alone
      swatch.value = hex.toLowerCase();
      if (colorOf(swatch) === before) return;
      swatch.dispatchEvent(new Event('input', { bubbles: true }));
      swatch.dispatchEvent(new Event('change', { bubbles: true }));
    };
    text.addEventListener('input', () => {
      const { hex, alpha } = parseHex(text.value, false, takesAlpha);
      if (!hex) return; // still typing: say nothing until Enter or Tab
      const [typed, at] = [text.value, text.selectionStart];
      apply(hex, alpha);
      text.value = typed; // the user's own spelling until they leave the field
      text.setSelectionRange(at, at);
      clear();
    });
    text.addEventListener('change', () => { // Enter, Tab or a click away
      const { hex, alpha, error: problem } = parseHex(text.value, true, takesAlpha);
      if (hex) {
        apply(hex, alpha);
        show();
        return;
      }
      error.textContent = `Error: ${problem} Still using ${colorOf(swatch)}.`;
      text.setAttribute('aria-invalid', 'true');
    });
    return field;
  }

  // Sets a swatch from code (a redraw, Undo, a draft, Reset) and its hex with
  // it; never set a swatch's .value directly, or its hex goes stale.
  function setSwatch(swatch, color) {
    swatch.value = color.slice(0, 7).toLowerCase();
    if (!swatch.hexField) return;
    swatch.hexField.alpha = swatch.hexField.takesAlpha ? alphaDigits(color.slice(7)) : '';
    swatch.hexField.show();
  }

  window.EwokHex = { parseHex, attachHex, setSwatch, colorOf };
})();
