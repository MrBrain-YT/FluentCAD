"""Express the same world-registered texture in another native planar chart."""

import math

import numpy as np

from UI.model.planar_appearance_pattern import PlanarPatternFrame, validate_planar_pattern


def aligned_coplanar_texture(source, target, recipe):
    """Preserve world origin, handedness, pitch/width and direction on a common plane."""
    if not isinstance(source, PlanarPatternFrame) or not isinstance(target, PlanarPatternFrame):
        raise ValueError('Aligned texture copying requires two flat faces on the same plane.')
    recipe = validate_planar_pattern(recipe)
    if recipe.get('mapping') is not None:
        raise ValueError('Only a planar texture can keep its world alignment on another face.')
    source_basis = np.array([source.across, source.along])
    target_basis = np.array([target.across, target.along])
    delta = np.subtract(source.origin, target.origin, dtype=np.float64)
    if not all(np.isfinite(array).all() for array in (source_basis, target_basis, delta)):
        raise ValueError('The texture chart is not finite.')
    if any(not np.allclose(basis @ basis.T, np.eye(2), rtol=0., atol=1.e-9)
           for basis in (source_basis, target_basis)):
        raise ValueError('The texture chart axes are not orthonormal.')
    n_source, n_target = (np.cross(*basis) for basis in (source_basis, target_basis))
    if not np.allclose(n_source, n_target, rtol=0., atol=1.e-8) or abs(n_target @ delta) > 2.e-6:
        raise ValueError('Aligned texture copying requires coplanar faces pointing the same way.')
    local_origin = np.array([recipe.get('offset_x_mm', 0.), recipe.get('offset_y_mm', 0.)])
    source_angle = math.radians(recipe['angle_deg'])
    source_direction = np.array([math.cos(source_angle), math.sin(source_angle)])
    offset_x, offset_y = (delta + local_origin @ source_basis) @ target_basis.T
    along_x, along_y = source_direction @ source_basis @ target_basis.T
    return validate_planar_pattern({
        **recipe, 'offset_x_mm': float(offset_x), 'offset_y_mm': float(offset_y),
        'angle_deg': math.degrees(math.atan2(along_y, along_x)),
    })
