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

## Local project folders and versions

The Data Panel offers **Local Projects** (recent and pinned), **Project Folder**
(a single folder you choose), **Shared Folder**, and the shipped example designs.
Filter by project name, folder path, or both. The pinned filter applies to local
projects. Local folders do not require a sign-in or an internet connection.

In **Shared Folder**, importing a copy writes a new verified native file. Opening
a shared project makes an unsaved separate copy. Save As with a new filename to
publish another revision; FluentCAD never overwrites a shared original as part
of this flow. A sync app can transport the folder outside FluentCAD, but FluentCAD
does not upload, synchronize versions, resolve cloud conflicts, or manage access.

File → **Save Named Version** saves the exact bytes of a clean local project.
File → **Open Named Version** opens a version in a separate unsaved tab. **Promote
Local Version** reviews the file and keeps a named backup of the current
saved bytes before changing the current version. Versions are local sidecar
files under `.fluentcad-versions` next to the project, grouped by the project
filename. They are not moved by project rename; return the project to its old
filename in the same folder to see that history again. Use Save As to put an
editable copy elsewhere.

In the Browser, **Save Component Copy As** writes a native project containing
one root component with up to 32 solid bodies. Exact solid positions, physical
materials, part number, and description are preserved with fresh identifiers.
The original assembly, linked sources, Timeline, and joints are not copied.

The Data Panel's **Project File Details** shows the saved file's type, unit,
version, and Timeline/mesh summary without opening the model or following
references. It does not include unsaved edits. Normal Save stops if the
project file changed since it was opened; Save As can keep your edits in a
new file. When Save As targets an existing file, the operation shows the
exact path before replacing it and checks it again after staging the copy.
