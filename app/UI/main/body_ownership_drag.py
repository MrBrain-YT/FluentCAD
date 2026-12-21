"""Guarded native Browser drag/drop for changing body ownership."""

from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.body_ownership_transfer import prepare_body_ownership_transfer


_BODY_MIME = 'application/x-fluentcad-internal-body-ownership'


class BodyOwnershipDrag:
    def __init__(self, browser, allowed, commit):
        self.browser = browser
        self.allowed = allowed
        self.commit = commit
        self.plan = None
        self.target = QtWidgets.QRubberBand(QtWidgets.QRubberBand.Rectangle, browser.viewport())
        self.target.setObjectName('bodyOwnershipDropTarget')
        self.target.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.target.hide()
        self.scroll_axis = 0
        self.scroll_timer = QtCore.QTimer(browser)
        self.scroll_timer.setInterval(45)
        self.scroll_timer.timeout.connect(self._scroll)

    def start(self):
        manager = self.browser.manager
        if manager is None or not self.allowed() or manager.active_component_occurrence is not None:
            return
        selected = self.browser.selectedItems()
        keys = [item.data(0, self.browser.OBJECT_ROLE) for item in selected if not item.isHidden()]
        if not keys or len(keys) != len(selected) or any(not key or key[0] != 'body' for key in keys):
            return
        try:
            self.plan = prepare_body_ownership_transfer(manager.parametric_graph, manager.current_part,
                                                        [key[1] for key in keys])
        except ValueError:
            return
        drag = QtGui.QDrag(self.browser)
        mime = QtCore.QMimeData()
        mime.setData(_BODY_MIME, b'internal')
        drag.setMimeData(mime)
        try:
            drag.exec(QtCore.Qt.MoveAction)
        finally:
            self.plan = None
            self.leave()
            drag.deleteLater()

    def _local(self, event):
        manager = self.browser.manager
        return (event.source() is self.browser and event.mimeData().hasFormat(_BODY_MIME)
                and bool(event.possibleActions() & QtCore.Qt.MoveAction) and self.plan is not None
                and manager is not None and manager.active_component_occurrence is None
                and self.allowed() and self.plan.current(manager.parametric_graph, manager.current_part))

    def _destination(self, item):
        tree = self.browser
        if item is tree.document or item is tree.groups['Bodies']:
            return self.plan.destination(None)
        if item is None or item.isHidden():
            return None
        component = item.data(0, tree.COMPONENT_ROLE)
        owner = component[0] if component else item.data(0, tree.BODY_DROP_ROLE)
        return self.plan.destination(owner) if isinstance(owner, str) else None

    def enter(self, event):
        if self._local(event):
            event.setDropAction(QtCore.Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def _scroll(self):
        bar = self.browser.verticalScrollBar()
        value = bar.value()
        bar.setValue(value + self.scroll_axis * bar.singleStep())
        if bar.value() == value:
            self.scroll_timer.stop()
        else:
            self.target.hide()

    def leave(self):
        self.target.hide()
        self.scroll_axis = 0
        self.scroll_timer.stop()

    def _track_scroll(self, point):
        height = self.browser.viewport().height()
        margin = min(24, height // 5)
        step = -1 if point.y() < margin else 1 if point.y() >= height - margin else 0
        if not step:
            self.scroll_timer.stop()
        elif step != self.scroll_axis or not self.scroll_timer.isActive():
            self.scroll_timer.start()
        self.scroll_axis = step

    def move(self, event):
        if not self._local(event):
            self.leave()
            event.ignore()
            return
        point = event.position().toPoint()
        self._track_scroll(point)
        item = self.browser.itemAt(point)
        destination = self._destination(item) if item is not None else None
        if destination is None or not self.plan.changes(destination):
            self.target.hide()
            event.ignore()
            return
        rect = self.browser.visualItemRect(item)
        self.target.setGeometry(rect.intersected(self.browser.viewport().rect()))
        self.target.raise_()
        self.target.show()
        event.setDropAction(QtCore.Qt.MoveAction)
        event.accept()

    def drop(self, event):
        self.leave()
        if self._local(event):
            target = self._destination(self.browser.itemAt(event.position().toPoint()))
            if target is not None and self.plan.changes(target) and self.commit(self.plan, target):
                event.setDropAction(QtCore.Qt.MoveAction)
                event.accept()
                return
        event.ignore()
