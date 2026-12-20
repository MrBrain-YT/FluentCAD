# Parallel sheet bends and development

Use this workflow for a rectangular native Base Flange such as a channel,
an offset bracket, or a folded tray side with bends on a single axis. It
creates exact planar and cylindrical faces. It is not a forming simulation,
a collision-free manufacturing guarantee, or a replacement for validated
material and tooling data.

## Fold the stock

1. Save one or more sketches on the stock plane after creating the stock
   profile. Draw two to six separate straight construction lines that reach
   both opposite edges. The lines may belong to one or several sketches and
   must all run across the same pair of edges.
2. With the Base Flange active, open **Sheet Metal → Create → Parallel
   Bends**. Add the lines. The dialog orders them by coordinate across the
   stock. Choose a bend direction, inner radius and angle for each one.
   A positive bend turns toward the sketch normal when traversed in order.
3. Choose the straight panel to keep in its original position. Preview
   isolates the sheet without changing the saved model. Apply saves one
   Timeline step. Editing that step can change the bends without recreating
   the Base Flange. Undo restores the previous operation.

Bend bands use the mid-thickness radius for dividing the original blank.
Adjacent bands may not overlap, and each straight panel must retain
positive width. The original sheet volume is checked after folding. The
operation refuses nonadjacent panels touching or overlapping, including
contact with a different body in the document. Body IDs and unrelated bodies
are preserved.

The blank may contain up to 32 existing circular, rectangular, or straight
obround holes. Each must lie entirely inside a straight panel. Native arcs
remain circular. Moving a bend line leaves each hole at its original stock coordinates.
Cutouts that touch the fold band or
stock boundary prevent the rebuild. Off-axis or shortened lines also fail
without producing an approximate result.

## Unfold, cut and refold

**Unfold** can open any selected subset of the bends. The stationary panel
stays at the exact position and orientation it had in the folded part.
You can preselect one broad planar face for that panel and cylindrical faces
for the bends to open; these selections seed the dialog, which still shows
the choices before Apply. Bent sections that are not selected retain their
angle and radius. K-factor sets the developed lengths of the sections that
are opened.

**Cut Unfolded Sheet** supports exact circles, rotated rectangles, and
straight obrounds. For numerical placement, X runs along the **full**
developed blank, even when one bend remains folded. The panel intervals in
the dialog show which X values belong to each straight part, and Y runs
across the width. The center is saved as a panel ID and local offset so a
different K-factor does not shift a cut to another panel.

To cut multiple shapes together, unfold all bends, draw a new sketch on a
broad face of the unfolded sheet, and choose **Use saved sketch regions**.
Select up to 24 exact closed regions in the same sketch. Each must fit
entirely in a straight panel; different cuts in one operation may use
different panels. The cut is associative with the saved sketch. Regions with islands and unsupported contour types are refused. An
overlap or invalid shape rejects the operation as a whole. Existing and
authored cutouts together are limited to 64 per strip.

**Rectangle across bends** is the limited through-bend option. Use a
rectangle aligned with the developed X/Y axes whose two X ends lie inside
different straight panels; the Y sides stay clear of both long stock edges.
It can cross one or several complete bend bands, including bands held
folded. The exact curved portions of the cut follow the native sheet
thickness during Refold. The two endpoints remain anchored to their
respective panels when K-factor changes. In grouped sketch mode, enable **Allow axis-aligned rectangles across
bends** to use the same operation on a rectangular sketch region. Other
shapes in the group still need to fit entirely on one straight panel.

**Refold** returns the developed sheet to the original fold angles while
carrying the cutouts back to each original local panel. If there are no new
cutouts, Refold reuses the original folded solid.

## Export the developed blank

**Flat Pattern** is independent of the temporary Unfold selection. It
develops all bends at the chosen production K-factor, preserving the local
placement of cutouts. Save the pattern in the project to update or reference
it later. Split DXFs use the same millimeter coordinates for the cut outline
and all selected bend guides. The CSV table includes each bend's angle,
radius, thickness, direction, allowance, and start/center/end coordinates.
Drawings sourced from a saved pattern can include all the same guides.

Projects containing this workflow, including only in Undo or Redo, use
`.fcad` archive version 238. Older single-bend and corner-relief formats
continue to load without conversion.
