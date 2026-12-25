"""Common identity and graph guards for exact cyclic sketch splits."""
from dataclasses import replace
from uuid import uuid4

import numpy as np
from UI.model.profiles import indexed_sketch_edges


def independent_periodic_points(params, sketch, index):
    from UI.model.sketch_break import _uses
    from UI.model.sketch_projection_curves import sketch_curve_name

    entity = params['entities'][index]
    names = entity['points']
    identities = [sketch_curve_name(entity, token) for token, _ in
                  indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))]
    refs = [*names, *identities, ['@curve', index], ['@nurbs', index], names, names[::-1]]
    if any(_uses(params.get(group, ()), refs) for group in
           ('constraints', 'links', 'detached_links', 'corners', 'offsets', 'mirrors', 'patterns')):
        raise ValueError('Break cannot replace a periodic spline used by another sketch relationship.')
    if any(_uses(item, refs) or item.get('curve') == index or index in item.get('curves', ())
           for i, item in enumerate(params['entities']) if i != index):
        raise ValueError('Break cannot replace a periodic spline used by another sketch entity.')
    if any(name not in params['points'] or any(isinstance(v, str) for v in params['points'][name])
           for name in names):
        raise ValueError('Break cannot replace projected or expression-driven spline points.')
    return names


def finish_periodic_break(graph, sketch_id, index, cuts, controls):
    from UI.model.sketch_break import _finalize_break, _profile_selector_rewrite
    from UI.model.sketch_break_spline import _named_piece

    before = graph.results[sketch_id]
    a, b = cuts
    features = list(graph.features)
    step = next(i for i, item in enumerate(features) if item.id == sketch_id)
    feature = features[step]
    params = feature.parameters
    names = independent_periodic_points(params, before, index)
    entities, points = params['entities'], params['points']
    source, tail = entities[index], len(entities)
    joints = tuple(f'break:{uuid4().hex}' for _ in range(2))
    for name in names:
        del points[name]
    points.update({joints[0]: a.tolist(), joints[1]: b.tolist()})
    entities[index] = _named_piece(points, source, controls[0], *joints)
    entities.append(_named_piece(points, source, controls[1], *joints[::-1]))
    features[step] = replace(feature, parameters=params)

    def verify(after):
        for slot, data in zip((index, tail), controls, strict=True):
            controls_after = [after.constraint_status.points[name] for name in after.entities[slot]['points']]
            if not np.allclose(controls_after, data[0], atol=1.e-7, rtol=0.):
                raise ValueError('Break moved one of the exact spline controls.')
        if len(before.profiles) != len(after.profiles):
            raise ValueError('Break would change the number of sketch profiles.')
        mapping = {}
        for profile in range(len(before.profiles)):
            _profile_selector_rewrite(before, after, {'profile_index': profile}, mapping)
        if len(set(mapping.values())) != len(mapping):
            raise ValueError('Break would make the original periodic spline profiles ambiguous.')

    candidate, _ = _finalize_break(graph, sketch_id, features, step, before, joints[0], a,
                                   removed_points=names, verify=verify)
    return candidate, joints
