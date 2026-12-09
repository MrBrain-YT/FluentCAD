"""Non-selectable exact interference results in the primary and mirrored views."""
from dataclasses import dataclass

import build123d as cad

from UI.model.ModelConverter import b123d_to_pro_mesh


_PALETTE = ('#ee6969', '#fb9e45', '#efda64', '#b57af1', '#69bbf6', '#68cb9f')
_SELECTION = '#63acff'


@dataclass
class _OverlayPart:
    part: object
    contact: bool
    color: str


class InterferenceOverlay:
    """Own only diagnostic props; never rewrite the canonical CAD tessellation."""

    def __init__(self, selection):
        self.selection = selection
        self.plotter = selection.manager.plotter
        self._selection_actor = None
        self.target_ids = frozenset()
        self._rows = {}
        self._result_props = {}
        self._cache = {}
        self._row_order = {}
        self._results = None
        self._body = None
        self._opacity = None
        self._ghosted = False

    def set_targets(self, identities):
        identities = frozenset(identities) & self.selection.visible_body_ids()
        if identities == self.target_ids:
            return
        self.target_ids = identities
        actor = self._selection_actor
        mesh = self.selection.display_bodies(identities)
        if mesh is None or not mesh.n_cells:
            if actor is not None:
                self.plotter.remove_actor(actor, render=False)
                self._selection_actor = None
                self.plotter.render()
            return
        # One mask and one actor for a many-body selection, not one full
        # scan of the model's cell array per selected body.
        if actor is None:
            actor = self._selection_actor = self._add(mesh, 'interference_selection', _SELECTION, opacity=.28)
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-1., -2.)
        else:
            actor.GetMapper().SetInputData(mesh)
        self.plotter.render()

    def _geom(self, record):
        if record.solid is not None:
            return b123d_to_pro_mesh(record.solid), False
        if record.faces:
            # Merge the triangulated face seams and extract only the boundary.
            # Genuine coincident curved faces keep their actual trim outlines.
            compound = cad.Compound(record.faces)
            face_mesh = b123d_to_pro_mesh(compound).clean(tolerance=1.e-9, absolute=True)
            edges = face_mesh.extract_feature_edges(boundary_edges=True, feature_edges=False,
                                                    manifold_edges=False, non_manifold_edges=False)
            if edges.n_lines:
                return edges, True
            return face_mesh, True
        return None, False

    def _data(self, record):
        if record.key not in self._cache:
            mesh, contact = self._geom(record)
            self._cache[record.key] = _OverlayPart(mesh, contact, _PALETTE[self._row_order[record.key] % len(_PALETTE)])
        return self._cache[record.key]

    def _add(self, mesh, name, color, *, opacity=1., contact=False):
        actor = self.plotter.add_mesh(mesh, name=name, color=color, opacity=opacity, lighting=False,
                                      pickable=False, reset_camera=False, render=False,
                                      show_scalar_bar=False, line_width=3. if contact else 1.)
        actor.UseBoundsOff()
        return actor

    def _dim_model(self, enabled):
        current = self.plotter.actors.get('main_part')
        if self._ghosted and (not enabled or current is not self._body):
            self._body.GetProperty().SetOpacity(self._opacity)
            self._ghosted = False
            self._body = self._opacity = None
        if enabled and current is not None and current.GetVisibility():
            if not self._ghosted:
                self._body, self._opacity = current, current.GetProperty().GetOpacity()
                self._ghosted = True
            current.GetProperty().SetOpacity(min(.24, self._opacity))

    def after_display_style(self, actor, *, primary=False):
        if not self._ghosted or actor is None or not actor.GetVisibility():
            return
        prop = actor.GetProperty()
        opacity = prop.GetOpacity()
        if primary and actor is self._body:
            self._opacity = opacity
        prop.SetOpacity(min(.24, opacity))

    def show(self, rows, selected=None, *, show_all=True):
        if rows is not self._results:
            self.clear_results(render=False)
            self._results = rows
            self._rows = {record.key: record for record in rows}
            self._row_order = {record.key: i for i, record in enumerate(rows)}
        visible = set(self._rows) if show_all else {selected} & set(self._rows)
        self._dim_model(bool(visible))
        for key in tuple(self._result_props):
            if key not in visible:
                self.plotter.remove_actor(self._result_props.pop(key), render=False)
        for key in sorted(visible):
            part = self._data(self._rows[key])
            if part.part is None:
                continue
            if key not in self._result_props:
                self._result_props[key] = self._add(part.part, f'interference_result_{key[0]}_{key[1]}',
                                                    part.color, contact=part.contact)
            prop = self._result_props[key].GetProperty()
            if part.contact:
                if part.part.n_lines:
                    prop.SetLineWidth(4. if key == selected else 2.5)
                else:
                    # An untrimmed closed contact surface has no outline.
                    prop.SetOpacity(.52 if key == selected else .38)
            else:
                prop.SetOpacity(1. if key == selected else .87)
        self.plotter.render()

    def clear_results(self, *, render=True):
        changed = bool(self._result_props or self._ghosted)
        for actor in self._result_props.values():
            self.plotter.remove_actor(actor, render=False)
        self._result_props.clear()
        self._dim_model(False)
        self._cache.clear()
        self._row_order.clear()
        self._rows.clear()
        self._results = None
        if render and changed:
            self.plotter.render()

    def bounds(self, key):
        record = self._rows.get(key)
        part = self._data(record).part if record is not None else None
        return part.bounds if part is not None else None

    def close(self):
        actor = self._selection_actor
        changed = bool(actor is not None or self._result_props or self._ghosted)
        self.clear_results(render=False)
        if actor is not None:
            self.plotter.remove_actor(actor, render=False)
        self._selection_actor = None
        self.target_ids = frozenset()
        if changed:
            self.plotter.render()
