"""Transactional proof and viewport session for reviewed sketch relations."""

from dataclasses import dataclass, replace
import math

import build123d as cad
import numpy as np

from UI.model.feature_graph import FeatureGraph, RebuildError
from UI.model.sketch_relation_proposals import (
    ANGLE_LIMIT, ANGLES_AND_GAPS, DATUM, DIMENSION, DISTANCE_LIMIT, MAX_CURVES, MAX_POINTS,
    contact_still_finite, propose_relations, review_curve, stable_curve_change,
)

READY = 'Will apply'
EXISTS = 'Already defined'
NO_FREEDOM = 'No freedom removed'
CONFLICT = 'Conflicts with the sketch'
UNRELATED = 'Would change unselected geometry'
TRAVEL = 'Movement exceeds review tolerance'
LOST = 'Would break a dependent operation'
NOT_FINITE = 'Contact leaves the finite curve'
STALE = 'The sketch changed. Reopen automatic review.'
MAX_REVIEW = 64
SIZE_FAMILIES = (DIMENSION,ANGLES_AND_GAPS,DATUM)
SOLVED_TOL = 1.e-6
PREVIEW_COLOR = '#45d5ad'
HELD = '#f1b35a'


def _normalize_operand(kind, operand, offset):
    if not isinstance(operand, (tuple,list)):
        return operand
    ref = tuple(operand)
    if kind in ('horizontal','vertical','parallel','perpendicular','collinear','equal_length',
                'tangent_line_circle','tangent_line_arc') and len(ref) == 2:
        if offset == 0 or kind in ('parallel','perpendicular','collinear','equal_length'):
            return tuple(sorted(ref))
    return ref


def _constraint_key(kind, operands):
    values = tuple(_normalize_operand(kind, value,i) for i,value in enumerate(operands))
    reorderable = {'coincident','parallel','perpendicular','collinear','equal_length','equal_radius',
                   'equal_radius_arc_arc','concentric','concentric_arc_arc','tangent_circles_external',
                   'tangent_circles_internal','distance','horizontal_distance','vertical_distance'}
    if kind in reorderable:
        values = tuple(sorted(values,key=repr))
    return kind, values


def _dependent_blocked(baseline, candidate):
    return bool(candidate.blocked.keys() - baseline.blocked.keys() or any(
        issues.keys() - baseline.link_issues.get(key, {}).keys()
        for key, issues in candidate.link_issues.items()))


def _state(graph, sketch):
    geometry = graph.results.get(sketch)
    state = getattr(geometry,'constraint_status',None)
    if state is None or state.status == 'conflict':
        raise ValueError('Open a solved named sketch for automatic review.')
    return state


@dataclass(frozen=True)
class ReviewDecision:
    proposal: object
    status: str
    removed: int = 0


@dataclass(frozen=True)
class ReviewResult:
    graph: FeatureGraph
    decisions: tuple[ReviewDecision, ...]
    remaining_before: int
    remaining_after: int

    @property
    def accepted(self):
        return tuple(item.proposal for item in self.decisions if item.removed)


def _sketch_feature(graph, sketch):
    item = graph.feature_step(sketch)
    if item is None or item.kind != 'planar_sketch':
        raise ValueError('Open a solved named sketch for automatic review.')
    return item


