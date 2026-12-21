"""Choose, review and publish repaired mesh copies in one collection transaction."""
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.mesh_publication import publish_mesh_collection
from UI.main.mesh_scene import _stage_mesh_actor, apply_mesh_actor_matrix
from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_batch_repair import MAX_REVIEW_MESHES, MAX_REVIEW_TRIANGLES, RepairRecipe, plan_repaired_copies, review_mesh_repairs


_TITLE = 'Repair Mesh Bodies in Batch'


class BatchMeshRepairOptions(QtWidgets.QDialog):
    def __init__(self, owner, meshes, selected, units, text):
        super().__init__(owner.window)
        self.setObjectName('meshBatchRepairOptions')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text(_TITLE))
        self.factor = LENGTH_UNITS[units]
        self.text = text
        layout = QtWidgets.QVBoxLayout(self)
        self.sources = QtWidgets.QListWidget()
        self.sources.setAccessibleName(text('Mesh bodies to repair'))
        self.sources.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.sources.setMinimumHeight(98)
        for mesh, visible in meshes:
            label = text('{name} · {count} triangles').format(name=mesh.name, count=mesh.geometry.triangle_count)
            row = QtWidgets.QListWidgetItem(label, self.sources)
            row.setData(QtCore.Qt.UserRole, mesh)
            enabled = mesh.identity in selected if selected else visible
            row.setCheckState(QtCore.Qt.Checked if enabled else QtCore.Qt.Unchecked)
        layout.addWidget(self.sources)
        self.counts = QtWidgets.QLabel()
        self.counts.setWordWrap(True)
        layout.addWidget(self.counts)
        form = QtWidgets.QFormLayout()
        self.clean = QtWidgets.QCheckBox(text('Remove exact duplicates and degenerate triangles'))
        self.clean.setChecked(True)
        form.addRow(self.clean)
        self.winding = QtWidgets.QComboBox()
        for value, label in (('none', 'Leave winding unchanged'), ('consistent', 'Make adjacent faces consistent'),
                             ('outward', 'Orient closed shells outward')):
            self.winding.addItem(text(label), value)
        form.addRow(text('Face winding'), self.winding)
        self.cap = QtWidgets.QCheckBox(text('Close one planar end opening'))
        self.rim = QtWidgets.QDoubleSpinBox()
        self.rim.setDecimals(6)
        self.rim.setRange(.000001, min(1.e6 / self.factor, 1.e6))
        self.rim.setValue(20. / self.factor)
        self.rim.setSuffix(' ' + units)
        self.rim.setAccessibleName(text('Maximum rim diameter'))
        self.rim.setEnabled(False)
        form.addRow(self.cap, self.rim)
        self.islands = QtWidgets.QCheckBox(text('Remove small disconnected shells'))
        self.area = QtWidgets.QDoubleSpinBox()
        self.area.setRange(.001, 99.)
        self.area.setDecimals(3)
        self.area.setValue(1.)
        self.area.setSuffix('%')
        self.area.setAccessibleName(text('Maximum relative shell area'))
        self.area.setEnabled(False)
        form.addRow(self.islands, self.area)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(text('Review Repairs'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.sources.itemChanged.connect(self.refresh)
        self.clean.toggled.connect(self.refresh)
        self.winding.currentIndexChanged.connect(self.refresh)
        self.cap.toggled.connect(self.refresh)
        self.islands.toggled.connect(self.refresh)
        self.refresh()

    def selected(self):
        return tuple(self.sources.item(i).data(QtCore.Qt.UserRole) for i in range(self.sources.count())
                     if self.sources.item(i).checkState() == QtCore.Qt.Checked)

    def options(self):
        return RepairRecipe(self.clean.isChecked(), self.winding.currentData(),
                            self.rim.value() * self.factor if self.cap.isChecked() else 0.,
                            self.area.value() if self.islands.isChecked() else 0.)

    def refresh(self):
        self.rim.setEnabled(self.cap.isChecked())
        self.area.setEnabled(self.islands.isChecked())
        assets = self.selected()
        triangles = sum(mesh.geometry.triangle_count for mesh in assets)
        self.counts.setText(self.text('{bodies} mesh bodies · {count} triangles').format(
            bodies=len(assets), count=triangles))
        enough = 1 <= len(assets) <= MAX_REVIEW_MESHES and triangles <= MAX_REVIEW_TRIANGLES
        if not enough:
            self.counts.setText(self.counts.text() + '\n' +
                                self.text('Review up to 12 mesh bodies and 240,000 triangles at a time.'))
        try:
            self.options()
        except ValueError:
            enough = False
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(enough)


class BatchMeshRepairReview(QtWidgets.QDialog):
    def __init__(self, owner, reports, max_copies, view, text):
        super().__init__(owner.window)
        self.setObjectName('meshBatchRepairReview')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text('Review Mesh Repairs'))
        self.max_copies, self.reports, self.view, self.text = max_copies, reports, view, text
        layout = QtWidgets.QVBoxLayout(self)
        self.review = QtWidgets.QTreeWidget()
        self.review.setRootIsDecorated(False)
        self.review.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.review.setHeaderLabels([text('Mesh body'), text('Triangles'), text('Review result')])
        self.review.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.review.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.review.header().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.review.setMinimumHeight(124)
        marked = 0
        for index, result in enumerate(reports):
            source = result.source
            triangles = f'{source.geometry.triangle_count:,}'
            if result.eligible:
                message = text('Ready')
                triangles += f' → {result.geometry.triangle_count:,}'
            elif result.issue:
                message = text('Not repaired')
            else:
                message = text('No changes')
            row = QtWidgets.QTreeWidgetItem(self.review, (source.name, triangles, message))
            row.setData(0, QtCore.Qt.UserRole, index)
            if result.eligible:
                row.setCheckState(0, QtCore.Qt.Checked if marked < max_copies else QtCore.Qt.Unchecked)
                marked += 1
        self.detail = QtWidgets.QLabel()
        self.detail.setTextFormat(QtCore.Qt.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(50)
        self.new_visible = QtWidgets.QCheckBox(text('Show the repaired copies after creating them'))
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        for widget in (self.review, self.detail, self.new_visible, self.note):
            layout.addWidget(widget)
        btn = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.create = btn.addButton(text('Create Checked Copies'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.create.setAutoDefault(False)
        btn.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        layout.addWidget(btn)
        self.review.currentItemChanged.connect(self.show_row)
        self.review.itemChanged.connect(self.refresh)
        self.refresh()

    def selected_ids(self):
        return tuple(result.source.identity for i, result in enumerate(self.reports)
                     if result.eligible and self.review.topLevelItem(i).checkState(0) == QtCore.Qt.Checked)

    def refresh(self):
        count = len(self.selected_ids())
        self.note.setText(self.text('Copies selected: {count} of {limit}. Originals are not changed.').format(
            count=count, limit=self.max_copies))
        self.create.setEnabled(0 < count <= self.max_copies)

    def show_row(self, row, _prior):
        result = self.reports[row.data(0, QtCore.Qt.UserRole)] if row is not None else None
        self.detail.clear()
        if result is not None:
            if result.issue:
                self.detail.setText(self.text(result.issue))
            elif not result.eligible:
                self.detail.setText(self.text('The selected repair operations did not change this mesh.'))
            else:
                details = []
                for key, amount in zip((
                    '{count} duplicate vertices welded', '{count} degenerate triangles removed',
                    '{count} duplicate triangles removed', '{count} unused vertices removed',
                    '{count} triangle windings changed', '{count} cap triangles added',
                    '{count} disconnected shell triangles removed',
                ), (*result.cleaned, result.winding_changes, result.capped_faces, result.removed_shell_faces), strict=True):
                    if amount:
                        details.append(self.text(key).format(count=amount))
                details.append(self.text('Open edges: {before} → {after}').format(
                    before=result.report_before.boundary_edges, after=result.report_after.boundary_edges))
                self.detail.setText('\n'.join(details))
        try:
            self.view(result if result is not None and result.eligible else None)
        except (ValueError, RuntimeError) as exc:
            self.detail.setText(self.text(str(exc)))


class _BatchPreview:
    def __init__(self, plotter, witnesses, still_current):
        self.plotter, self.witnesses, self.current = plotter, witnesses, still_current
        self.name = f'mesh-batch-repair-preview-{uuid4().hex}'
        self.actor = None

    def close(self, *, render=True):
        if self.actor is not None and self.plotter.renderer.actors.get(self.name) is self.actor:
            self.plotter.remove_actor(self.actor, reset_camera=False, render=False)
            if render and not getattr(self.plotter, '_closed', False):
                self.plotter.render()
        self.actor = None

    def show(self, report):
        self.close(render=False)
        if report is None:
            self.plotter.render()
            return
        if not self.current():
            raise ValueError('The selected mesh bodies changed. Review the repairs again.')
        source = report.source
        preview = replace(source, geometry=report.geometry, face_groups=report.groups)
        actor = _stage_mesh_actor(preview, group_colors=False)
        self.actor = actor
        apply_mesh_actor_matrix(actor, self.witnesses[source.identity].matrix)
        actor.prop.color = '#5fd2e8'
        actor.prop.style = 'wireframe'
        actor.prop.line_width = 2.
        actor.SetUseBounds(False)
        actor.SetVisibility(True)
        self.plotter.add_actor(actor, name=self.name, pickable=False, reset_camera=False, render=False)
        self.plotter.render()


def run_batch_mesh_repair(commands):
    from UI.model.document_mesh import MAX_MESHES

    owner = commands.owner
    if not owner._direct_model_allowed():
        return False
    scene, manager, plotter = owner.mesh_scene, owner.action_manager, owner.plotter
    before, initial_document = scene.meshes, getattr(getattr(owner, 'documents', None), 'current', None)
    if len(before) >= MAX_MESHES:
        owner.report_status(commands.text('The document mesh limit has been reached.'))
        return False
    witnesses = {mesh.identity: pose for mesh in before
                 if (pose := scene.presentation(mesh.identity)) is not None and pose.issue is None}
    entries = tuple((mesh, witnesses[mesh.identity].visible) for mesh in before if mesh.identity in witnesses)
    if not entries:
        owner.report_status(commands.text('No mesh bodies can be repaired from the current model.'))
        return False
    units = manager.document_units
    graph = manager.parametric_graph
    revision = graph.to_data() if graph is not None else None
    text = commands.text

    def current(chosen):
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is initial_document
                and scene.meshes is before and manager.document_units == units and manager.parametric_graph is graph
                and (graph is None or graph.to_data() == revision)
                and all(scene.presentation(mesh.identity) == witnesses.get(mesh.identity) for mesh in chosen))

    try:
        options = BatchMeshRepairOptions(owner, entries, commands.selected_ids(), units, text)
        try:
            if owner.exec_viewport_tool(options) != QtWidgets.QDialog.Accepted:
                return False
            chosen, recipe = options.selected(), options.options()
        finally:
            options.deleteLater()
        if not current(chosen) or not owner._direct_model_allowed():
            raise ValueError('The selected mesh bodies changed. Review the repairs again.')
        reports = commands.run_mesh_task(_TITLE, 'Checking mesh topology and repair candidates…',
                                         lambda stopped: review_mesh_repairs(chosen, recipe, cancelled=stopped))
        if reports is None:
            return False
        if not current(chosen):
            raise ValueError('The selected mesh bodies changed. Review the repairs again.')
        preview = _BatchPreview(plotter, witnesses, lambda: current(chosen))
        review = BatchMeshRepairReview(owner, reports, MAX_MESHES - len(before), preview.show, text)
        try:
            if owner.exec_viewport_tool(review) != QtWidgets.QDialog.Accepted:
                return False
            selected, visible = review.selected_ids(), review.new_visible.isChecked()
        finally:
            preview.close()
            review.deleteLater()
        if not current(chosen) or not owner._direct_model_allowed():
            raise ValueError('The selected mesh bodies changed. Review the repairs again.')
        after = plan_repaired_copies(before, reports, selected, suffix=text('Repaired copy'), visible=visible)

        def display():
            manager.refresh_camera_clipping()
            plotter.render()

        publish_mesh_collection(owner, scene, before, after, display=display,
                                append_only=True, label=_TITLE)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    if (documents := getattr(owner, 'documents', None)) is not None:
        documents.refresh()
    owner.report_status(text('Created {count} repaired mesh copies. Originals were unchanged.').format(count=len(selected)))
    return True
