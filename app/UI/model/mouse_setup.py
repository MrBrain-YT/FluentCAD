"""Named mouse navigation conventions, independent of Qt event dispatch."""

import sys


CUSTOM_MOUSE_SETUP = 'Custom'
FUSION_MOUSE_SETUP = 'Fusion'
SOLIDWORKS_MOUSE_SETUP = 'SolidWorks'
TINKERCAD_MOUSE_SETUP = 'Tinkercad'
ALIAS_MOUSE_SETUP = 'Alias'
POWERMILL_MOUSE_SETUP = 'PowerMill'
INVENTOR_MOUSE_SETUP = 'Inventor'
_PORTABLE_SETUPS = (CUSTOM_MOUSE_SETUP, FUSION_MOUSE_SETUP, SOLIDWORKS_MOUSE_SETUP,
                    ALIAS_MOUSE_SETUP, POWERMILL_MOUSE_SETUP, TINKERCAD_MOUSE_SETUP)
_INVENTOR_FUNCTIONS = {2: 'pan', 3: 'zoom', 4: 'orbit'}
_ALIAS_BUTTONS = {'left': 'orbit', 'middle': 'pan', 'right': 'zoom'}
_POWERMILL_AXES = {'left': 'orbit_x', 'middle': 'orbit_y', 'right': 'orbit_z'}


def available_mouse_setups(platform=None):
    platform = sys.platform if platform is None else platform
    return (*_PORTABLE_SETUPS, INVENTOR_MOUSE_SETUP) if platform == 'win32' else _PORTABLE_SETUPS


MOUSE_SETUPS = available_mouse_setups()


def normalized_mouse_setup(value, *, platform=None):
    return value if value in available_mouse_setups(platform) else CUSTOM_MOUSE_SETUP


def drag_mode(setup, button, *, shift, control, alt=False, other, custom_middle_orbits=False,
              function=None, platform=None):
    setup = normalized_mouse_setup(setup, platform=platform)
    if setup == ALIAS_MOUSE_SETUP:
        return _ALIAS_BUTTONS.get(button) if shift and alt and not (control or other) else None
    if setup == INVENTOR_MOUSE_SETUP:
        if button == 'left' and not (shift or control or alt or other):
            return _INVENTOR_FUNCTIONS.get(function)
        return None
    if setup == POWERMILL_MOUSE_SETUP:
        if shift and alt and not (control or other):
            return _POWERMILL_AXES.get(button)
        if button != 'middle' or alt or other or control and not shift:
            return None
        return 'zoom_box' if control else 'pan' if shift else 'orbit'
    if setup == TINKERCAD_MOUSE_SETUP and button == 'right':
        return 'orbit' if not (shift or control or alt or other) else None
    if button != 'middle':
        return None
    if setup == SOLIDWORKS_MOUSE_SETUP:
        if alt or other or shift:
            return None
        return 'pan' if control else 'orbit'
    if setup in (FUSION_MOUSE_SETUP, TINKERCAD_MOUSE_SETUP):
        if alt or other or control and not shift:
            return None
        if control and shift:
            return 'zoom'
        if shift:
            return 'orbit' if setup == FUSION_MOUSE_SETUP else None
        return 'pan'
    if control and shift:
        return 'zoom'
    return 'orbit' if shift != custom_middle_orbits else 'pan'


def middle_drag_mode(setup, *, shift, control, other, custom_middle_orbits, alt=False):
    return drag_mode(setup, 'middle', shift=shift, control=control, alt=alt, other=other,
                     custom_middle_orbits=custom_middle_orbits)


def wheel_zooms(setup, *, shift, control, other, alt=False):
    if setup == SOLIDWORKS_MOUSE_SETUP:
        return shift and not (control or alt or other)
    return setup not in (ALIAS_MOUSE_SETUP, INVENTOR_MOUSE_SETUP)


def shift_middle_can_place_pivot(setup):
    return setup in (CUSTOM_MOUSE_SETUP, FUSION_MOUSE_SETUP)
