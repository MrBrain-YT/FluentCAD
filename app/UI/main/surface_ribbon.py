"""Surface ribbon entry points: expose existing modelers without duplicating them."""
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtSvg

from UI.main.ribbon_group import RibbonGroup


# Only operations backed by the existing Surface dialogs/modeler appear here.
# Separate browser-only variants retain their specific geometric prerequisites.
CREATE = (
    ('sketch', 'Create Sketch', 'open_sketch_command', ''),
    ('patch_surface', 'Patch', 'open_patch_surface', ''),
    ('patch_boundary', 'Patch Boundary Edges', 'open_boundary_patch', ''),
    ('patch_spatial_boundary', 'Patch Spatial Boundary', 'open_spatial_boundary_patch', ''),
    ('extrude_surface', 'Extrude Surface', 'open_extrude_surface', ''),
    ('revolve_surface', 'Revolve Surface', 'open_revolve_surface', ''),
    ('sweep_surface', 'Sweep Surface', 'open_sweep_surface', ''),
    ('arc_sweep_surface', 'Sweep Surface Along Circular Arc', 'open_arc_sweep_surface', ''),
    ('loft_surface', 'Loft Surface', 'open_loft_surface', ''),
    ('ruled_surface_loft', 'Ruled Surface Loft…', 'open_ruled_surface_loft', ''),
    ('boundary_fill', 'Boundary Fill', 'open_boundary_fill', ''),
    ('create_form', 'Create Form', 'enter_form_workspace', ''),
    ('form_plane', 'Form Plane…', 'open_form_plane', ''),
    ('form_box', 'Form Box…', 'open_form_box', ''),
    ('form_bridge', 'Bridge Form Planes…', 'open_form_bridge', ''),
    ('surface_bezier', 'Bézier Surface…', 'open_bezier_surface', ''),
    ('surface_rail_patch', 'Patch Rectangle to Interior Rail…', 'open_rail_patch', 'named'),
    ('surface_point_patch', 'Patch Rectangle to Interior Point…', 'open_point_patch', 'named'),
    ('surface_two_point_patch', 'Patch Rectangle to Two Interior Points…', 'open_two_point_patch', 'named'),
)
MODIFY = (
    ('split_body', 'Split Solid Body', 'open_split_body_command', ''),
    ('split_face', 'Split Solid Face', 'open_split_face_command', ''),
    ('surface_stitch_shell', 'Stitch Two Faces into an Open Shell…', 'open_shell_stitch', 'named'),
    ('surface_stitch_planar', 'Stitch Planar Surfaces as Copy…', 'open_planar_stitch', 'named'),
    ('surface_stitch_tolerant', 'Stitch Two Faces with Gap Tolerance…', 'open_tolerant_stitch', 'named'),
    ('surface_stitch_capped', 'Stitch Capped Rotational Solid…', 'open_capped_stitch', 'named'),
    ('surface_stitch_convex', 'Stitch Convex Planar Solid…', 'open_convex_stitch', 'named'),
    ('surface_stitch_closed', 'Stitch Six Rectangles into a Solid…', 'open_closed_stitch', 'named'),
    ('surface_stitch_manifold', 'Stitch Closed Manifold Solid…', 'open_manifold_stitch', 'multi_optional'),
    ('surface_stitch_cavity','Stitch Solid with Cavities…','open_cavity_stitch','multi_optional'),
    ('surface_stitch_independent','Stitch Separate Closed Solids…','open_independent_stitch','multi_optional'),
    ('surface_copy_form_charts', 'Copy Original Form Charts…', 'open_copy_form_chain_charts', 'positional'),
    ('surface_copy_form_shell', 'Copy Form Chain Shell…', 'open_copy_form_chain_shell', 'positional'),
    ('surface_unstitch_faces', 'Unstitch Faces as Copies…', 'open_unstitch_surface', 'positional'),
    ('surface_extract_solid_faces', 'Extract Solid Faces as Surfaces…', 'open_extract_solid_faces', ''),
    ('surface_trim', 'Trim Planar Surface as Copy…', 'open_trim_surface', 'named'),
    ('surface_trim_parametric', 'Trim Spline Range…', 'open_trim_spline_range', 'named'),
    ('surface_round_slot', 'Round Slot on Extrusion…', 'open_extrusion_round_slot', 'named'),
    ('surface_trim_solid', 'Trim Surface with Solid…', 'open_solid_surface_trim', 'named'),
    ('surface_split_trim', 'Split Rectangular Surface by Strip…', 'open_split_trim_surface', 'positional'),
    ('surface_untrim', 'Untrim All Internal Holes…', 'untrim_surface_body', 'positional'),
    ('surface_untrim_native', 'Untrim Selected Inner Boundary…', 'open_native_untrim', 'positional'),
    ('surface_untrim_circular', 'Untrim Selected Circular Hole…', 'open_selective_untrim', 'positional'),
    ('surface_restore_trim', 'Restore Outer Trim as Copy…', 'open_restore_outer_trim', 'positional'),
    ('surface_extend', 'Extend Rectangular Surface…', 'open_extend_surface', 'named'),
    ('surface_extend_parametric', 'Extend Spline Trim Edge…', 'open_extend_spline_edge', 'named'),
    ('surface_extend_opposite', 'Extend Two Opposite Edges…', 'open_extend_opposite', 'named'),
    ('surface_extend_cylinder', 'Extend Cylindrical Surface…', 'open_extend_cylinder', 'named'),
    ('surface_extend_sphere', 'Extend Spherical Surface…', 'open_extend_sphere', 'named'),
    ('surface_extend_torus', 'Extend Toroidal Edges…', 'open_toroidal_extension', 'named'),
    ('surface_torus_sector', 'Extract Toroidal Sector…', 'open_toroidal_sector', 'optional'),
    ('surface_divide_torus', 'Divide Toroidal Surface…', 'open_toroidal_subdivision', 'named'),
    ('offset_surface', 'Offset Surface', 'open_offset_surface', 'optional'),
    ('offset_surface_review', 'Offset Multiple Surfaces…', 'open_offset_review', 'multi_optional'),
    ('offset_spherical_surface', 'Offset Spherical Surface', 'open_spherical_offset', 'optional'),
    ('offset_toroidal_surface', 'Offset Toroidal Surface', 'open_toroidal_offset', 'optional'),
    ('offset_conical_surface', 'Offset Conical Surface', 'open_conical_offset', 'optional'),
    ('offset_cylindrical_surface', 'Offset Cylindrical Surface', 'open_cylindrical_offset', 'optional'),
    ('surface_thicken', 'Thicken Surface…', 'open_thicken_surface', 'optional'),
    ('thicken_surface_review', 'Thicken Multiple Surfaces…', 'open_thicken_review', 'multi_named'),
)
INSPECT = (
    ('surface_isocurve', 'Isocurve Analysis…', 'open_isocurve_analysis', 'optional'),
    ('surface_inspect_shell', 'Inspect Open Shell…', 'inspect_open_shell', 'positional'),
)


