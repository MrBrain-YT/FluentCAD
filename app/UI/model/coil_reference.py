"""Model-supported Coil axes that remain attached to their saved body."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.round_surface_support import support_of


MODEL_COIL_AXIS = 'model_axis'
COIL_REFERENCE_DIAMETER = 'reference_diameter'
COIL_PHASE = 'start_angle'


def reference_frame(entity, end='start'):
    if end not in ('start', 'end'):
        raise ValueError('Choose the start or end of the selected Coil axis.')
    if isinstance(entity, cad.Face) and entity.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE):
        support = support_of(entity)
        if not support.full_wrap(entity):
            raise ValueError('Choose a complete cylindrical or conical face for the Coil axis.')
        station = support.start if end == 'start' else support.end
        radius = support.radius(station)
        if radius <= support.tolerance:
            raise ValueError('Choose a Coil start away from the cone apex.')
        return support.plane(station), 2 * radius
    if isinstance(entity, cad.Edge) and entity.geom_type == cad.GeomType.CIRCLE and entity.is_closed:
        model = BRepAdaptor_Curve(entity.wrapped).Circle()
        native = model.Position()
        plane = cad.Plane(origin=native.Location().Coord(), x_dir=native.XDirection().Coord(),
                          z_dir=native.Direction().Coord())
        return plane, 2 * float(model.Radius())
    raise ValueError('Select a complete round face or circular rim for the Coil axis.')


def serialize_coil_axis(feature_id, shape, names, kind, index, *, end='start'):
    items = shape.faces() if kind == 'face' else shape.edges() if kind == 'edge' else None
    if items is None or type(index) is not int or not 0 <= index < len(items):
        raise ValueError('Select a complete round face or circular rim for the Coil axis.')
    reference_frame(items[index], end)
    ref = make_reference(feature_id, shape, kind, index, names, body_frame=True)
    if ref.get('body_id') not in names or not ref.get('body_frame'):
        raise ValueError('Assign the Coil axis to one uniquely identified body.')
    return {'kind': MODEL_COIL_AXIS, 'feature_id': feature_id, 'geometry': ref, 'end': end}


def resolve_model_coil_axis(spec, results, body_names):
    if (not isinstance(spec, dict) or set(spec) != {'kind', 'feature_id', 'geometry', 'end'}
            or spec['kind'] != MODEL_COIL_AXIS or not isinstance(spec['feature_id'], str)):
        raise ValueError('Select a valid Coil axis on the model.')
    identity = spec['feature_id']
    geom = spec['geometry']
    shape = results.get(identity)
    if shape is None or not isinstance(geom, dict) or geom.get('kind') not in ('face', 'edge'):
        raise ValueError('The selected Coil face or rim is unavailable.')
    names = (body_names or {}).get(identity, ())
    if geom.get('version') != 3 or not geom.get('body_frame') or geom.get('body_id') not in names:
        raise ValueError('The original support body of the Coil axis is unavailable.')
    slot = resolve_reference(geom, shape, identity, body_names=names)
    entity = shape.faces()[slot] if geom['kind'] == 'face' else shape.edges()[slot]
    return reference_frame(entity, spec['end'])


def coil_start_phase(plane, angle):
    if type(angle) not in (int, float) or not math.isfinite(angle) or abs(angle) > 360.:
        raise ValueError('The Coil start angle must be between −360° and 360°.')
    theta = math.radians(angle)
    return cad.Plane(plane.origin, x_dir=plane.x_dir * math.cos(theta) + plane.y_dir * math.sin(theta),
                     z_dir=plane.z_dir)
