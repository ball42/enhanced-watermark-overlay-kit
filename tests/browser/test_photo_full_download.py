"""Photo editor in a browser: the live preview is screen sized, and Download
saves the full-size result."""

from PIL import Image

from views.api import PREVIEW_SIDE


def test_the_preview_is_screen_sized_and_download_is_full_size(page, tmp_path):
    path = tmp_path / "big.jpg"
    Image.linear_gradient("L").resize((2400, 1800)).convert("RGB").save(path, "JPEG")
    page.goto("/")
    page.set_input_files("#fileInput", str(path))
    page.wait_for_selector("#preview-image[src^='/api/original/']")
    page.fill("#brightness", "120")
    page.wait_for_selector("#preview-image[src^='/api/preview/']", timeout=5000)
    page.wait_for_function("document.querySelector('#preview-image').naturalWidth > 0")
    assert page.evaluate("document.querySelector('#preview-image').naturalWidth") == PREVIEW_SIDE
    assert "2400" in page.inner_text("#statusMessage")  # the real size, not the preview's

    with page.expect_download() as info:
        page.click("#downloadBtn")
    saved = tmp_path / "saved"
    info.value.save_as(saved)
    with Image.open(saved) as img:
        assert img.size == (2400, 1800)
    page.wait_for_function("document.querySelector('#statusMessage').textContent.includes('Downloaded')")
