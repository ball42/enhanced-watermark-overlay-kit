"""Template designer in a browser: On device shows the render as the picked
device crops it, under a mock lock or home screen drawn at the profile's own
safe areas, and nothing of the mock reaches a render or a download."""

import json
from importlib import resources

import pytest

from wallrender.devices import device_profiles, visible_region

AXE = resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()
PROFILES = {p["id"]: p for p in device_profiles()}
TURNS = [(p["id"], turn) for p in device_profiles() for turn in (("portrait", "landscape") if p["rotates"] else ("portrait",))]


def open_designer(page, width=1280, height=900, theme="light"):
    page.add_init_script(f"localStorage.setItem('roster-theme', '{theme}');")
    page.set_viewport_size({"width": width, "height": height})
    page.goto("/template")
    page.wait_for_function("document.querySelector('#previewImage').naturalWidth === 1290")


def on_device(page, device="iphone-6.7", turn="portrait", screen="lock"):
    page.click('[data-view="device"]')
    page.select_option("#mockDevice", device)
    if PROFILES[device]["rotates"]:
        page.select_option("#mockTurn", turn)
    page.select_option("#mockScreen", screen)
    page.wait_for_function("document.querySelector('.tpl-mock-wall').naturalWidth > 0")


# An element's box as fractions of the mock's screen.
PART = """(sel) => [...document.querySelectorAll(sel)].map((e) => {
  const s = document.querySelector('.tpl-mock-screen').getBoundingClientRect();
  const r = e.getBoundingClientRect();
  return [(r.left - s.left) / s.width, (r.top - s.top) / s.height, (r.right - s.left) / s.width, (r.bottom - s.top) / s.height];
})"""


@pytest.mark.parametrize("device,turn", TURNS)
def test_the_mock_sits_in_the_profiles_safe_areas(page, device, turn):
    open_designer(page)
    for screen in ("lock", "home"):
        on_device(page, device, turn, screen)
        w, h = PROFILES[device]["screen"] if turn == "portrait" else PROFILES[device]["screen"][::-1]
        size = page.locator(".tpl-mock-screen").bounding_box()
        assert size["width"] / size["height"] == pytest.approx(w / h, abs=0.01)
        zones = PROFILES[device]["zones"][turn][screen]
        for zone in zones:
            sel = f'.tpl-mock-zone[data-zone="{zone["label"]}"]'
            assert page.evaluate(PART, sel) == [pytest.approx(zone["box"], abs=0.005)], (screen, zone)
            parts = page.evaluate(PART, f"{sel} *")
            assert parts, f"nothing is drawn in {zone['label']}"
            x0, y0, x1, y1 = zone["box"]
            for a, b, c, d in parts:
                assert a >= x0 - 0.005 and b >= y0 - 0.005 and c <= x1 + 0.005 and d <= y1 + 0.005, (screen, zone["label"])
        # The icons stay between the status bar and the dock.
        icons = page.evaluate(PART, ".tpl-mock-grid *")
        assert bool(icons) == (screen == "home")
        if icons:
            top = zones[0]["box"][3]
            dock = zones[1]["box"][1]
            assert min(i[1] for i in icons) >= top - 0.001 and max(i[3] for i in icons) <= dock + 0.001


@pytest.mark.parametrize("device,turn", [("iphone-6.7", "portrait"), ("ipad-12.9", "portrait"), ("ipad-12.9", "landscape")])
def test_the_wallpaper_is_cropped_as_wallrender_says(page, device, turn):
    open_designer(page)
    on_device(page, device, turn)
    w, h = PROFILES[device]["screen"] if turn == "portrait" else PROFILES[device]["screen"][::-1]
    x0, y0, x1, y1 = visible_region((1290, 2796), (w, h))
    (a, b, c, d), = page.evaluate(PART, ".tpl-mock-wall")
    # The image, in screens: the visible region of it fills the screen exactly.
    assert [a + x0 * (c - a), b + y0 * (d - b), a + x1 * (c - a), b + y1 * (d - b)] == pytest.approx([0, 0, 1, 1], abs=0.01)
    assert page.evaluate("document.querySelector('.tpl-mock-wall').src === document.querySelector('#previewImage').src")


def test_the_lock_screen_shows_the_time_and_date_of_now(page):
    page.clock.install(time="2026-03-05T16:07:00")
    open_designer(page)
    on_device(page)
    assert page.inner_text(".tpl-mock-time") == "4:07"
    assert page.inner_text(".tpl-mock-date") == "Thursday, March 5"
    page.clock.run_for(61_000)
    assert page.inner_text(".tpl-mock-time") == "4:08"