def _judge(original_graph, original, current_state, test, after, accepted, step, distance, locked):
    if _dependent_blocked(original_graph, test):
        return LOST, 0
    removed = current_state.degrees_of_freedom - after.degrees_of_freedom
    if after.status == 'conflict':
        return CONFLICT, 0
    if removed <= 0:
        return NO_FREEDOM, 0
    if original.points.keys() != after.points.keys() or original.radii.keys() != after.radii.keys():
        return UNRELATED, 0
    points = frozenset().union(step.affected_points, *(item.affected_points for item in accepted))
    locked = locked.union(*(item.reference_points for item in (*accepted,step)))
    radii = frozenset().union(step.affected_radii, *(item.affected_radii for item in accepted))
    if (any(np.linalg.norm(after.points[n]-p)>SOLVED_TOL for n,p in original.points.items() if n not in points or n in locked)
            or any(abs(after.radii[n]-r)>SOLVED_TOL for n,r in original.radii.items() if n not in radii)):
        return UNRELATED, 0
    if step.category in SIZE_FAMILIES:
        # A proposed driving size records the pose. Selecting it must not
        # resize or shift any of the preceding solved geometry.
        if (any(np.linalg.norm(after.points[n]-p)>SOLVED_TOL for n,p in current_state.points.items())
                or any(abs(after.radii[n]-r)>SOLVED_TOL for n,r in current_state.radii.items())):
            return TRAVEL, 0
    if (any(np.linalg.norm(after.points[n]-original.points[n]) > distance+SOLVED_TOL for n in points)
            or any(abs(after.radii[n]-original.radii[n]) > distance+SOLVED_TOL for n in radii)):
        return TRAVEL, 0
    reviewed_curves = set(curve for proposal in (*accepted,step) for curve in proposal.curves)
    if any(not stable_curve_change(curve,original,after,distance+SOLVED_TOL) for curve in reviewed_curves):
        return TRAVEL,0
    for proposal in (*accepted, step):
        try:
            if not contact_still_finite(proposal,after):
                return NOT_FINITE,0
        except (ValueError, KeyError, np.linalg.LinAlgError):
            return NOT_FINITE,0
    return READY,removed


def protected_shared_points(entities,curves,explicit=()):
    """Lock named endpoints shared with visible or hidden unreviewed shapes."""
    reviewed = {(curve.index,curve.segment) for curve in curves}
    affected = set().union(*(curve.named_points for curve in curves))
    locked = set()
    for i,entity in enumerate(entities):
        names = entity.get('points',())
        names = names if isinstance(names,(list,tuple)) else ()
        if entity.get('type')=='line':
            for j,(a,b) in enumerate(zip(names,names[1:])):
                if (i,j) not in reviewed:
                    locked.update(name for name in (a,b) if isinstance(name,str))
            continue
        if (i,0) not in reviewed:
            locked.update(name for name in (*names,entity.get('center')) if isinstance(name,str))
    return frozenset((affected&locked)-set(explicit))


def prove_relations(graph, sketch, proposals, *, distance=DISTANCE_LIMIT, locked_points=()):
    """Prove the selected bundle in order; an invalid row never leaks into it."""
    proposals = tuple(proposals)
    if not math.isfinite(distance) or not .001 <= distance <= .5 or len(proposals) > MAX_REVIEW:
        raise ValueError('Review at most sixty-four relations with a valid movement tolerance.')
    feature = _sketch_feature(graph,sketch)
    state = original = _state(graph,sketch)
    current = graph
    locked = frozenset(locked_points)
    applied,decisions = [],[]
    params = feature.parameters
    for step in proposals:
        constraints = params.get('constraints',[])
        key = _constraint_key(step.kind,step.operands)
        if any(not entry.get('driven') and _constraint_key(entry['kind'],entry['entities']) == key
               for entry in constraints):
            decisions.append(ReviewDecision(step,EXISTS))
            continue
        draft = {**params,'constraints':[*constraints,step.entry]}
        try:
            test = current.replacing(replace(feature,parameters=draft))
            after = _state(test,sketch)
        except (ValueError, RuntimeError, KeyError) as exc:
            status = LOST if isinstance(exc,RebuildError) and getattr(exc,'feature_id',sketch) != sketch else CONFLICT
            decisions.append(ReviewDecision(step,status))
            continue
        status,removed = _judge(graph,original,state,test,after,applied,step,distance,locked)
        decisions.append(ReviewDecision(step,status,removed))
        if removed:
            applied.append(step)
            current,state,params = test,after,draft
    return ReviewResult(current,tuple(decisions),original.degrees_of_freedom,state.degrees_of_freedom)


