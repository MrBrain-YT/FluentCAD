"""Resolve a native Loft section, retaining its original source identity."""
import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.parametric_sketch import ParametricSketch


def loft_section_source(selection):
    if not isinstance(selection, dict):
        raise ValueError('Choose a sketch profile or a planar solid face for Loft.')
    sketch_id = selection.get('sketch_id')
    if 'face_reference' not in selection and isinstance(sketch_id, str) and sketch_id:
        return sketch_id
    ref = selection.get('face_reference')
    identity = ref.get('feature_id') if isinstance(ref, dict) else None
    if (set(selection) != {'face_reference'} or not isinstance(identity, str) or not identity
            or ref.get('kind') != 'face'):
        raise ValueError('Choose a stable planar solid face for the Loft section.')
    return identity


def loft_face_selection(shape, feature_id, names, index):
    faces = list(shape.faces())
    if type(index) is not int or not 0 <= index < len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
        raise ValueError('Choose a planar solid face for the Loft section.')
    return {'face_reference': make_reference(feature_id, shape, 'face', index, names, body_frame=True)}


def resolve_loft_section(selection, source, body_names=()):
    identity = loft_section_source(selection)
    if 'face_reference' in selection:
        if not hasattr(source, 'solids') or not source.solids():
            raise ValueError('The selected Loft face has no existing solid.')
        index = resolve_reference(selection['face_reference'], source, identity, body_names=body_names)
        face = source.faces()[index]
        if face.geom_type != cad.GeomType.PLANE:
            raise ValueError('The selected Loft face is no longer planar.')
        return index, face, None
    if not isinstance(source, ParametricSketch):
        raise ValueError('The selected Loft profile has no planar sketch.')
    from UI.model.feature_graph import sketch_profile_index

    index = sketch_profile_index(source, selection)
    return index, source.profiles[index], source


def loft_native_rims(face):
    # Outer face reference is stable. Do not assign arbitrary identities to
    # several holes just from OCC child-wire order. They still build normally.
    return [('native-face-outer', cad.Face(face.outer_wire())),
            *((None, cad.Face(wire)) for wire in face.inner_wires())]
