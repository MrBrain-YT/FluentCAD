"""Conservative profile identity from sketch boundary provenance."""
from collections import Counter
from hashlib import sha256
import json
import numpy as np
import build123d as cad
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name

ELLIPSE_PROFILE_ARCHIVE = 340
ELLIPSE_SOURCE = 'ellipse_source'


def _authored_dimension(value):
    if isinstance(value, str):
        return ''.join(value.split())
    if type(value) in (int, float):
        return format(float(value), '.17g')
    return None


def _ellipse_signature(entity):
    components = tuple(_authored_dimension(entity.get(key, default)) for key, default in
                       (('radius_x', None), ('radius_y', None), ('rotation', 0)))
    if None in components:
        return None
    data = json.dumps(components, separators=(',', ':'), ensure_ascii=True)
    return sha256(data.encode('ascii')).hexdigest()


def profile_keys(profiles, entities, tools, normal, linked_edges=(), corner_edges=(), corner_sources=None):
    candidates, source_tokens = [], {}
    has_text = False
    # Multiple concentric authored circles can deliberately share one
    # named center. Different saved expressions disambiguate those source
    # boundaries without relying on evaluated radii, face order or pixels.
    # Truly identical declarations remain ambiguous.
    concentric = Counter(entity.get('center') for entity, tool in zip(entities, tools)
                         if entity.get('type') == 'circle' and isinstance(entity.get('center'), str)
                         and not getattr(tool, 'is_construction', False))
    nested_ellipses = Counter(entity.get('center') for entity, tool in zip(entities, tools)
                              if entity.get('type') == 'ellipse' and entity.get('is_closed', True) is True
                              and isinstance(entity.get('center'), str)
                              and not getattr(tool, 'is_construction', False))
    for entity, tool in zip(entities, tools):
        if getattr(tool, 'is_construction', False): continue
        kind = entity.get('type')
        if kind == 'text':
            center = entity.get('center')
            if not isinstance(center, str):
                continue
            # The named anchor is stable across placement, path and size
            # edits. The text/font signature prevents an equal edge ordinal
            # in replacement text from silently selecting another glyph.
            spec = json.dumps([getattr(tool, 'text_content', entity['text']), entity.get('font', 'Arial')], ensure_ascii=True)
            signature = sha256(spec.encode('ascii')).hexdigest()
            for ordinal, edge in indexed_sketch_edges(tool, normal):
                identity = json.dumps(['text', center, signature, ordinal], separators=(',', ':'))
                candidates.append((identity, edge, kind))
            has_text = True
            continue
        if kind in ('line_blend', 'curve_blend'):
            for segment, edge in indexed_sketch_edges(tool, normal):
                candidates.append((sketch_curve_name(entity, segment), edge, kind))
            continue
        if kind not in ('line', 'circle', 'arc', 'ellipse', 'slot', 'spline', 'fit_spline', 'nurbs', 'periodic_nurbs'):
            continue
        references = entity.get('points', [entity.get('center')])
        if not isinstance(references, list) or not all(isinstance(name, str) for name in references): continue
        for ordinal, (segment, edge) in enumerate(indexed_sketch_edges(tool, normal)):
            index = segment if 'curve_spans' in entity else ordinal
            signature = [kind, references, index]
            if kind == 'circle' and concentric[entity.get('center')] > 1:
                radius = entity.get('radius')
                if type(radius) in (str, int, float):
                    expression = ''.join(str(radius).split()) if isinstance(radius, str) else format(float(radius), '.17g')
                    signature.append(['radius_source', sha256(expression.encode('utf-8')).hexdigest()])
            if (kind == 'ellipse' and entity.get('is_closed', True) is True
                    and nested_ellipses[entity.get('center')] > 1):
                source = _ellipse_signature(entity)
                if source is not None:
                    signature.append([ELLIPSE_SOURCE, source])
            identity = json.dumps(signature, separators=(',', ':'), ensure_ascii=True)
            candidates.append((identity, edge, kind))
            if corner_sources:
                source_tokens[sketch_curve_name(entity, segment)] = identity
    for name, edge in linked_edges:
        identity = json.dumps(['linked', name], separators=(',', ':'))
        candidates.append((identity, edge, 'linked'))
    candidates.extend((name, edge, 'corner') for name, edge in corner_edges)
    # Font outlines can have hundreds of edges. Reject distant candidates
    # by bounds before running the exact Open CASCADE distance tests.
    tolerance = 1e-5
    if has_text and candidates:
        boxes = [edge.bounding_box() for _, edge, _ in candidates]
        lower = np.array([tuple(box.min) for box in boxes]) - 2 * tolerance
        upper = np.array([tuple(box.max) for box in boxes]) + 2 * tolerance
    keys = []
    for face in profiles:
        tokens, sides, matched_corners, valid = set(), {}, [], True
        center = np.asarray(tuple(face.center()), dtype=float)
        for edge in face.edges():
            points = [tuple(edge.position_at(t)) for t in (.2, .5, .8)]
            possible = candidates
            if has_text and candidates:
                minimum, maximum = np.min(points, axis=0), np.max(points, axis=0)
                nearby = np.flatnonzero(np.all((lower <= minimum) & (upper >= maximum), axis=1))
                possible = (candidates[i] for i in nearby)
            samples = [cad.Vertex(*point) for point in points]
            matches = [(name, source, kind) for name, source, kind in possible
                       if all(vertex.distance_to(source) < tolerance for vertex in samples)]
            if len(matches) != 1:
                valid = False; break
            name, source, kind = matches[0]
            if kind == 'corner':
                whole = abs(edge.length - source.length) < 1e-5
                matched_corners.append((name, whole))
                continue
            tokens.add(name)
            if kind == 'line':
                a, b = np.asarray(tuple(source.position_at(0))), np.asarray(tuple(source.position_at(1)))
                direction = b-a
                value = float(np.dot(np.cross(direction, center-a), normal))
                scale = max(np.linalg.norm(direction), 1.)
                if abs(value) < 1e-8*scale:
                    valid = False; break
                sides[name] = 1 if value > 0 else -1
        for name, whole in matched_corners:
            # A complete corner connector replaces the old vertex on the same profile.
            if not whole or any(source_tokens.get(ref) not in tokens for ref in corner_sources[name]):
                tokens.add(json.dumps(['corner', name], separators=(',', ':')))
        keys.append(json.dumps([sorted(tokens), sorted(sides.items())], separators=(',', ':')) if valid and tokens else None)
    return [key if key is not None and keys.count(key) == 1 else None for key in keys]