def _browser_surface_ids(owner):
    browser = getattr(owner, 'model_browser', None)
    if browser is None:
        return ()
    return tuple(dict.fromkeys(
        role[1] for item in browser.selectedItems()
        if isinstance(role := item.data(0, QtCore.Qt.UserRole), (tuple, list))
        and len(role) == 2 and role[0] == 'surface_body'
    ))


def _invoke(owner, method, selection):
    if not selection:
        return getattr(owner, method)()
    selected = _browser_surface_ids(owner)
    if selection in ('multi_optional', 'multi_named'):
        return getattr(owner, method)(surface_ids=selected)
    if len(selected) != 1 and (selected or selection != 'optional'):
        label = 'Select exactly one surface in the Browser.'
        translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        owner.report_status(translate(label))
        return False
    if not selected:
        # Historically these commands also accept a preselected solid face.
        return getattr(owner, method)()
    source, = selected
    if selection == 'positional':
        return getattr(owner, method)(source)
    return getattr(owner, method)(surface_id=source)


_PANE = '<path fill="#edac7a" d="M2 5l12-3 8 4v11L10 22l-8-4z"/><path fill="#bd774f" d="M2 5l8 5v12l-8-4z"/><path fill="none" stroke="#ffe0bd" d="M2 5l8 5 12-4"/>'
_PATCH = '<path fill="#efb181" stroke="#ffe0bd" d="M2 5l14-3 6 6-14 3-6 10z"/>'
_SWEEP = '<path fill="#efb181" stroke="#ffe0bd" d="M2 18q3-14 11-13l9 4q-9-1-12 13z"/><path fill="none" stroke="#926149" d="M3 16q5-10 14-8"/>'
_STITCH = '<path fill="#e9a475" d="M2 4h9v16H2zM13 4h9v16h-9z"/><path fill="none" stroke="#fef0d9" stroke-width="1.4" d="M8 7h8m-8 5h8m-8 5h8"/>'
_ARROW = '<path fill="none" stroke="#f7f3e8" stroke-width="1.8" d="M18 19V5m-4 4 4-4 4 4"/>'
_ICON_PATHS = {
    'create_form': _SWEEP,
    'form_plane': _PATCH,
    'form_box': _PANE,
    'form_bridge': _STITCH,
    'surface_bezier': _SWEEP,
    'surface_rail_patch': _PATCH,
    'patch_surface': _PATCH,
    'patch_boundary': _PATCH + '<path fill="none" stroke="#8c5941" stroke-dasharray="2 1" d="M4 7l12-3 3 3-11 3-4 7z"/>',
    'patch_spatial_boundary': _SWEEP,
    'extrude_surface': _PANE + _ARROW,
    'revolve_surface': _SWEEP + '<path fill="none" stroke="#f7f3e8" stroke-width="1.4" d="M3 5q9-6 16-1l-4 1m4-1-2-3"/>',
    'sweep_surface': _SWEEP,
    'arc_sweep_surface': _SWEEP,
    'boundary_fill': _PANE + '<path fill="#9bdad7" stroke="#e1fffa" d="M6 9l8-3 5 3-8 3z M11 12l8-3v6l-8 4z"/>',
    'ruled_surface_loft': _SWEEP,
    'loft_surface': _SWEEP + '<path fill="none" stroke="#ffe8cf" d="M7 10l10 3m-12 1 9 3"/>',
    'surface_stitch_shell': _STITCH,
    'surface_stitch_planar': _STITCH,
    'surface_stitch_tolerant': _STITCH,
    'surface_stitch_capped': _STITCH,
    'surface_stitch_convex': _STITCH,
    'surface_stitch_closed': _STITCH,
    'surface_stitch_manifold': _STITCH,
    'surface_copy_form_charts': _STITCH,
    'surface_copy_form_shell': _STITCH,
    'surface_unstitch_faces': _STITCH + '<path fill="none" stroke="#a9443b" stroke-width="2" d="m8 8 8 8m0-8-8 8"/>',
    'surface_trim': '<path fill="#edac7a" d="M3 4h18v16H3z"/><path fill="none" stroke="#655362" stroke-dasharray="2 1" d="m4 18 16-12"/><path fill="none" stroke="#f7f3e8" stroke-width="1.7" d="m8 9 12 9M9 17l11-8m-11 0a2.5 2.5 0 1 0-3 3m3 5a2.5 2.5 0 1 1-3-3"/>',
    'surface_extend': _PANE + _ARROW,
    'surface_extend_sphere': _SWEEP + _ARROW,
    'surface_extend_parametric': _SWEEP + _ARROW,
    'surface_round_slot': _SWEEP + '<rect x="7" y="9" width="12" height="5" rx="2.5" fill="none" stroke="#fff1d2"/>',
    'surface_trim_parametric': _SWEEP + '<path fill="none" stroke="#fff1d2" d="M7 15l11-6M6 17l11-6"/>',
    'offset_spherical_surface': _SWEEP + _ARROW,
    'offset_toroidal_surface': _SWEEP + _ARROW,
    'surface_extend_torus': _SWEEP + _ARROW,
    'surface_torus_sector': _SWEEP,
    'surface_divide_torus': _SWEEP + _ARROW,
    'offset_surface_review': _STITCH + _ARROW,
    'thicken_surface_review': _PANE + _ARROW,
    'offset_surface': '<path fill="#bd774f" d="M2 13l12-4 8 5-12 6z"/><path fill="#efb181" stroke="#ffe0bd" d="M2 7l12-4 8 5-12 6z"/>',
    'surface_thicken': _PANE,
    'surface_isocurve': _PANE + '<path fill="none" stroke="#fff1d7" d="m5 7 11 8m-6-10 11 8m-10 3 10-4m-10 8 10-4"/>',
}


