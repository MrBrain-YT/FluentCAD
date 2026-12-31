"""Surface ribbon entry points: expose existing modelers without duplicating them."""

from PySide6 import QtCore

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


def create_surface_tab(owner):
    ribbon, layout = owner.ribbon_layout()
    ribbon.setProperty('designRibbonKey', 'surface')
    # Show distinct tools first, then alternate specialized variants that share icons.
    groups = (
        ('create', 'Create', CREATE,
         {'sketch', 'patch_surface', 'extrude_surface', 'revolve_surface', 'sweep_surface', 'loft_surface'},
         ('ruled_surface_loft', 'boundary_fill', 'surface_bezier', 'create_form', 'form_plane',
          'form_box', 'patch_boundary', 'form_bridge', 'patch_spatial_boundary', 'surface_rail_patch',
          'surface_point_patch', 'arc_sweep_surface', 'surface_two_point_patch')),
        ('modify', 'Modify', MODIFY,
         {'surface_stitch_shell', 'surface_unstitch_faces', 'surface_trim', 'surface_extend',
          'offset_surface', 'surface_thicken'},
         ('split_body', 'split_face', 'surface_extract_solid_faces', 'surface_untrim',
          'surface_round_slot', 'surface_copy_form_charts', 'surface_stitch_capped',
          'surface_extend_sphere', 'surface_torus_sector', 'surface_divide_torus',
          'surface_trim_solid', 'offset_surface_review', 'thicken_surface_review',
          'surface_stitch_manifold', 'surface_extend_opposite', 'surface_untrim_native',
          'surface_stitch_tolerant', 'surface_trim_parametric', 'surface_extend_parametric',
          'surface_stitch_planar', 'surface_split_trim', 'offset_cylindrical_surface',
          'surface_stitch_cavity', 'surface_extend_cylinder', 'surface_restore_trim',
          'offset_spherical_surface', 'surface_stitch_independent', 'surface_copy_form_shell',
          'offset_conical_surface', 'surface_stitch_convex', 'surface_untrim_circular',
          'surface_extend_torus', 'offset_toroidal_surface', 'surface_stitch_closed')),
        ('inspect', 'Inspect', INSPECT, {'surface_isocurve'}, ('surface_inspect_shell',)),
    )
    for key, label, entries, pinned, wide in groups:
        owner.ribbon_group(layout, key, label, [
            (command, title, lambda name=method, selected=selection: _invoke(owner, name, selected))
            for command, title, method, selection in entries
        ], pinned, wide=wide)
    for group in ribbon.findChildren(RibbonGroup):
        for action in group.menu.actions():
            key = action.property('toolKey')
            if key is not None:
                action.setProperty('requiresRootContext', True)
    layout.addStretch(1)
    return ribbon
