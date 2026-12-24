"""Unpickable outlines for an explicitly selected projection face."""
from UI.model.sketch_projection_support import projection_support_faces

MAX_OUTLINED_EDGES = 144
MAX_FOCUSED_FACE_EDGES = 64


class ProjectionSupportOverlay:
    def __init__(self, manager):
        self.manager = manager
        self.outlines = {}
        self.signature = None

    def clear(self, *, render=True):
        had_actors = bool(self.outlines)
        for actors in self.outlines.values():
            for actor in actors:
                self.manager.plotter.remove_actor(actor, render=False)
        self.outlines.clear()
        self.signature = None
        if had_actors and render:
            self.manager.plotter.render()

    def refresh(self, graph, choices, active, focus=None, hover=None):
        selected = tuple(choices)
        transient = hover if hover not in selected else None
        candidates = list(selected)
        if transient is not None:
            candidates.append(transient)
        involved = dict.fromkeys(feature for feature, _ in candidates)
        shapes = tuple((feature, id(graph.results.get(feature))) for feature in involved)
        signature = (id(graph), selected, active, focus, transient, shapes)
        if self.signature == signature:
            return
        self.clear(render=False)
        self.signature = signature
        if focus in candidates:
            candidates.remove(focus)
            candidates.insert(0, focus)
        total = 0
        per_target = {}
        for choice in candidates:
            feature, index = choice
            if feature not in per_target:
                per_target[feature] = projection_support_faces(graph.results.get(feature))
            faces = per_target[feature]
            if not 0 <= index < len(faces):
                continue
            edges = tuple(faces[index].edges())
            if not edges or len(edges) > MAX_FOCUSED_FACE_EDGES or total + len(edges) > MAX_OUTLINED_EDGES:
                continue
            focused = choice == focus
            temporary = choice == transient
            color = '#ddab62' if temporary else '#ad88df' if focused else '#40a6ae'
            width = 5 if focused else 3 if feature == active else 2
            opacity = 1. if focused or feature == active else .52
            actors = []
            for edge in edges:
                actor = self.manager.draw_sketch_edge(edge, color, width, pickable=False)
                actor.GetProperty().SetOpacity(opacity)
                actors.append(actor)
            total += len(actors)
            self.outlines[choice] = actors
        self.manager.plotter.render()


class ProjectionVectorArrow:
    """A non-selectable world-space arrow pinned to the authored source point."""

    def __init__(self, manager):
        self.manager = manager
        self.actors = []
        self.signature = None
        self.tip = None

    def clear(self, *, render=True):
        had_actors = bool(self.actors)
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.signature = self.tip = None
        if had_actors and render:
            self.manager.plotter.render()

    def refresh(self, edge, direction):
        import build123d as cad

        origin = edge.position_at(.5)
        try:
            vector = cad.Vector(direction).normalized()
        except (TypeError, ValueError, RuntimeError):
            self.clear()
            return
        camera = self.manager.plotter.camera
        model_scale = float(camera.parallel_scale)
        length = max(edge.length * .08, min(edge.length * .38, model_scale * .24))
        if length <= 1.e-5:
            self.clear()
            return
        signature = (tuple(origin), tuple(vector), length)
        if signature == self.signature:
            return
        self.clear(render=False)
        self.signature = signature
        self.tip = tip = origin + vector * length
        frame_axes = (cad.Vector(1., 0., 0.), cad.Vector(0., 1., 0.), cad.Vector(0., 0., 1.))
        seed = min(frame_axes, key=lambda axis: abs(axis.dot(vector)))
        lateral = vector.cross(seed).normalized()
        other = vector.cross(lateral).normalized()
        base = tip - vector * (length * .25)
        pairs = [(origin, tip)]
        pairs.extend((tip, base + sign * length * .12 * wing) for wing in (lateral, other) for sign in (-1., 1.))
        self.actors = [self.manager.draw_sketch_edge(cad.Edge.make_line(a, b), '#69a9e5', 3, pickable=False)
                       for a, b in pairs]
        self.manager.plotter.render()


class ProjectionDirectionWitnessOverlay:
    """Outline the referenced model face or edge without affecting hit tests."""

    def __init__(self, manager):
        self.manager = manager
        self.selection = None
        self.actors = []

    def clear(self, *, render=True):
        changed = bool(self.actors)
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.selection = None
        if changed and render:
            self.manager.plotter.render()

    def refresh(self, feature_id, style, model, graph):
        from UI.model.sketch_projection_model_direction import resolve_model_direction

        shape = graph.results.get(feature_id)
        owners = graph.body_names.get(feature_id)
        selection = (feature_id, style, model, id(shape), owners)
        if selection == self.selection:
            return
        self.clear(render=False)
        self.selection = selection
        try:
            _, geometry = resolve_model_direction(model, feature_id, shape, owners)
            edges = (geometry,) if model['reference'].get('kind') == 'edge' else tuple(geometry.edges())
        except (ValueError, RuntimeError):
            self.manager.plotter.render()
            return
        if 0 < len(edges) <= MAX_FOCUSED_FACE_EDGES:
            self.actors = [self.manager.draw_sketch_edge(edge, '#73bde9', 4, pickable=False) for edge in edges]
        self.manager.plotter.render()
