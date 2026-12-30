"""Identify the generating sketch segments and caps of an evaluated revolution."""

from math import isclose

import build123d as cad

from UI.model.f3d_topology import Tag, _faces, _inherit, _samples, _sides


def revolved_faces(doc, graph, plan, step, profile, owner, solid, previous):
    steps = {s['id']: s for s in plan['steps']}
    sketch = steps[step['source']]
    frame = steps[sketch['source']]['frame']
    origin = cad.Vector(step['axis_origin'])
    direction = cad.Vector(step['axis_direction']).normalized()
    normal = cad.Vector(frame['normal'])
    radial = direction.cross(normal).normalized()
    sides = list(_sides(doc, graph, sketch, profile, frame, owner))
    angle = step['angle'][0]
    axis = cad.Axis(origin, direction)
    # A revolution can use either half of the profile plane. Fold every
    # surface sample back to both rays and require a unique generating curve.
    def rays(point):
        pole = origin + direction*(point-origin).dot(direction)
        offset = radial*(point-pole).length
        return pole+offset, pole-offset

    def cap(points, rotation):
        # Vector.rotate acts on a displacement, ignoring the axis location.
        back = [origin+(p-origin).rotate(axis, -rotation) for p in points] if rotation else points
        if not all(abs((p-origin).dot(normal)) < 2.e-6 for p in back):
            return False
        return all(any(edge.distance_to(p) < 3.e-6 for _, pieces in sides for edge in pieces) for p in back)

    def generated(face):
        points = _samples(face)
        if face.geom_type == cad.GeomType.PLANE and not isclose(abs(angle), 360.):
            for token, rotation in enumerate((0., angle), 1):
                if cap(points, rotation):
                    return Tag(owner, token)
        projected = [rays(p) for p in points]
        candidates = [tag.token for tag, parts in sides if
                      all(any(edge.distance_to(p) < 3.e-6 for edge in parts for p in pair) for pair in projected)]
        # A disk has just its perimeter. The axial wall also contains every
        # point on that perimeter but cannot generate the planar disk.
        if (len(candidates) > 1 and face.geom_type == cad.GeomType.PLANE
                and abs(face.normal_at().dot(direction)) > 1. - 1.e-9):
            candidates = [tag.token for tag, parts in sides if tag.token in candidates
                          and any(all(abs((edge.position_at(t) - points[0]).dot(direction)) < 3.e-6
                                      for t in (0., .5, 1.)) for edge in parts)]
        if len(candidates) != 1:
            raise ValueError(f'Cannot identify the generating curve of {step["name"]}.')
        return Tag(owner, candidates[0])

    return {f: _inherit(f, previous) or generated(f) for f in _faces(solid)}


def copied_faces(solid, originals, pattern, instance):
    """OCCT rigid copies preserve the occurrence order of topological faces."""
    result = {}
    for face, (seed, tag) in zip(_faces(solid), originals.items(), strict=True):
        if face.geom_type != seed.geom_type or not isclose(face.area, seed.area, abs_tol=1.e-7):
            raise ValueError('Pattern copy does not match the seed topology.')
        path = tag.owner if isinstance(tag.owner, tuple) else (tag.owner,)
        result[face] = Tag((*path, pattern, instance), tag.token, tag.sketch)
    return result


def repeated_faces(solid, originals, operation, pattern, step):
    """Name just the repeated faces of a Cut or Join, preserving the stock."""
    from UI.model.body_pattern import circular_body_slots
    from UI.model.transforms import rectangular_slots

    seed = {face: tag for face, tag in originals.items() if tag.owner == operation}
    if step['kind'] == 'circular_pattern':
        axis = cad.Axis(step['center'], getattr(cad.Axis, step['axis']).direction)
        poses = circular_body_slots(step['count'], step['angle'][0], axis, None)
    else:
        poses = rectangular_slots(step['count_x'], step['count_y'],
                                  step['spacing_x'][0], step['spacing_y'][0])[1:]
    copies = {}
    for (_, placement), instance in zip(poses, pattern.instance_ids, strict=True):
        path = (operation, pattern.design_id, instance)
        for face, tag in seed.items():
            copies[face.moved(placement)] = Tag(path, tag.token, tag.sketch)
    result = {}
    for face in _faces(solid):
        tag = _inherit(face, originals) or _inherit(face, copies)
        if tag is None:
            raise ValueError(f'Cannot track repeated faces of {step["name"]}.')
        result[face] = tag
    if set(pattern.instance_ids) != {t.owner[-1] for t in result.values()
                                     if isinstance(t.owner, tuple) and t.owner[1] == pattern.design_id}:
        raise ValueError(f'Incomplete feature pattern: {step["name"]}.')
    return result
