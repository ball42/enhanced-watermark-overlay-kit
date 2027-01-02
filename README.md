<div align="center">

# Enhanced Watermark Overlay Kit (EWOK)

[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg)](https://python.org)
[![Flask](https://img.shields.io/badge/Flask-3.1-green.svg)](https://flask.palletsprojects.com/)
[![License](https://img.shields.io/badge/License-MIT-brightgreen.svg)](LICENSE)

A local template designer for Brander device wallpapers, with a photo editor for watermarks and overlays.

</div>

---

EWOK runs on your own computer. Its main page is the **template designer** (`/template`): you design a wallpaper template for JAWA's Brander, which fills in each device's details (name, serial number, asset tag and more) when it sets the wallpaper. The **photo editor** (`/`) is EWOK's original tool: it adds text, watermarks, overlays and backgrounds to one photo.

Both modes preview through `wallrender/`, or Pillow for the photo editor. `wallrender` is the renderer that JAWA vendors, so the template preview is what a device receives.

## Template designer (`/template`)

- **Canvas and background** — iPhone and iPad presets or a custom size, and a color or an image background.
- **Background art** — pick or upload a photo under Canvas › Background › Image, then **Crop and adjust**: drag a frame in the canvas's shape over the photo (or use the arrow keys, + and −), and move Darken, Blur and Tint. The preview and its contrast warnings follow as you drag. **Save background** keeps the result in the asset library at the canvas size, with its settings, so Crop and adjust starts again from the original photo later; the photo itself is never changed.
- **Layers** — text, QR code, image and panel (a translucent backdrop) layers. Text and QR data use device variables: `{{device_name}}`, `{{serial_number}}`, `{{asset_tag}}`, `{{jss_id}}`, `{{location.building}}`, `{{role.*}}`, and `{{user.*}}` when the template opts in to personal fields.
- **Live preview** — renders through `wallrender` against sample devices after each change, with warnings for missing values, missing glyphs, overflow and low contrast. **Save as a sample device** names the values you typed and adds them to Preview with, kept in this browser only and never in a download; saved devices can be renamed and removed, and a removed one waits 30 days under Recently removed with Restore and Delete forever. A low-contrast warning on a text layer carries its fix: **Use white text** (or dark, whichever passes) or **Add a backdrop**, a panel just behind the text at the lowest opacity that reaches WCAG's ratio. Either says the ratio before and after ("✓ Contrast 1.5:1 → 5.0:1") with Undo. Contrast is judged against the worst part of what is behind the text, so text over a busy photo is held to its brightest or darkest part, not the average. A role render under **Long, empty and roles** carries the same fixes, worked out against that role's background.
- **Stress view** — extra renders with every value long, then empty, then once per role.
- **Your devices** — load a CSV of real devices (a Jamf Pro inventory export with value names in the header row) and see a summary (how many fit, the problems by kind and by layer) above a thumbnail of each, with the devices that have warnings first; pick one to preview it. Long lists are checked ten at a time, two chunks at once, with a progress meter and a Stop button. Check again compares the numbers with the last check (▼ fewer, ▲ more). A switch, Off by default, remembers the list in this browser. When names shrink or print smaller than the set size, **Fit the longest name** sets the name layer's size so every name prints at full size, says what changed ("Layer 1 size 0.028 → 0.022") with Undo, and checks again. A name can fit and still print smaller than the size set for it; the line over the name-length strip says how many do and the smallest size ("↓ 1 name prints smaller than the set size"), with the same button under it. **Try a name** takes a name no device has yet, with or without a list: the words say "✓ fits" or "⚠ past the break point", and the preview shows the template with it. With a list it sits under the strip, where a hollow mark shows the name's place. A list holds up to 300 devices. **Proof sheet** turns the check into a page for the people who hold the devices: every wallpaper by building, each with the device's name and "✓ Fits" or what is wrong in words, under a line such as "48 devices · ✓ all fit". Pick one building for that site's sheet. Print prints it; Download PDF saves it on Letter pages. The PDF has one font, so the sheet says which names it can't print (Japanese, Chinese, Hebrew); Print has them all.
- **Zoom and On device** — above the preview, **50%** and **100%** show the render's real pixels; drag, scroll, swipe or use the arrow keys to pan (+ and − zoom, 0 fits). **On device** shows the wallpaper cropped in a drawn iPhone or iPad, under a lock screen (time, date, controls) or a home screen (icons, dock). The drawing is never part of a download.
- **Red-green color-blind view** — a switch under the preview shows about how the wallpaper looks to someone who is green-blind (deuteranopia, the most common kind) or red-blind (protanopia), by the published simulation of Machado, Oliveira and Fernandes (2009). It is only a view: the template and its downloads keep their true colors. A warning names two roles that print the same words and differ only in a background color that red-green color blindness hides; a different word or symbol on each ends it. A picture of one flat color counts as that color; photos are not compared.
- **Placement** — drag boxes on the preview, or move and resize them with the arrow keys. While dragging, a box snaps to the canvas center lines, the guide device's safe areas and the edges and middles of other layers, with a labelled guide ("aligns with Layer 1"); hold Option (Alt) to drag freely. A typed X, Y, W or H that would leave the canvas is held at the nearest value that fits, and a line under the fields says which.
- **On a phone** — while a field is edited, a strip at the top of the screen shows the wallpaper, the layer being edited close up, and any warnings. Tap it for the full preview.
- **Devices** — safe-area guides for the clock, controls and dock, and a grid that shows how each iPhone and iPad crops the canvas. With Screen set to Home screen, a note names each layer that may sit under app icons; it is not counted as a warning. The checked devices follow the canvas preset until you change them.
- **Role variants** — one template with a background and wording per device role, read from a Jamf extension attribute.
- **Asset library** — PNG and JPEG images that backgrounds and image layers use. Choose a file, or drop one anywhere on the page. On a Mac an iPhone photo (HEIC) works too: it is kept as an upright JPEG. Every picture is kept without where, when and with which phone it was taken, its pixels untouched, and downloads never carry those. If pictures from an older EWOK still hold a position, Assets says how many, and **Remove positions** takes it out after asking. A deleted or replaced one waits 30 days under Recently deleted, which says the day it goes for good, with Restore and Delete forever. **Download library (.zip)** is a copy to keep elsewhere: a saved background in it carries its crop and adjustments, and uploading the pictures again brings them back.
- **Ready for JAWA?** — hovering Download for JAWA, or its ▾ button, shows a preflight: whether JAWA's wallrender renders it, how many of your devices fit, the sample render's warnings by kind, and whether the assets are there, each with the way to it. When all pass, the button reads "Ready: Download for JAWA".
- **Export** — a `.brander.json` package for JAWA's template store, or a `.zip` bundle for Brander's assets folder. Both open again in EWOK. After a package download the top bar says its sha256, the one JAWA's store shows for the upload, and More › Downloads lists the last 20 with a thumbnail.
- **iPhone and iPad from one design** — under Layers, **Add canvas** turns the template into a set and lays out an iPad canvas from the iPhone one. Preview shows both canvases side by side, the one being edited outlined ("✎ Editing · iPad (square)"); click a frame or its tab to edit the other. Words, colors and QR data are shared, so a change is made once and both frames update. A box dragged on the iPad gets an iPad position of its own (its row says "◆ iPad position", with **Relink** to put it back on the iPhone layout); the rest stay "Linked". The draft keeps the set, and **Download set** gives one `.zip` with a template per device type and the set itself, which Open takes back. From the command line, `wallrender set add`, `set preview` and `set export` do the same; see wallrender's README.
- **Renderer version** — a package records the wallrender it was made with (`wallrender`) and the lowest release that renders every feature it uses (`requires_wallrender`). The preview warns when a feature is newer than the release JAWA runs.
- **The shelf** — every design is also saved to this computer as you work, a moment after each edit: a line by the name says "Saved to the shelf", or why not yet. An edit made just before New template, or just before the tab closes, is saved too. **Open** shows the shelf as cards with a rendered thumbnail, the canvas, the last edit and "v4 downloaded", the last edited first, with search, New template and Open a file. A new tab with no design in the browser starts there. Each card has **Versions**: one is kept at every download (numbered) and for each hour of editing, 40 at most (the oldest that is not a download goes first). Preview shows a version large, and Restore brings it back and keeps the design as it was as a version too. A version keeps the design, not its pictures, which stay in the asset library: when a picture was replaced or deleted since, the version says which, and Restore says so again and asks first. Remove takes the template off the disk and out of the browser at once and waits 30 days under Recently removed, with Undo, Restore and Delete forever. A design that is only in this browser (EWOK was away, or the shelf did not take it) is a card in the same list and says so. Opening a file adds a card, or lands on the card that already holds that design. When two tabs or browsers edit one template, the later save is not written: "Changed in another tab" offers Keep mine (a card of its own) or Load (yours is filed in Versions). While EWOK is not running the design stays in the browser and is sent when EWOK is back. The shelf lives beside the asset library, outside the checkout (`~/Library/Application Support/EWOK/template_shelf` on a Mac; `EWOK_SHELF_DIR` overrides), one folder of plain JSON per template.
- **Drafts** — every design is also kept in the browser after each edit, so a reload does not lose it. The browser holds the last 10, and more while the shelf has not confirmed them: a design leaves the browser only once it is on disk.

## Photo editor (`/`)

- **Image upload** — JPG, PNG, GIF, BMP or WebP (16 MB at most), with drag and drop. On a Mac, iPhone photos (HEIC) too: macOS's `sips` converts them on the way in, and their location and other details are left out. Elsewhere EWOK says to save the photo as a JPEG first. A photo in another color profile (a Mac screenshot, Display P3) is converted to sRGB, so the preview and the download show the same colors, and a 16-bit grayscale PNG keeps its grays.
- **Adjustments** — opacity, saturation, brightness, contrast, blur or sharpen, rotation and resize.
- **Text overlays** — several overlays with position, size, color and effects (shadow, outline, glow). Click the preview to place one.
- **Image overlays and watermarks** — corner or center positions, with adjustable opacity. A watermark is sized as a share of the image width, so one setting looks the same on a phone wallpaper and a 6K display.
- **Wallpaper mode** — resize by fit, crop or stretch to the template designer's canvases (listed first, so background art is not upscaled or cropped there), the iPhones and iPads wallrender checks, or Mac and display sizes.
- **Backgrounds** — solid color, gradient or pattern (dots, stripes, checker, starburst, sunburst).
- **Live preview** — the preview renders again a moment after each change. **Update preview** renders at once.
- **Use as template background** — keeps the finished picture in the template designer's library and opens the designer with it as the background of your design, with Undo.

Uploads expire one hour after their last use.

## Installation

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ball42/enhanced-watermark-overlay-kit.git
cd enhanced-watermark-overlay-kit
uv sync
uv run ewok
```

Open `http://127.0.0.1:5055/template` in your browser, or start with `ewok --open` to open it for you. EWOK listens on localhost only and has no login, so don't expose it to a network. `--port` (or `EWOK_PORT`) changes the port, and `EWOK_DEBUG=1` turns on Flask's debug mode.

### JAWA's wallrender version

JAWA vendors its own copy of `wallrender`. An older copy renders a feature it does not know as if it were absent: text with a `weight` of Medium, Semibold or Bold shows as Regular on devices. **JAWA must vendor wallrender 0.12.0 or later before you use `weight`.**

`EWOK_WALLRENDER_TARGET` is the release JAWA runs (default `0.9.0`). The preview warns for each feature that needs a newer release. Set it to the release JAWA vendors, for example `EWOK_WALLRENDER_TARGET=0.13.0 uv run ewok`.

`EWOK_PILLOW_TARGET` is the Pillow major.minor JAWA renders with (default `13.0`). When EWOK runs another one, `ewok` prints a warning at start and "Ready for JAWA?" says the preview may differ from devices, since text fits follow Pillow's measurements.

## Testing

```bash
uv run pytest
(cd wallrender && uv run --project .. pytest)
```

The app tests cover both modes: the photo API (upload, processing, download, preview, expiry, path traversal), the template API (preview, asset library, export and import), the pages, and the local-only server settings. Browser tests in `tests/browser` drive both pages in headless Chromium. They are skipped until Playwright is installed:

```bash
uv sync --group browser
uv run playwright install chromium
uv run pytest tests/browser
```

On a pull request they run in a job of their own, with `REQUIRE_BROWSER=1`: a missing Playwright or Chromium fails there instead of skipping. That job runs them four at a time (`-n 4`, pytest-xdist), then the ones marked `alone`, which time the work, by themselves; add `-n 2` here to run two at a time.

`wallrender/` has its own suite, and its own README for the template format and the `wallrender` command line.

## Architecture

```
app.py                  # Entry point: the `ewok` command
app_factory.py          # Flask factory: config, blueprints, local-only checks, cleanup
config.py               # Settings, canvas presets, sample devices, Brander variables
views/
  main.py               # Pages: / and /template
  api.py                # Photo editor API: upload, process, download, preview
  template_api.py       # Template designer API: preview, asset library, export, import
utils/
  image_processing.py   # Photo editor: resize, overlays, backgrounds, watermarks (Pillow)
  color_vision.py       # The red-green color-blind view's numbers, and its warning about roles
  icon_area.py          # Layers the home screen's app icons may cover
  heic.py               # iPhone photos (HEIC) to JPEG with macOS's sips
  photo_details.py      # Takes the GPS position and other details out of a PNG or JPEG, pixels untouched
  cleanup.py            # Removes uploads and results an hour after their last use
templates/
  index.html            # Photo editor page
  template.html         # Template designer page
  not_found.html        # The page for an address EWOK doesn't have
  _nav.html             # The navbar they share
static/
  css/style.css         # Design tokens shared with JAWA, Endor theme
  css/template.css      # Template designer layout
  js/app.js             # Photo editor
  js/template.js        # Template designer
wallrender/             # Renderer shared with JAWA (Pillow + qrcode only)
  wallrender/schema.py      # Validates untrusted templates
  wallrender/render.py      # Rendering and lint warnings
  wallrender/devices.py     # Device profiles, crops and covered areas
  wallrender/roles.py       # Role variants
  wallrender/variables.py   # {{variable}} substitution
  wallrender/cli.py         # `wallrender preview` and `wallrender devices`
tests/                  # App tests; tests/browser for Playwright
```

## API endpoints

Photo editor:

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/upload` | Upload an image file |
| `POST` | `/api/process` | Process the image with the given settings |
| `GET` | `/api/preview/<filename>` | Preview a processed image |
| `GET` | `/api/original/<filename>` | Preview the original upload |
| `GET` | `/api/download/<filename>` | Download a processed image |

Template designer:

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/template/preview` | Render a template with sample values; returns images and warnings, with device warnings for the chosen devices and screen, and for the home screen the layers app icons may cover (`icon_notes`, not warnings) |
| `POST` | `/api/template/fit-names` | The size each named text layer needs so the devices sent (up to 200) print without shrinking; changes nothing, and says when that size would be too small to read |
| `POST` | `/api/template/preview-batch` | Render a template for up to 200 devices (rows of a CSV loaded in the browser); returns a 240 px thumbnail and the warnings for each, and keeps nothing; optional `first` numbers unnamed devices when the page sends a long list in chunks; `adjust` draws the background being worked on (in a set, on the canvas numbered `adjust_canvas`) |
| `GET` | `/api/template/assets` | List the asset library |
| `GET` | `/api/template/assets.zip` | Download every asset in the library as one `.zip` (not the trash or thumbnails); a saved background carries its settings, which an upload of it reads |
| `POST` | `/api/template/assets` | Add a PNG or JPEG to the asset library (on a Mac, a HEIC too, kept as a JPEG) |
| `GET` | `/api/template/assets/<asset_id>` | Serve one asset |
| `GET` | `/api/template/assets/<asset_id>/thumb` | A thumbnail of one asset, at most 96 px on its longest side, for the library list (made once, kept in the library's `.thumbs/`) |
| `DELETE` | `/api/template/assets/<asset_id>` | Delete one asset (it waits 30 days in the library's `.trash/`) |
| `POST` | `/api/template/assets/<asset_id>/restore` | Undo a delete: bring the asset back from the trash |
| `GET` | `/api/template/assets/<asset_id>/view` | The asset upright and at most 800 px, for the crop frame |
| `POST` | `/api/template/backgrounds` | Crop, darken, blur and tint a library picture for a canvas and keep the result as an asset; `over` replaces one made here before |
| `POST` | `/api/template/backgrounds/photo` | Keep the photo editor's finished picture as an asset |
| `GET` | `/api/template/positions` | Count the pictures (in the library, and deleted) that still say where they were taken |
| `POST` | `/api/template/positions` | Take the position and other details out of those pictures; the old bytes are not kept |
| `GET` | `/api/template/trash` | List every deleted or replaced copy, with the day it goes for good |
| `GET` | `/api/template/trash/<slot>/<name>/thumb` | A thumbnail of one copy in the trash |
| `POST` | `/api/template/trash/<slot>/<name>/restore` | Put one copy back in the library; `?swap=yes` moves an asset that has its id now to the trash |
| `DELETE` | `/api/template/trash/<slot>/<name>` | Delete one copy forever |
| `POST` | `/api/template/export` | Download a `.zip` bundle: the template JSON, its assets and a README |
| `POST` | `/api/template/backdrop` | For a low-contrast text layer: the panel to put just behind it, at the lowest opacity a real render confirms reaches WCAG's ratio; changes nothing |
| `POST` | `/api/template/package` | Download a `.brander.json` package for JAWA's template store; the `X-Template-SHA256` header is the sha256 JAWA's store shows for it (of the template dumped with indent 2 and a newline) |
| `POST` | `/api/template/proof-sheet.pdf` | The proof sheet as a PDF: takes the sheet's words and up to 300 thumbnails from the page, renders nothing and keeps nothing; `X-Proof-Pages` says how many pages |
| `POST` | `/api/template/proof-sheet/unprintable` | Which of the names sent (`texts`) the PDF's font can only show as boxes |
| `POST` | `/api/template/import` | Open a template `.json`, a `.zip` bundle, a `.brander.json` package, or a set (its `.zip` or `.set.json`) |
| `POST` | `/api/template/set-preview` | Render each canvas of a set (except those in `skip`) with the sample values, reduced to about 1000 px, with each canvas's boxes and the layers placed there by hand; `adjust` (the first canvas's background being worked on) shows on each canvas with no background of its own |
| `POST` | `/api/template/set-export` | Download a set as one `.zip`: a template per canvas, the `.set.json`, its assets and a README (the same files as `wallrender set export`) |

## Configuration

| Setting | Default |
|---------|---------|
| Address | `127.0.0.1:5055` (`--port` or `EWOK_PORT`) |
| Upload folder | `static/uploads/` |
| Temp folder | `temp/` |
| Template asset library | `~/Library/Application Support/EWOK/template_assets` on a Mac, `$XDG_DATA_HOME/EWOK/template_assets` (or `~/.local/share/...`) on Linux; `EWOK_ASSETS_DIR` overrides |
| Max file size | 16 MB; Open takes a `.zip` or package up to 64 MB, and Download .zip refuses, naming the largest asset, a bundle Open would not take back |
| Photo formats | PNG, JPG, JPEG, GIF, BMP, WebP; HEIC on a Mac |
| SECRET_KEY | `$SECRET_KEY` env var (random fallback) |

## Technology stack

| Layer | Technology |
|-------|-----------|
| Backend | Flask 3.1, Python 3.12+ |
| Rendering | Pillow 13 (pinned below 14, the same as JAWA), qrcode |
| Frontend | HTML, CSS, vanilla JavaScript |
| Icons | Font Awesome Free 6 (solid), vendored as a subset of the icons in use in `static/vendor/fontawesome/` (made by `scripts/subset_icons.py`), so no page loads anything from the internet |
| Testing | pytest, pytest-flask, Playwright |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `uv: command not found` | Install [uv](https://docs.astral.sh/uv/), then run `uv sync` again. |
| Port 5055 is in use | EWOK may be running already: open `http://127.0.0.1:5055/template`. Or start on another port: `uv run ewok --port 5056`. |
| 403 from another computer or a hostname | EWOK answers only to `127.0.0.1`, `localhost` and `[::1]`. Open it by one of those. |
| Weight (Medium, Semibold, Bold) looks like Regular on devices | The JAWA install vendors a wallrender older than 0.12.0. Update JAWA's copy. |
| Preview text differs slightly from the device, or "Preview may differ from devices" | Pillow versions differ between EWOK and JAWA. Both pin `Pillow>=13.0,<14`; keep them equal, and set `EWOK_PILLOW_TARGET` to JAWA's. |
| Uploaded photo disappears | Uploads are deleted an hour after last use. Upload it again. |

## Maintenance

- **Dependencies.** Pillow is pinned below 14 to match JAWA, and a Pillow change shifts text pixels. Move EWOK and JAWA to a new Pillow release together. Run `uv lock --upgrade` to refresh other dependencies, then both test suites.
- **Design files.** `static/css/vendor/` and `static/js/vendor/` are generated copies of the shared design system. Replace them whole; do not edit them.
- **wallrender.** It is versioned in `wallrender/pyproject.toml`. When you release a new version, update the copy vendored in JAWA and raise `EWOK_WALLRENDER_TARGET`'s default if appropriate.
- **Data.** The asset library is the only copy of every logo and background, so it lives outside the checkout, in `~/Library/Application Support/EWOK/template_assets` (set `EWOK_ASSETS_DIR` to put it elsewhere). A library left in the checkout's old `template_assets/` folder moves there on the first `ewok` start, which prints one line saying so. Back it up, or use **Download library** in the Assets panel for a `.zip` copy. `static/uploads/` and `temp/` are disposable.
- **More detail.** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the components and design decisions.

## Contributing

1. Fork the repository.
2. Create a feature branch (`git checkout -b feature/name`).
3. Run both test suites (see Testing).
4. Commit and push.
5. Open a pull request.

## License

MIT — see [LICENSE](LICENSE).
