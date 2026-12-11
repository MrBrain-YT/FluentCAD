"""Resolve a saved Mirror reference against the input feature or a datum."""
import build123d as cad

from UI.model.operation_geometry import extrusion_target


def mirror_plane(selection, shape, feature_id=None, names=None, results=None):
    if not isinstance(selection, dict) or selection.get('kind') not in ('face', 'plane'):
        raise ValueError('Select a planar face or construction plane.')
    geom = extrusion_target(selection, shape, feature_id, names, results)
    if isinstance(geom, cad.Plane):
        return geom
    if isinstance(geom, cad.Face) and geom.geom_type == cad.GeomType.PLANE:
        return cad.Plane(geom.center(), z_dir=geom.normal_at())
    raise ValueError('Mirror requires a planar face.')
