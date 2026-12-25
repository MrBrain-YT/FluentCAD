"""Persistent native center of a single independent named surface patch."""
import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.conic_face_center import native_conic_face_center
from UI.model.surface_construction_axis import (
    SURFACE_PLANE, curved_surface_selection, planar_surface_selection, resolve_curved_surface,
    resolve_planar_surface_face,
)

SURFACE_CENTER_POINT = 'point_at_independent_surface_center'
SURFACE_CENTER_POINT_ARCHIVE = 625
ROUND_SUPPORTS = frozenset((cad.GeomType.SPHERE, cad.GeomType.TORUS))
SURFACE_CENTER_PROMPT = 'Choose a complete circular or elliptical surface, spherical surface or ring torus.'


def center_witness(face):
    if face.geom_type == cad.GeomType.PLANE:
        center = native_conic_face_center(face)
        return center.point, {'geometry': center.outer, 'opening': center.opening}
    if face.geom_type in ROUND_SUPPORTS:
        from UI.model.construction_geometry import analytic_center

        if face.geom_type == cad.GeomType.TORUS:
            torus = BRepAdaptor_Surface(face.wrapped, True).Torus()
            if torus.MinorRadius() <= 1.e-8 or torus.MajorRadius() - torus.MinorRadius() <= 1.e-8:
                raise ValueError(SURFACE_CENTER_PROMPT)
        return analytic_center(face), {'geometry': face.geom_type.name, 'opening': None}
    raise ValueError(SURFACE_CENTER_PROMPT)


def surface_center_selection(display):
    face = display.native.face
    _, witness = center_witness(face)
    ref = (planar_surface_selection(display) if face.geom_type == cad.GeomType.PLANE
           else curved_surface_selection(display, ROUND_SUPPORTS))
    return {'method': SURFACE_CENTER_POINT, 'references': [ref], 'witness': witness}


def build_surface_center(kind, args, results):
    refs = args.get('references')
    if (kind != 'datum_point' or set(args) != {'method', 'references', 'witness'}
            or not isinstance(refs, (list, tuple)) or len(refs) != 1 or not isinstance(refs[0], dict)):
        raise ValueError(SURFACE_CENTER_PROMPT)
    ref = refs[0]
    face = (resolve_planar_surface_face(ref, results) if ref.get('kind') == SURFACE_PLANE
            else resolve_curved_surface(ref, results, ROUND_SUPPORTS))
    point, witness = center_witness(face)
    if args['witness'] != witness:
        raise ValueError('The center support changed its native boundary type. Pick it again.')
    return point
