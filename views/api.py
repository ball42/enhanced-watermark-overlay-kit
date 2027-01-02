from flask import Blueprint, current_app, request, jsonify, send_file
import logging
import math
import os
import re
import uuid
from werkzeug.utils import secure_filename
from PIL import Image, ImageColor, ImageEnhance, ImageFilter

from config import (ALLOWED_EXTENSIONS, MAX_EFFECT_STRENGTH, MAX_IMAGE_OVERLAY_SECONDS,
                    MAX_OVERLAYS, MAX_PHOTO_PIXELS,
                    MAX_TEXT_LENGTH, MAX_TEXT_SECONDS, MAX_TEXT_SIZE, MAX_TEXT_SIZE_PERCENT,
                    PHOTO_FORMATS, WALLPAPER_PRESETS)
from utils import heic
from utils.image_processing import (
    resize_for_wallpaper, optimize_wallpaper_size,
    add_text_overlays, add_image_overlays,
    add_background, add_watermark, as_srgb, images_too_slow, text_too_slow, upright_size
)

api_bp = Blueprint('api', __name__, url_prefix='/api')
logger = logging.getLogger(__name__)

RESIZE_RANGE = (10, 400)  # percent, as the slider offers
# The live preview (`preview: true`) is the full result made at most this
# long on its longer side: the preview box is under 1000 CSS px wide, so 1600
# is sharp at 2x. A 12 MP photo's full PNG took about 0.35 s to encode and
# 15 MB to send on every slider move; Download asks for the full result.
PREVIEW_SIDE = 1600
PREVIEW_JPEG_QUALITY = 85

# Upload names are "<uuid4>_<name>" (upload_file below).
UPLOAD_NAME = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_')
EXPIRED = 'This upload expired after an hour without use. Upload it again.'
PREVIEW_EXPIRED = 'This preview expired after an hour without use. Click Update preview to make it again.'
UNEXPECTED = 'EWOK hit an error; the log has details.'
TOO_SLOW = ('That text would take too long to draw. Use a smaller text size, a weaker effect, '
            'or fewer or shorter texts.')
IMAGES_TOO_SLOW = ('Those picture overlays would take too long to draw. Use a smaller width '
                   'or height, smaller picture files, or fewer overlays.')
# The photo editor's sliders, by the label the page shows for each.
SETTINGS = {
    'opacity': 'Image Opacity',
    'saturation': 'Color Saturation',
    'resize': 'Custom Resize',
    'brightness': 'Brightness',
    'contrast': 'Contrast',
    'blur_sharpen': 'Blur / Sharpen',
    'rotation': 'Rotation',
}


# A color the drawing code can add an alpha byte to.
HEX_COLOR = re.compile(r'#[0-9a-fA-F]{6}')
# A slider number is held within this either side of 0: far past every slider,
# and still a number Pillow can multiply.
SLIDER_HELD = 1_000_000


