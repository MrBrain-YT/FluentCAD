"""Transactional native pose review for a tangent relationship's supporting joint."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND
from UI.model.motion_link import scalar_coordinate
from UI.model.rigid_joint import (MAX_JOINT_GAP_MM, drive_revolute_joint, drive_slider_joint,
                                  validate_revolute_limits, validate_slider_limits)
from UI.model.tangent_relationship import live_tangent_position

_REVIEW_RANGE = 'The driver position is outside its saved limits.'


@dataclass(frozen=True)
class TangentDrivePose:
    coordinate: float
    candidate: object
    contact: object
    moved_indices: tuple[int, ...]


class TangentDrive:
    """Preview and capture the one exact valid driven pose without editing live state."""

    def __init__(self, graph, identity):
        self.graph = graph
        self.revision = graph.to_data()
        self.identity = identity
        self.start = live_tangent_position(graph, identity)
        self.driver = graph.feature_step(self.start.driver)
        if self.driver is None or self.driver.kind not in (SLIDER_JOINT_KIND, REVOLUTE_JOINT_KIND):
            raise ValueError('This tangent relationship has a fixed support, not a drive joint.')
        self.linear = self.driver.kind == SLIDER_JOINT_KIND
        self.coordinate = scalar_coordinate(self.driver.kind)
        self.initial = self.driver.parameters[self.coordinate]
        settings = self.driver.parameters.get('motion_limits')
        if self.linear:
            limits = validate_slider_limits(settings)
            defaults = -MAX_JOINT_GAP_MM, MAX_JOINT_GAP_MM
        else:
            limits = validate_revolute_limits(settings)
            defaults = (-360., 360.) if limits else (-179.999999999, 180.)
        self.minimum = limits.get('minimum', defaults[0])
        self.maximum = limits.get('maximum', defaults[1])
        self.support_group = frozenset(self.driver.parameters['members'])
        self.names = graph.body_names[graph.latest_solid_id]
        if not self.support_group <= set(self.names):
            raise ValueError('The driver bodies are no longer available for preview.')
        self.changed = tuple(sorted(set(self.start.indices).union(i for i, label in enumerate(self.names)
                                                                  if label in self.support_group)))

    def check_current(self, graph):
        if graph is not self.graph or graph.to_data() != self.revision:
            raise ValueError('The assembly changed. Reopen Tangent Drive.')

    def review(self, coordinate):
        self.check_current(self.graph)
        if type(coordinate) not in (int, float) or not math.isfinite(coordinate) or not (
                self.minimum <= coordinate <= self.maximum):
            raise ValueError(_REVIEW_RANGE)
        if coordinate == self.initial:
            return TangentDrivePose(float(coordinate), self.graph, self.start, ())
        drive = drive_slider_joint if self.linear else drive_revolute_joint
        ready = drive(self.graph, self.driver.id, coordinate)
        if (ready.latest_solid_id != self.graph.latest_solid_id
                or ready.body_names.get(ready.latest_solid_id) != self.names):
            raise ValueError('The reviewed tangent drive did not preserve the assembly identity.')
        result = live_tangent_position(ready, self.identity)
        original, changed = self.graph.latest_solid.solids(), ready.latest_solid.solids()
        if (len(original) != len(changed)
                or any(not before.is_same(after) for i, (before, after) in enumerate(zip(original, changed, strict=True))
                       if i not in self.changed)):
            raise ValueError('The reviewed tangent drive changed an unrelated body.')
        actual = ready.feature_step(self.driver.id).parameters[self.coordinate]
        if abs(actual - coordinate) > 1.e-9:
            raise ValueError(_REVIEW_RANGE)
        moved = tuple(i for i in self.changed
                      if not cad.Plane(original[i].location) == cad.Plane(changed[i].location))
        return TangentDrivePose(float(coordinate), ready, result, moved)

    def capture(self, graph, pose):
        self.check_current(graph)
        if not isinstance(pose, TangentDrivePose):
            raise ValueError('Preview a valid tangent position first.')
        # Re-evaluate the exact pose before accepting a supplied review. The
        # reviewed geometry must agree with the saved assembly inputs.
        checked = self.review(pose.coordinate)
        if (checked.candidate.to_data() != pose.candidate.to_data()
                or abs(checked.contact.travel - pose.contact.travel) > 1.e-8
                or (checked.contact.contact.point - pose.contact.contact.point).length > 1.e-7):
            raise ValueError('The reviewed tangent drive no longer matches the assembly.')
        return checked.candidate
