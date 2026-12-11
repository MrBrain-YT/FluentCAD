"""Exact single-line sketch text inside an axis-aligned local rectangle."""
import math

FRAME_ALIGNMENT_OPTIONS = {
    'horizontal': ('left', 'center', 'right'),
    'vertical': ('bottom', 'center', 'top'),
}


def text_frame_size(frame, number=float):
    if not isinstance(frame, list) or len(frame) != 2:
        raise ValueError('A Text Frame requires a width and a height.')
    width, height = (number(value) for value in frame)
    if not all(math.isfinite(value) and value > 1.e-6 for value in (width, height)):
        raise ValueError('Text Frame width and height must be positive.')
    return width, height


def text_frame_alignment(options):
    if not isinstance(options, dict) or options.keys() - FRAME_ALIGNMENT_OPTIONS.keys():
        raise ValueError('Invalid Text Frame alignment settings.')
    horizontal = options.get('horizontal', 'center')
    vertical = options.get('vertical', 'center')
    if horizontal not in FRAME_ALIGNMENT_OPTIONS['horizontal'] or vertical not in FRAME_ALIGNMENT_OPTIONS['vertical']:
        raise ValueError('Choose Left, Center or Right and Bottom, Center or Top for the Text Frame.')
    return horizontal, vertical


def place_text_in_frame(text, size, alignment=('center', 'center')):
    """Translate the exact glyphs (never scale or clip) into the local frame."""
    width, height = size
    if not text.faces():
        raise ValueError('Enter text that produces closed glyph outlines.')
    bounds = text.bounding_box()
    left, bottom, right, top = bounds.min.X, bounds.min.Y, bounds.max.X, bounds.max.Y
    if right - left > width + 1.e-7 or top - bottom > height + 1.e-7:
        raise ValueError('Text does not fit in this frame at its current height and rotation. Enlarge the frame or change the text.')
    horizontal, vertical = alignment
    dx = {'left': -left, 'center': width / 2 - (left + right) / 2, 'right': width - right}[horizontal]
    dy = {'bottom': -bottom, 'center': height / 2 - (bottom + top) / 2, 'top': height - top}[vertical]
    return text.translate((dx, dy, 0.))


def _has_text_frame(graph, predicate):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
            continue
        params = feature.get('parameters')
        if isinstance(params, dict) and isinstance(params.get('entities'), list):
            if any(isinstance(item, dict) and item.get('type') == 'text' and 'frame' in item and predicate(item)
                   for item in params['entities']):
                return True
    return False


def _has_text_frame_manifest(manifest, predicate):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return any(_has_text_frame(graph, predicate) for graph in graphs)


def has_sketch_text_frame_manifest(manifest):
    """Gate placement-changing frames in live, history and recovery draft graphs."""
    return _has_text_frame_manifest(manifest, lambda _: True)


def has_sketch_text_frame_alignment_manifest(manifest):
    """Version guard for non-centered ink placement; ordinary center/center remains v26-compatible."""
    def noncentered(entity):
        if 'frame_alignment' not in entity:
            return False
        try:
            return text_frame_alignment(entity['frame_alignment']) != ('center', 'center')
        except ValueError:
            return True

    return _has_text_frame_manifest(manifest, noncentered)
