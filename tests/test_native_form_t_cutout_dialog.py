"""Use the live Qt/VTK panel on the CI display as well as the offscreen fixture."""
from unittest import TestCase

from UI.model.form_plane_t_mesh import edit_t_mesh_segments
from test_form_plane_t_mesh import base, SEGMENTS
import test_form_t_cutout_dialog as hosted
import test_native_form_t_mesh_editor as native


class NativeCutoutDialogTest(TestCase):
    setUp = native.NativeTMeshEditorTest.setUp
    setup_graph = native.NativeTMeshEditorTest.setup_graph
    invoke = native.NativeTMeshEditorTest.invoke
    actor = native.NativeTMeshEditorTest.actor
    test_cells_history_display_and_cancel = hosted.CutoutDialogTest.test_cells_history_display_and_cancel
    test_draw_drag_numerical_edit_validation_and_commit = hosted.CutoutDialogTest.test_draw_drag_numerical_edit_validation_and_commit

    def setup_mesh(self):
        return self.setup_graph(edit_t_mesh_segments(base(edited=True), SEGMENTS))
