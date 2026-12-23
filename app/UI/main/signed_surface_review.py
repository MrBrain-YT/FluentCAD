"""A display-only native face overlay for a transactional surface preview."""
from uuid import uuid4

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


class SignedSurfaceReview:
    def __init__(self, plotter, feature_id, current):
        self.plotter, self.feature_id, self.current = plotter, feature_id, current
        self.actor_name = f'signed-surface-preview-{uuid4().hex}'
        self.actor = None

    def _remove_owned_actor(self):
        old = self.actor
        self.actor = None
        if old is not None and self.plotter.actors.get(self.actor_name) is old:
            self.plotter.remove_actor(old, render=False)
            return True
        return False

    def __call__(self, graph):
        removed = self._remove_owned_actor()
        if graph is None:
            if removed:
                self.plotter.render()
            return
        try:
            if not self.current():
                raise ValueError('The model changed while editing the surface.')
            result = graph.results.get(self.feature_id)
            if not isinstance(result, (SurfaceBody,SewnSurfaceBody)):
                raise ValueError('The surface could not be rebuilt.')
            mesh = b123d_to_pro_mesh(result.shell if isinstance(result,SewnSurfaceBody) else result.face)
            if mesh.n_cells < 1:
                raise ValueError('The surface did not produce visible preview geometry.')
            self.actor = self.plotter.add_mesh(mesh, name=self.actor_name, color='#f4a62a',
                                              opacity=.62, pickable=False, reset_camera=False, render=False)
            self.actor.UseBoundsOff()
            mapper = self.actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-3., -3.)
        finally:
            self.plotter.render()
