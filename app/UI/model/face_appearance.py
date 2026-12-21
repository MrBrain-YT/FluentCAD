"""Saved visual overrides for independently identifiable solid faces.

The token describes native analytic geometry in the owning body's frame.
Never use tessellation, viewport IDs, or traversal order as saved identity.
A changed or non-unique boundary stays unresolved until the geometry returns.
"""
from collections import Counter
import hashlib
import json
import math
import re

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box

from UI.model.appearance_finish import validate_appearance_finish
from UI.model.appearance_identity import validate_swatch_id
from UI.model.body_appearance import validate_appearance_color

from UI.model.planar_appearance_pattern import MAX_PATTERN_TILES, planar_pattern_frame, validate_planar_pattern
from UI.model.planar_image_pattern import MAX_DOCUMENT_IMAGE_CHARS
from UI.model.round_appearance_pattern import NEW_ROUND_MAPPINGS, CONE_MAPPING, SPHERE_MAPPING, TORUS_MAPPING

MAX_FACE_OVERRIDES = 1024
MAX_FACE_EDGES = 128
MAX_BODY_FACES = 4096
_TOKEN = re.compile('[0-9a-f]{64}', re.ASCII)


def validate_face_appearances(entries):
    if not isinstance(entries, list) or len(entries) > MAX_FACE_OVERRIDES:
        raise ValueError('Invalid face appearances.')
    normalized = []
    seen = set()
    image_chars = 0
    for entry in entries:
        if (not isinstance(entry, dict) or not {'body', 'face'} <= entry.keys()
                or set(entry) - {'body', 'face', 'color', 'swatch', 'finish', 'pattern', 'support'}
                or not {'color', 'pattern'} & entry.keys()
                or ('color' not in entry and {'swatch', 'finish'} & entry.keys())):
            raise ValueError('Invalid face appearance.')
        body, face = entry['body'], entry['face']
        if (not isinstance(body, str) or not body.strip() or len(body) > 4096
                or not body.isprintable()
                or not isinstance(face, str) or _TOKEN.fullmatch(face) is None):
            raise ValueError('Invalid face appearance identity.')
        key = body, face
        if key in seen:
            raise ValueError('Duplicate face appearance identity.')
        seen.add(key)
        style = {'body': body, 'face': face}
        if 'support' in entry:
            if entry['support'] not in NEW_ROUND_MAPPINGS:
                raise ValueError('Invalid round face appearance support.')
            style['support'] = entry['support']
        if 'color' in entry:
            style['color'] = validate_appearance_color(entry['color'])
        if 'pattern' in entry:
            style['pattern'] = validate_planar_pattern(entry['pattern'])
            mapping = style['pattern'].get('mapping')
            if (mapping in NEW_ROUND_MAPPINGS or 'support' in style) and style.get('support') != mapping:
                raise ValueError('The texture mapping does not agree with the round face support.')
            if style['pattern']['kind'] == 'image':
                image_chars += len(style['pattern']['image'])
                if image_chars > MAX_DOCUMENT_IMAGE_CHARS:
                    raise ValueError('Too many embedded face textures. Reduce the number of textured faces.')
        if 'finish' in entry:
            style['finish'] = validate_appearance_finish(entry['finish'])
        if 'swatch' in entry:
            style['swatch'] = validate_swatch_id(entry['swatch'])
        normalized.append(style)
    if sum('pattern' in entry for entry in normalized) > MAX_PATTERN_TILES:
        raise ValueError('Too many patterned faces.')
    return normalized


def replace_face_appearance_color(entries, old, new):
    return validate_face_appearances([
        {**entry, 'color': new} if 'color' in entry and entry['color'] == old and 'swatch' not in entry else entry for entry in entries
    ])


