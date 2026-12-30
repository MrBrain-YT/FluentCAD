"""Verified smooth face and the original local control sequences as separate actors."""

from pyvista import PolyData

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.form_plane_local_lattice import authored_lattice_controls


_CONTROL_COLORS = {'coarse': '#c5a889', 'first_row': '#f2ce65', 'second_row': '#ed8f78', 'column': '#55dbcc', 'second_column': '#afa0f2'}

_CONTROL_COLORS.update({f'row_{i}': color for i, color in enumerate(
    ('#ffab40', '#e57373', '#ffecb3', '#d7a2eb', '#ffcdd2', '#ffcc80'), 3)})
_CONTROL_COLORS.update({f'column_{i}': color for i, color in enumerate(
    ('#80cbc4', '#64b5f6', '#9ccc65', '#90caf9', '#b2dfdb', '#c5e1a5'), 3)})


def _open_polyline(points):
    return PolyData(list(points), lines=[len(points), *range(len(points))])


def _cage_mesh(rows):
    if not rows or not rows[0]:
        raise ValueError('The original Form lattice cage could not be identified.')
    height, width = len(rows), len(rows[0])
    segments = []
    for j in range(height):
        for i in range(width):
            site = j * width + i
            if i + 1 < width:
                segments.extend((2, site, site + 1))
            if j + 1 < height:
                segments.extend((2, site, site + width))
    return PolyData([point for row in rows for point in row], lines=segments)


class FormLatticePreview:
    def __init__(self, plotter, token):
        self.plotter, self.token = plotter, token
        self.actors = {}
        self.pole_sites = {}
        self.marker_name = f'form-lattice-marker-{token}'

    def mark_poles(self, sequence):
        self.plotter.remove_actor(self.marker_name, render=False)
        points = self.pole_sites.get(sequence)
        if points:
            actor = self.plotter.add_mesh(PolyData(list(points)), name=self.marker_name, color=_CONTROL_COLORS[sequence],
                                         point_size=10., render_points_as_spheres=True, lighting=False,
                                         pickable=False, reset_camera=False, render=False)
            actor.UseBoundsOff()
        self.plotter.render()

    def reset(self):
        self.plotter.remove_actor(self.marker_name, render=False)
        self.pole_sites.clear()
        for key, (name, actor) in self.actors.items():
            if self.plotter.actors.get(name) is actor:
                self.plotter.remove_actor(actor, render=False)
        self.actors.clear()

    def _add(self, key, mesh):
        smooth = key == 'surface'
        name = f'form-lattice-preview-{self.token}' if smooth else f'form-lattice-control-{key}-{self.token}'
        actor = self.plotter.add_mesh(mesh, name=name,
                                     color='#f4a62a' if smooth else _CONTROL_COLORS[key],
                                     opacity=.82 if smooth else .56 if key == 'coarse' else 1.,
                                     line_width=1.5 if key == 'coarse' else 3.,
                                     lighting=smooth, pickable=False, reset_camera=False, render=False)
        # Verified visible geometry participates in near/far clipping when
        # the source is hidden. reset_camera=False still preserves framing.
        actor.UseBoundsOn()
        self.actors[key] = name, actor

    def _control_geometry(self, args, frame):
        coarse, sequences = authored_lattice_controls(args)

        def world(point):
            return tuple(point if frame is None else frame.from_local_coords(point))

        sites = {name: tuple(world(point) for point in points) for name, points in sequences}
        meshes = {
            'coarse': _cage_mesh(tuple(tuple(world(point) for point in row) for row in coarse)),
            **{name: _open_polyline(points) for name, points in sites.items()},
        }
        return sites, meshes

    def _show_meshes(self, sites, meshes, mode):
        self.reset()
        try:
            for name, mesh in meshes.items():
                self._add(name, mesh)
            self.set_mode(mode)
            self.pole_sites = sites
        except (ValueError, RuntimeError):
            self.reset()
            raise

    def show(self, face, args, frame, mode):
        sites, controls = self._control_geometry(args, frame)
        self._show_meshes(sites, {'surface': b123d_to_pro_mesh(face), **controls}, mode)

    def show_controls(self, args, frame, mode):
        """Show only the verified input cage, never an unreviewed output face."""
        sites, controls = self._control_geometry(args, frame)
        self._show_meshes(sites, controls, mode)

    def set_mode(self, mode):
        if mode not in ('cage', 'frame', 'smooth'):
            raise ValueError('Choose a Form display mode.')
        for key, (_, actor) in self.actors.items():
            visible = mode in ('frame', 'smooth') if key == 'surface' else mode in ('cage', 'frame')
            actor.SetVisibility(visible)