@lru_cache(maxsize=24)
def _surface_icon(key):
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           + _ICON_PATHS[key] + '</svg>')
    renderer = QtSvg.QSvgRenderer(svg.encode())
    icon = QtGui.QIcon()
    for size in (20, 24, 32, 48, 64):
        pixels = QtGui.QPixmap(size, size)
        pixels.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixels)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        renderer.render(painter)
        painter.end()
        icon.addPixmap(pixels)
    return icon


def create_surface_tab(owner):
    ribbon, layout = owner.ribbon_layout()
    ribbon.setProperty('designRibbonKey', 'surface')
    groups = (
        ('create', 'Create', CREATE, {'sketch', 'patch_surface', 'extrude_surface',
                                    'revolve_surface', 'sweep_surface', 'loft_surface'}),
        ('modify', 'Modify', MODIFY, {'surface_stitch_shell', 'surface_unstitch_faces',
                                     'surface_trim', 'surface_extend', 'offset_surface', 'surface_thicken'}),
        ('inspect', 'Inspect', INSPECT, {'surface_isocurve'}),
    )
    for key, label, entries, pinned in groups:
        owner.ribbon_group(layout, key, label, [
            (command, title, lambda name=method, selected=selection: _invoke(owner, name, selected))
            for command, title, method, selection in entries
        ], pinned)
    for group in ribbon.findChildren(RibbonGroup):
        for action in group.menu.actions():
            key = action.property('toolKey')
            if key is not None:
                action.setProperty('requiresRootContext', True)
            if key in _ICON_PATHS:
                action.setIcon(_surface_icon(key))
                if key in group.buttons:
                    group.buttons[key].setIcon(action.icon())
    layout.addStretch(1)
    return ribbon
