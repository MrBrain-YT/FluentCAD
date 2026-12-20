# Round Draft and multiple-body Shell

## Round Draft

In **Solid → Modify → Draft**, choose a neutral plane and the cylindrical or
conical wall to taper. The default pull follows the plane normal. The separate
**Pull Direction** field can instead reference an origin axis, a named
construction axis, a straight edge, or a cylindrical face; it must stay
perpendicular to the chosen plane. A saved direction referenced from an edge
or model face keeps its reviewed sign. **Flip Pull Direction** reverses it.

Round walls must be complete, coaxial around their own support, and bounded by
two planar ends. This includes outer walls and through bores with the selected
support crossing the neutral plane. Fixed Plane and Parting Line can change
one or both sides without moving the neutral ring. Relative adds to the
current signed angle; Absolute sets it directly, including zero on a
conical wall. Planar and round walls on one body are separate operations.
Partial walls, walls meeting an apex, and changes that hit an unrelated
feature are refused. The preview uses native cylinder/cone faces, not a
tessellated approximation.

The stable face and axis references are re-evaluated in Timeline history. If a
referenced datum is suppressed, the Draft is blocked rather than switching to
another direction. Round Draft and explicit pull axes use project format 243.

## Multiple-body Shell

Enable **Multiple Bodies** in **Solid → Modify → Shell**, or preselect several
solid bodies in the Browser. Click the faces to remove on each body. A listed
body with no selected face receives a closed cavity. Body memberships and
opening faces are stored separately and resolved against the original input
to the operation, not against an intermediate shell.

The main thickness applies to all listed bodies by default. To change one,
select its row and enable **Separate Thickness for Selected Body**. Its
direction and inside/outside thicknesses do not change the remaining bodies.
For example, one operation can create a closed inward shell on the base and
an open outward shell on the lid. Cancel leaves both untouched; confirming
commits both in one Timeline step. If one body cannot be shelled, none are
committed.

Each preview handles up to twelve separate bodies. Shell does not join bodies
or change the identities of bodies not selected for the operation. Multiple-body
Shell uses project format 244; earlier single-body Shell files remain readable.
