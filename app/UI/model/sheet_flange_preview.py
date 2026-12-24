"""Section dimensions of a successfully rebuilt ordinary Edge Flange."""
from dataclasses import dataclass
from math import cos, radians, sin

import build123d as cad

from UI.model.sheet_edge_flange import FLANGE_HEIGHT_DATUM
from UI.model.sheet_unfold import sheet_source_frame


@dataclass(frozen=True)
class FlangeHeightWitness:
    datum: str
    stock: cad.Vector
    projected_tip: cad.Vector
    tip: cad.Vector

    @property
    def height(self):
        return (self.projected_tip - self.stock).length


@dataclass(frozen=True)
class FlangePreviewSection:
    root: cad.Vector
    across: cad.Vector
    rise: cad.Vector
    outer_radius: float
    signed_angle: float
    straight_length: float
    thickness: float
    height_datum: str | None

    @property
    def height(self):
        if self.height_datum is None:
            return None
        theta = radians(abs(self.signed_angle))
        depth = self.thickness if self.height_datum == 'inner' else 0.
        stock = self.root + self.rise * depth
        tip_axis = self.rise * cos(theta) - self.across * sin(theta)
        tip = self.tip + tip_axis * depth
        projected = stock + self.rise * (tip - stock).dot(self.rise)
        return FlangeHeightWitness(self.height_datum, stock, projected, tip)

    def bend_point(self, fraction):
        theta = radians(abs(self.signed_angle)) * fraction
        return self.root + self.outer_radius * (self.across * sin(theta) + self.rise * (1. - cos(theta)))

    @property
    def tip(self):
        theta = radians(abs(self.signed_angle))
        return self.bend_point(1.) + self.straight_length * (self.across * cos(theta) + self.rise * sin(theta))


def flange_preview_section(graph, feature_id):
    """Use the accepted candidate's resolved scope, not the editor's raw text."""
    feature = graph.feature_step(feature_id)
    if feature is None or feature_id not in graph.results:
        raise ValueError('The flange preview has no rebuilt sheet.')
    frame = sheet_source_frame(graph.feature_step(feature.input_id), feature, graph.results, graph.values_for, .5)
    spec = frame.spec
    # On a sheet with relief at both ends, half of the full span is
    # always within the surviving straight segment and bend.
    cross_section = frame.edge + frame.span * (.5 * spec.width)
    return FlangePreviewSection(cross_section, frame.across, frame.rise, spec.radius + spec.thickness,
                                spec.angle if spec.direction == 'positive' else -spec.angle, spec.straight,
                                spec.thickness, feature.parameters.get(FLANGE_HEIGHT_DATUM))
