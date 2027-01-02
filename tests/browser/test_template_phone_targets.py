"""Template designer on a phone, at the usual text size and at 200%: every
control is at least 44 px both ways, no text is under 14 px, no word breaks in
the middle, and nothing runs off the side, whatever is open."""

import io

import pytest

import config
from tests.conftest import make_test_image
from tests.test_photo_details import keep_as_before, photo
from utils import shelf

# Controls a person can tap now. A checkbox, radio or file input counts as the
# label around it. Not counted: the boxes drawn on the wallpaper (they are as
# big as the layer) and the name-length marks, which sit where the data puts
# them and share one tap area, the plot (checked below).
SMALL = """() => [...document.querySelectorAll('button, a, input, select, summary, textarea, [role=tab]')]
  .filter((e) => !e.matches('.tpl-fleet-mark'))
  .map((e) => (e.matches('[type=checkbox], [type=radio], [type=file]') ? e.closest('label') : e))
  .filter((e) => e && e.checkVisibility({ visibilityProperty: true }))
  .map((e) => [e, e.getBoundingClientRect()])
  .filter(([, r]) => r.width && r.height && (r.width < 43.5 || r.height < 43.5))
  .map(([e, r]) => `${e.id || e.className || e.dataset.box || e.tagName} "${e.textContent.trim().slice(0, 24)}" ${Math.round(r.width)}x${Math.round(r.height)}`)"""

TINY = """() => {
  const found = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement;
    if (!walk.currentNode.textContent.trim() || e.closest('script, style, option, #stageView, .tpl-screen, .visually-hidden')) continue;
    if (!e.checkVisibility({ visibilityProperty: true })) continue;
    const size = parseFloat(getComputedStyle(e).fontSize);
    if (size < 13.99) found.add(`${e.id || e.className || e.tagName} "${walk.currentNode.textContent.trim().slice(0, 24)}" ${size}px`);
  }
  for (const e of document.querySelectorAll('#templateEditor *')) {
    if (e.closest('#stageView, .tpl-screen') || !e.checkVisibility({ visibilityProperty: true })) continue;
    for (const part of ['::before', '::after']) {
      const s = getComputedStyle(e, part);
      if (/[A-Za-z]/.test(s.content.replace(/^none$|^normal$|url\\(.*\\)/, '')) && parseFloat(s.fontSize) < 13.99) found.add(`${e.className || e.tagName}${part} ${s.content} ${s.fontSize}`);
    }
  }
  return [...found];
}"""

# A plain word (letters only, no longer than a real one) drawn on two lines.
BROKEN = """() => {
  const found = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode;
    const e = node.parentElement;
    if (e.closest('script, style, option, textarea, #stageView, .tpl-screen, .visually-hidden') || !e.checkVisibility({ visibilityProperty: true })) continue;
    for (const m of node.textContent.matchAll(/(?<![A-Za-z])[A-Za-z]{2,20}(?![A-Za-z])/g)) {
      const range = document.createRange();
      range.setStart(node, m.index);
      range.setEnd(node, m.index + m[0].length);
      const tops = new Set([...range.getClientRects()].filter((r) => r.width > 0.5).map((r) => Math.round(r.top)));
      if (tops.size > 1) found.add(`${e.id || e.className || e.tagName} "${m[0]}"`);
    }
  }
  return [...found];
}"""

OFF_SIDE = """() => [...document.querySelectorAll('body *')].filter((e) => {
  if (e.closest('#stageView, .tpl-screen, .tpl-strip, .visually-hidden') || !e.checkVisibility({ visibilityProperty: true })) return false;
  const r = e.getBoundingClientRect();
  return r.width > 1 && (r.right > innerWidth + 0.5 || r.left < -0.5);
}).map((e) => `${e.id || e.className || e.tagName} ${Math.round(e.getBoundingClientRect().right)}`)"""

# Words wider than the button or badge that holds them.
CUT = """() => [...document.querySelectorAll('.rb-btn, .rb-badge, .tpl-more-menu button, [role=tab], .tpl-canvas-pick, .tpl-fleet-filter')]
  .filter((e) => e.checkVisibility({ visibilityProperty: true }) && (e.scrollWidth > e.clientWidth + 1 || e.scrollHeight > e.clientHeight + 1))
  .map((e) => `${e.id || e.className} "${e.textContent.trim().slice(0, 30)}" ${e.scrollWidth}x${e.scrollHeight} in ${e.clientWidth}x${e.clientHeight}`)"""

