"""Resolve the native entry method named by the installed game's CLR header."""

import struct
import sys

import dnfile


with dnfile.dnPE(sys.argv[1], fast_load=True) as pe:
    pe.parse_data_directories(directories=[14])
    if pe.net is None:
        sys.exit("The executable has no CLR header.")
    token = pe.net.struct.EntryPointTokenOrRva
    if token >> 24 != 0x06 or not token & 0xFFFFFF:
        sys.exit(f"Expected a CLR method token, got {token:#x}.")
    methods = pe.net.mdtables.MethodDef.rows
    row = (token & 0xFFFFFF) - 1
    if row >= len(methods):
        sys.exit(f"CLR entry method {token:#x} is outside the method table.")
    method = methods[row]
    if not (str(method.Name) == "_WinMainCRTStartup" and method.ImplFlags.miNative and method.ImplFlags.miUnmanaged):
        sys.exit("The CLR entry method differs from the native CRT entry in the tested Steam release.")
    by_name = {str(row.Name): (index, row) for index, row in enumerate(methods, 1)}
    guard_index, guard = by_name["ManagedGuardedMain"]
    _, native_guard = by_name["GuardedMainWrapper"]
    if not (guard.ImplFlags.miIL and native_guard.ImplFlags.miNative and native_guard.ImplFlags.miUnmanaged):
        sys.exit("The managed startup wrapper or its native target differs from the tested Steam release.")
    # The ordinary path through ManagedGuardedMain calls GuardedMainWrapper with the same arguments.
    # The managed exception reporting path still requires CLR support.
    fixup_rva = pe.net.struct.VTableFixupsRva
    fixup_size = pe.net.struct.VTableFixupsSize
    guard_token = 0x06000000 | guard_index
    slots = []
    for slot_rva, count, flags in struct.iter_unpack("<IHH", pe.get_data(fixup_rva, fixup_size)):
        if not flags & 1:
            continue
        for index, (value,) in enumerate(struct.iter_unpack("<I", pe.get_data(slot_rva, 4 * count))):
            if value == guard_token:
                slots.append(slot_rva + 4 * index)
    if len(slots) != 1:
        sys.exit(f"Expected one ManagedGuardedMain fixup, found {len(slots)}.")
    print(hex(method.Rva))
    print(f"{slots[0]:#x}={native_guard.Rva:#x}")
