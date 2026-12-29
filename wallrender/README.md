# wallrender

Renders wallpaper **templates** with **device variables**. EWOK uses it to preview a design; JAWA's Brander uses the same code (vendored, hash-pinned) to render each device's wallpaper. The preview is therefore exactly what a device receives.

It depends only on Pillow and qrcode: no Flask, no network, no Jamf.

```python
from wallrender import render, lint, validate

problems = validate(template)                     # [] when the template is renderable
image = render(template, values, asset_resolver)  # RGB PIL image, ready to deliver
warnings = lint(template, values, asset_resolver) # missing values, missing glyphs
```

- `values` is a dict of device data, for example built from the verified Jamf record. Nested dicts are addressed with dots: `{{location.building}}`.
- `asset_resolver(asset_id)` returns PNG or JPEG bytes, or a PIL image; raise `KeyError` for an unknown id. Templates never contain file paths, only asset ids.
- Every failure, whether from the template, the values or the assets, raises `TemplateError`, never another exception.
- Rendering one template many times (a batch of devices, a preview after each edit)? Pass one `AssetCache()` as `cache=` to `render`, `render_with_report` or `render_with_lint`. Decoded assets and resized image layers are then reused across calls instead of decoded and resized again: a 2000 px logo over 200 devices costs one decode, not 200. Entries are keyed by a digest of the resolver's bytes, so a changed asset is decoded again; the cache is thread-safe and bounded (256 MB by default, least recently used out first). Assets the resolver returns as PIL images are not cached. Without a cache nothing changes (from 0.14.0).
- A canvas that is opaque everywhere (a solid colour, or a photo with no transparency) is no longer composited over black at the end; the pixels are the same and a render is about twice as fast. A background with any transparency still renders black there (from 0.14.0).
- Every picture is drawn as sRGB, and no render carries a colour profile (from 0.16.0). See **Colours** below for which pixels that changes.

## Preview from the command line

```bash
wallrender preview template.json sample-device.json -o preview.png
```

It renders the template with the sample values, writes the PNG, and prints warnings for:

- variables with no value;
- characters the font cannot draw;
- text that shrank below half its set size, or is cut off even at the minimum size;
- text that shrank below 1.2% of the canvas height (34 px on a 2796 px iPhone canvas), too small to read on the device;
- text whose contrast against what is behind it is below WCAG's 4.5:1, or 3:1 for large text. It is judged against the worst part of the box, not its average: white text over a photo that is half sky and half trees is held to the sky. The brightest and darkest 5% of a 16x16 sample of the box are ignored, so a star or a logo corner does not fail it (from 0.13.1).
- QR codes whose box is too small to draw them, whose modules are under 3 px, or whose colors have a contrast below 3:1, any of which phones may fail to scan. A translucent QR background is judged the same way as text: against the worst part of what is behind the box, so a light color over a photo that is half dark does not pass on the average (from 0.13.2).

It numbers layers from 1 and names each one as EWOK's layer list does, for example `layer 1 (text: {{device_name}})`. The library's own messages (`lint`, `fit_warnings`) number layers from 0.

Assets load from the template's folder (`<id>.png`, `.jpg` or `.jpeg`), or from `--assets DIR`. `--stress` also writes `OUT-long.png` and `OUT-empty.png`, with every variable the template uses set to a long, wide value and then to nothing, and one `OUT-role-<key>.png` per role variant. `--devices iphone-6.7,ipad-12.9` (or `--devices all`) also checks which layers each device crops off or covers with its clock, controls or dock, as EWOK's device grid does; `wallrender devices` lists the ids. `--screen lock` or `--screen home` picks the screen; by default it is the template's `screen`, and `both` checks each. `--strict` exits 3 when there are warnings in any of them, device warnings included, for use in CI.

TEMPLATE may also be a `.brander.json` package, the one file EWOK's Download for JAWA writes and JAWA's template store keeps: it renders the package's template with the assets inside it, so a stored version can be checked without unpacking it. `--assets DIR` still overrides: an asset found there is used instead of the package's copy. Any other JSON with a `kind` field, such as a template set, exits 1 with "not a template or package" (from 0.15.1). Exit 1 means nothing was written, because the template, the values or an asset was unusable. An `-o` that can't be written (no .png or .jpg ending, a folder that does not exist) also exits 1 with one "error:" line (from 0.15.2; `set add` and `set export` from 0.15.3). `python -m wallrender` works too.

