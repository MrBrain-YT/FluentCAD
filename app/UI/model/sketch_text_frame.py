"""Exact single-line sketch text inside an axis-aligned local rectangle."""
import math


def text_frame_size(frame, number=float):
    if not isinstance(frame, list) or len(frame) != 2:
        raise ValueError('A Text Frame requires a width and a height.')
    width, height = (number(value) for value in frame)
    if not all(math.isfinite(value) and value > 1.e-6 for value in (width, height)):
        raise ValueError('Text Frame width and height must be positive.')
    return width, height


def place_text_in_frame(text, size):
    """Translate the exact glyphs (never scale or clip) into the local frame."""
    width, height = size
    if not text.faces():
        raise ValueError('Enter text that produces closed glyph outlines.')
    bounds = text.bounding_box()
    left, bottom, right, top = bounds.min.X, bounds.min.Y, bounds.max.X, bounds.max.Y
    if right - left > width + 1.e-7 or top - bottom > height + 1.e-7:
        raise ValueError('Text does not fit in this frame at its current height and rotation. Enlarge the frame or change the text.')
    return text.translate((width / 2 - (left + right) / 2, height / 2 - (bottom + top) / 2, 0.))


def _has_text_frame(graph):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
            continue
        params = feature.get('parameters')
        if isinstance(params, dict) and isinstance(params.get('entities'), list):
            if any(isinstance(item, dict) and item.get('type') == 'text' and 'frame' in item
                   for item in params['entities']):
                return True
    return False


def has_sketch_text_frame_manifest(manifest):
    """Gate placement-changing frames in live, history and recovery draft graphs."""
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return any(_has_text_frame(graph) for graph in graphs)
