"""
Image processing utilities for EWOK
Handles all image manipulation operations including resizing, overlays, backgrounds, and watermarks
"""

import io
import logging
import math
import os
import re

from PIL import Image, ImageCms, ImageDraw, ImageFont, ImageEnhance, ImageChops, ImageOps

from config import MAX_PHOTO_PIXELS, PHOTO_FORMATS
from wallrender.render import MAX_PROFILE, _is_srgb, to_srgb

logger = logging.getLogger(__name__)

_HEX_PATTERN = re.compile(r'^#?([0-9a-fA-F]{6})$')


def hex_to_rgb(hex_color):
    """Convert hex color string to RGB tuple with validation.
    Returns (0, 0, 0) for invalid input."""
    if not isinstance(hex_color, str):
        return (0, 0, 0)
    match = _HEX_PATTERN.match(hex_color.strip())
    if not match:
        return (0, 0, 0)
    h = match.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


FONT_MAP = {
    'Arial': ['Arial.ttf', '/System/Library/Fonts/Arial.ttf'],
    'Times New Roman': ['Times New Roman.ttf', '/System/Library/Fonts/Supplemental/Times New Roman.ttf'],
    'Courier New': ['Courier New.ttf', '/System/Library/Fonts/Supplemental/Courier New.ttf'],
    'Georgia': ['Georgia.ttf', '/System/Library/Fonts/Supplemental/Georgia.ttf'],
    'Verdana': ['Verdana.ttf', '/System/Library/Fonts/Supplemental/Verdana.ttf'],
    'Impact': ['Impact.ttf', '/System/Library/Fonts/Supplemental/Impact.ttf'],
    'Comic Sans MS': ['Comic Sans MS.ttf', '/System/Library/Fonts/Supplemental/Comic Sans MS.ttf'],
}


def load_font(size, family=None):
    """Load a font with system fallbacks. Optionally specify a font family."""
    if family and family in FONT_MAP:
        for path in FONT_MAP[family]:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    # Default fallback chain
    try:
        return ImageFont.truetype("Arial.ttf", size)
    except Exception:
        try:
            return ImageFont.truetype("/System/Library/Fonts/Arial.ttf", size)
        except Exception:
            # Pillow's scalable built-in font, so the size is still honoured.
            return ImageFont.load_default(size=size)


def optimize_wallpaper_size(img):
    """Optimize image size for common wallpaper use while maintaining quality"""
    width, height = img.size
    
    # Calculate aspect ratio
    aspect_ratio = width / height
    
    # Common wallpaper optimization targets
    if aspect_ratio > 1.5:  # Wide/landscape
        # Optimize for desktop use
        if width > 2560:
            new_width = 2560
            new_height = int(new_width / aspect_ratio)
        else:
            return img  # Already optimized
    elif aspect_ratio < 0.8:  # Portrait (mobile)
        # Optimize for mobile use
        if height > 2560:
            new_height = 2560
            new_width = int(new_height * aspect_ratio)
        else:
            return img  # Already optimized
    else:  # Square-ish
        # Optimize for general use
        max_dim = max(width, height)
        if max_dim > 1920:
            scale_factor = 1920 / max_dim
            new_width = int(width * scale_factor)
            new_height = int(height * scale_factor)
        else:
            return img  # Already optimized
    
    return img.resize((new_width, new_height), Image.Resampling.LANCZOS)


def resize_for_wallpaper(img, target_size, fit_mode='fit'):
    """Resize image for wallpaper with different fit modes"""
    target_width, target_height = target_size
    
    if fit_mode == 'stretch':
        return img.resize((target_width, target_height), Image.Resampling.LANCZOS)
    
    elif fit_mode == 'crop':
        # Scale and crop to fill
        img_ratio = img.width / img.height
        target_ratio = target_width / target_height
        
        if img_ratio > target_ratio:
            # Image is wider, crop sides
            new_height = target_height
            new_width = int(new_height * img_ratio)
            img = img.resize((new_width, new_height), Image.Resampling.LANCZOS)
            left = (new_width - target_width) // 2
            img = img.crop((left, 0, left + target_width, target_height))
        else:
            # Image is taller, crop top/bottom
            new_width = target_width
            new_height = int(new_width / img_ratio)
            img = img.resize((new_width, new_height), Image.Resampling.LANCZOS)
            top = (new_height - target_height) // 2
            img = img.crop((0, top, target_width, top + target_height))
        
        return img
    
    else:  # fit mode
        # Scale to fit within bounds
        img.thumbnail((target_width, target_height), Image.Resampling.LANCZOS)
        
        # Create new image with target size and paste centered
        result = Image.new('RGBA', (target_width, target_height), (0, 0, 0, 0))
        x = (target_width - img.width) // 2
        y = (target_height - img.height) // 2
        result.paste(img, (x, y))
        
        return result


