"""A4 projection picker. Screen coordinates choose a witness, never measure it."""

import math

from PySide6 import QtCore, QtGui

from UI.main.drawing_base_view_dialog import DrawingSheetPreview
from UI.model.drawing_annotation_anchors import paper_anchor
from UI.model.drawing_base_view import PAPER_HEIGHT,PAPER_WIDTH

PICK_RADIUS=8.


class DrawingAnnotationCanvas(DrawingSheetPreview):
    anchorPicked=QtCore.Signal(object)
    paperPicked=QtCore.Signal(object)
    paperHovered=QtCore.Signal(object)
    ambiguous=QtCore.Signal()

    def __init__(self,parent=None):
        super().__init__(parent)
        self.setMinimumHeight(216)
        self.setMouseTracking(True)
        self.setAccessibleName('Drawing sheet with selectable projected anchors')
        self.picks=()
        self.highlighted=()
        self.hovered=None
        self.paper_mode=False
        self.annotation_texts=()

    def set_picks(self,view,offset,anchors,highlighted=()):
        self.picks=tuple((a,paper_anchor(view,a.xy,offset)) for a in anchors) if view is not None else ()
        self.highlighted=tuple(highlighted)
        self.hovered=None
        self.update()

    def set_annotation_texts(self,texts):
        self.annotation_texts=tuple(texts)
        self.update()

    def set_paper_mode(self,value):
        self.paper_mode=bool(value)
        self.hovered=None
        self.setCursor(QtCore.Qt.CrossCursor if value else QtCore.Qt.ArrowCursor)
        self.update()

    def _scale(self):
        return max(.001,min((self.width()-8)/PAPER_WIDTH,(self.height()-8)/PAPER_HEIGHT))

    def paper_from(self,point):
        factor=self._scale()
        return (point.x()-self.width()/2.)/factor, (self.height()/2.-point.y())/factor

    def screen_at(self,point):
        factor=self._scale()
        return QtCore.QPointF(self.width()/2.+point[0]*factor,self.height()/2.-point[1]*factor)

    def closest(self,point):
        hits=[]
        for anchor,paper in self.picks:
            mapped=self.screen_at(paper)
            dist=math.hypot(mapped.x()-point.x(),mapped.y()-point.y())
            if dist<=PICK_RADIUS:
                hits.append((dist,anchor))
        hits.sort(key=lambda hit:hit[0])
        if len(hits)>1 and hits[1][0]-hits[0][0]<1.4:
            return None,True
        return (hits[0][1] if hits else None),False

    def mousePressEvent(self,event):
        if event.button()!=QtCore.Qt.LeftButton:
            return super().mousePressEvent(event)
        if self.paper_mode:
            x,y=self.paper_from(event.position())
            if abs(x)<=PAPER_WIDTH/2. and abs(y)<=PAPER_HEIGHT/2.:
                self.paperPicked.emit((x,y))
                event.accept()
                return
        else:
            anchor,ambiguous=self.closest(event.position())
            if ambiguous:
                self.ambiguous.emit()
                event.accept()
                return
            if anchor is not None:
                self.anchorPicked.emit(anchor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self.paper_mode:
            x,y=self.paper_from(event.position())
            self.paperHovered.emit((x,y) if abs(x)<=PAPER_WIDTH/2. and abs(y)<=PAPER_HEIGHT/2. else None)
        else:
            anchor,_=self.closest(event.position())
            if anchor!=self.hovered:
                self.hovered=anchor
                self.setCursor(QtCore.Qt.PointingHandCursor if anchor else QtCore.Qt.ArrowCursor)
                self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self,event):
        if self.paper_mode:
            self.paperHovered.emit(None)
        self.hovered=None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self,event):
        super().paintEvent(event)
        if not self.picks and not self.annotation_texts:
            return
        painter=QtGui.QPainter(self)
        try:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            factor=self._scale()
            for item in self.annotation_texts:
                painter.setPen(QtGui.QColor('#273845'))
                x=self.screen_at(item.at)
                font=painter.font()
                font.setPixelSize(max(1,round(item.height*factor)))
                painter.setFont(font)
                align={'middle':QtCore.Qt.AlignHCenter,'start':QtCore.Qt.AlignLeft,'end':QtCore.Qt.AlignRight}[item.alignment]
                left=x.x()-50 if item.alignment=='middle' else x.x()-100 if item.alignment=='end' else x.x()
                painter.drawText(QtCore.QRectF(left,x.y()-6,100,12),align|QtCore.Qt.AlignVCenter,item.caption)
            for anchor,paper in self.picks:
                selected=anchor in self.highlighted
                hover=anchor==self.hovered
                p=self.screen_at(paper)
                color='#10a578' if selected else '#c7741e' if hover else '#3074aa'
                pen=QtGui.QPen(QtGui.QColor(color))
                pen.setWidthF(1.7 if selected or hover else .9)
                painter.setPen(pen)
                radius=4.2 if selected or hover else 2.7
                if anchor.kind=='circle':
                    painter.drawEllipse(p,radius,radius)
                    painter.drawLine(QtCore.QPointF(p.x()-radius,p.y()),QtCore.QPointF(p.x()+radius,p.y()))
                    painter.drawLine(QtCore.QPointF(p.x(),p.y()-radius),QtCore.QPointF(p.x(),p.y()+radius))
                else:
                    painter.drawRect(QtCore.QRectF(p.x()-radius,p.y()-radius,2.*radius,2.*radius))
        finally:
            painter.end()
