"""Shared fixtures for EWOK tests."""

import io
import os
import shutil
import tempfile

import pytest
from PIL import Image

from app_factory import create_app


@pytest.fixture(autouse=True)
def no_real_library(tmp_path, monkeypatch):
    """No test reads, writes or moves a real asset library: `ewok` moves the
    one inside the checkout on start, and tests call main()."""
    import config
    monkeypatch.setattr(config, "TEMPLATE_ASSETS_FOLDER", str(tmp_path / "template_assets"))
    monkeypatch.setattr(config, "LEGACY_ASSETS_FOLDER", str(tmp_path / "legacy_template_assets"))
    # Nor a real shelf: the designer saves every design there.
    monkeypatch.setattr(config, "TEMPLATE_SHELF_FOLDER", str(tmp_path / "template_shelf"))


@pytest.fixture()
def app(tmp_path):
    """Create a Flask app with isolated temp directories."""
    upload_dir = str(tmp_path / "uploads")
    temp_dir = str(tmp_path / "temp")
    os.makedirs(upload_dir, exist_ok=True)
    os.makedirs(temp_dir, exist_ok=True)

    # Patch config before creating app
    import config
    orig_upload = config.UPLOAD_FOLDER
    orig_temp = config.TEMP_FOLDER
    orig_assets = config.TEMPLATE_ASSETS_FOLDER
    config.UPLOAD_FOLDER = upload_dir
    config.TEMP_FOLDER = temp_dir
    config.TEMPLATE_ASSETS_FOLDER = str(tmp_path / "template_assets")

    application = create_app()
    application.config["TESTING"] = True

    yield application

    # Restore original config
    config.UPLOAD_FOLDER = orig_upload
    config.TEMP_FOLDER = orig_temp
    config.TEMPLATE_ASSETS_FOLDER = orig_assets


@pytest.fixture()
def client(app):
    """Flask test client."""
    return app.test_client()


def make_test_image(width=100, height=100, color=(255, 0, 0), fmt="PNG"):
    """Create an in-memory test image and return as BytesIO."""
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    buf.seek(0)
    buf.name = f"test.{fmt.lower()}"
    return buf


def make_psd_bytes(width=4, height=4):
    """A minimal 8-bit RGB Photoshop file, which Pillow's PSD plugin reads."""
    import struct

    header = b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, height, width, 8, 3)
    sections = struct.pack(">III", 0, 0, 0)  # color mode, resources, layers
    return header + sections + struct.pack(">H", 0) + bytes(width * height * 3)