# Removing something is never right beside another button.
CLOSE = """() => {
  const undoes = /delete|remove|undo|clear|forget|empty|relink/i;
  const all = [...document.querySelectorAll('button')].filter((e) => !e.matches('.tpl-fleet-mark') && e.checkVisibility({ visibilityProperty: true }))
    .map((e) => ({ name: (e.getAttribute('aria-label') || e.textContent).trim(), r: e.getBoundingClientRect() }));
  const found = [];
  all.forEach((a, i) => all.slice(i + 1).forEach((b) => {
    if (!undoes.test(a.name) || !undoes.test(b.name)) return;
    const dx = Math.max(a.r.left - b.r.right, b.r.left - a.r.right, 0);
    const dy = Math.max(a.r.top - b.r.bottom, b.r.top - a.r.bottom, 0);
    if (Math.hypot(dx, dy) < 7.5) found.push(`${a.name} / ${b.name}: ${Math.hypot(dx, dy).toFixed(1)}px`);
  }));
  return found;
}"""


def problems(page):
    return {
        "under 44 px": page.evaluate(SMALL),
        "text under 14 px": page.evaluate(TINY),
        "broken words": page.evaluate(BROKEN),
        "off the side": page.evaluate(OFF_SIDE),
        "cut off": page.evaluate(CUT),
        "undo or delete too close": page.evaluate(CLOSE),
        "page width": [] if page.evaluate("document.documentElement.scrollWidth") <= 390 else ["scrolls sideways"],
    }


def as_first_opened(page, tmp_path):
    pass


def every_section_and_layer(page, tmp_path):
    for name in ("logo", "photo"):
        page.set_input_files("#assetFile", {
            "name": f"{name}.png", "mimeType": "image/png",
            "buffer": make_test_image(60, 60, (40, 120, 200)).getvalue()})
        page.wait_for_function(f"document.querySelector('#assetList').textContent.includes('{name}')")
    page.check("#personFields")


def a_layer(kind):
    def state(page, tmp_path):
        page.click(f"[data-add={kind}]")
        page.fill("[data-box=x]", "0.3")
        page.evaluate("document.activeElement.blur()")
    state.__name__ = f"a_{kind}_layer"
    return state


def zoomed_in(page, tmp_path):
    page.click('[data-zoom="100"]')


def on_device(page, tmp_path):
    page.click('[data-view="device"]')
    page.select_option("#mockDevice", "ipad-11")


def color_blind_view(page, tmp_path):
    page.click('[data-cvd-pick="deutan"]')


def more_menu(page, tmp_path):
    page.click("#moreActions > summary")


def preflight(page, tmp_path):
    page.click("#preflightToggle")


def downloads(page, tmp_path):
    page.click("#moreActions > summary")
    page.click("#showDownloads")


def downloads_cleared(page, tmp_path):
    page.evaluate("""() => localStorage.setItem('ewok-downloads', JSON.stringify([
      { file: 'front-office-ipads.brander.json', sha256: 'a'.repeat(64), at: Date.now(), name: 'Front office iPads', thumb: '' },
    ]))""")
    page.click("#moreActions > summary")
    page.click("#showDownloads")
    page.click("#downloadsClear")


def shelf_of_this_browser(page, tmp_path):
    """Designs only this browser holds, and one removed here, with EWOK away."""
    page.context.route("**/api/template/shelf**", lambda route: route.abort())
    page.context.route("**/api/template/shelf/**", lambda route: route.abort())
    for name in ("Front office iPads", "Library kiosk", "Science wing"):
        page.fill("#tplName", name)
        page.once("dialog", lambda d: d.accept())
        page.click("#moreActions > summary")
        page.click("#newTemplate")
    page.fill("#tplName", "Lobby")
    page.evaluate("""() => { const list = JSON.parse(localStorage.getItem('ewok-drafts'));
      const last = list.pop();
      localStorage.setItem('ewok-drafts-removed', JSON.stringify([{ ...last, removedAt: Date.now() }]));
      localStorage.setItem('ewok-drafts', JSON.stringify(list)); }""")
    page.click("#openShelf")
    page.wait_for_selector('[aria-label="Open Science wing"]')
    page.click("#shelfRemoved > summary")


def deleted_assets(page, tmp_path):
    for name in ("logo", "school-crest-with-a-long-name"):
        page.set_input_files("#assetFile", {
            "name": f"{name}.png", "mimeType": "image/png",
            "buffer": make_test_image(60, 60, (40, 120, 200)).getvalue()})
        page.click(f'[aria-label="Delete asset {name}"]')
        page.wait_for_selector(f'[aria-label="Restore {name}"]', state="attached")
    page.click("#assetTrash > summary")
    page.wait_for_selector('[aria-label="Delete logo forever"]')


def photos_with_a_place(page, tmp_path):
    keep_as_before(photo())
    page.reload()
    page.wait_for_selector("#assetPlaces", state="attached")
    page.evaluate("""(text) => {
      document.documentElement.style.fontSize = text;
      document.querySelectorAll('details.tpl-section').forEach((d) => { d.open = true; }); }""", page.text_size)
    page.wait_for_selector("#assetPlaces")


