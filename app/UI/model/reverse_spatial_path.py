"""Explicit opposite endpoint of a previously verified open native 3D route."""
from UI.model.inline_spatial_path import INLINE_CHAIN_END, INLINE_PATH_END, resolve_inline_path
from UI.model.mixed_spatial_path import MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_END


REVERSE_PATH_END = 'reverse_spatial_path_end'
REVERSE_PATH_ARCHIVE = 689
REVERSE_SINGLE_END = 'reverse_inline_spatial_path_end'
REVERSE_SINGLE_ARCHIVE = 690
FORWARD_MARKERS = (INLINE_CHAIN_END, MIXED_SPATIAL_PATH_END, SPLINE_SPATIAL_PATH_END)


def explicit_reversal(references):
    marker = references[-1]
    if marker.get('kind') not in FORWARD_MARKERS:
        raise ValueError('Only a supported authored open 3D route can be reversed.')
    return [*references[:-1], {**marker, 'kind': REVERSE_PATH_END, 'forward_kind': marker['kind'],
                             'reverse_from': references[-2]['curve']}]


def original_references(references):
    marker = references[-1]
    terminal = marker.get('reverse_from')
    if (marker.get('kind') != REVERSE_PATH_END or marker.get('forward_kind') not in FORWARD_MARKERS
            or not isinstance(terminal, str) or terminal != references[-2].get('curve')):
        raise ValueError('The selected original end of the reversed route is unavailable.')
    original = {key: value for key, value in marker.items() if key not in ('forward_kind', 'reverse_from')}
    original['kind'] = marker['forward_kind']
    return [*references[:-1], original]


def reversed_path(references, results, names):
    from UI.model.plane_along_path import resolve_path_chain

    edges, frame = resolve_path_chain(original_references(references), results, names, allow_inline=True)
    return tuple(edge.reversed() for edge in reversed(edges)), frame


def explicit_single_reversal(references):
    source, endpoint = references
    if (source.get('kind') != 'sketch_curve' or endpoint.get('kind') != INLINE_PATH_END
            or source.get('feature_id') != endpoint.get('feature_id')
            or source.get('curve') != endpoint.get('curve') or endpoint.get('station') != 'start'):
        raise ValueError('The selected exact 3D curve cannot be reversed.')
    return [source, {**endpoint, 'kind': REVERSE_SINGLE_END, 'station': 'finish'}]


def original_single_references(references):
    source, endpoint = references
    if endpoint.get('kind') != REVERSE_SINGLE_END or endpoint.get('station') != 'finish':
        raise ValueError('The selected original end of the reversed route is unavailable.')
    return [source, {**endpoint, 'kind': INLINE_PATH_END, 'station': 'start'}]


def resolve_reversed_inline_path(references, results):
    source, original = original_single_references(references)
    edge, _, frame = resolve_inline_path(source, original, results)
    return edge, edge.position_at(1.), frame
