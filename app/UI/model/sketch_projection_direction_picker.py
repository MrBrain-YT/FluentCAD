"""Pick only the explicitly offered model feature for an Along Vector reference."""
from UI.model.edge_selection import face_edge_indices
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.sketch_projection_model_direction import model_direction_choices
from UI.model.sketch_projection_support import projection_support_faces, projection_support_shape


class SketchProjectionDirectionPicker:
    def __init__(self, manager, feature_id, shape, kind):
        self.manager, self.feature_id = manager, feature_id
        self.shape, self.kind = shape, kind
        self.choices = {index for option, index in model_direction_choices(shape) if option == kind}
        if not self.choices:
            raise ValueError('No supported model geometry of this type can be picked.')
        self.mesh = b123d_to_pro_mesh(projection_support_shape(shape))
        self.actor = manager.plotter.add_mesh(self.mesh, name=f'projection_direction:{id(self)}',
                                               color='#5f93bc', opacity=.34, pickable=True,
                                               reset_camera=False, render=False)
        self.outline = []
        self.choice = None
        manager.refresh_camera_clipping()
        manager.plotter.render()

    def picked(self):
        picker = self.manager._pick_actor([self.actor], tolerance=.008)
        if picker is None or not 0 <= picker.GetCellId() < self.mesh.n_cells:
            return None
        index = int(self.mesh.cell_data['face_id'][picker.GetCellId()])
        if self.kind == 'model_edge':
            edges, indices = face_edge_indices(self.shape, index)
            index = self.manager._nearest_edge(edges, indices)
        return index if index in self.choices else None

    def clear_preview(self, *, render=True):
        previous = bool(self.outline)
        for actor in self.outline:
            self.manager.plotter.remove_actor(actor, render=False)
        self.outline.clear()
        self.choice = None
        if previous and render:
            self.manager.plotter.render()

    def hover(self):
        index = self.picked()
        if index == self.choice:
            return
        self.clear_preview(render=False)
        self.choice = index
        if index is not None:
            if self.kind == 'model_face':
                edges = projection_support_faces(self.shape)[index].edges()
            else:
                edges = (self.shape.edges()[index],)
            self.outline = [self.manager.draw_sketch_edge(edge, '#dfb677', 4, pickable=False)
                            for edge in tuple(edges)[:64]]
        self.manager.plotter.render()

    def close(self):
        self.clear_preview(render=False)
        self.manager.plotter.remove_actor(self.actor, render=False)
        self.manager.plotter.render()
