"""Render exact faces and open shells without making them solid targets."""

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_plane_mosaic import FORM_MOSAIC_KIND
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.form_bridge_quilt import FORM_BRIDGE_QUILT_KIND
from UI.model.form_chain_surface import FORM_CHAIN_SHELL_KIND, FORM_CHAIN_SURFACE_KIND
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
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
        self.catalog = ()
        self.form_outputs = {}

    def sync(self, graph, end=None):
        self.timeline_end = end
        bodies = graph.surface_body_steps() if graph is not None else ()
        self.catalog = tuple((identity, name) for index, identity, name, _ in bodies if end is None or index <= end)
        visible_history = tuple((identity, result) for index, identity, _, result in bodies
                                if end is None or index <= end)
        face_copies = {identity: step.input_id for identity, result in visible_history
                       if result.operation in (FORM_PLANE_OUTPUT_KIND, FORM_BRIDGE_OUTPUT_KIND)
                       and (step := graph.feature_step(identity)) is not None}
        self.form_outputs = {identity: (source,) for identity, source in face_copies.items()}
        for identity, result in visible_history:
            if isinstance(result, SewnSurfaceBody) and result.operation in (FORM_BRIDGE_QUILT_KIND,FORM_BRIDGE_CHAIN_KIND,FORM_MOSAIC_KIND,FORM_T_JUNCTION_KIND):
                # Visibility is presentation-only. A larger chain covers
                # exact constituent copies and wholly contained small quilts,
                # not an independent downstream trim or offset.
                members=set(result.source_ids)
                aliases=tuple(key for key,source in face_copies.items() if source in members)
                small=tuple(key for key, other in visible_history if key!=identity
                            and result.operation==FORM_BRIDGE_CHAIN_KIND
                            and isinstance(other,SewnSurfaceBody) and other.operation==FORM_BRIDGE_QUILT_KIND
                            and set(other.source_ids)<members)
                self.form_outputs[identity] = (*result.source_ids,*aliases,*small)
        for identity, result in visible_history:
            if not isinstance(result, SewnSurfaceBody) or result.operation != FORM_CHAIN_SHELL_KIND:
                continue
            step = graph.feature_step(identity)
            parent = step.input_id
            aliases = tuple(key for key, other in visible_history
                            if other.operation == FORM_CHAIN_SURFACE_KIND
                            and (face := graph.feature_step(key)).input_id == parent
                            and face.parameters.get('source_face_id') in result.source_ids)
            self.form_outputs[identity] = (parent, *self.form_outputs.get(parent, ()), *aliases)
        rows = self.visible_rows()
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

    def visible_rows(self):
        covered = {source for output, sources in self.form_outputs.items() if output not in self.hidden
                   for source in sources}
        return tuple((identity, name, identity not in self.hidden and identity not in covered)
                     for identity, name in self.catalog)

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
        previous = {key: shown for key, _, shown in self.rows}
        if identity not in previous or previous[identity] == visible:
            return False
        if visible:
            self.hidden.discard(identity)
            # Selecting the source eye swaps the representation, not the
            # model. Both historical surfaces remain independently editable.
            self.hidden.update(output for output, sources in self.form_outputs.items() if identity in sources)
        else:
            self.hidden.add(identity)
        self.rows = self.visible_rows()
        for key, _, shown in self.rows:
            if shown != previous[key]:
                self.actors[key].SetVisibility(shown)
        return True