def is_number(value):
    """A finite number. An int of any length is one; true and false are not."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def is_color(value):
    """Whether Pillow can draw in this color: "#RRGGBB", "#RGB", "red"..."""
    if not isinstance(value, str):
        return False
    try:
        return all(0 <= part <= 255 for part in ImageColor.getrgb(value))
    except ValueError:
        return False


def is_hex_color(value):
    return isinstance(value, str) and HEX_COLOR.fullmatch(value) is not None


def bad_setting(data):
    """The label of the first slider setting that is not a number, or None."""
    for key, label in SETTINGS.items():
        if key in data:
            if not is_number(data[key]):
                return label
    return None


# A text overlay's numbers that decide how much work it is, and their ranges.
# A size_percent of 0 means "use size".
OVERLAY_LIMITS = (
    ('effect_strength', 'Effect strength', -MAX_EFFECT_STRENGTH, MAX_EFFECT_STRENGTH),
    ('size', 'Text size', 1, MAX_TEXT_SIZE),
    ('size_percent', 'Text size in percent', 0, MAX_TEXT_SIZE_PERCENT),
)


def bad_text(value):
    """Whether a text to draw is not words, or is more of them than allowed."""
    return value is not None and (not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH)


def bad_overlays(data):
    """A sentence saying what is wrong with the overlays, watermark or
    background, or None. A null setting is one not given."""
    for key, label in (('text_overlays', 'text overlays'), ('image_overlays', 'image overlays')):
        overlays = data.get(key, [])
        if not isinstance(overlays, list) or not all(isinstance(o, dict) for o in overlays):
            return f'The {label} must be a list.'
        if len(overlays) > MAX_OVERLAYS:
            return f'Use {MAX_OVERLAYS} {label} at most.'
    for key in ('watermark', 'background'):
        if data.get(key) and not isinstance(data[key], dict):
            return f'The {key} must be a set of settings.'
    watermark = data.get('watermark') or {}
    if bad_text(watermark.get('text')):
        return f'Watermark text must be words, {MAX_TEXT_LENGTH} characters at most.'
    if watermark.get('color') is not None and not is_hex_color(watermark['color']):
        return 'Watermark color must be a color like #FF0000.'
    if watermark.get('opacity') is not None and not is_number(watermark['opacity']):
        return 'Watermark opacity must be a number.'
    for overlay in data.get('image_overlays', []):
        if overlay.get('opacity') is not None and not is_number(overlay['opacity']):
            return 'Image overlay opacity must be a number.'
    for overlay in data.get('text_overlays', []):
        if bad_text(overlay.get('text')):
            return f'Overlay text must be words, {MAX_TEXT_LENGTH} characters at most.'
        for key, label, least, most in OVERLAY_LIMITS:
            value = overlay.get(key)
            if value is None:
                continue
            # The chained comparison also refuses NaN.
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not least <= value <= most:
                return f'{label} must be a number from {least} to {most}.'
        font = overlay.get('font_family')
        if font is not None and not isinstance(font, str):
            return 'Font must be a font name.'
        if overlay.get('color') is not None and not is_color(overlay['color']):
            return 'Text color must be a color like #FF0000.'
        effect = overlay.get('text_effect')
        effect_color = overlay.get('effect_color')
        if effect_color is not None and effect in ('shadow', 'outline', 'glow'):
            # A glow adds its own alpha to the color, so only #RRGGBB will do.
            readable = is_hex_color if effect == 'glow' else is_color
            if not readable(effect_color):
                return 'Effect color must be a color like #FF0000.'
        if overlay.get('text_opacity') is not None and not is_number(overlay['text_opacity']):
            return 'Text opacity must be a number.'
    return None


def given_settings(overlay):
    """A text overlay without its null settings, so each takes its default,
    and with a whole effect strength (the effects count in whole pixels)."""
    settings = {key: value for key, value in overlay.items() if value is not None}
    if 'effect_strength' in settings:
        settings['effect_strength'] = int(settings['effect_strength'])
    return settings


def held(value):
    """An opacity in percent, held within 0 to 100."""
    return max(0, min(value, 100))


def settle(data):
    """Ready settings that passed the checks for drawing: a null one is taken
    out, so its default is used, and a number out of reach is held."""
    for key in SETTINGS:
        if key in data:
            data[key] = max(-SLIDER_HELD, min(data[key], SLIDER_HELD))
    if 'text_overlays' in data:
        data['text_overlays'] = [given_settings(o) for o in data['text_overlays']]
        for overlay in data['text_overlays']:
            if 'text_opacity' in overlay:
                overlay['text_opacity'] = held(overlay['text_opacity'])
    parts = [(data.get('watermark'), ('text', 'color', 'opacity')),
             (data.get('background'), ('color', 'start_color', 'end_color', 'color1', 'color2'))]
    parts += [(overlay, ('opacity',)) for overlay in data.get('image_overlays', [])]
    for part, keys in parts:
        if not part:
            continue
        for key in keys:
            if part.get(key) is None:
                part.pop(key, None)
        if 'opacity' in part and 'opacity' in keys:
            part['opacity'] = held(part['opacity'])


def upload_folder():
    """The app's upload folder, read per request (tests give each app its own)."""
    return current_app.config['UPLOAD_FOLDER']


