"""Template designer in a browser: uploading a file whose asset id is
already in the library asks before it replaces that asset."""

import io

from PIL import Image

from tests.browser.test_template_asset_delete import open_designer, uses_logo


def png(color):
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, "PNG")
    return buf.getvalue()


def served_color(page, asset_id):
    data = page.request.get(f"/api/template/assets/{asset_id}").body()
    return Image.open(io.BytesIO(data)).convert("RGB").getpixel((0, 0))


def upload(page, name, color):
    page.set_input_files("#assetFile", files=[
        {"name": name, "mimeType": "image/png", "buffer": png(color)}])


def test_cancel_keeps_the_used_asset(page):
    open_designer(page, uses_logo())
    messages = []
    page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    upload(page, "Logo.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent.startsWith('Not uploaded')")
    assert messages == [
        "logo is already in the library and is used by the background and layer 3. Replace it?"]
    assert served_color(page, "logo") == (200, 30, 30)


def test_confirm_replaces_the_asset(page):
    open_designer(page, uses_logo())
    page.once("dialog", lambda d: d.accept())
    upload(page, "logo.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Replaced asset logo.'")
    assert served_color(page, "logo") == (0, 0, 255)


def test_an_unused_existing_id_still_asks(page):
    open_designer(page, uses_logo())
    messages = []
    page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    upload(page, "spare.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent.startsWith('Not uploaded')")
    assert messages == ["spare is already in the library. Replace it?"]


def test_a_new_name_uploads_without_asking(page):
    open_designer(page, uses_logo())
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    upload(page, "New Badge.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Uploaded asset new-badge.'")
    assert dialogs == []


def test_an_accented_name_asks_about_the_folded_id(page):
    # The page predicts the server's id to ask first, so it folds accents the
    # same way: Ñandú.png is nandu, the logo already in the library.
    open_designer(page, uses_logo())
    upload(page, "Nandu.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Uploaded asset nandu.'")
    messages = []
    page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    upload(page, "Ñandú.png", (255, 128, 0))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent.startsWith('Not uploaded')")
    assert messages == ["nandu is already in the library. Replace it?"]
    assert served_color(page, "nandu") == (0, 0, 255)


def test_a_name_with_no_usable_letters_uploads_under_a_generated_id(page):
    open_designer(page, uses_logo())
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    upload(page, "ロゴ.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Uploaded asset asset-1.'")
    upload(page, "標誌.png", (255, 128, 0))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Uploaded asset asset-2.'")
    assert dialogs == []
    assert served_color(page, "asset-1") == (0, 0, 255)


def test_a_second_upload_asks_even_before_the_library_has_reloaded(page):
    open_designer(page, uses_logo())
    waiting = []
    page.route("**/api/template/assets", lambda route: waiting.append(route)
               if route.request.method == "GET" else route.continue_())
    upload(page, "badge.png", (0, 0, 255))
    page.wait_for_function(
        "document.querySelector('#assetStatus').textContent === 'Uploaded asset badge.'")
    messages = []
    page.once("dialog", lambda d: (messages.append(d.message), d.dismiss()))
    upload(page, "badge.png", (255, 128, 0))
    page.wait_for_timeout(500)
    assert messages == ["badge is already in the library. Replace it?"]
    assert served_color(page, "badge") == (0, 0, 255)
    for route in waiting:
        route.continue_()
