"""Conservative body identities for display state, independent of list order."""
import math
import numpy as np


def describe_body(body):
    box = body.bounding_box()
    return {'center': [float(box.center().X), float(box.center().Y), float(box.center().Z)],
            'size': [float(box.size.X), float(box.size.Y), float(box.size.Z)],
            'volume': float(body.volume), 'faces': len(body.faces()), 'edges': len(body.edges())}


def validate_body_reference(value):
    if not isinstance(value, dict) or set(value) != {'center', 'size', 'volume', 'faces', 'edges'}:
        raise ValueError('Invalid body visibility reference.')
    for key in ('center', 'size'):
        if not isinstance(value[key], list) or len(value[key]) != 3 or any(type(x) not in (int, float) or not math.isfinite(x) for x in value[key]):
            raise ValueError('Invalid body visibility reference.')
    if (type(value['volume']) not in (int, float) or not math.isfinite(value['volume']) or value['volume'] <= 0
            or any(type(value[key]) is not int or value[key] < 0 for key in ('faces', 'edges'))):
        raise ValueError('Invalid body visibility reference.')
    return value


def resolve_body_reference(reference, bodies, *, descriptions=None):
    reference = validate_body_reference(reference)
    matches = []
    records = descriptions if descriptions is not None else map(describe_body, bodies)
    for index, actual in enumerate(records):
        if (actual['faces'] != reference['faces'] or actual['edges'] != reference['edges']
                or not np.allclose(actual['center'], reference['center'], rtol=1e-7, atol=1e-7)
                or not np.allclose(actual['size'], reference['size'], rtol=1e-7, atol=1e-7)
                or not math.isclose(actual['volume'], reference['volume'], rel_tol=1e-7, abs_tol=1e-7)):
            continue
        matches.append(index)
    if len(matches) != 1:
        raise ValueError('Hidden body is missing or ambiguous after rebuild.')
    return matches[0]


def solid_body_reference(bodies, names, index):
    name = names[index] if index < len(names) else None
    return name if name and names.count(name) == 1 else describe_body(bodies[index])


def resolve_solid_body_reference(reference, bodies, names, *, descriptions=None):
    if isinstance(reference, str):
        matches = [index for index, name in enumerate(names) if name == reference]
        if len(matches) == 1 and matches[0] < len(bodies):
            return matches[0]
    else:
        try:
            return resolve_body_reference(reference, bodies, descriptions=descriptions)
        except ValueError as exc:
            raise ValueError('A selected body is missing or ambiguous.') from exc
    raise ValueError('A selected body is missing or ambiguous.')


def resolve_body_targets(references, bodies, names):
    if not isinstance(references, list) or not 1 <= len(references) <= len(bodies):
        raise ValueError('Select one or more valid bodies to move or copy.')
    descriptions = tuple(map(describe_body, bodies)) if any(isinstance(ref, dict) for ref in references) else None
    indices = tuple(resolve_solid_body_reference(ref, bodies, names, descriptions=descriptions)
                    for ref in references)
    if len(set(indices)) != len(indices):
        raise ValueError('The same body was selected more than once.')
    return tuple(sorted(indices))
