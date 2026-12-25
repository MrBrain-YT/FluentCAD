"""Exact texture alignment preserves the existing repeat size when requested."""

from UI.model.planar_appearance_pattern import validate_planar_pattern
from UI.model.procedural_texture_placement import fit_pattern_repeat
from UI.model.texture_placement import center_placement


def reposition_pattern_origin(frame, recipe, anchor):
    recipe = validate_planar_pattern(recipe)
    if recipe['kind'] == 'image' or recipe.get('mapping') != getattr(frame, 'mapping', None):
        raise ValueError('The pattern no longer matches the native texture chart.')
    if 'repeat_count' in recipe or 'repeat_count_v' in recipe:
        raise ValueError('Turn off fitted repeats before using on-face pattern placement.')
    result = center_placement(anchor)
    return validate_planar_pattern({**recipe, 'offset_x_mm': result.x_mm, 'offset_y_mm': result.y_mm})


def align_pattern_without_rescale(frame, recipe, first, second):
    original = validate_planar_pattern(recipe)
    fitted = fit_pattern_repeat(frame, original, first, second)
    return validate_planar_pattern({**fitted, 'pitch_mm': original['pitch_mm']})
