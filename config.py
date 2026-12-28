"""
Configuration settings for EWOK
"""

import logging
import os
import secrets

from utils.asset_home import default_assets_folder, default_shelf_folder

from wallrender.devices import device_profiles

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# File upload settings (absolute, so they do not depend on the cwd)
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')
TEMP_FOLDER = os.path.join(BASE_DIR, 'temp')
# Template mode's asset library (backgrounds, logos): kept, not cleaned up.
# It is the only copy, so it lives outside the checkout (on a Mac in
# ~/Library/Application Support/EWOK/template_assets; EWOK_ASSETS_DIR
# overrides). The `ewok` command moves a library from the old place inside
# the checkout on its first start.
TEMPLATE_ASSETS_FOLDER = default_assets_folder()
LEGACY_ASSETS_FOLDER = os.path.join(BASE_DIR, 'template_assets')
# The shelf: every template the designer saves, with its older versions
# (utils/shelf.py). Beside the library, outside the checkout, for the same
# reason; EWOK_SHELF_DIR overrides.
TEMPLATE_SHELF_FOLDER = default_shelf_folder()
# A .heic (an iPhone photo) is converted to a JPEG first (utils/heic.py).
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'heic', 'heif'}
# Pillow decoders the photo editor may use: a file is decoded by its content,
# not its name, so a PSD named .png must not reach the PSD plugin.
PHOTO_FORMATS = ('PNG', 'JPEG', 'GIF', 'BMP', 'WEBP')
MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16MB max file size

# The photo editor's ceilings, far above what the page offers, so only a typo
# or a hand-made request meets them.
MAX_PHOTO_PIXELS = 40_000_000  # a photo or a resized overlay; wallrender's canvas budget
MAX_OVERLAYS = 50  # of each kind
MAX_EFFECT_STRENGTH = 30  # the slider stops at 10; outline draws the text (2s+1)^2 times
MAX_TEXT_SIZE = 1000  # pixels; the size box stops at 200
MAX_TEXT_SIZE_PERCENT = 100  # of the photo's width; the size box stops at 50
MAX_TEXT_LENGTH = 1000  # characters in one text overlay or the watermark
# The ceilings above still multiply to minutes of drawing, so one request's
# text is also held to this much work, estimated before any of it is drawn.
MAX_TEXT_SECONDS = 5
# The same for its image overlays: fifty large ones took 17 s.
MAX_IMAGE_OVERLAY_SECONDS = 5

# Template mode: values Brander can print (its allowlist), and canvas presets.
BRANDER_VARIABLES = ['device_name', 'serial_number', 'asset_tag', 'jss_id', 'location.building']
TEMPLATE_CANVASES = {
    'iPhone (portrait)': (1290, 2796),
    'iPad (square, both orientations)': (2732, 2732),
    'iPad Pro 12.9" (portrait)': (2048, 2732),
}

# Photo editor wallpaper sizes, in groups: the template designer's canvases
# first (art sized for a template is not upscaled or cropped there), then the
# devices wallrender checks, then Mac and display sizes. WALLPAPER_PRESETS is
# the same list flat, by name, for the photo API.
_MAC_AND_DISPLAYS = {
    'MacBook Air 13"': (2560, 1600),
    'MacBook Pro 14"': (3024, 1964),
    'MacBook Pro 16"': (3456, 2234),
    'iMac 24"': (4480, 2520),
    'Studio Display': (5120, 2880),
    'Pro Display XDR': (6016, 3384),
}
_CUSTOM_SIZES = {
    'Custom 16:9 1080p': (1920, 1080),
    'Custom 16:9 4K': (3840, 2160),
    'Custom 4:3': (1024, 768),
    'Custom Square': (1080, 1080),
    'Optimized': 'auto',  # sized from the photo itself
}
WALLPAPER_PRESET_GROUPS = [
    ('Template canvases', {f'Template canvas: {name}': size for name, size in TEMPLATE_CANVASES.items()}),
    ('Devices', {p['name']: tuple(p['screen']) for p in device_profiles()}),
    ('Mac and displays', _MAC_AND_DISPLAYS),
    ('Other sizes', _CUSTOM_SIZES),
]
WALLPAPER_PRESETS = {name: size for _, group in WALLPAPER_PRESET_GROUPS for name, size in group.items()}

# The devices each canvas is meant for: the designer's "On devices" picks
# start from these (wallrender device_profiles.json ids). A tall iPhone
# canvas is always cropped on an iPad, so it does not check iPads.
CANVAS_DEVICES = {
    'iPhone (portrait)': ['iphone-6.7', 'iphone-6.1'],
    'iPad (square, both orientations)': ['ipad-12.9', 'ipad-10.9'],
    'iPad Pro 12.9" (portrait)': ['ipad-12.9', 'ipad-10.9'],
}

# Sample devices for the template preview: the shape Brander's
# build_values() produces from a verified Jamf record (user.* only when
# both the template and the admin allow personal fields).
SAMPLE_DEVICES = [
    {'name': 'iPhone', 'values': {
        'device_name': 'Front Desk iPhone', 'serial_number': 'F9FXK2Q1N72Q',
        'asset_tag': 'HR-0042', 'jss_id': 42, 'location': {'building': 'North Campus'},
        'user': {'username': 'jdoe', 'real_name': 'Jordan Doe', 'email': 'jordan.doe@example.org'}}},
    {'name': 'iPad', 'values': {
        'device_name': 'Ward 3 iPad', 'serial_number': 'DMPX1234ABCD',
        'asset_tag': 'NUR-0317', 'jss_id': 317, 'location': {'building': 'Main Hospital'},
        'user': {'username': 'nurse.station3', 'real_name': 'Ward 3 Nurses', 'email': 'ward3@example.org'}}},
    {'name': 'No asset tag, no building', 'values': {
        'device_name': 'ControlPad', 'serial_number': 'T9T0377WR6',
        'asset_tag': '', 'jss_id': 12, 'location': {'building': ''}}},
]

# Flask app settings
# Local tool: debug (and its interactive debugger) only when asked for.
DEBUG = os.environ.get('EWOK_DEBUG', '').lower() in ('1', 'true', 'yes')
HOST = '127.0.0.1'
PORT = int(os.environ.get('EWOK_PORT', '5055'))  # 5000 is macOS AirPlay
# The wallrender release JAWA's Brander runs. The designer warns when a
# template uses a feature newer than this, since devices would not show it.
WALLRENDER_TARGET = os.environ.get('EWOK_WALLRENDER_TARGET', '0.9.0')
# The Pillow major.minor JAWA's Brander renders with (its requirements pin).
# Text pixels and fits differ between releases, so the designer warns when
# EWOK runs another one.
PILLOW_TARGET_DEFAULT = '13.0'
PILLOW_TARGET = os.environ.get('EWOK_PILLOW_TARGET', PILLOW_TARGET_DEFAULT)
SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(32)
    # EWOK keeps no sessions, so a random key changes nothing a user sees.
    logger.debug("SECRET_KEY not set — using random key. Sessions will not persist across restarts.")