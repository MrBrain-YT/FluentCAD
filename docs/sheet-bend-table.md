# Export a bend table

In **Sheet Metal → Flat Pattern**, choose **Export Bend Table CSV…**.
The table reports the bend direction, swept angle, inside radius, sheet
thickness, K-factor, allowance and guide positions for the displayed
blank. Lengths are in millimeters and the angle is in degrees. Up and
down match the DXF bend-center layers. The X coordinates are measured
from the origin of the developed blank; the Y limits respect end reliefs.

The table covers the one bend supported by Flat Pattern. It does not
change the model, save the preview settings, or generate machine-specific
tool assignments or a bend sequence.

For DXF output, **Export Separate DXFs…** places cut paths in the chosen
file and bend guides in a companion file ending in `-bends.dxf`. Both
files use the same millimeter coordinate system. Enable at least one
bend guide, then review the two paths before export. Choose a new name
if either file already exists. The standard **Export DXF…** command
still writes both into one file on separate layers.
