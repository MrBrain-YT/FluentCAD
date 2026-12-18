# Bend a sheet along a sketch line

Create a separate sketch on the plane of a rectangular Base Flange.
Draw a straight interior line, parallel to one sheet axis, with both
ends on the opposite outside edges. In **Sheet Metal → Create → Bend
from Sketch Line**, choose the saved line, moving side, direction,
inside radius and angle. Preview the folded result and confirm. The
line is the center of the developed bend zone; this command uses the
mid-thickness arc length, conserving the original sheet volume.

The operation follows the saved reference and stops rebuilding if the
line becomes invalid. It supports a single full-width bend on a flat
rectangle without cutouts. Oblique, partial-width and multi-bend
cases, bend reliefs and cuts through the curved bend zone are not supported.

Use **Flat Pattern** on the active bend to preview, save or export a
developed blank. At K = 0.5 the blank matches the original stock
length and bend-line station, measured from the fixed edge. Changing
K changes the developed allowance, not the folded sheet. The saved
pattern follows changes to the bend line and supports the existing
DXF and bend-table exports.

**Unfold** can temporarily develop this bend with either straight leg
stationary. Use **Cut Unfolded Sheet** for supported cutouts clear of
the bend zone, then **Refold**. Cutouts are carried back to their
respective straight faces and appear in a flat pattern created from
the refolded result.