def _matches_drawn_curve(curve, edge, manager, state):
    """Reject implicit trimmed spans instead of constraining a hidden support."""
    if curve.kind == 'circle':
        radius = state.radii.get(curve.refs[1],0.)
        return (radius>0. and edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed
                and math.isclose(edge.length, math.tau*radius, rel_tol=1.e-7, abs_tol=SOLVED_TOL))
    kind = cad.GeomType.LINE if curve.kind == 'line' else cad.GeomType.CIRCLE
    if edge.geom_type != kind:
        return False
    actual = [np.asarray(tuple(edge.position_at(t))) for t in (0.,1.)]
    intended = [manager.get_global_pos_in_sketch(state.points[name]) for name in curve.ends]
    return (any(all(np.linalg.norm(a-b)<=SOLVED_TOL for a,b in zip(actual,witness))
                for witness in (intended,list(reversed(intended))))
            and (curve.kind != 'arc' or edge.distance_to(cad.Vertex(*manager.get_global_pos_in_sketch(
                 state.points[curve.refs[2]]))) <= SOLVED_TOL))



def _owned_points(entity):
    points = entity.get('points',())
    points = points if isinstance(points,(list,tuple)) else ()
    return tuple(name for name in (*points,entity.get('center')) if isinstance(name,str))


def collect_review_selection(manager,*,whole=False):
    """Map the current visible editable scene selection to exact operands."""
    graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
    feature = _sketch_feature(graph,sketch_id)
    entities = feature.parameters.get('entities',[])
    state = _state(graph,sketch_id)
    points = set()
    candidates = manager.history_point_actors if whole else manager._selected_sketch_points()
    for name in candidates:
        actor = manager.history_point_actors.get(name)
        if isinstance(name,str) and name in state.points and actor is not None and actor.GetVisibility():
            points.add(name)
    curves = set()
    actors = manager.history_segment_actors if whole else manager._selected_sketch_segment_actors()
    for actor in actors:
        index, segment, edge, editable = manager.history_segment_actors[actor]
        if editable and actor.GetVisibility():
            if ((curve := review_curve(entities,index,segment)) is not None
                    and _matches_drawn_curve(curve,edge,manager,state)):
                curves.add(curve)
    if whole:
        owned = {name for item in entities for name in _owned_points(item)}
        visible = {index for actor,(index,_,_,_) in manager.history_segment_actors.items()
                   if index>=0 and actor.GetVisibility()}
        visible_points = {name for index in visible if index<len(entities) for name in _owned_points(entities[index])}
        points.difference_update(owned-visible_points)
    if len(curves) > MAX_CURVES or len(points) > MAX_POINTS:
        raise ValueError('Select no more than 48 native curves and 64 visible points for one review.')
    return tuple(sorted(curves)),tuple(sorted(points))


