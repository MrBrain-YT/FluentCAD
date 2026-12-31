"""Additional Design panels for workspaces with a small native tool set."""

# Keep the most useful command first. The remaining buttons compete for spare
# width only after all workspace pins fit. Each panel keeps its own pin order.
_PANELS = {
    'configure': ('Configure', ('parametric_parameters', 'compute_all', 'document_units', 'timeline_compute_time')),
    'construct': ('Construct', ('plane', 'plane_midplane', 'plane_angle', 'axis_geometry', 'datum_point',
                                'plane_three_points', 'plane_tangent', 'user_coordinate_system',
                                'axis_two_points', 'point_center', 'plane_along_path', 'point_along_path')),
    'inspect': ('Inspect', ('inspect', 'section_analysis', 'inspect_body', 'interference', 'center_of_mass',
                            'draft_analysis', 'zebra_analysis', 'curvature_analysis', 'inspect_edges',
                            'environment_analysis', 'isocurve_analysis', 'comb_analysis')),
    'insert': ('Insert', ('import', 'insert_canvas', 'insert_mesh', 'insert_svg', 'import_dxf',
                          'derive_solid', 'derive_parameter_pin', 'external_component')),
    'select': ('Select', ('selection_filters', 'clear_selection', 'invert_selection', 'select_by_size',
                          'select_by_name', 'save_selection_set', 'manage_selection_sets', 'select_by_boundary',
                          'seed_boundary')),
    'materials': ('Materials', ('appearance', 'physical_material')),
    'assemble': ('Assemble', ('joint_origin', 'rigid_joint_aligned', 'rigid_joint_as_built', 'rigid_group_native',
                              'contact_settings', 'motion_link_scalar_pair', 'animate_model', 'assembly_pose_preset')),
}

_WORKSPACES = {
    'sheet_metal': ('configure', 'construct', 'inspect', 'insert', 'select'),
    'plastic': ('materials', 'configure', 'construct', 'inspect', 'insert', 'select'),
    'manage': ('configure', 'assemble', 'materials', 'inspect', 'insert', 'select'),
    'utilities': ('configure', 'construct', 'insert'),
    'form': ('materials', 'construct', 'inspect', 'select'),
}


def populate_shared_panels(owner, layout, commands):
    """Reuse the underlying operations, with distinct actions and controls per tab."""
    workspace = layout.parentWidget().property('designRibbonKey')
    if workspace not in _WORKSPACES:
        return
    # Keep one trailing stretch after the last separator, including workspaces
    # whose standalone builders already inserted it.
    if layout.count() and layout.itemAt(layout.count() - 1).spacerItem() is not None:
        layout.takeAt(layout.count() - 1)
    for key in _WORKSPACES[workspace]:
        title, tools = _PANELS[key]
        # Utilities already exposes compute time in its native Inspect menu.
        if workspace == 'utilities' and key == 'configure':
            tools = tuple(tool for tool in tools if tool != 'timeline_compute_time')
        panel = owner.ribbon_group(layout, key, title, [commands[tool] for tool in tools],
                                   {tools[0]}, wide=tools[1:])
        panel.setProperty('ribbonSecondary', True)
    layout.addStretch(1)