def devices_tab(page, tmp_path):
    page.click("#tabDevices")
    page.wait_for_selector("#deviceGrid figure", state="visible")


def icon_notes(page, tmp_path):
    page.click("#tabDevices")
    page.select_option("#guideScreen", "home")
    page.wait_for_selector("#iconNotes li", state="visible")


def stress_tab(page, tmp_path):
    page.click("#tabStress")
    page.check("#stressToggle")
    page.wait_for_selector("#stressRenders figure", state="visible")


def warnings_and_saved_sample(page, tmp_path):
    page.fill("#sample-device_name", "W" * 48)
    page.click("#saveSample")
    page.fill("#saveSampleName", "Front desk")
    page.click("#saveSampleForm button[type=submit]")
    page.click("#saveSample")
    page.wait_for_function("/\\d+ warning/.test(document.querySelector('#warningCount').textContent)")


def removed_samples(page, tmp_path):
    for name in ("Front desk", "Library kiosk with a long name"):
        page.click("#saveSample")
        page.fill("#saveSampleName", name)
        page.click("#saveSampleForm button[type=submit]")
        page.click(f'[aria-label="Remove {name}"]')
    page.click("#samplesRemoved > summary")
    page.wait_for_selector('[aria-label="Delete Front desk forever"]')


def a_bad_and_a_clear_colour(page, tmp_path):
    page.fill("#bgColorHex", "#12zz")
    page.fill("#propColorHex", "#FFFFFF80")


def a_box_held_inside(page, tmp_path):
    page.fill("[data-box=x]", "0.95")
    assert "at most" in page.inner_text("#boxNote")


def background_art(page, tmp_path):
    page.check('input[name="bgKind"][value="asset"]')
    page.set_input_files("#bgFile", {"name": "front-lobby-at-dawn.png", "mimeType": "image/png",
                                     "buffer": make_test_image(800, 600, (40, 120, 200)).getvalue()})
    page.wait_for_selector("#bgArt")
    page.click("#artSave")
    page.wait_for_selector("#bgArt", state="hidden")
    page.wait_for_function("!document.querySelector('#bgAdjust').disabled")
    page.click("#bgAdjust")  # with Save over and Save as new
    page.wait_for_function("document.querySelector('#bgCropImage').naturalWidth > 0")


def roles(page, tmp_path):
    page.check("#rolesOn")


def a_set(page, tmp_path):
    page.click("#addCanvas > summary")
    page.click("#addCanvasMenu button >> nth=0")
    page.wait_for_selector("#setFoot", state="visible")


def a_device_list(page, tmp_path):
    rows = [f"{'Front desk iPad ' * (i % 4 + 1)}{i},IT-{i:04d},Building {i % 3}" for i in range(12)]
    csv = io.BytesIO(("device_name,asset_tag,location.building\n" + "\n".join(rows)).encode())
    page.set_input_files("#fleetFile", {"name": "devices.csv", "mimeType": "text/csv", "buffer": csv.getvalue()})
    page.wait_for_selector("#fleetSummary", state="visible")
    page.wait_for_function("document.querySelectorAll('#fleetSheet > li').length === 12")


def every_device_ready(page, tmp_path):
    """The "ready" banner, and the trend line a second check draws."""
    rows = "device_name,asset_tag,jss_id,location.building\nFront Desk iPad,IT-1,1,North\nLab iPad,IT-2,2,South"
    page.set_input_files("#fleetFile", {"name": "devices.csv", "mimeType": "text/csv", "buffer": rows.encode()})
    page.wait_for_selector("#fleetReady", state="visible")
    page.click("#fleetRecheck")
    page.wait_for_selector("#fleetTrend", state="visible")
    page.wait_for_selector("#fleetReady", state="visible")


def a_name_tried(page, tmp_path):
    a_device_list(page, tmp_path)
    page.fill("#fleetTry", "MSHS-LIBRARY-CART-12-IPAD-" * 3)
    page.wait_for_function("document.querySelector('#fleetTrySay').textContent.includes('past the break point')")


def a_name_tried_with_no_list(page, tmp_path):
    page.fill("#fleetTry", "MSHS-LIBRARY-CART-12-IPAD-" * 3)
    page.wait_for_function("document.querySelector('#fleetTrySay').textContent.includes('past the break point')")


def shelf_design(name, color="#0B2545"):
    return {"template": {"schema_version": 1, "name": name, "canvas": {"width": 1290, "height": 2796},
                         "background": {"color": color}, "layers": []},
            "roleLabels": {}, "canvases": None, "active": 0}