class SketchRelationReviewSession:
    command = 'review_sketch_relations'

    def __init__(self,manager,translate=None):
        self.manager = manager
        self.translate = translate if callable(translate) else lambda value:value
        self.graph = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        self.baseline = self.graph.to_data()
        self.state = _state(self.graph,self.sketch_id)
        self.curves,self.points = collect_review_selection(manager)
        self.original_selection = self.curves,self.points
        self.whole = False
        self.datum_points = self._candidate_datum_points()
        self.options = ()
        self.accepted = ()
        self.result = None
        self.preview = []
        self.show_preview = True
        self.focus = None
        self.closed = False
        self.distance = DISTANCE_LIMIT
        self.angle = ANGLE_LIMIT

    def _candidate_datum_points(self):
        names = set(self.points)
        for curve in self.curves:
            names.update(curve.refs[:1] if curve.kind == 'circle' else curve.ends)
        return tuple(sorted(names&self.state.points.keys()))

    def set_whole(self,whole):
        if not self.current():
            raise ValueError(STALE)
        curves,points = (collect_review_selection(self.manager,whole=True) if whole else self.original_selection)
        self.curves,self.points = curves,points
        self.datum_points = self._candidate_datum_points()
        self.whole = bool(whole)
        self.clear_preview()

    def current(self):
        manager = self.manager
        return (not self.closed and manager.sketch_modifier is self and manager.sketch_editing
                and manager.history_edit_id == self.sketch_id and manager.history_edit_graph is self.graph
                and self.graph.to_data() == self.baseline)

    def options_for(self,families,datum,distance,angle,axis=None):
        self.distance,self.angle = distance,angle
        self.clear_preview()
        self.result = None
        self.accepted = ()
        self.options = propose_relations(self.state,self.curves,self.points,families=tuple(families),
                                         datum=datum,distance=distance,angle=angle,axis=axis)
        self.focus = None
        return self.options

    def review(self,proposals):
        self.clear_preview()
        self.accepted = ()
        self.result = None
        if not self.current():
            return None
        selected = set(proposals)
        entities = _sketch_feature(self.graph,self.sketch_id).parameters.get('entities',[])
        locked = protected_shared_points(entities,self.curves,self.original_selection[1])
        self.result = prove_relations(self.graph,self.sketch_id,
                                      (proposal for proposal in self.options if proposal in selected),
                                      distance=self.distance,locked_points=locked)
        self.accepted = self.result.accepted
        self._draw()
        return self.result

    def _curve_edge(self,curve,state):
        manager = self.manager
        p = lambda name: tuple(manager.get_global_pos_in_sketch(state.points[name]))
        if curve.kind == 'line':
            a,b = map(p,curve.refs)
            return cad.Edge.make_line(a,b)
        if curve.kind == 'arc':
            a,b,m = map(p,curve.refs)
            return cad.Edge.make_three_point_arc(a,m,b)
        center, radius = curve.refs
        plane = cad.Plane(origin=p(center),z_dir=tuple(manager.active_normal))
        return cad.Edge.make_circle(state.radii[radius],plane)

    def _draw(self):
        if self.preview or not self.show_preview or not self.current() or self.result is None or not self.accepted:
            return
        from UI.model.sketch_dimension_session import DimensionActors
        from UI.model.sketch_dimensions import dimension_annotation

        state = _state(self.result.graph,self.sketch_id)
        shown = self.accepted if self.focus not in self.accepted else (self.focus,)
        manager = self.manager
        shapes = sorted(set(curve for proposal in shown for curve in proposal.curves
                            if proposal.category not in SIZE_FAMILIES))
        for curve in shapes:
            try:
                edge = self._curve_edge(curve,state)
            except (ValueError, RuntimeError):
                continue
            self.preview.append(manager.draw_sketch_edge(edge,PREVIEW_COLOR,4,pickable=False))
        datums = ({proposal.points[0] for proposal in shown if proposal.category == DATUM}
                  | {name for proposal in shown for name in proposal.reference_points})
        names = {name for proposal in shown for name in proposal.points}|datums
        for name in sorted(names):
            p = manager.get_global_pos_in_sketch(state.points[name])
            actor = manager.plotter.add_points(p,color=HELD if name in datums else PREVIEW_COLOR,point_size=10,
                                               pickable=False,reset_camera=False,render=False)
            self.preview.append(actor)
        for proposal in shown:
            if proposal.category not in SIZE_FAMILIES:
                continue
            annotation = dimension_annotation(proposal.entry,state,{},getattr(manager,'document_units','mm'),
                                              precision=getattr(manager,'dimension_precision',None))
            self.preview.extend(DimensionActors(manager,annotation,kind=proposal.kind,color=PREVIEW_COLOR).actors)
        manager.plotter.render()

    def set_focus(self,proposal):
        self.clear_preview()
        self.focus = proposal
        self._draw()

    def set_preview(self,value):
        self.show_preview = bool(value)
        self.clear_preview()
        self._draw()

    def clear_preview(self):
        if self.preview:
            for actor in self.preview:
                self.manager.plotter.remove_actor(actor,render=False)
            self.preview.clear()
            self.manager.plotter.render()

    def apply(self):
        return False

    def close(self):
        self.closed = True
        self.clear_preview()

    def refresh_preview(self):
        self.clear_preview()
        self._draw()

    hover = _draw

    def confirm(self):
        if not self.current():
            self.manager.status_callback(self.translate(STALE))
            return False
        if not self.accepted or self.result is None:
            return False
        manager = self.manager
        graph,result_count = self.result.graph,len(self.accepted)
        self.close()
        manager.record_sketch_constraint_change(graph)
        manager.history_edit_graph = graph
        manager.sketch_modifier = None
        manager.history_selection = None
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback(self.translate('Applied sketch relations: {count}.').format(count=result_count))
        return True
