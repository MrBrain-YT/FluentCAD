"""Exact analytic full round for a validated rectangular solid."""
import math

import build123d as cad

from UI.model.geometry_references import resolve_reference

EXTENDED_ROUND = 'extended_full_round'
EXTENDED_ROUND_ARCHIVE = 275


def extended_full_round_used(args):
    if EXTENDED_ROUND not in args:
        return False
    if (args[EXTENDED_ROUND] is not True or not ('full_round_sets' in args
            or ('full_round' in args and args.get('full_round_cap') is True))):
        raise ValueError('Invalid extended Full Round selection.')
    return True


_ROLES = ('center', 'side_one', 'side_two')
_UNSUPPORTED = ('Full Round currently supports a single rectangular box: choose a center face '
                'and its two opposite, parallel side faces.')


def full_round_fillet(shape, indices):
    """Replace the center face's cross-section with a semicircle tangent to both sides."""
    if len(indices) != 3 or any(index is None for index in indices):
        raise ValueError('Select a center face and both side faces.')
    if len(set(indices)) != 3:
        raise ValueError('The center and side faces must be different.')
    faces, edges, vertices = shape.faces(), shape.edges(), shape.vertices()
    if (len(shape.solids()) != 1 or len(faces) != 6 or len(edges) != 12 or len(vertices) != 8
            or any(face.geom_type != cad.GeomType.PLANE for face in faces)
            or any(edge.geom_type != cad.GeomType.LINE for edge in edges)
            or any(type(i) is not int or not 0 <= i < len(faces) for i in indices)
            or not shape.is_valid):
        raise ValueError(_UNSUPPORTED)
    center, side_one, side_two = (faces[i] for i in indices)
    origin = center.center()
    x, y = side_one.normal_at().normalized(), center.normal_at().normalized()
    if abs(x.dot(y)) > 1e-8 or x.dot(side_two.normal_at().normalized()) > -1 + 1e-8:
        raise ValueError(_UNSUPPORTED)
    z = x.cross(y).normalized()
    points = [cad.Vector(vertex) - origin for vertex in vertices]
    coordinates = [[point.dot(axis) for point in points] for axis in (x, y, z)]
    bounds = [(min(seq), max(seq)) for seq in coordinates]
    width, depth, length = (high - low for low, high in bounds)
    tol = max(1e-6, max(width, depth, length) * 1e-8)
    if min(width, depth, length) <= tol or abs(bounds[1][1]) > tol:
        raise ValueError(_UNSUPPORTED)
    corners = set()
    for point in zip(*coordinates):
        corner = []
        for coordinate, (low, high) in zip(point, bounds):
            if abs(coordinate - low) <= tol:
                corner.append(0)
            elif abs(coordinate - high) <= tol:
                corner.append(1)
            else:
                raise ValueError(_UNSUPPORTED)
        corners.add(tuple(corner))
    if len(corners) != 8 or not math.isclose(shape.volume, width * depth * length, rel_tol=1e-8):
        raise ValueError(_UNSUPPORTED)
    # The analytic half-cylinder extends out from its diameter plane into +Y;
    # the retained block extends inwards. Their shared rectangle is fused away.
    radius = width / 2
    if depth - radius <= tol:
        raise ValueError('Full Round needs box depth greater than half the distance between its side faces.')
    base = origin + z * bounds[2][0]
    axis = base + x * sum(bounds[0]) / 2 - y * radius
    block_origin = base + x * bounds[0][0] + y * bounds[1][0]
    block = cad.Solid.make_box(width, depth - radius, length, cad.Plane(block_origin, x_dir=x, z_dir=z))
    round_top = cad.Solid.make_cylinder(radius, length, cad.Plane(axis, x_dir=x, z_dir=z), angle=180)
    result = block.fuse(round_top)
    expected = (width * (depth - radius) + math.pi * radius ** 2 / 2) * length
    if (not isinstance(result, cad.Shape) or not result.is_valid or len(result.solids()) != 1
            or not math.isclose(result.volume, expected, rel_tol=1e-8)):
        raise ValueError('Full Round did not produce one valid solid.')
    return cad.Part(list(result.solids()))


