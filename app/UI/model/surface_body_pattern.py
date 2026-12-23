"""Associative planar-path and rigid placement of individual exact surface bodies."""

import math

import build123d as cad
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

SURFACE_PATTERN_KIND = 'surface_body_pattern'
MAX_SURFACE_POSITIONS = 24


def surface_offsets(primary, secondary=None):
    """Expand Spacing/Extent and retain the original at the zero slot."""
    from UI.model.component_pattern import rectangular_offsets

    if secondary is not None and primary[0] == secondary[0]:
        raise ValueError('Choose distinct world axes for the surface pattern.')
    return rectangular_offsets(primary, secondary)


def surface_rotations(axis, count, angle, mode):
    from UI.model.component_pattern import circular_angles

    payload = {'axis': axis}
    return tuple({**payload, 'angle': station}
                 for _, station in circular_angles('Z', count, angle, mode))


def surface_pattern_axis(parameters):
    if isinstance(parameters, dict) and parameters.get('shell_copy') is True:
        parameters = {key: value for key, value in parameters.items() if key != 'shell_copy'}
    if (not isinstance(parameters, dict) or set(parameters) != {'axis', 'angle'}
            or type(parameters['angle']) not in (int, float)
            or not 1.e-7 < abs(parameters['angle']) < 360.):
        raise ValueError('Invalid circular surface pattern position.')
    axis = parameters['axis']
    if (not isinstance(axis, dict) or set(axis) != {'datum'}
            or not isinstance(axis['datum'], str) or not 1 <= len(axis['datum']) <= 128):
        if not isinstance(axis, str) or axis not in ('X', 'Y', 'Z'):
            raise ValueError('Choose a world or construction axis for the surface pattern.')
        return None
    return axis['datum']


def surface_pattern_path(parameters):
    from UI.model.component_path_pattern import component_path_settings

    if not isinstance(parameters, dict):
        raise ValueError('Invalid surface path pattern position.')
    closed = parameters.get('closed', False)
    if 'closed' in parameters and closed is not True:
        raise ValueError('Invalid closed surface path mode.')
    settings = {key: value for key, value in parameters.items() if key not in ('index', 'closed', 'model_path', 'shell_copy')}
    if 'model_path' in parameters:
        reference = parameters['model_path']
        if ('path' in parameters or not isinstance(reference, dict)
                or reference.get('kind') != 'edge' or reference.get('version') != 3
                or reference.get('body_frame') is not True
                or reference.get('track_survivors') is not False
                or not isinstance(owner := reference.get('feature_id'), str) or not owner):
            raise ValueError('Choose a uniquely identifiable solid edge for the surface pattern.')
        # Use the same distribution/position contract as a sketch path without
        # feeding a model-edge record to the sketch curve resolver.
        component_path_settings({**settings, 'path': [[owner, 'edge']]}, indexed=False)
    else:
        component_path_settings(settings, indexed=False)
        owner = settings['path'][0][0]
    if type(parameters.get('index')) is not int or not 1 <= parameters['index'] < settings['count']:
        raise ValueError('Invalid surface path pattern position.')
    return owner, settings


def surface_model_wire(edge, reverse, closed):
    if (edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
            or edge.is_closed != closed or edge.length <= 1.e-7):
        raise ValueError('Choose an exact straight or circular solid edge matching the path mode.')
    directed = edge.reversed() if reverse else edge
    wire = cad.Wire([directed])
    if not wire.is_valid or wire.is_closed != closed or len(wire.edges()) != 1:
        raise ValueError('The selected solid edge did not produce a valid path.')
    start = directed.position_at(0.)
    tangent = directed.tangent_at(0.)
    if wire.tangent_at(0.).dot(tangent) < 0.:
        wire = wire.reversed()
    if ((wire.position_at(0.) - start).length > 1.e-7
            or (wire.tangent_at(0.) - tangent).length > 1.e-7
            or not math.isclose(wire.length, edge.length, rel_tol=1.e-9, abs_tol=1.e-7)):
        raise ValueError('Could not orient the selected solid path.')
    return wire