def has_text_profile_boundary(key):
    """Text replacements may reuse edge ordinals; never guess by position."""
    try:
        return any(json.loads(token)[0] == 'text' for token in json.loads(key)[0])
    except (TypeError, ValueError, IndexError, KeyError):
        return False


def has_radius_source_boundary(key):
    """Recognize the persistent identity of a formerly ambiguous concentric profile."""
    if not isinstance(key, str) or 'radius_source' not in key:
        return False
    try:
        for token in json.loads(key)[0]:
            item = json.loads(token)
            if (isinstance(item, list) and len(item) == 4 and item[0] == 'circle'
                    and isinstance(item[3], list) and len(item[3]) == 2 and item[3][0] == 'radius_source'):
                return True
    except (TypeError, ValueError, IndexError, KeyError):
        return False
    return False



def has_ellipse_source_boundary(key):
    """Recognize explicitly disambiguated concentric closed ellipse identities."""
    if not isinstance(key, str) or ELLIPSE_SOURCE not in key:
        return False
    try:
        for token in json.loads(key)[0]:
            item = json.loads(token)
            if (isinstance(item, list) and len(item) == 4 and item[0] == 'ellipse'
                    and isinstance(item[3], list) and len(item[3]) == 2 and item[3][0] == ELLIPSE_SOURCE):
                return True
    except (TypeError, ValueError, IndexError, KeyError):
        return False
    return False