def clear_body_face_appearances(entries, body_ids, targets):
    """Keep other bodies' styles and reject ambiguous occurrence identity."""
    counts = Counter(body_ids)
    names = {body_ids[index] for index in targets
             if 0 <= index < len(body_ids) and counts[body_ids[index]] == 1}
    return [entry if entry['body'] not in names else
            {key: entry[key] for key in ('body', 'face', 'pattern', 'support') if key in entry}
            for entry in entries if entry['body'] not in names or 'pattern' in entry]


def _length(value):
    # Fixed document-unit resolution, independent of camera and part bounds.
    if not math.isfinite(value) or abs(value) > 1.e9:
        raise ValueError('Face geometry exceeds appearance limits.')
    return round(value * 1.e6)


def _xyz(value):
    return tuple(_length(component) for component in value)


def _axis(direction):
    values = _xyz(direction)
    # Canonical unoriented axis for analytic circular supports.
    return min(values, tuple(-value for value in values))


def _curve(edge):
    kind = edge.geom_type
    if kind == cad.GeomType.LINE:
        endpoints = tuple(sorted(_xyz(vertex.center()) for vertex in edge.vertices()))
        if len(endpoints) != 2 or endpoints[0] == endpoints[1]:
            raise ValueError('The face has a degenerate straight boundary.')
        return 'line', endpoints
    if kind != cad.GeomType.CIRCLE:
        raise ValueError('This face has an unsupported boundary curve.')
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    span = abs(adaptor.LastParameter() - adaptor.FirstParameter())
    circle = adaptor.Circle()
    support = _xyz(circle.Location().Coord()), _axis(circle.Axis().Direction().Coord()), _length(circle.Radius())
    if math.isclose(span, math.tau, rel_tol=0, abs_tol=1.e-8):
        return 'circle', support
    if not 1.e-8 < span < math.tau:
        raise ValueError('The face has a degenerate circular boundary.')
    ends = tuple(sorted(_xyz(vertex.center()) for vertex in edge.vertices()))
    if len(ends) != 2 or ends[0] == ends[1]:
        raise ValueError('The face has an ambiguous circular boundary.')
    return 'arc', support, ends, _xyz(edge.position_at(.5)), _length(span)


def _body_frame(body):
    # Booleans may bake the body's translation into its native topology.
    # Use the exact neutralized bounds as an origin, and never call the
    # build123d bounding_box helper here: it clears native triangulations.
    bounds = Bnd_Box()
    local = body.located(cad.Location())
    BRepBndLib.AddOptimal_s(local.wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('This body has no finite appearance frame.')
    minimum, maximum = bounds.Get()[:3], bounds.Get()[3:]
    extents = _xyz(high - low for high, low in zip(maximum, minimum))
    return cad.Pos(*(-value for value in minimum)) * body.location.inverse(), extents


def _token(face, frame, extents):
    if face.geom_type not in (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS):
        return None
    try:
        local = face.moved(frame)
        if local.geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS):
            from UI.model.round_appearance_pattern import round_face_witness

            description = (extents, round_face_witness(local, _length, _xyz))
            return hashlib.sha256(json.dumps(description, separators=(',', ':')).encode('ascii')).hexdigest()
        wires = list(local.wires())
        if not wires or sum(len(wire.edges()) for wire in wires) > MAX_FACE_EDGES:
            return None
        outer = local.outer_wire()
        inside = [wire for wire in wires if not wire.is_same(outer)]
        if len(inside) != len(wires) - 1:
            return None
        boundary = lambda wire: tuple(sorted(_curve(edge) for edge in wire.edges()))
        if local.geom_type == cad.GeomType.PLANE:
            support = 'plane', _xyz(local.normal_at())
        else:
            cylinder = BRepAdaptor_Surface(local.wrapped).Cylinder()
            axis = cylinder.Axis()
            direction = cad.Vector(*axis.Direction().Coord())
            origin = cad.Vector(*axis.Location().Coord())
            point = local.position_at(.5, .5) - origin
            radial = point - direction * point.dot(direction)
            support = ('cylinder', _xyz(origin - direction * origin.dot(direction)),
                       _axis(direction), _length(cylinder.Radius()), local.normal_at(.5, .5).dot(radial) > 0)
        # Area and mass center also distinguish complementary trimmed regions.
        # String encoding of integers is deterministic and independent of locale.
        area = local.area
        if not math.isfinite(area) or not 0 < area <= 1.e18:
            return None
        # The complete neutralized extents also prevent jumping to a
        # translated parallel face after a cut moves the body's minimum.
        description = (extents, support, round(area * 1.e6), _xyz(local.center(cad.CenterOf.MASS)),
                       boundary(outer), tuple(sorted(boundary(wire) for wire in inside)))
        return hashlib.sha256(json.dumps(description, separators=(',', ':')).encode('ascii')).hexdigest()
    except (ValueError, RuntimeError, TypeError, OverflowError):
        return None


