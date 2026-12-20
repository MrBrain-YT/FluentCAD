# Sheet-metal edge returns and independent corners

## Opposite edge returns

In **Sheet Metal → Create → Opposite Edge Returns**, choose the two full
opposite edges along sketch X or Y. Selecting one full edge, or both opposite
edges, before opening the command seeds the direction.

Choose a type and bend direction independently on the minimum and maximum
edges:

- **Edge Flange**: inside radius, bend angle, and straight length or projected
  height from the inside/outside stock face. **Up to Plane** seats the native
  square tip on an earlier construction plane perpendicular to the return.
- **Open Hem**: 180° bend, gap and straight return.
- **Teardrop Hem**: exact circular bend from 185° to 265° and a tangent return.
  Choose a length that clears the stock and the other return.
- **Rolled Hem**: 270° bend, gap, and no straight return.

The joint operation retains the original central stock, thickness, body
identity and supported circles, rectangular cutouts and obround slots. It
rejects touching nonadjacent panels or returns that hit another body. The
flat pattern includes both bend allowances, using the sheet rule's K-factor
or the reviewed export value, and supports DXF with separate cut/bend files,
bend-table CSV, and linked drawings.

**Unfold** can open either or both bends with an unrolled straight panel kept
stationary. A rolled edge has no straight panel to fix or take a straight-panel
cut. The shared strip model supports reviewed cutouts and **Refold** without
changing the unrelated bodies. This operation is bounded to one rectangular
Base Flange and two full opposite edges; arbitrary edges and per-edge reliefs
are not added. The project format is 248 for opposite edge returns.

## Corner relief with separate bend settings

For two adjacent edges on a rectangular base, open **Corner Relief** and
enable **Set each corner bend separately**. The X and Y bends can have
different radii and angles from 1° to 90°, and the Y side can bend in the
opposite direction. The two leg lengths, square/round/triangular relief,
and supported stock cutouts still work as before. Both bends and the relief
are committed together as one history step.

The developed contour and bend table use each bend's own radius, signed
direction, angle and allowance. Round corner reliefs retain their exact DXF
arc. This option uses project format 249; older equal-angle corners open
without changing their previous results.

## Parallel bends by distance

**Parallel Bends by Distance** uses the same constant-thickness strip and
selective Unfold/Refold as sketch-line Parallel Bends, but does not require
editing or drawing bend lines. Choose X or Y and the minimum or maximum stock
edge. Enter two to six increasing full-width centerline distances from that
edge. Each row has its own radius, angle and bend direction; distances can use
expressions. Choose the stationary panel counting from the same edge.

The operation refuses overlapping bend zones, edited distances that change
order, positions outside the blank and existing holes that touch a bend zone.
Switching the reference from the minimum to the maximum edge reverses the
panel numbering, not the sign entered for each bend. Flat Pattern
and DXF/CSV export always use the physical sequence along the stock axis.
Project format 250 saves this mode; sketch-line bends still use their earlier
format where possible.
