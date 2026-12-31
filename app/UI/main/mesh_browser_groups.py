"""Transactional placement of the document's single Browser row per mesh."""
from contextlib import contextmanager

from PySide6 import QtCore, QtWidgets

from UI.main.icons import tool_icon


_ROLE = QtCore.Qt.UserRole
_ROOT = None


class MeshBrowserGroups:
    def __init__(self, browser):
        self.browser = browser
        self.meshes = ()
        self.items = {}
        self.folders = {}
        self._selection_on_refresh = None

    @property
    def root(self):
        return self.browser.groups['Mesh Bodies']

    def _component_row(self, identity):
        return self.browser.object_rows.get(('component', identity))

    def _parent_key(self, mesh):
        owner = mesh.attachment.occurrence if mesh.attachment is not None else None
        return owner if owner is not None and self._component_row(owner) is not None else _ROOT

    def _group(self, key, *, create=False):
        if key is _ROOT:
            return self.root
        group = self.folders.get(key)
        if create:
            owner = self._component_row(key)
            if owner is None:
                raise RuntimeError('The destination component changed before publishing the mesh.')
            new_group = group is None
            if new_group:
                group = QtWidgets.QTreeWidgetItem([self.browser._translate('Mesh Bodies')])
                group.setToolTip(0, group.text(0))
                group.setData(0, _ROLE, ('component_mesh_folder', key))
                group.setIcon(0, tool_icon('folder'))
                group.setFlags(group.flags() & ~QtCore.Qt.ItemIsSelectable)
                self.folders[key] = group
            if group.parent() is not owner:
                if group.parent() is not None:
                    group.parent().takeChild(group.parent().indexOfChild(group))
                owner.addChild(group)
            if new_group:
                group.setExpanded(True)
        return group

    @staticmethod
    def _rows(group):
        return tuple(group.child(i) for i in range(group.childCount()))

    def _ordered(self, meshes):
        identities = tuple(mesh.identity for mesh in meshes)
        if identities != tuple(mesh.identity for mesh in self.meshes) or set(identities) != self.items.keys():
            raise RuntimeError('The Mesh Bodies Browser changed; the operation was not applied.')
        by_parent = {_ROOT: []}
        for mesh in meshes:
            key = self._parent_key(mesh)
            item = self.items[mesh.identity]
            if item.data(0, _ROLE) != ('mesh', mesh.identity):
                raise RuntimeError('The Mesh Bodies Browser changed; the operation was not applied.')
            by_parent.setdefault(key, []).append(item)
        for key in set(self.folders) | by_parent.keys():
            group = self._group(key)
            if group is None or self._rows(group) != tuple(by_parent.get(key, ())):
                raise RuntimeError('The Mesh Bodies Browser changed; the operation was not applied.')
        return tuple(self.items[key] for key in identities)

    def mesh_row(self, identity):
        return self.items.get(identity)

    def set_language(self):
        label = self.browser._translate('Mesh Bodies')
        for group in self.folders.values():
            group.setText(0, label)
            group.setToolTip(0, label)
        for mesh in self.meshes:
            self.browser._update_mesh_row_hint(mesh, self.items[mesh.identity])

    def is_mesh_group(self, item):
        return item is self.root or any(item is group for group in self.folders.values())

    def _detach(self, group):
        parent = group.parent()
        if parent is not None:
            parent.takeChild(parent.indexOfChild(group))

    def _layout(self, meshes, rows):
        groups = [self.root, *self.folders.values()]
        for group in groups:
            group.takeChildren()
        live = set()
        for mesh, row in zip(meshes, rows, strict=True):
            owner = self._parent_key(mesh)
            target = self._group(owner, create=True)
            self.browser._update_mesh_row_hint(mesh, row)
            target.addChild(row)
            live.add(owner)
        for owner, group in tuple(self.folders.items()):
            if owner not in live:
                self._detach(group)
        self.folders = {key: value for key, value in self.folders.items() if key in live}
        for owner in live | {_ROOT}:
            self._filter_group(owner)
        self.meshes, self.items = tuple(meshes), {mesh.identity: row for mesh, row in zip(meshes, rows, strict=True)}

    def _filter_group(self, owner):
        group = self._group(owner)
        parent = group.parent()
        prefix = group.text(0)
        if owner is not None and parent is not None:
            prefix = f'{parent.text(0)} {prefix}'
        words = self.browser.query.casefold().split()
        rows = self._rows(group)
        for row in rows:
            text = f'{prefix} {row.text(0)}'.casefold()
            row.setHidden(not all(word in text for word in words))
        show = bool(rows) and (not words or any(not row.isHidden() for row in rows))
        group.setHidden(not show)
        if show and words:
            group.setExpanded(True)
        self.browser._sync_group_visibility(group)

    def _selection(self):
        browser = self.browser
        return (browser.currentItem(), browser.currentColumn(), tuple(browser.selectedItems()),
                browser.horizontalScrollBar().value(), browser.verticalScrollBar().value())

    def _restore_selection(self, state, replacements=None):
        browser = self.browser
        active, column, selected, h_value, v_value = state
        replace = (replacements or {}).get
        current = replace(active, active)
        browser.setCurrentItem(current if current is None or current.treeWidget() is browser else None,
                               max(0, column), QtCore.QItemSelectionModel.NoUpdate)
        selected = {new for original in selected if (new := replace(original, original)) is not None
                    and new.treeWidget() is browser}
        for row in browser.selectedItems():
            if row not in selected:
                row.setSelected(False)
        for row in selected:
            row.setSelected(True)
        browser.horizontalScrollBar().setValue(h_value)
        browser.verticalScrollBar().setValue(v_value)

    def before_component_refresh(self):
        if not self.folders and not any(mesh.attachment is not None for mesh in self.meshes):
            return
        self._selection_on_refresh = self._selection()
        for group in self.folders.values():
            self._detach(group)

    def after_component_refresh(self):
        if self._selection_on_refresh is None:
            return
        before = self._selection_on_refresh
        self._selection_on_refresh = None
        self._layout(self.meshes, tuple(self.items[mesh.identity] for mesh in self.meshes))
        # Restore only mesh rows: their item handles survive component tree
        # rebuilds; the other items belonged to the old geometry generation.
        active, column, selected, h, v = before
        mesh_rows = set(self.items.values())
        for row in selected:
            if row in mesh_rows:
                row.setSelected(True)
        if active in mesh_rows and active.treeWidget() is self.browser:
            self.browser.setCurrentItem(active, max(0, column), QtCore.QItemSelectionModel.NoUpdate)
        self.browser.horizontalScrollBar().setValue(h)
        self.browser.verticalScrollBar().setValue(v)

    def reset(self, meshes):
        meshes = tuple(meshes)
        pending = tuple(self.browser._mesh_row(mesh) for mesh in meshes)
        with QtCore.QSignalBlocker(self.browser):
            root_expansion = self.root.isExpanded() or not self.root.childCount()
            self._layout(meshes, pending)
            self.root.setExpanded(root_expansion and not self.root.isHidden())
        self.browser.filter_objects(self.browser.query)
        self.browser.tree_changed.emit()

    @contextmanager
    def visibility_transaction(self, before, after):
        rows = self._ordered(before)

        def sync(meshes):
            for row, mesh in zip(rows, meshes, strict=True):
                row.setCheckState(0, QtCore.Qt.Checked if mesh.visible else QtCore.Qt.Unchecked)
            for group in (self.root, *self.folders.values()):
                self.browser._sync_group_visibility(group)
            self.meshes = tuple(meshes)

        with QtCore.QSignalBlocker(self.browser):
            try:
                sync(after)
                yield
            except Exception:
                sync(before)
                raise

    @contextmanager
    def replace_transaction(self, before, after, *, append_only=False):
        old_rows = self._ordered(before)
        prior = {mesh.identity: (mesh, row) for mesh, row in zip(before, old_rows, strict=True)}
        rows = tuple(prior[mesh.identity][1] if mesh.identity in prior and prior[mesh.identity][0] is mesh
                     else self.browser._mesh_row(mesh) for mesh in after)
        new_items = {mesh.identity: row for mesh, row in zip(after, rows, strict=True)}
        retired = {row: new_items.get(identity) for identity, (_, row) in prior.items()}
        old_folders = self.folders.copy()
        old_items = self.items
        selection = self._selection()
        known = (self.root, *old_folders.values())
        state = [(group, group.parent(), self._rows(group), group.isHidden(), group.isExpanded(),
                  group.data(0, QtCore.Qt.CheckStateRole)) for group in known]
        visibility = {row: row.isHidden() for row in old_rows}
        with QtCore.QSignalBlocker(self.browser):
            try:
                self._layout(after, rows)
                if self.root.childCount() and not state[0][2]:
                    self.root.setExpanded(not self.root.isHidden())
                self._restore_selection(selection, retired)
                yield
                if self.browser.query:
                    # A renamed or reparented mesh may reveal a previously hidden ancestor.
                    self.browser.filter_objects(self.browser.query)
            except Exception:
                for group in (self.root, *self.folders.values()):
                    group.takeChildren()
                    if group not in known:
                        self._detach(group)
                self.folders = old_folders
                self.meshes, self.items = tuple(before), old_items
                for group, parent, children, hidden, expanded, checkbox in state:
                    if group.parent() is not parent:
                        self._detach(group)
                        if parent is not None:
                            parent.addChild(group)
                    group.addChildren(children)
                    group.setHidden(hidden)
                    group.setExpanded(expanded)
                    group.setData(0, QtCore.Qt.CheckStateRole, checkbox)
                for row, hidden in visibility.items():
                    row.setHidden(hidden)
                self._restore_selection(selection)
                raise
