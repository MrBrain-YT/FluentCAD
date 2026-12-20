"""Finite, body-local Loft rails and centerlines selected from model edges."""
from collections import defaultdict

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.loft_guide_chains import composite_guide_edge

MODEL_GUIDES = 'loft_model_guides'
MAX_MODEL_RAILS = 24
MAX_MODEL_SEGMENTS = 32
_ALLOWED = {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE,
            cad.GeomType.BSPLINE, cad.GeomType.BEZIER}
_TOL = 1.e-7


def model_guide_dependencies(groups):
    """Validate the outer payload without resolving any shapes."""
    if not isinstance(groups, list) or not 1 <= len(groups) <= MAX_MODEL_RAILS:
        raise ValueError('Choose between one and 24 model Loft guides.')
    dependencies = set()
    for group in groups:
        if not isinstance(group, list) or not 1 <= len(group) <= MAX_MODEL_SEGMENTS:
            raise ValueError('A model Loft guide needs between one and 32 edges.')
        source = owner = None
        for ref in group:
            if (not isinstance(ref, dict) or type(ref.get('version')) is not int or ref['version'] != 3
                    or ref.get('kind') != 'edge' or ref.get('body_frame') is not True
                    or not isinstance(ref.get('feature_id'), str) or not ref['feature_id']
                    or not isinstance(ref.get('body_id'), str) or not ref['body_id']):
                raise ValueError('A model Loft guide requires a stable body-local edge reference.')
            key = ref['feature_id'], ref['body_id']
            if source is not None and key != (source, owner):
                raise ValueError('All edges in one model Loft guide must come from the same body.')
            source, owner = key
            if (not isinstance(local := ref.get('local'), dict) or local.get('kind') != 'edge'
                    or local.get('feature_id') != ref['feature_id'] or local.get('version') != 2):
                raise ValueError('Invalid local edge in a model Loft guide.')
            dependencies.add(source)
    return dependencies


def is_model_guide_edge(edge):
    return edge.geom_type in _ALLOWED and not edge.is_closed and edge.length > 10 * _TOL


def model_guide_reference(source, shape, names, index):
    edges = shape.edges()
    if type(index) is not int or not 0 <= index < len(edges) or not is_model_guide_edge(edges[index]):
        raise ValueError('Choose an open straight, circular, elliptical or spline model edge.')
    ref = make_reference(source, shape, 'edge', index, names, body_frame=True)
    model_guide_dependencies([[ref]])
    return ref


def resolve_model_guide_shapes(groups, results, names):
    """Preserve both saved membership and order; never search for substitute rails."""
    model_guide_dependencies(groups)
    seen = defaultdict(list)
    output = []
    for group in groups:
        source = group[0]['feature_id']
        shape = results.get(source)
        if shape is None or not hasattr(shape, 'solids') or not shape.solids():
            raise ValueError('A model Loft guide source has no solid.')
        choices = shape.edges()
        indices = []
        for ref in group:
            index = resolve_reference(ref, shape, source, body_names=names.get(source, ()))
            edge = choices[index]
            if any(edge.is_same(other) for other in seen[source]):
                raise ValueError('A model Loft guide edge was selected more than once.')
            if not is_model_guide_edge(edge):
                raise ValueError('A saved model Loft guide is no longer an open supported edge.')
            seen[source].append(edge)
            indices.append(index)
        output.append((source, indices, [choices[i] for i in indices]))
    return output


def _direct_after(previous, edge):
    outgoing = previous.position_at(1.)
    a = (outgoing - edge.position_at(0.)).length <= _TOL
    b = (outgoing - edge.position_at(1.)).length <= _TOL
    if a == b:
        return None
    return edge if a else edge.reversed()


def _same_tangent(first, second):
    return first.tangent_at(1.).normalized().dot(second.tangent_at(0.).normalized()) >= 1. - 1.e-8


def _orient_group(edges):
    if len(edges) == 1:
        return edges
    first = edges[0]
    forward = _direct_after(first, edges[1])
    backward = _direct_after(first.reversed(), edges[1])
    if (forward is None) == (backward is None):
        raise ValueError('Saved model Loft guide edges must share exactly one endpoint in order.')
    ordered = [first, forward] if forward is not None else [first.reversed(), backward]
    for edge in edges[2:]:
        oriented = _direct_after(ordered[-1], edge)
        if oriented is None:
            raise ValueError('Saved model Loft guide edges are no longer connected in order.')
        ordered.append(oriented)
    return ordered


def build_model_guides(groups, results, names):
    curves = []
    for _, _, edges in resolve_model_guide_shapes(groups, results, names):
        ordered = _orient_group(edges)
        curves.append(ordered[0] if len(ordered) == 1 else composite_guide_edge(ordered))
    return curves


def grow_model_guide(ref, results, names, reserved=()):
    """Review all tangent edges on one owned solid, refusing loops and forks."""
    [(source, [index], [seed])] = resolve_model_guide_shapes([[ref]], results, names)
    shape = results[source]
    owner = list(names[source]).index(ref['body_id'])
    own_edges = shape.solids()[owner].edges()
    pool = [(i, edge) for i, edge in enumerate(shape.edges())
            if i != index and is_model_guide_edge(edge) and any(edge.is_same(own) for own in own_edges)]
    unavailable = set(reserved)
    chain, used = [index], {index}

    def extend(start, at_front):
        while True:
            candidates = [(i, target) for i, edge in pool
                          if (target := _direct_after(start, edge)) is not None and _same_tangent(start, target)]
            if not candidates:
                return
            if len(candidates) != 1:
                raise ValueError('A tangent model Loft guide branches. Choose a single edge instead.')
            i, target = candidates[0]
            if i in used:
                raise ValueError('A model Loft guide must not close into a loop.')
            if (source, i) in unavailable:
                raise ValueError('A tangent edge already belongs to a different Loft guide.')
            if len(chain) >= MAX_MODEL_SEGMENTS:
                raise ValueError('Limit one model Loft guide to 32 edges.')
            used.add(i)
            if at_front:
                chain.insert(0, i)
            else:
                chain.append(i)
            start = target

    extend(seed, False)
    extend(seed.reversed(), True)
    if len(chain) == 1:
        raise ValueError('There are no tangent model edges connected to the selected guide.')
    references = [model_guide_reference(source, shape, names[source], i) for i in chain]
    # Check the final chain again. In particular, both directions must not have
    # grown into the two ends of the same previously consumed open segment.
    build_model_guides([references], results, names)
    return references
