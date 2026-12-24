"""Atomic groups of target faces with independent splitting settings."""

from collections import defaultdict
from dataclasses import replace

from UI.model.cone_line_projection import CONE_VECTOR_SPLIT
from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_CLOSEST_SPLIT
from UI.model.spline_iso_vector import (
    CONIC_SPLINE_CHARTS, CONIC_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_CHARTS, CURVES_SPLINE_OPENINGS_SPLIT,
    RATIONAL_SPLINE_SPLIT, SPLINE_ISO_SPLIT, WEIGHTED_SPLINE_SPLIT,
)
from UI.model.split_face_round_curves import (
    CENTRAL_CONIC_SPHERE_SPLIT, CLOSEST_ROUND_CURVES_SPLIT, EQUATORIAL_SPLINE_SPLIT, MERIDIAN_SPLINE_SPLIT,
)

from UI.model.round_surface_support import ANALYTIC_CLOSEST
from UI.model.split_face_spherical_conic_trim import TRIMMED_CONIC_SPHERE_SPLIT
from UI.model.split_face_complete_surface import COMPLETE_SURFACE_SPLIT
from UI.model.split_face import apply_face_patches, prepare_face_patches, split_face_tools
from UI.model.split_face_projected_edges import (
    CLIP_AXIAL_SPLIT, CLIP_PLANAR_SPLIT, EXACT_SPLIT_PROJECTION, EXTENDED_ROUND_SPLIT, PLANAR_NATIVE_CONIC_SPLIT,
)


SPLIT_FACE_GROUPS = 'split_face_groups'
SPLIT_FACE_GROUPS_VERSION = 284
MAX_GROUPS = 12
MAX_GROUP_FACES = 32
MAX_GROUP_TOOLS = 64
_FLAGS = (ANALYTIC_CLOSEST, EXACT_SPLIT_PROJECTION, EXTENDED_ROUND_SPLIT, CLIP_PLANAR_SPLIT, CLIP_AXIAL_SPLIT,
          'split_reverse_vector', CONE_VECTOR_SPLIT,CLOSEST_ROUND_CURVES_SPLIT,GENERATED_VECTOR_SPLIT,GENERATED_CLOSEST_SPLIT,SPLINE_ISO_SPLIT, MERIDIAN_SPLINE_SPLIT, EQUATORIAL_SPLINE_SPLIT, RATIONAL_SPLINE_SPLIT, WEIGHTED_SPLINE_SPLIT, CENTRAL_CONIC_SPHERE_SPLIT,
          TRIMMED_CONIC_SPHERE_SPLIT, PLANAR_NATIVE_CONIC_SPLIT, COMPLETE_SURFACE_SPLIT)
_FIELDS = frozenset(('faces', 'tools', 'split_projection', 'split_axis', CONIC_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_SPLIT, *_FLAGS))


def _validate_groups(rows, *, minimum=2):
    if not isinstance(rows, (tuple, list)) or not minimum <= len(rows) <= MAX_GROUPS:
        raise ValueError(f'Choose {minimum}–{MAX_GROUPS} reviewed Split Face groups.')
    faces = tools = 0
    for row in rows:
        if (not isinstance(row, dict) or set(row) - _FIELDS or not {'faces', 'tools'} <= set(row)
                or not isinstance(row['faces'], list) or not row['faces'] or any(
                    not isinstance(target, dict) or target.get('kind') != 'face' for target in row['faces'])
                or any(row[key] is not True for key in _FLAGS if key in row)
                or CONIC_SPLINE_SPLIT in row and row[CONIC_SPLINE_SPLIT] not in CONIC_SPLINE_CHARTS
                or CURVES_SPLINE_OPENINGS_SPLIT in row and row[CURVES_SPLINE_OPENINGS_SPLIT] not in CURVES_SPLINE_OPENINGS_CHARTS):
            raise ValueError('Invalid reviewed Split Face group settings.')
        faces += len(row['faces'])
        tools += len(split_face_tools(row))
    if faces > MAX_GROUP_FACES or tools > MAX_GROUP_TOOLS:
        raise ValueError(f'Review at most {MAX_GROUP_FACES} target faces and {MAX_GROUP_TOOLS} tools across all groups.')
    return rows


