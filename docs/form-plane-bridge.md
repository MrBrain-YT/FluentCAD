# Bridge Form Planes

On the Surface ribbon choose **Bridge Form Planes**. Select two earlier
Form Planes on the same support, then choose +U or +V with a positive gap
between their facing boundaries. The surfaces must have matching transverse
origin/span. If their transverse span counts differ, the optional exact
refinement is limited to a common grid with no more than eight spans.

The command produces a new native cubic surface; it does not sew or
modify the source faces. The bridge matches the two boundary curves and
their first derivatives in the common support coordinates. Both source
identities are saved in the Timeline. An incompatible source edit or
suppression blocks the bridge instead of reusing its previous result.
Creased, locally refined, extended, or in-plane-deformed sources are not
accepted by this bounded bridge command.

## Symmetrize a Form Plane

In the Form Plane editor, choose U or V, choose which side supplies the
control points (or average them), then choose **Make Form Symmetric**.
The editor stages a reflection around the midpoint of the chosen support
span; **Cancel** discards it and **Finish Form** saves the updated cage.
The surface is symmetric at this point, but later pole edits are not
automatically mirrored. This covers regular, unextended cages with a
symmetric knot vector in the chosen direction, not creased or locally
refined forms. Keeping one side preserves its poles off the midplane,
not necessarily every evaluated surface point on that side.
