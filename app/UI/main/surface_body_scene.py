"""Render exact faces and open shells without making them solid targets."""

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.native_surface_selection import SurfaceDisplaySource
from UI.model.surface_body import SewnSurfaceBody


class SurfaceBodyScene:
    prefix = 'document-surface-'

    def __init__(self, plotter):
        self.plotter = plotter
        self.hidden = set()
        self.actors = {}
        self.results = {}
        self.rows = ()
        self.timeline_end = None

    def sync(self, graph, end=None):
        self.timeline_end = end
        bodies = graph.surface_body_steps() if graph is not None else ()
        rows = tuple((identity, name, identity not in self.hidden)
                     for index, identity, name, _ in bodies if end is None or index <= end)
        active = {identity for identity, _, visible in rows if visible}
        desired = {identity: result for _, identity, _, result in bodies}
        changed = False
        for identity in self.results.keys() - desired.keys():
            self.plotter.remove_actor(self.actors.pop(identity), render=False)
            changed = True
        for identity, result in desired.items():
            visible = identity in active
            if result is not self.results.get(identity):
                mesh = b123d_to_pro_mesh(result.shell if isinstance(result, SewnSurfaceBody) else result.face)
                actor = self.actors[identity] = self.plotter.add_mesh(
                    mesh, name=f'{self.prefix}{identity}', color='#6cbedd', opacity=.6,
                    pickable=False, reset_camera=False, render=False)
                mapper = actor.GetMapper()
                # A zero offset can sit on the exact original face. Draw it
                # with depth bias rather than moving its geometric position.
                mapper.SetResolveCoincidentTopologyToPolygonOffset()
                mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2., -2.)
                changed = True
            actor = self.actors[identity]
            if actor.GetVisibility() != visible:
                actor.SetVisibility(visible)
                changed = True
        self.results, self.rows = desired, rows
        return changed

    def selection_source(self, graph, identity):
        if graph is None or identity in self.hidden:
            return None
        result = self.results.get(identity)
        actor = self.actors.get(identity)
        if (result is None or graph.results.get(identity) is not result
                or actor is None or not actor.GetVisibility()
                or self.plotter.actors.get(f'{self.prefix}{identity}') is not actor):
            return None
        mesh = actor.GetMapper().GetInput()
        return (SurfaceDisplaySource(identity, result, actor, mesh, mesh.GetMTime())
                if mesh is not None and mesh.GetNumberOfCells() > 0 else None)

    def selection_sources(self, graph):
        return tuple(source for identity, _, shown in self.rows
                     if shown and (source := self.selection_source(graph, identity)) is not None)

    def set_visible(self, identity, visible):
        if identity not in self.actors or (identity not in self.hidden) == visible:
            return False
        if visible:
            self.hidden.discard(identity)
        else:
            self.hidden.add(identity)
        self.actors[identity].SetVisibility(visible)
        self.rows = tuple((key, name, visible if key == identity else prior) for key, name, prior in self.rows)
        return True