def temp_folder():
    """The app's folder for processed results, read per request."""
    return current_app.config['TEMP_FOLDER']


def mark_used(path):
    """Refresh a file's mtime: cleanup removes files an hour after their last use."""
    try:
        os.utime(path)
    except OSError:
        pass

def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def safe_filepath(filename, base_folder):
    """Prevent path traversal by constraining file to base_folder"""
    safe_name = os.path.basename(filename)
    full_path = os.path.realpath(os.path.join(base_folder, safe_name))
    real_base = os.path.realpath(base_folder)
    if not full_path.startswith(real_base + os.sep) and full_path != real_base:
        return None
    return full_path

@api_bp.route('/upload', methods=['POST'])
def upload_file():
    """Handle file uploads"""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    if file and allowed_file(file.filename):
        filename = secure_filename(file.filename)
        # An iPhone photo is kept as the JPEG (or PNG) made from it. It is
        # known by its content: a .heic can hold a JPEG, and the other way.
        converted = None
        stem, ext = os.path.splitext(filename)
        if heic.is_heic(file.stream.read(256)):
            file.stream.seek(0)
            try:
                converted, kind = heic.convert(file.stream.read())
            except heic.HeicError as err:
                return jsonify({'error': str(err)}), 400
            filename = f"{stem}.{kind}"
        elif ext.lower().lstrip('.') in heic.EXTENSIONS:
            filename = f"{stem}.jpg"
        file.stream.seek(0)
        unique_filename = f"{uuid.uuid4()}_{filename}"
        filepath = os.path.join(upload_folder(), unique_filename)
        if converted is None:
            file.save(filepath)
        else:
            with open(filepath, 'wb') as handle:
                handle.write(converted)
        
        # Get image dimensions, and refuse what is not an image or too big
        try:
            with Image.open(filepath, formats=PHOTO_FORMATS) as img:
                width, height = upright_size(img)
        except (OSError, Image.DecompressionBombError):
            os.remove(filepath)
            return jsonify({'error': 'That file is not a readable image.'}), 400
        if width * height > MAX_PHOTO_PIXELS:
            os.remove(filepath)
            return jsonify({'error': 'That image is too large (40 megapixels at most).'}), 400
        
        return jsonify({
            'success': True,
            'filename': unique_filename,
            'dimensions': {'width': width, 'height': height}
        })
    
    return jsonify({'error': 'Invalid file type'}), 400

def remove_previous_result(previous, output_path):
    """Delete the result a new render replaces: only a processed_ file in the temp folder."""
    if not isinstance(previous, str) or not os.path.basename(previous).startswith('processed_'):
        return
    path = safe_filepath(previous, temp_folder())
    if not path or path == os.path.realpath(output_path):
        return
    try:
        os.remove(path)
    except OSError:
        pass  # already gone (cleanup, or a second tab)


def screen_sized(img):
    """The image at most PREVIEW_SIDE on its longer side, same shape."""
    if max(img.size) <= PREVIEW_SIDE:
        return img
    img = img.copy()
    img.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE), Image.Resampling.LANCZOS, reducing_gap=3.0)
    return img


def save_preview(img):
    """Save the live preview: screen sized, a PNG while any of it is
    see-through (the checkerboard shows through), else a JPEG.
    Returns (filename, path)."""
    img = screen_sized(img)
    see_through = img.mode == 'RGBA' and img.getextrema()[3][0] < 255
    ext = '.png' if see_through else '.jpg'
    name = f"processed_{uuid.uuid4()}{ext}"
    path = os.path.join(temp_folder(), name)
    if see_through:
        img.save(path, 'PNG')
    else:
        img.convert('RGB').save(path, 'JPEG', quality=PREVIEW_JPEG_QUALITY)
    return name, path


