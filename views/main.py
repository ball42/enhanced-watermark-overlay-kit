from flask import Blueprint, render_template

from config import (BRANDER_VARIABLES, CANVAS_DEVICES, SAMPLE_DEVICES, TEMPLATE_CANVASES,
                    WALLPAPER_PRESET_GROUPS)
from utils import color_vision
from wallrender.devices import device_profiles
from wallrender.sets import CANVASES as SET_CANVASES, MAX_CANVASES

main_bp = Blueprint('main', __name__)

@main_bp.route('/')
def index():
    """Main page with image editor interface"""
    return render_template('index.html', wallpaper_preset_groups=WALLPAPER_PRESET_GROUPS)


@main_bp.route('/template')
def template_editor():
    """Template mode: design a Brander wallpaper template"""
    return render_template('template.html', variables=BRANDER_VARIABLES,
                           canvases=TEMPLATE_CANVASES, canvas_devices=CANVAS_DEVICES,
                           # A new template starts on the first canvas.
                           default_devices=CANVAS_DEVICES[next(iter(TEMPLATE_CANVASES))],
                           sample_devices=SAMPLE_DEVICES, device_profiles=device_profiles(),
                           color_blind_kinds=color_vision.KINDS,
                           # The canvases a set may add, by id: label, width, height.
                           set_canvases={'canvases': [{'id': cid, 'label': label, 'width': w, 'height': h}
                                                      for cid, (label, w, h) in SET_CANVASES.items()],
                                         'max': MAX_CANVASES})
