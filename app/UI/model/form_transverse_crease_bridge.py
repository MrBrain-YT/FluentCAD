"""Model bridge preserving the exact C0 multiplicity of transverse donor creases."""
import math

from UI.model.form_plane import (
    FORM_EXTENSION_FIELDS, FormChart, _build_native_form_face, form_crease_specs,
)
from UI.model.form_warped_bridge import _certify_combined_projection, _warped_bridge_net


TRANSVERSE_DONOR_CREASE = 'transverse_donor_crease'
TRANSVERSE_DONOR_CREASE_ARCHIVE = 861
MIXED_DONOR_CREASE = 'mixed_donor_crease'
MIXED_DONOR_CREASE_ARCHIVE = 862


def _review_transverse_creases(start, end, axis, *, mixed):
    if any(FORM_EXTENSION_FIELDS & args.keys() for args in (start, end)):
        raise ValueError('A transverse crease bridge needs two unextended Form Planes.')
    transverse = 'v' if axis == 'u' else 'u'
    creases = {'u': set(), 'v': set()}
    for source in (start, end):
        for spec in form_crease_specs(source):
            direction = spec.get('axis', 'u') if isinstance(spec, dict) else None
            if (direction not in ('u', 'v') or not (mixed or direction == transverse)
                    or type(spec.get('at')) not in (int, float) or not math.isfinite(spec['at'])):
                raise ValueError('Use only verified transverse crease stations for this bridge.')
            creases[direction].add(float(spec['at']))
    if mixed and not all(creases.values()):
        raise ValueError('A mixed crease bridge needs original folds in both U and V.')
    if not creases[transverse]:
        raise ValueError('Choose an original transverse crease on one or both Form Planes.')
    return tuple(sorted(creases[transverse]))


def transverse_creased_bridge_chart(start, end, *, axis='u', curvature=False, mixed=False):
    """Match longitudinal jets in a common basis without smoothing donor hinges.

    Unlike a newly edited Form Plane, this derived chart already contains its
    authored crease geometry in the jets. Raising the knot multiplicity must
    not superpose an additional hinge or change a donor's control recipe.
    """
    if axis not in ('u', 'v') or type(curvature) is not bool or type(mixed) is not bool:
        raise ValueError('Choose the +U or +V bridge direction.')
    stations = _review_transverse_creases(start, end, axis, mixed=mixed)
    first, last, rows, ku, kv, origin, span, _, global_span = _warped_bridge_net(
        start, end, axis, curvature, retain_multiplicity=True)
    transverse = kv if axis == 'u' else ku
    if any(transverse.count(at) != 3 for at in stations):
        raise ValueError('The exact bridge lost an original transverse crease knot.')
    # Along the bridge, the interior uses only its own smooth Hermite
    # spans. A donor longitudinal crease changes the endpoint jets, but
    # copying its parameter into this new gap would invent a physical fold.
    chart = FormChart((), (), ku, kv, rows, None)
    _certify_combined_projection((first, chart, last), (start, {'origin': origin, 'span': span}, end), global_span)
    return chart


def build_transverse_creased_bridge_face(start, end, plane=None, *, axis='u', curvature=False, mixed=False):
    chart = transverse_creased_bridge_chart(start, end, axis=axis, curvature=curvature, mixed=mixed)
    return _build_native_form_face(chart, plane)
