"""Small, built-in illustrations for the transfer picker, independent of the model."""
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtSvg


# Both formats show the same part: a flanged, bored mounting block. Changing
# only the material palette makes the difference immediately visible.
_SAMPLE = '''
<svg xmlns="http://www.w3.org/2000/svg" width="360" height="228" viewBox="0 0 360 228">
  <defs>
    <radialGradient id="a"><stop stop-color="{glow}" stop-opacity=".32"/>
      <stop offset="1" stop-color="{glow}" stop-opacity="0"/></radialGradient>
    <radialGradient id="s"><stop stop-color="#020810" stop-opacity=".84"/>
      <stop offset="1" stop-color="#020810" stop-opacity="0"/></radialGradient>
    <linearGradient id="top" x1="0" x2="1" y1="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stop-color="{top}"/><stop offset="1" stop-color="{top_end}"/></linearGradient>
    <linearGradient id="front" x1="0" x2="0" y1="0" y2="1" gradientUnits="objectBoundingBox">
      <stop stop-color="{front}"/><stop offset="1" stop-color="{front_end}"/></linearGradient>
    <linearGradient id="rim" x1="0" x2="1" y1="1" y2="0" gradientUnits="objectBoundingBox">
      <stop stop-color="{rim}"/><stop offset="1" stop-color="{rim_hi}"/></linearGradient>
  </defs>
  <ellipse cx="180" cy="106" rx="151" ry="101" fill="url(#a)"/>
  <g fill="none" stroke="#799eba" stroke-width="1" opacity=".16">
    <path d="M37 162 169 89 323 170 188 221Z"/>
    <path d="M69 176 199 105M100 188 229 122M132 200 262 139M162 211 292 155"/>
    <path d="M65 147 214 210M95 130 243 198M125 114 272 189M153 98 300 180"/>
  </g>
  <ellipse cx="182" cy="185" rx="149" ry="39" fill="url(#s)"/>
  <path d="M56 136 183 186 183 202 56 152Z" fill="{base_front}" stroke="{edge}"/>
  <path d="M183 186 305 132 305 148 183 202Z" fill="{base_side}" stroke="{edge}"/>
  <path d="M56 136 177 84 305 132 183 186Z" fill="{base_top}" stroke="{edge}"/>
  <g fill="#172533" stroke="{edge}">
    <ellipse cx="82" cy="136" rx="8" ry="4"/><ellipse cx="281" cy="133" rx="8" ry="4"/>
    <ellipse cx="183" cy="173" rx="8" ry="4"/>
  </g>
  <path d="M104 79 183 109 183 172 104 142Z" fill="url(#front)" stroke="{edge}"/>
  <path d="M183 109 256 77 256 139 183 172Z" fill="{side}" stroke="{edge}"/>
  <g fill="none" stroke="{edge}" opacity=".28">
    <path d="M105 108 182 138 255 106M105 117 182 147 255 115M105 126 182 156 255 124"/>
  </g>
  <path d="M93 70 172 36 266 71 183 108Z" fill="url(#top)" stroke="{edge}"/>
  <path d="M93 70 183 108 183 118 93 80Z" fill="{rim_side}" stroke="{edge}"/>
  <path d="M183 108 266 71 266 81 183 118Z" fill="{rim_dark}" stroke="{edge}"/>
  <ellipse cx="180" cy="72" rx="43" ry="19" fill="url(#rim)" stroke="{edge}"/>
  <ellipse cx="180" cy="72" rx="32" ry="13" fill="#192b3a"/>
  <path d="M149 74 Q181 86 211 74 Q204 64 180 63 Q156 64 149 74Z" fill="{bore}"/>
  <path d="M99 70 172 40 256 71" fill="none" stroke="#fff" opacity=".32"/>
  <circle cx="293" cy="104" r="2" fill="{glow}" opacity=".62"/>
  <circle cx="66" cy="113" r="2" fill="{glow}" opacity=".48"/>
</svg>
'''

_NEUTRAL = dict(glow='#9aacc2', top='#dae5ee', top_end='#8294a8', front='#8499af',
                front_end='#40556d', side='#516980', rim='#576b7d', rim_hi='#e7edf2',
                rim_side='#778da0', rim_dark='#4e6379', edge='#a8bacd', bore='#53677a',
                base_front='#40566b', base_side='#304458', base_top='#72849a')
_COLOR = dict(glow='#30c9e6', top='#ffd276', top_end='#db8544', front='#47d5d4',
              front_end='#147177', side='#146b82', rim='#ab5f3b', rim_hi='#ffe1a0',
              rim_side='#cd8249', rim_dark='#9a512c', edge='#8bc7c9', bore='#704a42',
              base_front='#644aa3', base_side='#483d7e', base_top='#9a79db')


@lru_cache(maxsize=2)
def format_art(mode):
    """Rasterize each static sample once, before it can enter the drag loop."""
    palette = _COLOR if mode == 'color' else _NEUTRAL
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(_SAMPLE.format(**palette).encode('ascii')))
    image = QtGui.QImage(720, 456, QtGui.QImage.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    renderer.render(painter)
    painter.end()
    return image