def _draw_text_with_effects(draw, pos_x, pos_y, text, font, color, effect, effect_color, effect_strength):
    """Draw text with optional effects (shadow, outline, glow) onto a draw context."""
    if effect == 'shadow':
        shadow_offset = effect_strength
        draw.text((pos_x + shadow_offset, pos_y + shadow_offset), text, fill=effect_color, font=font)
    elif effect == 'outline':
        stroke_width = effect_strength
        for adj in range(-stroke_width, stroke_width + 1):
            for adj2 in range(-stroke_width, stroke_width + 1):
                if adj != 0 or adj2 != 0:
                    draw.text((pos_x + adj, pos_y + adj2), text, fill=effect_color, font=font)
    elif effect == 'glow':
        glow_radius = effect_strength * 2
        for radius in range(glow_radius, 0, -1):
            alpha = int(255 * (1 - radius / glow_radius) * 0.3)
            glow_color_with_alpha = effect_color + format(alpha, '02X')
            for angle in range(0, 360, 30):
                glow_x = pos_x + radius * math.cos(math.radians(angle))
                glow_y = pos_y + radius * math.sin(math.radians(angle))
                draw.text((glow_x, glow_y), text, fill=glow_color_with_alpha, font=font)

    # Draw main text on top
    draw.text((pos_x, pos_y), text, fill=color, font=font)


# EXIF Orientation (tag 0x0112). A phone stores a portrait shot as landscape
# pixels plus "turn 90 degrees to show"; 5 to 8 are the quarter turns.
EXIF_ORIENTATION = 0x0112
QUARTER_TURNS = {5, 6, 7, 8}


def upright(img):
    """The image as a phone or browser shows it: its EXIF orientation applied.
    A file whose EXIF can't be read is used as stored."""
    try:
        return ImageOps.exif_transpose(img)
    except Exception:  # Pillow raises several types for broken EXIF
        logger.debug("EXIF orientation unreadable; using the pixels as stored", exc_info=True)
        return img


def upright_size(img, decode=True):
    """(width, height) as shown. A PNG may keep its EXIF after the pixels, and
    Pillow decodes the whole picture to look there; decode=False reads only the
    header."""
    width, height = img.size
    try:
        exif = img.getexif() if decode else Image.Image.getexif(img)
        orientation = exif.get(EXIF_ORIENTATION)
    except Exception:
        return width, height
    return (height, width) if orientation in QUARTER_TURNS else (width, height)


def says_srgb(profile):
    """Whether a picture's colour profile is an sRGB one."""
    if not isinstance(profile, bytes) or len(profile) > MAX_PROFILE:
        return False
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.profile.xcolor_space.strip() != 'RGB':
            return False
        return _is_srgb(ImageCms.buildTransform(source, ImageCms.createProfile('sRGB'), 'RGB', 'RGB'), 'RGB')
    except (ImageCms.PyCMSError, ImportError, OSError, ValueError, TypeError):
        return False


def as_srgb(img):
    """An opened picture upright, as the 8-bit sRGB RGBA pixels EWOK draws on
    (wallrender's to_srgb). The result carries no profile, unless the picture
    came with an sRGB one: that is still true, and its download is unchanged."""
    profile = img.info.get('icc_profile')
    img = to_srgb(upright(img))
    if profile and says_srgb(profile):
        img.info['icc_profile'] = profile
    return img


