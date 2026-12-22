import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

from PySide6 import QtCore,QtGui,QtWidgets
from UI.main.ribbon_help import ribbon_help_html,show_ribbon_help
from UI.main.ribbon_help_geometry import DIAGRAMS,HELP,IsoPanel,arrow,polyline


class NativeRibbonHelpGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_world_diagram_panel_projected_points_and_arrow_heads(self):
        panel=IsoPanel((45,70),100,53)
        self.assertEqual(panel.interpolate(0,0),panel.corners[0])
        self.assertEqual(panel.interpolate(1,1),panel.corners[2])
        self.assertEqual(panel.lifted(20).corners[2][1],panel.corners[2][1]-20.)
        self.assertIn('Z',panel.outline())
        self.assertEqual(arrow((4,4),(4,4)),'')
        self.assertEqual(polyline((0,0),(2,2),closed=True),'M0 0L2 2Z')

    def test_all_new_native_tooltips_have_distinct_raster_and_bilingual_explanation(self):
        self.assertEqual(set(DIAGRAMS),set(HELP))
        unique=set()
        for key in DIAGRAMS:
            action=QtGui.QAction(f'<{key}>')
            action.setProperty('toolKey',key)
            action.setProperty('shortcutLabel','Ctrl+K')
            urls=[]
            for locale,i in (('English',0),('Russian',1)):
                with self.subTest(key=key,locale=locale):
                    markup=ribbon_help_html(action,locale,2)
                    document=QtGui.QTextDocument()
                    document.setHtml(markup)
                    text=document.toPlainText()
                    self.assertIn(HELP[key][i],text)
                    self.assertIn(f'<{key}>',text)
                    self.assertIn('Ctrl+K',text)
                    url=markup.split('src="',1)[1].split('"',1)[0]
                    raster=document.resource(QtGui.QTextDocument.ImageResource,QtCore.QUrl(url))
                    self.assertIsInstance(raster,(QtGui.QImage,QtGui.QPixmap))
                    self.assertEqual(raster.size(),QtCore.QSize(500,240))
                    image=raster.toImage() if isinstance(raster,QtGui.QPixmap) else raster
                    # Blue accent and pale support must both actually render.
                    accent=support=0
                    for y in range(12,228,2):
                        for x in range(12,488,2):
                            c=image.pixelColor(x,y)
                            if c.blue()>180 and c.blue()>c.red()+65:accent+=1
                            if c.red()>145 and c.green()>145 and c.blue()>145:support+=1
                    self.assertGreater(accent,20)
                    self.assertGreater(support,20)
                    urls.append(url)
            self.assertEqual(urls[0],urls[1])
            unique.add(urls[0])
        self.assertEqual(len(unique),len(DIAGRAMS))

    def test_tooltip_disabled_commands_and_unknown_keys_do_not_show_illustration(self):
        widget=QtWidgets.QWidget()
        self.addCleanup(widget.deleteLater)
        action=QtGui.QAction('Rib')
        action.setProperty('toolKey','rib')
        with patch.object(QtWidgets.QToolTip,'showText') as show:
            action.setEnabled(False)
            self.assertFalse(show_ribbon_help(widget,action,QtCore.QPoint(0,0),widget.rect(),'Russian'))
            show.assert_not_called()
            action.setEnabled(True)
            self.assertTrue(show_ribbon_help(widget,action,QtCore.QPoint(0,0),widget.rect(),'Russian'))
            self.assertIn('data:image/png;base64,',show.call_args.args[1])
            self.assertIn('толщину',show.call_args.args[1])
            action.setProperty('toolKey','unsupported-key')
            self.assertFalse(show_ribbon_help(widget,action,QtCore.QPoint(0,0),widget.rect(),'Russian'))
            self.assertEqual(show.call_count,1)
