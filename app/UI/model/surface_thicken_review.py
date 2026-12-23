"""Atomic New Body thickening of several independently reviewed surface bodies.

No automatic sewing, union, stock selection, or stock cutting is done by a
batch. Each result gets its existing feature recipe and a separate body ID.
"""

from dataclasses import dataclass

import build123d as cad

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.cylindrical_surface_thicken import (CYLINDRICAL_SECTOR_THICKEN, CYLINDRICAL_THICKEN_KIND,
                                                 SYMMETRIC_CYLINDRICAL_THICKEN_KIND,
                                                 cylindrical_thicken_source)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.freeform_surface_offset import FREEFORM_SUPPORT_TYPES, certified_offset_source
from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND
from UI.model.polygonal_spline_thicken import (
    POLYGON_SPLINE_THICKEN_KIND,PRESERVE_POLYGON_THICKEN_HOLES,certified_polygonal_wall,
)
from UI.model.round_surface_thicken import round_thicken_source
from UI.model.surface_body import ROUND_THICKEN_KIND, THICKEN_KIND, TORUS_THICKEN_KIND, SurfaceBody
from UI.model.toroidal_surface_tools import toroidal_trim

MAX_THICKEN_SOURCES = 12


@dataclass(frozen=True)
class ThickenSource:
    source_id: str
    label: str
    geometry: str
    face: cad.Face
    sector: bool = False

    def feature(self, name, geometry_input_id, value, symmetric):
        if type(symmetric) is not bool:
            raise ValueError('Choose a supported thicken direction.')
        args = {'base_id': geometry_input_id, 'thickness': value}
        if self.geometry == 'Cylindrical':
            kind = SYMMETRIC_CYLINDRICAL_THICKEN_KIND if symmetric else CYLINDRICAL_THICKEN_KIND
            if self.sector:
                args[CYLINDRICAL_SECTOR_THICKEN] = True
        else:
            kind = {'Planar': THICKEN_KIND, 'Toroidal': TORUS_THICKEN_KIND, 'Spline': FREEFORM_THICKEN_KIND,
                    'Polygonal spline':POLYGON_SPLINE_THICKEN_KIND}.get(self.geometry, ROUND_THICKEN_KIND)
            args['symmetric'] = symmetric
            if kind==POLYGON_SPLINE_THICKEN_KIND and self.face.inner_wires():
                args[PRESERVE_POLYGON_THICKEN_HOLES]=True
        return Feature.create(name, kind, args, self.source_id)


def thicken_sources(graph, surface_ids):
    chosen = tuple(surface_ids)
    if graph is None or not 1 <= len(chosen) <= MAX_THICKEN_SOURCES:
        raise ValueError('Choose between 1 and 12 source surfaces.')
    if any(type(identity) is not str for identity in chosen) or len(set(chosen)) != len(chosen):
        raise ValueError('Each exact thicken source must be selected only once.')
    order = {step.id: i for i, step in enumerate(graph.features)}
    plans = []
    for identity in sorted(chosen, key=lambda group: order.get(group, -1)):
        source = graph.results.get(identity)
        if not isinstance(source, SurfaceBody):
            raise ValueError('Choose a single-face surface body, not a sewn shell.')
        face = source.face
        if not face.is_valid:
            raise ValueError('The selected source surface is invalid.')
        sector = False
        if face.geom_type == cad.GeomType.PLANE:
            geometry = 'Planar'
        elif face.geom_type == cad.GeomType.CYLINDER:
            geometry = 'Cylindrical'
            sector = not cylindrical_rectangle(face)[2]
            cylindrical_thicken_source(source, sector=sector)
        elif face.geom_type in (cad.GeomType.CONE, cad.GeomType.SPHERE):
            geometry = 'Conical' if face.geom_type == cad.GeomType.CONE else 'Spherical'
            round_thicken_source(source)
        elif face.geom_type == cad.GeomType.TORUS:
            geometry = 'Toroidal'
            toroidal_trim(face)
        elif face.geom_type in FREEFORM_SUPPORT_TYPES:
            try:
                certified_offset_source(face)
            except ValueError:
                certified_polygonal_wall(face,preserve_holes=bool(face.inner_wires()))
                geometry = 'Polygonal spline'
            else:
                geometry = 'Spline'
        else:
            raise ValueError('Choose planar, cylindrical, conical, spherical, toroidal or supported spline surfaces for this thickness review.')
        plans.append(ThickenSource(identity, graph.feature_name(identity), geometry, face, sector))
    return tuple(plans)


@dataclass(frozen=True)
class ThickenResult:
    graph: FeatureGraph
    features: tuple[Feature, ...]
    outputs: tuple[tuple[int, cad.Solid], ...]


def build_thicken_review(graph, plans, values, names, symmetric):
    """Build and prove a complete separate-wall sequence without replacing stock."""
    plans, values, names = tuple(plans), tuple(values), tuple(names)
    if not 1 <= len(plans) <= MAX_THICKEN_SOURCES or len(plans) != len(values) or len(plans) != len(names):
        raise ValueError('The reviewed surface selection changed.')
    steps = []
    stock_id = graph.latest_solid_id
    previous_id = stock_id
    for index, (source, value, name) in enumerate(zip(plans, values, names, strict=True)):
        if value is not None:
            step = source.feature(name, previous_id, value, symmetric)
            steps.append((index, step))
            previous_id = step.id
    if not steps:
        raise ValueError('Enable at least one source surface.')
    features = tuple(step for _, step in steps)
    candidate = graph.inserting(len(graph.features), features)
    outputs = []
    baseline = graph.latest_solid
    originals = tuple(baseline.solids()) if baseline is not None else ()
    names_so_far = graph.body_names.get(stock_id, ())
    if len(names_so_far) != len(originals):
        names_so_far = (None,) * len(originals)
    earlier = list(originals)

    for index, step in steps:
        body = candidate.results.get(step.id)
        if body is None:
            raise ValueError(candidate.blocked.get(step.id, 'A reviewed thickened solid could not be rebuilt.'))
        if candidate.results.get(step.input_id) is not graph.results[step.input_id]:
            raise ValueError('The thicken review could not retain each exact source.')
        pieces = body.solids()
        names_so_far = (*names_so_far, f'body:{step.id}')
        if (len(pieces) != len(earlier) + 1 or any(not a.is_same(b) for a, b in zip(earlier, pieces))
                or candidate.body_names.get(step.id) != names_so_far):
            raise ValueError('The thicken review could not retain each independent solid.')
        wall = pieces[-1]
        earlier.append(wall)
        outputs.append((index, wall))
    return ThickenResult(candidate, features, tuple(outputs))