def parse_position(value, total, default=0):
    """A position or size in pixels: an int or float, or a string such as
    "25", "25px" or "12.5%" (of total). Anything else gives default. Held
    within MAX_PHOTO_PIXELS either side of 0, past any picture's edge."""
    pixels = _parse_pixels(value, total, default)
    if pixels is None:
        return None
    return max(-MAX_PHOTO_PIXELS, min(pixels, MAX_PHOTO_PIXELS))


def _parse_pixels(value, total, default):
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else default
    if isinstance(value, str):
        text = value.strip().lower()
        try:
            if text.endswith('%'):
                return int(float(text[:-1]) / 100 * total)
            if text.endswith('px'):
                text = text[:-2].strip()
            return int(float(text))
        except OverflowError:  # "1e999": too large, not unreadable
            return int(total) * MAX_PHOTO_PIXELS
        except ValueError:
            return default
    return default


def overlay_font_size(img, overlay):
    """A text overlay's size in pixels: size_percent (of the width), or the
    bare size of older callers."""
    size_percent = overlay.get('size_percent')
    if size_percent:
        return max(1, int(img.width * (size_percent / 100)))
    return overlay.get('size', 24)


def _draw_count(effect, strength):
    """How many times _draw_text_with_effects draws the text."""
    strength = max(0, strength or 0)
    if effect == 'shadow':
        return 2
    if effect == 'outline':
        return (2 * strength + 1) ** 2
    if effect == 'glow':
        return strength * 2 * 12 + 1
    return 1


# What drawing text costs, in seconds, measured on an Apple silicon Mac with
# Pillow 13: each draw pays for the call (per line), each character, and each
# pixel of the text's box, more for those that land on the photo. A see-through
# layer also costs a pass over the whole photo.
_PER_LINE = 20e-6
_PER_CHARACTER = 12e-6
_PER_TEXT_PIXEL = 1e-9
_PER_SEEN_PIXEL = 2e-9
_PER_LAYER_PIXEL = 3e-9


def _draw_seconds(img, text, size, family=None):
    """One draw of this text. Text too large for Pillow to draw at all is
    endless."""
    measure = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    left, top, right, bottom = measure.textbbox((0, 0), text, font=load_font(size, family))
    box = (right - left) * (bottom - top)
    if box > 2 * Image.MAX_IMAGE_PIXELS:
        return math.inf
    return (_PER_LINE * (text.count('\n') + 1) + _PER_CHARACTER * len(text)
            + _PER_TEXT_PIXEL * box + _PER_SEEN_PIXEL * min(box, img.width * img.height))


def text_too_slow(img, text_overlays, watermark, limit):
    """Whether drawing this text on img would take more than limit seconds."""
    layer = _PER_LAYER_PIXEL * img.width * img.height
    seconds = 0
    for overlay in text_overlays:
        text = overlay.get('text', '')
        if not text:
            continue
        draws = _draw_count(overlay.get('text_effect', 'none'), overlay.get('effect_strength', 3))
        seconds += draws * _draw_seconds(img, text, overlay_font_size(img, overlay),
                                         overlay.get('font_family'))
        if overlay.get('text_opacity', 100) < 100:
            seconds += layer
        if seconds > limit:  # no need to measure the rest
            return True
    if watermark and watermark.get('type') == 'text':
        text = watermark.get('text', '').strip()
        if text:
            seconds += layer + _draw_seconds(img, text, watermark_font_size(img, watermark))
    return seconds > limit