## Template format (schema v1)

```json
{
  "schema_version": 1,
  "name": "Brander basic",
  "canvas": {"width": 1290, "height": 2796},
  "background": {"color": "#0B2545"},
  "layers": [
    {"type": "text", "text": "{{device_name}}", "box": {"x": 0.08, "y": 0.54, "w": 0.84, "h": 0.05},
     "size": 0.028, "color": "#FFFFFF", "align": "center"},
    {"type": "qr", "data": "jamf-device:{{jss_id}}", "box": {"x": 0.35, "y": 0.68, "w": 0.3, "h": 0.14}},
    {"type": "image", "asset": "logo", "box": {"x": 0.4, "y": 0.1, "w": 0.2, "h": 0.1}}
  ]
}
```

| Field | Rules |
|---|---|
| `canvas` | Whole pixels, at most 8192 per side and 40 MP in total. It may be omitted when the background is an asset, in which case the asset's size is used. |
| `background` | Either `{"color": "#RRGGBB"}` or `{"asset": "<id>"}`. An asset is scaled to cover the canvas and center-cropped. |
| `box` | `x`, `y`, `w`, `h` as fractions of the canvas (0–1), entirely inside the canvas. Fractions let one layout scale across screen sizes. |
| `text` | At most 500 characters, with `{{variables}}`. `size` is a fraction of canvas height (for example 0.028). `align` is `left`, `center` or `right`, and applies to every line of multi-line text; the text block is centered vertically in its box. Text that does not fit is handled by the layer's overflow policy (below). Font: `noto-sans` (bundled). `weight` is `regular` (the default), `medium`, `semibold` or `bold`. |
| `qr` | `data` of at most 512 characters, with `{{variables}}`. Drawn square, centered in its box, with a quiet zone so it scans. `color` and `background` are optional. `hide_if_empty` works as for text. |
| `image` | `asset` id matching `^[a-z0-9_-]{1,64}$`, contained (never stretched) and centered in its box. |
| `panel` | A filled rectangle that fills its box: a backdrop that keeps text readable over a photo. `color` (default black), `opacity` from 0 to 1 (default 1, multiplied with any alpha in the color) and `radius`, the corner radius as a fraction of the shorter side from 0 to 0.5 (default 0). Put it before the layers it sits behind; lint's contrast check sees it. |
| Colors | `#RRGGBB` or `#RRGGBBAA`. |
| Layers | At most 50, drawn in list order. |

**Long and empty values.** Each text layer chooses what happens:

| Field | Effect |
|---|---|
| `overflow: "shrink"` | The default. The text shrinks until it fits the box. Below `min_size` it is cut off at the box edge. |
| `overflow: "ellipsis"` | The text shrinks down to `min_size`, then is shortened with "…" so it fits the width. Without `min_size` it keeps its set size and is only shortened. |
| `min_size` | The smallest font size allowed, as a fraction of canvas height, at most `size`. |
| `hide_if_empty: true` | Skip the layer when any of its variables has no value, so `"Asset {{asset_tag}}"` disappears instead of printing a bare "Asset". QR layers accept it too. |

**Variables** are `{{path}}` only: letters, digits, `_` and dots, with no filters and no code.

- **What prints:** only scalars (strings and numbers). A missing, empty or non-scalar value (a dict or list) renders as nothing, never as the literal `{{...}}` or a whole data subtree, and `lint` reports it.
- **Length caps:** each value is capped at 200 characters, and the final text at 500.

**Output** is an RGB image. Transparent areas render black.

- **Deterministic:** for a given Pillow version, the same template, values and assets always give the same pixels. Text uses Pillow's BASIC layout engine, the named instance of the bundled font that the layer's `weight` picks (Regular by default), and whole-pixel positions.
- **Pinning:** pin Pillow exactly where byte-identical output across hosts matters.