class FaceAppearanceIndex:
    """Lazily resolve only requested body IDs in the current exact model."""

    def __init__(self, part, bodies, names, owners):
        self.part = part
        self.bodies = tuple(bodies)
        self.names = tuple(names)
        self.owners = tuple(int(owner) for owner in owners)
        self._face_ids_by_body = {}
        for face, owner in enumerate(self.owners):
            if owner >= 0:
                self._face_ids_by_body.setdefault(owner, []).append(face)
        self.name_to_owner = {}
        for owner, name in enumerate(self.names):
            if name is not None:
                self.name_to_owner[name] = None if name in self.name_to_owner else owner
        self._faces = None
        self._cached = {}

    def _body_index(self, owner):
        if owner in self._cached:
            return self._cached[owner]
        targets = self._face_ids_by_body.get(owner, ())
        tokens = {}
        if 0 <= owner < len(self.bodies) and 0 < len(targets) <= MAX_BODY_FACES:
            body = self.bodies[owner]
            if self._faces is None:
                self._faces = tuple(self.part.faces())
            # Include shared body faces in the ambiguity count, even though
            # the viewport refuses to assign them to an individual owner.
            native = list(body.faces())
            if len(native) <= MAX_BODY_FACES:
                try:
                    frame, extents = _body_frame(body)
                    witness_by_face = {face: _token(face, frame, extents) for face in native}
                except (ValueError, RuntimeError):
                    witness_by_face = {}
                occurrences = Counter(witness_by_face.values())
                for face_id in targets:
                    if (token := witness_by_face.get(self._faces[face_id])) and occurrences[token] == 1:
                        tokens[face_id] = token
        self._cached[owner] = tokens, {token: index for index, token in tokens.items()}
        return self._cached[owner]

    def key(self, face):
        if type(face) is not int or not 0 <= face < len(self.owners):
            return None
        owner = self.owners[face]
        if not 0 <= owner < len(self.names):
            return None
        name = self.names[owner]
        if name is None or self.name_to_owner.get(name) != owner:
            return None
        token = self._body_index(owner)[0].get(face)
        return (name, token) if token else None

    def resolve_face_reference(self, body_id, token):
        """Resolve a certified face to its current owner and exact CAD shape."""
        owner = self.name_to_owner.get(body_id)
        if owner is None:
            return None
        index = self._body_index(owner)[1].get(token)
        return None if index is None else (self.bodies[owner], self._faces[index])

    def _mapping_support(self, index):
        geom = self._faces[index].geom_type
        return {cad.GeomType.CONE: CONE_MAPPING, cad.GeomType.SPHERE: SPHERE_MAPPING,
                cad.GeomType.TORUS: TORUS_MAPPING}.get(geom)

    def resolve_styles(self, entries):
        styles = {}
        for entry in entries:
            owner = self.name_to_owner.get(entry['body'])
            if owner is not None:
                index = self._body_index(owner)[1].get(entry['face'])
                if index is not None and self._mapping_support(index) == entry.get('support'):
                    styles[index] = entry
        return styles

    def resolve(self, entries):
        return {index: entry['color'] for index, entry in self.resolve_styles(entries).items() if 'color' in entry}

    def pattern_frame(self, index, pattern=None):
        from UI.model.cylindrical_appearance_pattern import CYLINDER_MAPPING, cylinder_pattern_frame
        from UI.model.round_appearance_pattern import round_pattern_frame

        if self.key(index) is None:
            raise ValueError('Select an unambiguous flat or regular round face on a modeled solid.')
        face, body = self._faces[index], self.bodies[self.owners[index]]
        round_mapping = self._mapping_support(index)
        mapping = CYLINDER_MAPPING if face.geom_type == cad.GeomType.CYLINDER else round_mapping
        if pattern is not None and pattern.get('mapping') != mapping:
            raise ValueError('The saved texture does not match the selected face support.')
        if round_mapping is not None:
            return round_pattern_frame(face, body)
        return cylinder_pattern_frame(face, body) if mapping == CYLINDER_MAPPING else planar_pattern_frame(face, body)

    def edit_pattern(self, entries, targets, pattern):
        if not targets:
            raise ValueError('Select at least one face.')
        pattern = None if pattern is None else validate_planar_pattern(pattern)
        from UI.model.cylindrical_appearance_pattern import effective_cylinder_pattern

        keys = {}
        for index in targets:
            frame = self.pattern_frame(index) if pattern is not None else None
            key = self.key(index)
            if key is None:
                raise ValueError('Select an unambiguous flat or regular round face on a modeled solid.')
            mapping = getattr(frame, 'mapping', None)
            if pattern is not None and ('repeat_count' in pattern or 'across_seam' in pattern):
                if not getattr(frame, 'can_repeat_seam', False) or not frame.full:
                    raise ValueError('Seamless wrap settings require a complete cylindrical, spherical or toroidal band.')
                effective_cylinder_pattern(frame, pattern)
            keys[key] = mapping, self._mapping_support(index)
        result = {(entry['body'], entry['face']): entry.copy() for entry in entries}
        for body, face in sorted(keys):
            key = body, face
            if pattern is not None:
                mapping, support = keys[key]
                mapped = {name: value for name, value in pattern.items() if name != 'mapping'}
                if mapping is not None:
                    mapped['mapping'] = mapping
                row = result.setdefault(key, {'body': body, 'face': face})
                if support is not None:
                    row['support'] = support
                row['pattern'] = mapped
            elif key in result:
                result[key].pop('pattern', None)
                if 'color' not in result[key]:
                    del result[key]
        return validate_face_appearances(list(result.values()))

    def edit(self, entries, targets, color, *, swatch=None, finish=None):
        if not targets:
            raise ValueError('Select at least one face.')
        if swatch is not None:
            swatch = validate_swatch_id(swatch)
            if color is None:
                raise ValueError('A linked appearance requires its current color.')
        if finish is not None:
            if color is None:
                raise ValueError('An appearance finish requires a color.')
            finish = validate_appearance_finish(finish)
        keys = {}
        for index in targets:
            key = self.key(index)
            if key is None:
                raise ValueError('Select an unambiguous flat or regular round face on a modeled solid.')
            keys[key] = self._mapping_support(index)
        result = {(entry['body'], entry['face']): entry for entry in entries}
        if color is None:
            for key in keys:
                existing = result.pop(key, None)
                if existing and 'pattern' in existing:
                    result[key] = {name: existing[name] for name in ('body', 'face', 'pattern', 'support')
                                   if name in existing}
        else:
            color = validate_appearance_color(color)
            for body, face in sorted(keys):
                style = {'body': body, 'face': face, 'color': color}
                if (support := keys[body, face]) is not None:
                    style['support'] = support
                if 'pattern' in result.get((body, face), {}):
                    style['pattern'] = result[body, face]['pattern']
                if finish is not None:
                    style['finish'] = finish
                if swatch is not None:
                    style['swatch'] = swatch
                result[body, face] = style
        return validate_face_appearances(list(result.values()))