def add_text_overlays(img, text_overlays):
    """Add text overlays to image with alignment support and percentage-based sizing"""
    draw = ImageDraw.Draw(img)

    for overlay in text_overlays:
        text = overlay.get('text', '')
        if not text:
            continue

        x = overlay.get('x', 0)
        y = overlay.get('y', 0)

        size = overlay_font_size(img, overlay)

        alignment = overlay.get('alignment', 'center')
        color = overlay.get('color', '#FFFFFF')
        text_effect = overlay.get('text_effect', 'none')
        effect_color = overlay.get('effect_color', '#000000')
        effect_strength = overlay.get('effect_strength', 3)
        font_family = overlay.get('font_family')
        text_opacity = overlay.get('text_opacity', 100)

        font = load_font(size, font_family)

        # Calculate text dimensions for alignment
        bbox = draw.textbbox((0, 0), text, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]

        x = parse_position(x, img.width, default=img.width // 2)
        y = parse_position(y, img.height, default=img.height // 2)

        # Apply alignment to x position
        if alignment == 'center':
            positioned_x = x - (text_width // 2)
        elif alignment == 'right':
            positioned_x = x - text_width
        else:  # left
            positioned_x = x

        positioned_y = y

        # Ensure text doesn't go off the edges
        positioned_x = max(0, min(positioned_x, img.width - text_width))
        positioned_y = max(0, min(positioned_y, img.height - text_height))

        if text_opacity < 100:
            # Draw on a temporary layer and apply opacity
            text_layer = Image.new('RGBA', img.size, (0, 0, 0, 0))
            text_draw = ImageDraw.Draw(text_layer)
            _draw_text_with_effects(text_draw, positioned_x, positioned_y, text, font,
                                    color, text_effect, effect_color, effect_strength)
            alpha = text_layer.split()[-1]
            alpha = alpha.point(lambda p: int(p * (text_opacity / 100.0)))
            text_layer.putalpha(alpha)
            img = Image.alpha_composite(img, text_layer)
            draw = ImageDraw.Draw(img)
        else:
            _draw_text_with_effects(draw, positioned_x, positioned_y, text, font,
                                    color, text_effect, effect_color, effect_strength)

    return img


def _overlay_target(img, overlay, orig_w, orig_h):
    """The (width, height) an image overlay is resized to, or None to leave it
    as it is (px integers or "%" strings; a missing side keeps the shape)."""
    if 'width' not in overlay and 'height' not in overlay:
        return None
    raw_w = overlay.get('width')
    raw_h = overlay.get('height')
    w = parse_position(raw_w, img.width, default=None) if raw_w is not None else None
    h = parse_position(raw_h, img.height, default=None) if raw_h is not None else None
    if w and not h:
        h = int(orig_h * (w / orig_w))
    elif h and not w:
        w = int(orig_w * (h / orig_h))
    elif not w and not h:
        w, h = orig_w, orig_h
    return w, h


# What an image overlay costs, in seconds, measured the same way: each pixel of
# the file is decoded and converted (WEBP is far slower), a resize reads every
# source pixel, makes an in-between picture as wide as the result and as tall
# as the source, then the result, which is faded and pasted.
_PER_OVERLAY = 1e-3
_PER_DECODED_PIXEL = 8e-9
_PER_WEBP_PIXEL = 40e-9
# Only for a picture whose colour profile is not sRGB: as_srgb converts it.
_PER_PROFILE_PIXEL = 13e-9
_PER_CMYK_PROFILE_PIXEL = 33e-9
_PER_RESIZE_SOURCE_PIXEL = 3e-9
_PER_RESIZE_WIDENED_PIXEL = 5e-9
_PER_RESIZE_RESULT_PIXEL = 10e-9
_PER_PASTED_PIXEL = 2e-9


def _image_seconds(img, overlay, path):
    """One image overlay, judged from its file's header. A file that can't be
    read costs nothing here; add_image_overlays names it."""
    try:
        with Image.open(path, formats=PHOTO_FORMATS) as overlay_img:
            source_w, source_h = upright_size(overlay_img, decode=False)
            per_pixel = _PER_WEBP_PIXEL if overlay_img.format == 'WEBP' else _PER_DECODED_PIXEL
            profile = overlay_img.info.get('icc_profile')
            if profile and not says_srgb(profile):
                per_pixel += _PER_CMYK_PROFILE_PIXEL if overlay_img.mode == 'CMYK' else _PER_PROFILE_PIXEL
    except Exception:
        return 0
    seconds = _PER_OVERLAY + per_pixel * source_w * source_h
    try:
        target = _overlay_target(img, overlay, source_w, source_h)
    except Exception:  # skipped with a warning, after the decode
        return seconds
    w, h = target or (source_w, source_h)
    if w <= 0 or h <= 0 or w * h > MAX_PHOTO_PIXELS:  # skipped, with a warning
        return seconds
    if target and target != (source_w, source_h):
        seconds += (_PER_RESIZE_SOURCE_PIXEL * source_w * source_h
                    + _PER_RESIZE_WIDENED_PIXEL * w * source_h
                    + _PER_RESIZE_RESULT_PIXEL * w * h)
    return seconds + _PER_PASTED_PIXEL * w * h


def images_too_slow(img, image_overlays, upload_folder, limit):
    """Whether drawing these image overlays on img would take more than limit
    seconds."""
    seconds = 0
    for overlay in image_overlays:
        name = os.path.basename(str(overlay.get('filename', '')))
        path = os.path.join(upload_folder, name)
        if not name or not os.path.isfile(path):
            continue
        seconds += _image_seconds(img, overlay, path)
        if seconds > limit:
            return True
    return False


def add_image_overlays(img, image_overlays, upload_folder, warnings=None):
    """Add image overlays to main image. Problems are appended to warnings
    (when given) so the UI can say which overlay was skipped and why."""
    warnings = [] if warnings is None else warnings
    for overlay in image_overlays:
        name = os.path.basename(str(overlay.get('filename', '')))
        overlay_path = os.path.join(upload_folder, name)
        if not name or not os.path.isfile(overlay_path):
            warnings.append(f"Image overlay {name or '(none)'} was skipped: the file is not uploaded.")
            continue
            
        try:
            with Image.open(overlay_path, formats=PHOTO_FORMATS) as overlay_img:
                overlay_img = as_srgb(overlay_img)

                # Resize overlay if specified
                target = _overlay_target(img, overlay, overlay_img.width, overlay_img.height)
                if target:
                    w, h = target

                    # Before the resize: its memory grows with the area.
                    if w * h > MAX_PHOTO_PIXELS:
                        warnings.append(f"Image overlay {name} was skipped: at that width and "
                                        f"height it would pass {MAX_PHOTO_PIXELS // 1_000_000} "
                                        "megapixels. Use a smaller value.")
                        continue
                    overlay_img = overlay_img.resize((w, h), Image.Resampling.LANCZOS)
                
                # Apply opacity
                if 'opacity' in overlay and overlay['opacity'] != 100:
                    alpha = overlay_img.split()[-1]
                    alpha = alpha.point(lambda p: int(p * (overlay['opacity'] / 100.0)))
                    overlay_img.putalpha(alpha)
                
                x = parse_position(overlay.get('x', 0), img.width)
                y = parse_position(overlay.get('y', 0), img.height)
                img.paste(overlay_img, (x, y), overlay_img)

        except Exception as e:
            logger.warning("Error adding overlay: %s", e)
            warnings.append(f"Image overlay {name} was skipped: it could not be drawn. "
                            "Check its width and height, or upload it again.")
            continue
    
    return img


def add_background(img, background_config):
    """Add background to image"""
    bg_type = background_config.get('type', 'color')
    
    if bg_type == 'color':
        color = background_config.get('color', '#FFFFFF')
        rgb_color = hex_to_rgb(color)
        
        # Create background with same size as image
        background = Image.new('RGB', img.size, rgb_color)
        
        # If original image has transparency, paste it onto the background
        if img.mode == 'RGBA':
            background.paste(img, (0, 0), img)
            return background.convert('RGBA')
        else:
            # For non-transparent images, just return the original with background color applied
            background.paste(img, (0, 0))
            return background
            
    elif bg_type == 'gradient':
        start_color = background_config.get('start_color', '#FFFFFF')
        end_color = background_config.get('end_color', '#000000')
        direction = background_config.get('direction', 'vertical')

        start_rgb = hex_to_rgb(start_color)
        end_rgb = hex_to_rgb(end_color)
        
        # Built from Pillow's 256-step linear gradient: one resize, not a
        # putpixel per pixel.
        width, height = img.size
        vertical = Image.linear_gradient('L').resize((width, height))
        horizontal = Image.linear_gradient('L').rotate(90).resize((width, height))
        if direction == 'horizontal':
            mask = horizontal
        elif direction == 'diagonal':
            mask = ImageChops.add(horizontal, vertical, scale=2)
        else:
            mask = vertical
        background = Image.composite(Image.new('RGB', (width, height), end_rgb),
                                     Image.new('RGB', (width, height), start_rgb), mask)

        # Paste image onto gradient background
        if img.mode == 'RGBA':
            background.paste(img, (0, 0), img)
            return background.convert('RGBA')
        else:
            background.paste(img, (0, 0))
            return background
            
    elif bg_type == 'pattern':
        pattern_type = background_config.get('pattern', 'dots')
        color1 = background_config.get('color1', '#FFFFFF')
        color2 = background_config.get('color2', '#E0E0E0')

        rgb1 = hex_to_rgb(color1)
        rgb2 = hex_to_rgb(color2)
        
        width, height = img.size
        background = Image.new('RGB', (width, height), rgb1)
        draw = ImageDraw.Draw(background)
        
        if pattern_type == 'dots':
            # Dot pattern
            dot_size = 20
            spacing = 40
            for x in range(0, width, spacing):
                for y in range(0, height, spacing):
                    draw.ellipse([x, y, x + dot_size, y + dot_size], fill=rgb2)
        elif pattern_type == 'stripes':
            # Stripe pattern
            stripe_width = 30
            for x in range(0, width, stripe_width * 2):
                draw.rectangle([x, 0, x + stripe_width, height], fill=rgb2)
        elif pattern_type == 'checker':
            # Checkerboard pattern
            square_size = 40
            for x in range(0, width, square_size):
                for y in range(0, height, square_size):
                    if (x // square_size + y // square_size) % 2:
                        draw.rectangle([x, y, x + square_size, y + square_size], fill=rgb2)
        elif pattern_type == 'starburst':
            center_spacing = 120  # Distance between starburst centers
            ray_count = 8  # Number of rays per starburst
            ray_length = 40
            
            # Create starbursts across the image
            for center_x in range(center_spacing // 2, width, center_spacing):
                for center_y in range(center_spacing // 2, height, center_spacing):
                    # Draw rays emanating from center point
                    for i in range(ray_count):
                        angle = (2 * math.pi * i) / ray_count
                        # Calculate end point of ray
                        end_x = center_x + ray_length * math.cos(angle)
                        end_y = center_y + ray_length * math.sin(angle)
                        
                        # Draw ray as a line with thickness
                        draw.line([center_x, center_y, end_x, end_y], fill=rgb2, width=2)
                        
                        # Draw shorter rays between main rays for fuller starburst
                        mid_angle = angle + (math.pi / ray_count)
                        mid_end_x = center_x + (ray_length * 0.6) * math.cos(mid_angle)
                        mid_end_y = center_y + (ray_length * 0.6) * math.sin(mid_angle)
                        draw.line([center_x, center_y, mid_end_x, mid_end_y], fill=rgb2, width=1)
                    
                    # Draw center circle
                    circle_size = 4
                    draw.ellipse([
                        center_x - circle_size, center_y - circle_size,
                        center_x + circle_size, center_y + circle_size
                    ], fill=rgb2)
        elif pattern_type == 'sunburst':
            center_x = width // 2
            center_y = height // 2
            
            # Calculate optimal ray count based on image size
            # Larger images can support more rays while maintaining good proportions
            min_dimension = min(width, height)
            if min_dimension < 400:
                ray_count = 12
            elif min_dimension < 800:
                ray_count = 16
            else:
                ray_count = 20
            
            # Calculate ray length to extend beyond image edges
            max_distance = max(
                math.sqrt(center_x**2 + center_y**2),  # top-left corner
                math.sqrt((width - center_x)**2 + center_y**2),  # top-right corner
                math.sqrt(center_x**2 + (height - center_y)**2),  # bottom-left corner
                math.sqrt((width - center_x)**2 + (height - center_y)**2)  # bottom-right corner
            )
            ray_length = int(max_distance * 1.2)  # Extend well beyond edges
            
            # Draw alternating color wedges (not individual rays)
            angle_per_ray = (2 * math.pi) / ray_count
            
            for i in range(ray_count):
                start_angle = i * angle_per_ray
                end_angle = (i + 1) * angle_per_ray
                
                # Only fill every other wedge to create alternating pattern
                if i % 2 == 0:
                    # Create wedge points
                    points = [
                        (center_x, center_y),  # center point
                    ]
                    
                    # Add arc points for smooth wedge edge
                    arc_steps = 10  # More steps = smoother curve
                    for step in range(arc_steps + 1):
                        angle = start_angle + (end_angle - start_angle) * (step / arc_steps)
                        arc_x = center_x + ray_length * math.cos(angle)
                        arc_y = center_y + ray_length * math.sin(angle)
                        points.append((arc_x, arc_y))
                    
                    # Draw the wedge
                    draw.polygon(points, fill=rgb2)
            
            # Optional: Draw center circle (commented out for cleaner look)
            # center_size = min(width, height) // 20
            # draw.ellipse([
            #     center_x - center_size, center_y - center_size,
            #     center_x + center_size, center_y + center_size
            # ], fill=rgb2)
        
        # Paste image onto pattern background
        if img.mode == 'RGBA':
            background.paste(img, (0, 0), img)
            return background.convert('RGBA')
        else:
            background.paste(img, (0, 0))
            return background
    
    return img


# The watermark's text height is a share of the image width, like a text
# overlay's size_percent, so one setting looks the same on a phone canvas and
# on a 6K display; its margin is a share of the shorter side.
WATERMARK_PERCENT_DEFAULT = 2
WATERMARK_PERCENT_RANGE = (0.5, 25)
WATERMARK_MARGIN_SHARE = 0.025


def watermark_font_size(img, watermark_config):
    """The watermark's font size in pixels for this image. size_percent (of
    the width) is the setting; a bare pixel size is kept for older callers,
    held to the same largest share."""
    if 'size_percent' not in watermark_config and 'size' in watermark_config:
        size = watermark_config['size']
        if isinstance(size, (int, float)) and not isinstance(size, bool) and size == size:
            largest = max(1, round(img.width * WATERMARK_PERCENT_RANGE[1] / 100))
            return int(max(1, min(size, largest)))
    percent = watermark_config.get('size_percent')
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) \
            or percent != percent or percent <= 0:
        percent = WATERMARK_PERCENT_DEFAULT
    low, high = WATERMARK_PERCENT_RANGE
    percent = min(max(percent, low), high)
    return max(1, round(img.width * percent / 100))


def add_watermark(img, watermark_config):
    """Add watermark to image"""
    if watermark_config and watermark_config.get('type') == 'text':
        text = watermark_config.get('text', '').strip()
        if not text:  # Skip if no text provided
            return img
            
        position = watermark_config.get('position', 'bottom-right')
        size = watermark_font_size(img, watermark_config)
        color = watermark_config.get('color', '#FFFFFF')
        opacity = watermark_config.get('opacity', 50)
        
        # Create watermark layer
        watermark_layer = Image.new('RGBA', img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(watermark_layer)
        
        font = load_font(size)
        
        # Get text dimensions
        bbox = draw.textbbox((0, 0), text, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        
        # Calculate position
        margin = max(1, round(min(img.width, img.height) * WATERMARK_MARGIN_SHARE))
        if position == 'top-left':
            x, y = margin, margin
        elif position == 'top-right':
            x, y = img.width - text_width - margin, margin
        elif position == 'bottom-left':
            x, y = margin, img.height - text_height - margin
        elif position == 'bottom-right':
            x, y = img.width - text_width - margin, img.height - text_height - margin
        elif position == 'center':
            x = (img.width - text_width) // 2
            y = (img.height - text_height) // 2
        else:
            x, y = margin, img.height - text_height - margin
        
        # Draw text with opacity. The ink starts bbox[0:2] in from where the
        # text is drawn (much of a line's height at large sizes), so take
        # that off to keep the margin true.
        color_with_alpha = color + format(int(255 * opacity / 100), '02X')
        draw.text((x - bbox[0], y - bbox[1]), text, fill=color_with_alpha, font=font)
        
        # Composite watermark
        img = Image.alpha_composite(img, watermark_layer)
    
    return img