def group_dependencies(args):
    """List dependencies without materializing geometry, including named directions."""
    rows = args.get(SPLIT_FACE_GROUPS, [])
    if not isinstance(rows, (tuple, list)):
        return ()
    ids = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        tools = row.get('tools', ())
        if isinstance(tools, (tuple, list)):
            ids.update(tool['feature_id'] for tool in tools
                       if isinstance(tool, dict) and isinstance(tool.get('feature_id'), str))
        if isinstance(axis := row.get('split_axis'), dict) and isinstance(axis.get('feature_id'), str):
            ids.add(axis['feature_id'])
    return tuple(sorted(ids))


def group_options(row):
    return {'projection': row.get('split_projection', 'sketch_normal'), 'axis_selection': row.get('split_axis'),
            'analytic_closest': row.get(ANALYTIC_CLOSEST, False),
            'exact_projected': row.get(EXACT_SPLIT_PROJECTION, False),
            'extended_projected': row.get(EXTENDED_ROUND_SPLIT, False),
            'reverse_vector': row.get('split_reverse_vector', False), 'clip_planar': row.get(CLIP_PLANAR_SPLIT, False),
            'clip_axial': row.get(CLIP_AXIAL_SPLIT, False), 'cone_lines':row.get(CONE_VECTOR_SPLIT,False),
            'closest_round_curves':row.get(CLOSEST_ROUND_CURVES_SPLIT,False),
            'generated_vector':row.get(GENERATED_VECTOR_SPLIT,False),
            'generated_closest':row.get(GENERATED_CLOSEST_SPLIT,False),
            'spline_iso_vector':row.get(SPLINE_ISO_SPLIT,False),
            'meridian_splines': row.get(MERIDIAN_SPLINE_SPLIT, False),
            'equatorial_splines': row.get(EQUATORIAL_SPLINE_SPLIT, False),
            'central_conic_sphere': row.get(CENTRAL_CONIC_SPHERE_SPLIT, False),
            'trimmed_conic_sphere': row.get(TRIMMED_CONIC_SPHERE_SPLIT, False),
            'native_planar_conics': row.get(PLANAR_NATIVE_CONIC_SPLIT, False),
            'complete_surface_sections': row.get(COMPLETE_SURFACE_SPLIT, False),
            'rational_spline_vector': row.get(RATIONAL_SPLINE_SPLIT, False),
            'weighted_spline_vector': row.get(WEIGHTED_SPLINE_SPLIT, False),
            'conic_spline_chart': row.get(CONIC_SPLINE_SPLIT),
            'opened_spline_chart': row.get(CURVES_SPLINE_OPENINGS_SPLIT)}


def review_split_face_groups(source, source_id, names, rows, results, *, draft=False, number=None, include_patches=False, section_reviews=None):
    rows = _validate_groups(rows, minimum=1 if draft else 2)
    patches, seams, pending_reviews = defaultdict(dict), [], []
    for group_number, row in enumerate(rows, 1):
        options = group_options(row)
        if (options['extended_projected'] or options['clip_planar']) and not options['exact_projected']:
            raise ValueError(f'Split group {group_number}: extended and clipped projections need exact edges.')
        try:
            group_reviews = [] if section_reviews is not None else None
            result, group_seams = prepare_face_patches(source, row['faces'], row['tools'], source_id=source_id,
                                                        names=names, results=results, number=number,
                                                        section_reviews=group_reviews, **options)
            if group_reviews:
                pending_reviews.extend(replace(review, group_index=group_number-1) for review in group_reviews)
        except ValueError as exc:
            raise ValueError(f'Split group {group_number}: {exc}') from exc
        for owner, additions in result.items():
            if patches[owner].keys() & additions.keys():
                raise ValueError('A target face may belong to only one split group.')
            patches[owner].update(additions)
        seams.extend(group_seams)
    reviewed = apply_face_patches(source, patches), tuple(seams)
    if section_reviews is not None:
        section_reviews.extend(pending_reviews)
    return (*reviewed,patches) if include_patches else reviewed
