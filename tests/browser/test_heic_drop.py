"""An iPhone photo (HEIC) dropped on either page: it previews the right way up
on a Mac, and elsewhere the page says why not."""

import base64
import os
import pathlib

import pytest

from tests.conftest import make_test_image
from utils import heic

PHOTO = (pathlib.Path(__file__).parent.parent / "fixtures" / "phone-portrait.heic").read_bytes()
needs_sips = pytest.mark.skipif(not os.path.exists("/usr/bin/sips"), reason="sips is part of macOS")

DROP = """([on, files]) => {
  const data = new DataTransfer();
  files.forEach(([name, b64]) => data.items.add(new File([Uint8Array.from(atob(b64), (c) => c.charCodeAt(0))], name)));
  const send = (type) => document.querySelector(on).dispatchEvent(
    new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data }));
  const taken = !send('dragover');
  const lit = document.querySelectorAll('.is-dropping').length;
  return [taken, lit, !send('drop')];
}"""
# The colour near the top middle of an image on the page.
TOP = """(sel) => {
  const img = document.querySelector(sel);
  const c = document.createElement('canvas');
  c.width = img.naturalWidth; c.height = img.naturalHeight;
  const x = c.getContext('2d');
  x.drawImage(img, 0, 0);
  return [...x.getImageData(c.width / 2, c.height * 0.04, 1, 1).data];
}"""


def drop(page, on, *files):
    return page.evaluate(DROP, [on, [[name, base64.b64encode(data).decode()] for name, data in files]])


def designer(page):
    page.goto("/template")
    page.wait_for_selector("#previewImage:not([hidden])")


def says(page, sel, text):
    page.wait_for_function("([s, t]) => document.querySelector(s).textContent.includes(t)", arg=[sel, text])


@needs_sips
def test_dropped_on_the_photo_editor_it_previews_upright(page):
    page.goto("/")
    drop(page, "#uploadArea", ("IMG_0042.HEIC", PHOTO))
    says(page, "#statusMessage", "300×400")
    page.wait_for_function("[...document.images].some((i) => i.src.includes('/api/original/') && i.naturalHeight === 400)")


@needs_sips
def test_dropped_on_the_designer_it_joins_the_library_and_previews(page):
    designer(page)
    assert drop(page, "#stage", ("IMG_0042.HEIC", PHOTO)) == [True, 1, True]
    says(page, "#assetStatus", "Uploaded asset img_0042.")
    assert page.locator("#assetsSection").get_attribute("open") is not None
    assert page.locator(".is-dropping").count() == 0
    page.check("input[name=bgKind][value=asset]")
    page.select_option("#bgAsset", "img_0042")
    page.wait_for_function("document.querySelector('#previewImage').src.startsWith('data:image/jpeg')")
    page.wait_for_function("document.querySelector('#previewImage').complete")
    r, g, b, _ = page.evaluate(TOP, "#previewImage")
    assert r > 200 and b < 60  # the red tip is at the top


def test_without_sips_both_pages_say_why(page, monkeypatch):
    monkeypatch.setattr(heic, "SIPS", "/nowhere/sips")
    page.goto("/")
    drop(page, "#uploadArea", ("IMG_0042.HEIC", PHOTO))
    says(page, "#statusMessage", "Not uploaded: This is an iPhone photo (HEIC)")
    designer(page)
    drop(page, "#stage", ("IMG_0042.HEIC", PHOTO))
    says(page, "#assetStatus", "Upload failed: This is an iPhone photo (HEIC)")


def test_what_else_can_be_dropped_on_the_designer(page):
    designer(page)
    png = make_test_image(20, 20).getvalue()
    drop(page, "#stage", ("logo.png", png))
    says(page, "#assetStatus", "Uploaded asset logo.")
    drop(page, "#stage", ("a.png", png), ("b.png", png))
    says(page, "#assetStatus", "one picture at a time")
    drop(page, "#stage", ("ward.brander.json", b"{}"))
    says(page, "#assetStatus", "that is a template file")
    # A picture dragged within the page is not an upload.
    page.evaluate("document.querySelector('#previewImage').dispatchEvent(new DragEvent('dragstart', { bubbles: true }))")
    assert drop(page, "#stage", ("again.png", png)) == [False, 0, False]
    assert page.url.endswith("/template")
