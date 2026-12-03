"""Construct a solid through an ordered set of sketch profiles."""
import build123d as cad

from UI.model.solid_operations import combine_solid


def _loft_solid(profiles, guides, ends):
    from UI.model.guided_loft import guided_loft
    if ends:
        from UI.model.loft_end_conditions import constrained_loft
        from UI.model.loft_patch_continuity import PATCH_SUPPORTS
        try:
            return constrained_loft(profiles, ends, guides)
        except ValueError:
            if len(guides) < 2 or any(face.geom_type not in PATCH_SUPPORTS for _, face in ends.values()):
                raise
            return guided_loft(profiles, guides, ends)
    if guides:
        return guided_loft(profiles, guides)
    return cad.loft(profiles)


def _centerline_builder(segments, profiles):
    start, end = segments[0].position_at(0), segments[-1].position_at(1)
    if (start - profiles[0].center()).length > (end - profiles[0].center()).length:
        segments = [edge.reversed() for edge in reversed(segments)]
    path = cad.Wire(segments)
    if any(abs((path.position_at(position) - profile.center()).dot(profile.normal_at())) > 1e-6
           for position, profile in ((0, profiles[0]), (1, profiles[-1]))):
        raise ValueError('The centerline must start on the first section plane and end on the last one.')

    def build(sections, _guides, ends):
        if ends:
            from UI.model.loft_centerline import centerline_with_ends
            return centerline_with_ends(sections, path, ends)
        return cad.Solid.sweep_multi([section.outer_wire() for section in sections], path, make_solid=True)

    return build


def build_sketch_loft(profiles, base=None, *, guides=(), ends=None, rim_ends=None, hole_matches=None,
                      centerline=(), operation='new_body'):
    rim_ends = rim_ends or {}
    hole_matches = hole_matches or {}
    try:
        build = _centerline_builder(centerline, profiles) if centerline else _loft_solid
        if hole_matches or ((guides or ends or rim_ends or centerline) and any(profile.inner_wires() for profile in profiles)):
            from UI.model.loft_holes import loft_with_holes
            solid = loft_with_holes(profiles, guides, ends, rim_ends, hole_matches, build)
        else:
            conditions = dict(ends or {})
            for side, per_rim in rim_ends.items():
                if per_rim.keys() - {0}:
                    raise ValueError('The selected Loft contour is missing.')
                if per_rim:
                    conditions[side] = per_rim[0]
            solid = build(profiles, guides, conditions)
    except (ValueError, RuntimeError) as exc:
        raise ValueError(f'Could not loft the selected sections in this order. {exc}') from exc
    if len(solid.solids()) != 1 or not solid.is_valid or solid.volume <= 1e-9:
        raise ValueError('Loft did not produce one valid solid. Check the section order.')
    return combine_solid(solid, operation, base)