def rebuild_full_round_fillet(shape, config, source_id, body_names, *, use_cap=False, extended=False, tapered=False):
    if not isinstance(config, dict) or set(config) != set(_ROLES):
        raise ValueError('Invalid Full Round settings.')
    if any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in config.values()):
        raise ValueError('Full Round requires three saved face references.')
    indices = tuple(resolve_reference(config[role], shape, source_id, body_names=body_names) for role in _ROLES)
    if use_cap:
        from UI.model.full_round_cap import full_round_cap

        return full_round_cap(shape, indices, extended=extended, tapered=tapered)
    return full_round_fillet(shape, indices)


def preview_full_round(shape, indices, *, extended=True, tapered=True):
    try:
        return full_round_fillet(shape, indices), False
    except ValueError:
        if len(indices) != 3 or any(index is None for index in indices) or len(set(indices)) != 3:
            raise

    from UI.model.full_round_cap import full_round_cap

    return full_round_cap(shape, indices, extended=extended, tapered=tapered), True


def full_round_references(indices, reference):
    return {role: reference(index) for role, index in zip(_ROLES, indices)}



def preview_full_round_sets(shape, groups, *, extended=True, tapered=True):
    """Build separated rounding bands together, preserving untouched bodies."""
    if len(groups) == 1:
        return preview_full_round(shape, groups[0], extended=extended, tapered=tapered)
    if not groups or len(groups) > 40 or any(len(group) != 3 or None in group for group in groups):
        raise ValueError('Select a center and both sides for every Full Round set.')
    from UI.model.full_round_annulus import cut_independent_bands
    from UI.model.full_round_cap import prepare_round_cap

    faces, originals = list(shape.faces()), list(shape.solids())
    by_owner = {}
    local_faces = [tuple(solid.faces()) for solid in originals]
    for group in groups:
        if len(set(group)) != 3 or any(type(i) is not int or not 0 <= i < len(faces) for i in group):
            raise ValueError('Each Full Round set needs three different valid faces.')
        matches = []
        for owner, local in enumerate(local_faces):
            indices = [next((j for j, candidate in enumerate(local) if candidate.is_same(faces[index])), None)
                       for index in group]
            if None not in indices:
                matches.append((owner, indices))
        if len(matches) != 1:
            raise ValueError('The faces of each Full Round set must belong to one unambiguous solid.')
        owner, indices = matches[0]
        by_owner.setdefault(owner, []).append(indices)
    rounds = {}
    for owner, groups in by_owner.items():
        stock = cad.Part([originals[owner]])
        if len(groups) == 1:
            result, _ = preview_full_round(stock, groups[0], extended=extended, tapered=tapered)
            rounds[owner], = result.solids()
        elif not extended:
            raise ValueError('Use a different solid body for each legacy Full Round set.')
        else:
            cuts = [prepare_round_cap(stock, group, extended=True, tapered=tapered)[1] for group in groups]
            rounds[owner] = cut_independent_bands(originals[owner], cuts, isolate=tapered)
    combined = cad.Part([rounds.get(i, original) for i, original in enumerate(originals)])
    if not combined.is_valid:
        raise ValueError('The Full Round sets did not leave valid solid bodies.')
    return combined, True


def rebuild_full_round_sets(shape, settings, source_id, body_names, *, extended=False, tapered=False):
    if not isinstance(settings, list) or not 2 <= len(settings) <= 40:
        raise ValueError('Choose two or more Full Round sets.')
    groups = []
    for config in settings:
        if (not isinstance(config, dict) or set(config) != set(_ROLES)
                or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for ref in config.values())):
            raise ValueError('Each Full Round set requires three saved face references.')
        groups.append(tuple(resolve_reference(config[role], shape, source_id, body_names=body_names)
                            for role in _ROLES))
    return preview_full_round_sets(shape, groups, extended=extended, tapered=tapered)[0]
