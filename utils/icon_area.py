"""Where iOS puts the app icons on a home screen, and the layers they may cover.

Nobody knows which icons a device has, or where, so this is a note beside the
device warnings and never one of them: wallrender, and so JAWA, knows nothing
of it. No Flask here.
"""

from wallrender.devices import device_profiles, orientations, visible_region, zones_on_canvas

EPS = 1e-6


def icon_area(profile, orientation, canvas):
    """The part of the canvas between the status bar and the dock, as
    buildMock() in static/js/template.js fills it with icons."""
    x0, _, x1, _ = visible_region(canvas, dict(orientations(profile))[orientation])
    zones = [box for _, box in zones_on_canvas(profile, orientation, "home", canvas)]
    middle = (min(box[1] for box in zones) + max(box[3] for box in zones)) / 2
    return (x0, max(box[3] for box in zones if box[3] < middle),
            x1, min(box[1] for box in zones if box[1] > middle))


def icon_notes(template, canvas, device_ids):
    """One sentence for each layer that app icons may cover, naming the devices
    when it is not all of them."""
    profiles = {p["id"]: p for p in device_profiles()}
    areas = []
    for device_id in dict.fromkeys(device_ids):
        profile = profiles.get(device_id)
        for turn, _ in orientations(profile) if profile else ():
            where = profile["name"] + (f" ({turn})" if profile["rotates"] else "")
            areas.append((where, icon_area(profile, turn, canvas)))
    notes = []
    for i, layer in enumerate(template.get("layers", [])):
        b = layer["box"]
        under = [where for where, (x0, y0, x1, y1) in areas
                 if b["x"] < x1 - EPS and b["x"] + b["w"] > x0 + EPS
                 and b["y"] < y1 - EPS and b["y"] + b["h"] > y0 + EPS]
        if under:
            named = "every selected device" if len(under) == len(areas) else ", ".join(under)
            notes.append(f"layer {i}: may sit under app icons on {named}")
    return notes
