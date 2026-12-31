"""Direct manipulation of a solved slider follower and its supporting joint."""
import build123d as cad

from UI.model.linked_joint_animation import _Endpoint
from UI.model.rigid_joint import SLIDER_LIMITS, validate_slider_limits
from UI.model.tangent_contact_geometry import MAX_CONTACT_TRAVEL, solve_contact
from UI.model.tangent_drive import TangentDrive
from UI.model.tangent_relationship import _face


class TangentDrag:
    """Resolve contact on just two faces during motion and verify on capture."""

    def __init__(self, graph, relation, picked):
        self.graph = graph
        self.drive = drive = TangentDrive(graph, relation.id)
        start = drive.start
        self.support = _Endpoint(graph, drive.driver, 'drive')
        self.groups = (self.support.indices, start.indices)
        if picked not in drive.changed or set(self.groups[0]).intersection(self.groups[1]):
            raise ValueError('The selected component cannot drive this tangent relationship.')
        self.target = int(picked in start.indices)
        self.initial = (drive.initial,)
        self.bounds = ((drive.minimum, drive.maximum),)
        self.angular = (not drive.linear,)
        self.periodic = (not drive.linear and not drive.driver.parameters.get('motion_limits'),)
        follower = graph.feature_step(start.follower)
        limits = validate_slider_limits(follower.parameters.get(SLIDER_LIMITS))
        self.low = limits.get('minimum', -MAX_CONTACT_TRAVEL)
        self.high = limits.get('maximum', MAX_CONTACT_TRAVEL)
        source = graph.results[start.base_id]
        names = graph.body_names[start.base_id]
        self.head, self.surface = (_face(source, start.base_id, names, ref)
                                   for ref in (start.recipe.moving_face, start.recipe.support_face))

    def coordinates(self, values):
        start = self.drive.start
        support = self.support.relative_location(values[0])
        contact = solve_contact(self.head, self.surface.moved(support), start.axis,
                                start.recipe.branch, fit=start.recipe.fit)
        travel = start.initial + contact.delta
        if not self.low - 1.e-9 <= travel <= self.high + 1.e-9:
            raise ValueError('The tangent position lies outside the saved Slider limits.')
        return support, cad.Pos(*tuple(start.axis * (travel - start.travel)))

    def capture(self, values):
        # The independent CAD replay also checks finite face overlap and
        # body interference, which are not implied by the contact equation.
        review = self.drive.review(values[0])
        _, shown = self.coordinates(values)
        expected = self.drive.start.axis * (review.contact.travel - self.drive.start.travel)
        if (shown.position - expected).length > 1.e-7:
            raise ValueError('The reviewed tangent drive no longer matches the assembly.')
        return review.candidate