def seed_shelf():
    folder, t0 = config.TEMPLATE_SHELF_FOLDER, 1_700_000_000_000
    shelf.save(folder, "a1", shelf_design("Front office iPads"), "r1", [], t0)
    crest = shelf_design("Front office iPads")  # its picture is gone, so the row says so
    crest["template"]["layers"].append({"type": "image", "asset": "school-crest-with-a-long-name",
                                        "box": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.2}})
    shelf.add_version(folder, "a1", crest, "download", t0 + 1,
                      file="front-office-ipads.brander.json", sha256="ab" * 32)
    shelf.save(folder, "a1", shelf_design("Front office iPads", "#14532D"), "r2", ["r1"], t0 + 2)
    shelf.add_version(folder, "a1", shelf_design("Front office iPads", "#7C2D12"), "set-aside", t0 + 3)
    shelf.save(folder, "b2", shelf_design("Science wing loaner tablets for the autumn term"), "r1", [], t0 + 4)
    shelf.save(folder, "c3", shelf_design("Library kiosk"), "r1", [], t0 + 5)


def open_the_shelf(page):
    page.click("#openShelf")
    page.wait_for_function("document.querySelector('#shelfList').children.length > 0"
                           " || !document.querySelector('#shelfEmpty').hidden")


def shelf_empty(page, tmp_path):
    open_the_shelf(page)


def shelf_cards(page, tmp_path):
    seed_shelf()
    page.fill("#tplName", "Lobby")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Saved')")
    open_the_shelf(page)
    page.wait_for_function("[...document.querySelectorAll('#shelfList img')].every((i) => i.complete)")


def shelf_removed(page, tmp_path):
    seed_shelf()
    open_the_shelf(page)
    page.click('[aria-label="Remove Library kiosk"]')
    page.wait_for_selector('[aria-label="Undo removing Library kiosk"]')
    page.click("#shelfRemoved > summary")


def shelf_versions(page, tmp_path):
    seed_shelf()
    open_the_shelf(page)
    page.click('[aria-label="Versions of Front office iPads"]')
    page.wait_for_selector("#versionList li >> nth=2")
    page.click("#versionList li >> nth=1 >> button >> nth=0")
    page.wait_for_function("document.querySelector('#versionImage').complete")


def shelf_not_saved(page, tmp_path):
    page.route("**/api/template/shelf/**", lambda route: route.abort())
    page.fill("#tplName", "Lobby")
    page.wait_for_function("document.querySelector('#shelfState').textContent.includes('Not saved')")


STATES = [as_first_opened, shelf_empty, shelf_cards, shelf_removed, shelf_versions, shelf_not_saved, every_section_and_layer, a_layer("text"), a_layer("qr"), a_layer("image"),
          a_layer("panel"), zoomed_in, on_device, color_blind_view, more_menu, preflight, downloads, downloads_cleared, shelf_of_this_browser,
          deleted_assets, photos_with_a_place, devices_tab, icon_notes, stress_tab,
          warnings_and_saved_sample, removed_samples, a_bad_and_a_clear_colour, a_box_held_inside, background_art, roles, a_set, a_device_list, every_device_ready, a_name_tried,
          a_name_tried_with_no_list]


@pytest.mark.parametrize("text", [100, 200], ids=["text100", "text200"])
@pytest.mark.parametrize("state", STATES, ids=lambda s: s.__name__)
def test_every_control_is_easy_to_tap_and_read(page, tmp_path, state, text):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.evaluate(f"document.documentElement.style.fontSize = '{text}%'")
    if state is not as_first_opened:
        page.evaluate("document.querySelectorAll('details.tpl-section, .tpl-json-values').forEach((d) => { d.open = true; })")
    page.text_size = f"{text}%"
    state(page, tmp_path)
    page.wait_for_timeout(400)
    found = {what: list_ for what, list_ in problems(page).items() if list_}
    assert not found, "\n".join(f"{what} ({len(list_)}): {list_}" for what, list_ in found.items())


def test_a_tap_anywhere_on_the_name_length_plot_picks_the_nearest_device(page, tmp_path):
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")
    page.evaluate("document.querySelector('#valuesSection').open = true")
    a_device_list(page, tmp_path)
    plot = page.locator(".tpl-fleet-strip-plot")
    plot.scroll_into_view_if_needed()
    assert plot.bounding_box()["height"] >= 44
    plot.click(position={"x": 2, "y": 4})  # far from every mark; the shortest name is nearest
    picked = page.get_attribute(".tpl-fleet-mark[aria-current]", "title")
    first = page.evaluate("""[...document.querySelectorAll('.tpl-fleet-mark')]
      .sort((a, b) => parseFloat(a.style.left) - parseFloat(b.style.left))[0].style.left""")
    assert page.evaluate("document.querySelector('.tpl-fleet-mark[aria-current]').style.left") == first, picked