def test_it_follows_the_screen_picker_and_the_guide_device(page):
    open_designer(page)
    page.click('[data-view="device"]')
    assert page.input_value("#mockDevice") == "iphone-6.7"  # the first device ticked
    assert page.is_visible(".tpl-mock-time")
    assert page.is_disabled("#mockTurn")  # an iPhone wallpaper does not turn
    page.click("#tabDevices")
    page.select_option("#guideScreen", "home")
    assert page.is_visible(".tpl-mock-grid")
    assert page.input_value("#mockScreen") == "home"
    page.select_option("#guideDevice", "ipad-11")
    assert page.input_value("#mockDevice") == "ipad-11"
    page.select_option("#mockScreen", "lock")
    assert page.input_value("#guideScreen") == "lock"
    label = page.get_attribute("#mock", "aria-label")
    assert "iPad" in label and "lock screen" in label


def test_an_edit_shows_on_the_device_and_a_layer_button_goes_back_to_the_boxes(page):
    open_designer(page)
    on_device(page)
    assert not page.is_visible("#stage")
    src = page.get_attribute(".tpl-mock-wall", "src")
    page.fill("#sample-device_name", "W" * 48) if page.is_visible("#sample-device_name") else page.fill("#propText", "W" * 60)
    page.wait_for_function("(old) => document.querySelector('.tpl-mock-wall').getAttribute('src') !== old", arg=src)
    page.click("#warningList .tpl-warn-layer >> nth=0")
    assert page.is_visible("#stage")
    assert page.get_attribute('[data-view="design"]', "aria-pressed") == "true"
    assert page.evaluate("document.activeElement.classList.contains('tpl-boxframe')")


def test_zoom_shows_the_device_at_its_own_pixels(page):
    open_designer(page)
    on_device(page, "iphone-6.1")
    fit = page.locator(".tpl-mock").bounding_box()
    view = page.locator("#stageView").bounding_box()
    assert fit["height"] <= view["height"] + 1 and fit["y"] + fit["height"] <= 901
    page.click('[data-zoom="100"]')
    assert page.locator(".tpl-mock-screen").bounding_box()["width"] == pytest.approx(1179, abs=1)
    page.click('[data-zoom="50"]')
    assert page.locator(".tpl-mock-screen").bounding_box()["width"] == pytest.approx(589.5, abs=1)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_dark_mode_changes_the_mock(page):
    looks = []
    for theme in ("light", "dark"):
        open_designer(page, theme=theme)
        on_device(page, screen="home")
        looks.append(page.evaluate("getComputedStyle(document.querySelector('.tpl-mock-dock')).backgroundColor"))
    assert looks[0] != looks[1]


def test_the_clock_turns_dark_on_a_light_wallpaper(page):
    open_designer(page)
    on_device(page)
    clock = page.locator('.tpl-mock-zone[data-zone="Clock"]')
    assert "is-light" not in clock.get_attribute("class")
    page.evaluate("document.querySelector('#canvasSection').open = true")
    page.fill("#bgColor + input, #bgColor ~ input[type=text]", "#FFFFFF")
    page.wait_for_selector('.tpl-mock-zone[data-zone="Clock"].is-light')


def test_nothing_of_the_mock_reaches_a_render_or_a_package(page):
    sent = []
    page.on("request", lambda r: sent.append((r.url.split("/api/")[-1], r.post_data)) if "/api/template/" in r.url and r.method == "POST" else None)
    open_designer(page)

    def download(button):
        with page.expect_download() as got:
            page.click(button)
        return open(got.value.path(), "rb").read()

    design = page.evaluate("Object.values(localStorage).find((v) => v.includes('schema_version')) || ''")
    png, package = download("#downloadPreview"), json.loads(download("#downloadPackage"))
    sent.clear()
    on_device(page, "iphone-6.1")
    page.click('[data-zoom="50"]')
    page.wait_for_function("document.querySelector('.tpl-preview:not(.is-stale)')")
    assert download("#downloadPreview") == png
    after = json.loads(download("#downloadPackage"))
    assert after["template"] == package["template"]
    assert after.get("assets") == package.get("assets")
    assert not any("mock" in (body or "") for _, body in sent)
    assert page.evaluate("Object.values(localStorage).find((v) => v.includes('schema_version')) || ''").count("mock") == design.count("mock") == 0


@pytest.mark.parametrize("screen", ["lock", "home"])
def test_axe_finds_nothing_in_the_preview_panel(page, screen):
    open_designer(page)
    on_device(page, screen=screen)
    page.click('[data-zoom="100"]')
    page.add_script_tag(content=AXE)
    found = page.evaluate("""async () => (await axe.run('.tpl-preview')).violations
        .map((v) => [v.id, v.nodes.map((n) => n.html.slice(0, 120))])""")
    assert not found, found
