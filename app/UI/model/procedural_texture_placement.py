"""Align a procedural repeat to two exact points on a native texture chart."""

import math

from UI.model.planar_appearance_pattern import validate_planar_pattern
from UI.model.texture_placement import center_placement, fit_image_between


def fit_pattern_repeat(frame, recipe, first, second):
    """Place the phase origin at the first point and one repeat at the second."""
    recipe = validate_planar_pattern(recipe)
    if recipe.get('kind') == 'image':
        raise ValueError('Select a procedural texture pattern.')
    if 'repeat_count' in recipe or 'repeat_count_v' in recipe:
        raise ValueError('Turn off fitted repeats before placing the pattern by two points.')
    mapping = getattr(frame, 'mapping', None)
    if recipe.get('mapping') != mapping:
        raise ValueError('The pattern no longer matches the native texture chart.')
    for field, is_closed in (('longitude', getattr(frame, 'full', False)),
                             ('meridian', getattr(frame, 'full_meridian', False))):
        first_angle, second_angle = getattr(first, field), getattr(second, field)
        if is_closed and first_angle is not None and second_angle is not None and abs(first_angle - second_angle) > math.pi:
            raise ValueError('Choose both pattern points on the same side of the texture seam.')
    segment = fit_image_between(frame, first, second)
    origin = center_placement(first)
    return validate_planar_pattern({
        **recipe, 'pitch_mm': segment.width_mm, 'angle_deg': segment.angle_deg,
        'offset_x_mm': origin.x_mm, 'offset_y_mm': origin.y_mm,
    })
