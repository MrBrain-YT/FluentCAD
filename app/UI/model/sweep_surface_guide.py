"""Named independent guide support for certified solid Sweeps."""
from dataclasses import dataclass

from UI.model.sketch_projection_support import (
    projection_support_faces, resolve_surface_support_reference,
    surface_support_reference, valid_surface_support_reference,
)

INDEPENDENT_GUIDE_ARCHIVE = 381
INDEPENDENT_GUIDE_KIND = 'surface'
MAX_GUIDE_CHOICES = 256


@dataclass(frozen=True)
class SurfaceGuideChoice:
    feature_id: str
    row: int
    name: str
    face_number: int
    reference: dict
    face: object


def is_independent_guide(selection):
    return isinstance(selection, dict) and selection.get('kind') == INDEPENDENT_GUIDE_KIND


def independent_guide_reference(selection):
    if (not is_independent_guide(selection) or set(selection) != {'kind', 'reference'}
            or not valid_surface_support_reference(selection['reference'])):
        raise ValueError('Choose one stable native independent surface face for Sweep.')
    return selection['reference']


def validate_independent_guide(args):
    from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE

    selection = args.get('guide_surface')
    if not is_independent_guide(selection):
        return None
    ref = independent_guide_reference(selection)
    if args.get(CERTIFIED_GUIDE_SURFACE) is not True:
        raise ValueError('An independent Sweep surface requires exact guide verification.')
    return ref


def resolve_independent_guide(selection, source):
    reference = independent_guide_reference(selection)
    face, _ = resolve_surface_support_reference(reference, source)
    return face


def independent_guide_dependencies(args):
    selection = args.get('guide_surface')
    if is_independent_guide(selection):
        return {independent_guide_reference(selection)['feature_id']}
    return set()


def independent_guide_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    return any([validate_independent_guide(args) is not None
                for args in _feature_records(manifest, 'sweep')])


def guide_choices(source, hidden_ids=(), saved_selection=None):
    """List actual earlier native faces with stable source/member identity."""
    saved = independent_guide_reference(saved_selection) if is_independent_guide(saved_selection) else None
    choices = []
    hidden = set(hidden_ids)
    for row, identity, name, result in source.surface_body_steps():
        if identity in hidden and (saved is None or saved['feature_id'] != identity):
            continue
        for index, face in enumerate(projection_support_faces(result)):
            reference = surface_support_reference(identity, result, index)
            if identity in hidden and reference != saved:
                continue
            if len(choices) >= MAX_GUIDE_CHOICES:
                raise ValueError('Limit the independent guide selection to 256 visible surface faces.')
            choices.append(SurfaceGuideChoice(identity, row, name, index + 1,
                                             {'kind': INDEPENDENT_GUIDE_KIND, 'reference': reference}, face))
    return tuple(choices)