**Colours** (from 0.16.0). A render's numbers are sRGB, so a screen shows the photo and the template's own colours as designed.

- **A picture with another colour profile** (a Mac screenshot or an iPhone photo in Display P3, a press's CMYK) is converted to sRGB when it is opened. Before, its numbers were used as they were and its profile went out with a render over it, which shifted the text and panel colours too.
- **A 16-bit greyscale PNG** is drawn at its own levels. Before, every level above 255 of 65535 came out white.
- **Everything else is the same pixels as 0.15.3**: text, panels, QR codes, pictures with no profile, and pictures whose profile is sRGB. A profile that is broken, over 4 MB or for another kind of picture is ignored.
- No template field changed, so `required_version` does not ask for 0.16.0: an older copy still draws such a picture the old way, with no warning.

Pillow's LittleCMS does the conversion (its wheels include it). Without it, pictures are drawn by their own numbers and a warning is logged.

**Weight needs wallrender 0.12.0 or later.** Versions before 0.13.0 do not check unknown layer fields, so they render a `weight` layer as Regular with no warning. Vendor 0.12.0 or later into JAWA before templates that use `weight` go to devices.

**Version checks.** From 0.13.0, `validate()` reports a field that a layer's type does not have (`layer 0: unknown fields ['shadow']`), so a template made for a newer release fails in an older copy instead of rendering without the feature. `required_version(template)` returns the lowest release that renders every feature the template uses: `overflow`, `min_size` and `hide_if_empty` 0.3.0, roles 0.5.0, `person_fields` 0.6.0, `screen` 0.8.0, panel layers 0.9.0, a `weight` other than `regular` 0.12.0. EWOK writes it to a package as `requires_wallrender`.

## Which screen

`"screen": "lock"`, `"home"` or `"both"` says which screen a template is designed for. It's optional. JAWA Brander sets the wallpaper on that screen, overriding its own "wallpaper target" setting, and EWOK uses it to pick the safe areas it checks. The lock screen has a clock and controls; the home screen has a status bar and dock.

## Personal fields

A template may print who the device belongs to, as `{{user.real_name}}`, `{{user.username}}` and `{{user.email}}`, only if it sets `"person_fields": true`. `validate` rejects `user.*` in text otherwise, and **always** rejects it in QR codes, because anyone can scan them. JAWA Brander adds a second lock: it fills `user.*` only when the admin also allows personal fields for that Brander. Otherwise the fields render empty. See JAWA ADR-0013.

## Role variants

One template can change its background and wording by the device's role:

```json
"roles": {
  "attribute": "Jamf Setup Role",
  "variants": {
    "nursing": {"background": {"asset": "nursing"}, "values": {"title": "Nursing"}},
    "videoconferencing": {"values": {"title": "Video calls"}}
  },
  "empty": {"values": {"title": "Please open the Setup app"}},
  "default": {"values": {"title": "General use"}}
}
```

- **Where the role comes from.** Pass it as `values["role"]`, a string. JAWA Brander reads it from the extension attribute named in `attribute`.
- **Matching.** The role is lowercased with spaces removed (`"Video Conferencing"` becomes `videoconferencing`), the way Brander already matches role images, so variant keys use that form.
- **Which variant applies.** The matching variant applies. With no role, `empty` applies; with any other role, `default`.
- **What a variant can change.** Its `background` replaces the template's. Its `values` print as `{{role.<name>}}`, and `{{role.name}}` is the role as given. Layers don't change, so `hide_if_empty` and overflow still apply.
- **Limits.** At most 50 variants, each with at most 20 values of up to 200 characters. `lint` notes when a role falls back to the default or the empty variant.

## Devices: crops and covered areas

iOS scales a wallpaper to fill the screen and centers it, so a template whose shape differs from the screen loses its edges. On a 2048×2732 iPad, a 1290×2796 iPhone template keeps only the middle 62% of its height. `wallrender.devices` models this:

- `device_profiles()`: iPhone 6.7-inch, 6.1-inch and SE, and iPad Pro 12.9-inch, 11-inch and 10.9-inch, from `device_profiles.json`. Each has a screen size, whether it rotates, and the approximate areas the clock and controls (lock screen) or the status bar and dock (home screen) cover.
- `visible_region(canvas, screen)`: the part of the canvas a screen shows.
- `fit_warnings(template, canvas, device_ids, "lock" | "home")`: layers that a device crops off, or that sit under its clock, controls or dock, in each orientation.

A square canvas with everything in its center 75% survives both iPad orientations. The covered areas are approximate, so check a new device or iOS release on hardware.

## Template sets: one design on iPhone and iPad

An iPhone and an iPad version of the same wallpaper share their words, colors and QR data; only the layout differs. A set file holds the design once and lists its canvases, so a wording change is made once (from 0.15.0).

```bash
wallrender set add kiosk.json ipad-square -o kiosk.set.json   # the iPhone template plus an iPad (square) canvas
wallrender set preview kiosk.set.json sample-device.json -o sheet.png
wallrender set export kiosk.set.json -o kiosk.zip
```

- `set add SOURCE CANVAS` adds `iphone`, `ipad-square` or `ipad-portrait` to a template or a set. The new canvas is laid out from the first one: each layer keeps its center (as fractions) and its shape in pixels, scaled so the first canvas fits inside the new one, and text keeps its size the same way. A square QR code stays square.
- `set preview` renders every canvas to `OUT-<id>.png` and all of them side by side, at one height, to `OUT`. It prints each layer of every other canvas as `linked to <first canvas>` or `<canvas> position`, plus each canvas's warnings. `--strict` exits 3 when any canvas has warnings.
- `set export` writes one `.zip`: a plain template per canvas (`<name>-<id>.json`, what Brander renders), the set file, the assets every canvas uses, and a README saying which file is for which device. Nothing is written when the set or an asset is unusable (exit 1).

```json
{
  "kind": "wallrender-set", "set_version": 1, "name": "Kiosk",
  "template": {"schema_version": 1, "canvas": {"width": 1290, "height": 2796}, "layers": ["..."]},
  "canvases": [
    {"id": "iphone", "label": "iPhone (portrait)", "canvas": {"width": 1290, "height": 2796}, "layers": {}},
    {"id": "ipad-square", "label": "iPad (square)", "canvas": {"width": 2732, "height": 2732},
     "layers": {"1": {"box": {"x": 0.78, "y": 0.78, "w": 0.18, "h": 0.18}}}}
  ]
}
```

`template` is an ordinary schema v1 template; everything in it is shared. A canvas may add its own `background` (art cut for that shape) and, under `layers`, its own `box`, `size` or `min_size` for a layer, keyed by the layer's index from 0. A layer a canvas does not list is **linked**: it is placed from where it sits on the first canvas, so moving it there moves it on every linked canvas. Above, the QR code (index 1) has an iPad position of its own; everything else follows the iPhone. In Python: `wallrender.sets.validate_set`, `expand` (one plain template per canvas), `add_canvas` and `own_positions`. At most 8 canvases.

## Limits (templates are untrusted input)

| Limit | Value |
|---|---|
| Canvas | at most 8192 px per side and 40 MP |
| Layers | at most 50 |
| Assets | PNG or JPEG only (never EPS/PS, which would invoke Ghostscript), checked for size before decoding, with an aspect ratio of at most 1:50. JPEG EXIF orientation is applied. Each asset is decoded once per render. |
| Text | shrinks to fit its box using a bounded number of measurements, and is drawn clipped to the box |
| QR | data longer than 512 characters after substitution raises `TemplateError`: never silently truncated, which would encode a different code |
| Threads | fonts are created per render, so concurrent renders are safe |

## Font

`wallrender/fonts/NotoSans.ttf` is Noto Sans, licensed under the SIL Open Font License 1.1 (`wallrender/fonts/OFL.txt`). It covers Latin, Greek and Cyrillic. `lint` warns about any character it cannot draw, such as emoji or CJK.

## Try it

```bash
cd wallrender
uv venv && uv pip install -e . pytest
.venv/bin/python -m pytest
```

`examples/brander-basic.json` with `examples/sample-device.json` renders a sample iPhone lock-screen wallpaper.
