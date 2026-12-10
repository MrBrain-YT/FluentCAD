"""Verify that the Windows executable contains FluentCAD's generated icon group."""
from argparse import ArgumentParser
from pathlib import Path
import struct

import pefile


def check_exe_icon(executable, icon):
    directory_header = struct.Struct('<HHH')
    file_entry = struct.Struct('<8sII')
    group_entry = struct.Struct('<8sIH')
    source = icon.read_bytes()
    reserved, kind, count = directory_header.unpack_from(source)
    if reserved or kind != 1 or not count:
        raise ValueError(f'Invalid icon directory: {icon}')

    with pefile.PE(str(executable)) as pe:
        resources = {entry.id: entry.directory.entries for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries
                     if hasattr(entry, 'directory')}

        def read_resource(resource_type, resource_id):
            entries = resources[pefile.RESOURCE_TYPE[resource_type]]
            languages = next(entry.directory.entries for entry in entries if entry.id == resource_id)
            value = languages[0].data.struct
            return pe.get_data(value.OffsetToData, value.Size)

        group = read_resource('RT_GROUP_ICON', 1)
        if directory_header.unpack_from(group) != (reserved, kind, count):
            raise ValueError('The executable does not contain the expected icon group')
        for index in range(count):
            appearance, length, offset = file_entry.unpack_from(source, directory_header.size + index * file_entry.size)
            embedded, size, resource_id = group_entry.unpack_from(group, directory_header.size + index * group_entry.size)
            if (appearance, length) != (embedded, size) or read_resource('RT_ICON', resource_id) != source[offset:offset+length]:
                raise ValueError(f'Embedded icon frame {index + 1} is not the FluentCAD icon')
    return count


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('executable', type=Path)
    parser.add_argument('icon', type=Path)
    args = parser.parse_args()
    print(f'Verified {check_exe_icon(args.executable, args.icon)} embedded icon frames.')
