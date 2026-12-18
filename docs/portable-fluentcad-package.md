# Portable FluentCAD package

Use File → **Export FluentCAD Package** on a saved project. If its Timeline
or Undo history links to pinned revisions, choose the exact local files when
prompted. The export contains the native project and explicitly selected
sources, and does not overwrite an existing package.

Use File → **Open FluentCAD Package** to review and extract it into a new
folder. The native model opens in a new tab, and included source revisions
remain under Sources, grouped by checksum. The operation does not follow
external links automatically, repoint source references, or sync with a
cloud account. This is a FluentCAD format, not Autodesk F3D or F3Z.