@api_bp.route('/process', methods=['POST'])
def process_image():
    """Process image with applied effects"""
    data = request.get_json(silent=True)

    if not isinstance(data, dict) or 'filename' not in data:
        return jsonify({'error': 'No filename provided'}), 400
    if not isinstance(data['filename'], str) or not data['filename']:
        return jsonify({'error': 'The filename must be text.'}), 400
    label = bad_setting(data)
    if label:
        return jsonify({'error': f'{label} must be a number.'}), 400
    problem = bad_overlays(data)
    if problem:
        return jsonify({'error': problem}), 400
    settle(data)
    
    input_path = safe_filepath(data['filename'], upload_folder())
    if not input_path or not os.path.exists(input_path):
        if UPLOAD_NAME.match(os.path.basename(str(data['filename']))):
            return jsonify({'error': EXPIRED}), 410
        return jsonify({'error': 'File not found'}), 404
    mark_used(input_path)
    for overlay in data.get('image_overlays', []):
        if isinstance(overlay.get('filename'), str):
            overlay_path = safe_filepath(overlay['filename'], upload_folder())
            if overlay_path and os.path.exists(overlay_path):
                mark_used(overlay_path)
    
    warnings = []  # problems the user should see, e.g. a skipped overlay
    try:
        with Image.open(input_path, formats=PHOTO_FORMATS) as base_img:
            # Before anything else: a phone's portrait photo is stored sideways,
            # and a wide-gamut one has other numbers for the same colours.
            base_img = as_srgb(base_img)

            result_img = base_img.copy()
            
            # Apply opacity (transparency)
            if 'opacity' in data and data['opacity'] != 100:
                opacity = data['opacity'] / 100.0
                if result_img.mode != 'RGBA':
                    result_img = result_img.convert('RGBA')
                
                # Create new alpha channel based on opacity
                alpha = result_img.split()[-1]  # Get current alpha channel
                alpha = alpha.point(lambda p: int(p * opacity))  # Scale alpha values
                result_img.putalpha(alpha)
            
            # Apply saturation (color intensity)
            if 'saturation' in data and data['saturation'] != 100:
                saturation = data['saturation'] / 100.0
                enhancer = ImageEnhance.Color(result_img)
                result_img = enhancer.enhance(saturation)
            
            # Apply brightness
            if 'brightness' in data and data['brightness'] != 100:
                enhancer = ImageEnhance.Brightness(result_img)
                result_img = enhancer.enhance(data['brightness'] / 100.0)

            # Apply contrast
            if 'contrast' in data and data['contrast'] != 100:
                enhancer = ImageEnhance.Contrast(result_img)
                result_img = enhancer.enhance(data['contrast'] / 100.0)

            # Apply blur/sharpen (0-100, 50=neutral)
            if 'blur_sharpen' in data and data['blur_sharpen'] != 50:
                bs = data['blur_sharpen']
                if bs < 50:
                    radius = (50 - bs) / 5.0
                    result_img = result_img.filter(ImageFilter.GaussianBlur(radius=radius))
                else:
                    sharpener = ImageEnhance.Sharpness(result_img)
                    result_img = sharpener.enhance(1.0 + (bs - 50) / 50.0 * 3.0)

            # Apply rotation
            if 'rotation' in data and data['rotation'] != 0:
                result_img = result_img.rotate(data['rotation'], resample=Image.Resampling.BICUBIC,
                                               expand=True, fillcolor=(0, 0, 0, 0))

            # Apply custom resize
            if 'resize' in data and data['resize'] != 100:
                resize = data['resize']
                resize = min(max(resize, RESIZE_RANGE[0]), RESIZE_RANGE[1])
                resize_factor = resize / 100.0
                if result_img.width * result_img.height * resize_factor ** 2 > MAX_PHOTO_PIXELS:
                    return jsonify({'error': 'That resize would exceed 40 megapixels.'}), 400
                new_width = int(result_img.width * resize_factor)
                new_height = int(result_img.height * resize_factor)
                result_img = result_img.resize((new_width, new_height), Image.Resampling.LANCZOS)
            
            # Resize for wallpaper mode
            if data.get('wallpaper_mode') and data.get('wallpaper_preset'):
                preset_name = data['wallpaper_preset']
                if isinstance(preset_name, str) and preset_name in WALLPAPER_PRESETS:
                    if preset_name == 'Optimized':
                        # For optimized mode, calculate best size based on original dimensions
                        result_img = optimize_wallpaper_size(result_img)
                    else:
                        target_size = WALLPAPER_PRESETS[preset_name]
                        result_img = resize_for_wallpaper(result_img, target_size, data.get('fit_mode', 'fit'))
            
            # The size is final here; refuse text that would draw for too long
            # before drawing any of it.
            if text_too_slow(result_img, data.get('text_overlays', []), data.get('watermark'),
                             MAX_TEXT_SECONDS):
                return jsonify({'error': TOO_SLOW}), 400
            if images_too_slow(result_img, data.get('image_overlays', []), upload_folder(),
                               MAX_IMAGE_OVERLAY_SECONDS):
                return jsonify({'error': IMAGES_TOO_SLOW}), 400

            # Add text overlays
            if 'text_overlays' in data:
                result_img = add_text_overlays(result_img, data['text_overlays'])
            
            # Add image overlays
            if 'image_overlays' in data:
                result_img = add_image_overlays(result_img, data['image_overlays'], upload_folder(),
                                                warnings=warnings)
            
            # Add background
            if 'background' in data and data['background']:
                result_img = add_background(result_img, data['background'])
            
            # Add watermark
            if 'watermark' in data:
                result_img = add_watermark(result_img, data['watermark'])
            
            # Determine output format
            output_format = data.get('output_format')
            output_format = output_format.lower() if isinstance(output_format, str) else 'png'
            format_map = {
                'png': ('PNG', '.png'),
                'jpeg': ('JPEG', '.jpg'),
                'webp': ('WEBP', '.webp'),
            }
            pil_format, ext = format_map.get(output_format, ('PNG', '.png'))

            size = result_img.size  # what the page reports, preview or not
            # JPEG doesn't support alpha — convert to RGB
            if pil_format == 'JPEG' and result_img.mode == 'RGBA':
                if data.get('preview') is True:  # flatten only the copy shown
                    result_img = screen_sized(result_img)
                bg = Image.new('RGB', result_img.size, (255, 255, 255))
                bg.paste(result_img, mask=result_img.split()[3])
                result_img = bg

            if data.get('preview') is True:
                output_filename, output_path = save_preview(result_img)
            else:
                output_filename = f"processed_{uuid.uuid4()}{ext}"
                output_path = os.path.join(temp_folder(), output_filename)
                if pil_format == 'JPEG':
                    result_img.save(output_path, pil_format, quality=95)
                elif pil_format == 'WEBP':
                    result_img.save(output_path, pil_format, quality=90)
                else:
                    result_img.save(output_path, pil_format)
            remove_previous_result(data.get('previous_filename'), output_path)

            return jsonify({
                'success': True,
                'processed_filename': output_filename,
                'warnings': warnings,
                'dimensions': {'width': size[0], 'height': size[1]}
            })
            
    except Exception:
        # The traceback goes to the log; the page gets one fixed sentence.
        logger.exception("photo processing failed")
        return jsonify({'error': UNEXPECTED}), 500

@api_bp.route('/download/<filename>')
def download_file(filename):
    """Download processed image file"""
    filepath = safe_filepath(filename, temp_folder())
    if not filepath or not os.path.exists(filepath):
        return jsonify({'error': 'File not found'}), 404
    mark_used(filepath)
    return send_file(filepath, as_attachment=True, download_name=f"edited_{filename}")

@api_bp.route('/preview/<filename>')
def preview_file(filename):
    """Preview processed image file"""
    filepath = safe_filepath(filename, temp_folder())
    if not filepath or not os.path.exists(filepath):
        return jsonify({'error': PREVIEW_EXPIRED}), 404
    mark_used(filepath)
    return send_file(filepath)

@api_bp.route('/original/<filename>')
def preview_original(filename):
    """Preview original uploaded image file"""
    filepath = safe_filepath(filename, upload_folder())
    if not filepath or not os.path.exists(filepath):
        return jsonify({'error': EXPIRED}), 404
    mark_used(filepath)
    return send_file(filepath)