def surface_path_placement(parameters, results, published_names=None):
    from UI.model.component_path_pattern import pose_values
    from UI.model.geometry_references import resolve_reference
    from UI.model.path_pattern import open_path, path_instance_locations

    owner, settings = surface_pattern_path(parameters)
    closed = parameters.get('closed', False)
    if 'model_path' in parameters:
        shape = results.get(owner)
        if shape is None or not hasattr(shape, 'solids') or not shape.solids():
            raise ValueError('The solid path is suppressed or blocked.')
        index = resolve_reference(parameters['model_path'], shape, owner, tolerance=1.e-6,
                                  body_names=(published_names or {}).get(owner))
        wire = surface_model_wire(shape.edges()[index], settings['reverse'], closed)
    else:
        wire = open_path(settings['path'], results, settings['reverse'], closed_circle=closed)
    locations = path_instance_locations(wire, settings['count'], settings['distribution'],
                                        settings['distance'], follow=settings['follow'], start_fraction=settings['start'])
    location = locations[parameters['index'] - 1]
    if any(not math.isfinite(value) or abs(value) > 1.e6 for value in pose_values(location)):
        raise ValueError('A path surface placement is outside the supported range.')
    return location


def _copy_sewn_shell(source, placement):
    from dataclasses import replace

    shell = source.shell.moved(placement)
    if (not isinstance(shell, cad.Shell) or not shell.is_valid
            or len(shell.faces()) != len(source.shell.faces()) or len(shell.edges()) != len(source.shell.edges())
            or not math.isclose(shell.area, source.shell.area, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError('Could not preserve the exact sewn surface shell.')
    # An OCC rigid location must preserve shared seam topology. Reuse the
    # actual occurrences from the transformed shell, not independently
    # remade faces or line chords.
    def locate(items, candidates):
        moved = []
        for original in items:
            expected = original.moved(placement)
            matches = [part for part in candidates if part.is_same(expected)]
            if len(matches) != 1:
                raise ValueError('Could not preserve the exact sewn surface shell.')
            moved.append(matches[0])
        return tuple(moved)

    faces = locate(source.source_faces, shell.faces())
    free = locate(source.free_edges, shell.edges())
    polygon = source.axial_polygon.moved(placement) if source.axial_polygon is not None else None
    return replace(source, shell=shell, source_faces=faces, free_edges=free, operation=SURFACE_PATTERN_KIND,
                   axial_polygon=polygon)


def surface_pattern_copy(source, parameters, results=None, published_names=None):
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    shell_copy = isinstance(parameters, dict) and 'shell_copy' in parameters
    if shell_copy:
        if parameters['shell_copy'] is not True or not isinstance(source, SewnSurfaceBody):
            raise ValueError('Choose one exact sewn surface shell for the pattern.')
        parameters = {key: value for key, value in parameters.items() if key != 'shell_copy'}
    elif not isinstance(source, SurfaceBody):
        raise ValueError('Choose one exact surface face for the pattern.')
    if isinstance(parameters, dict) and ('path' in parameters or 'model_path' in parameters):
        placement = surface_path_placement(parameters, results or {}, published_names)
    elif isinstance(parameters, dict) and 'axis' in parameters:
        datum = surface_pattern_axis(parameters)
        if datum is None:
            components = tuple(float(parameters['axis'] == item) for item in 'XYZ')
            origin = (0., 0., 0.)
        else:
            axis = (results or {}).get(datum)
            if not isinstance(axis, cad.Axis):
                raise ValueError('The construction axis is no longer available.')
            origin, components = tuple(axis.position), tuple(axis.direction)
        if any(not math.isfinite(value) or abs(value) > 1.e6 for value in origin):
            raise ValueError('The construction axis is outside the supported range.')
        transform = gp_Trsf()
        transform.SetRotation(gp_Ax1(gp_Pnt(*origin), gp_Dir(*components)), math.radians(parameters['angle']))
        placement = cad.Location(transform)
    else:
        if (not isinstance(parameters, dict) or set(parameters) != {'offset'}
                or not isinstance(offset := parameters['offset'], (tuple, list)) or len(offset) != 3
                or any(type(value) not in (int, float) or not -1.e6 <= value <= 1.e6 for value in offset)
                or not any(abs(value) > 1.e-6 for value in offset)):
            raise ValueError('Invalid surface pattern offset.')
        placement = cad.Pos(*offset)
    if shell_copy:
        return _copy_sewn_shell(source, placement)
    face = source.face.moved(placement)
    if (not isinstance(face, cad.Face) or not face.is_valid
            or len(face.edges()) != len(source.face.edges())
            or not math.isclose(face.area, source.face.area, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError('Could not preserve the exact surface in the pattern.')
    return SurfaceBody(face, SURFACE_PATTERN_KIND)
