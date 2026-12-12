"""Apply the browser hooks for package loading, Scaleform uploads, and audio decoding."""

import argparse
import hashlib
import json
from pathlib import Path
import sys


HOOKS = {
    '5b89d0': '5b89d0',  # Name table polling while the package opens asynchronously.
    '5ad230': '5ad2c8',  # Iteration over serialized properties during package loading.
    '5cf5e0': '5cf648',  # Synchronous loop driving the package linker through its loading stages.
}

BUFFER_WRITER = b'void F_183c930(CPU* __restrict c) {'
BUFFER_UNMAP = b'ST32(R(4), 0x183c9d7ull);'
NATIVE_ENTRY = b'void F_1f2a1a7(CPU* __restrict c) {'
VORBIS_IMPORTS = (
    (0x2257d20, 'ov_pcm_seek_page'), (0x2257d24, 'ov_clear'),
    (0x2257d28, 'ov_time_total'), (0x2257d2c, 'ov_pcm_total'),
    (0x2257d30, 'ov_info'), (0x2257d34, 'ov_open_callbacks'), (0x2257d38, 'ov_read'),
)
SUPPORTED_EXE_SHA256 = 'b1d87e9a59b9f49fc2acf07cc54e5312df47626aaacade581057c8204f12745d'


def check_executable(executable):
    if not executable.is_file():
        sys.exit(f'Goat Simulator executable not found at {executable}. Pass the Steam install directory with -GameRoot.')
    with executable.open('rb') as game:
        digest = hashlib.file_digest(game, 'sha256').hexdigest()
    if digest != SUPPORTED_EXE_SHA256:
        sys.exit(f'The executable has SHA-256 {digest}. This build supports {SUPPORTED_EXE_SHA256}.')


def bind_vorbis_imports(code, newline):
    declaration = b'    extern void hle_bind_vorbis_import(uint32_t, const char*);'
    if declaration in code:
        return code
    # These IAT slots are tied to the executable digest checked below.
    hook = newline.join([NATIVE_ENTRY, declaration] + [
        f'    hle_bind_vorbis_import(0x{slot:x}u, "{name}");'.encode()
        for slot, name in VORBIS_IMPORTS
    ])
    return code.replace(NATIVE_ENTRY, hook, 1)


def note_scaleform_write(code, newline):
    prefix, function, tail = code.partition(BUFFER_WRITER)
    body, close, rest = tail.partition(newline + b'}')
    if body.count(BUFFER_UNMAP) != 1:
        sys.exit('The translated Scaleform buffer writer has no unique Unmap call.')
    declaration = b'extern void d3d11_note_buffer_write(uint64_t, uint32_t, uint32_t);'
    if declaration not in body:
        call = body.rfind(newline, 0, body.index(BUFFER_UNMAP))
        # ESI holds the mapped buffer, EBP points to its byte offset, and EDI holds the memcpy length.
        hint = (newline + b'    { ' + declaration + newline
                + b'      d3d11_note_buffer_write(R(6), (uint32_t)LD32((uint32_t)R(5)), (uint32_t)R(7)); }')
        body = body[:call] + hint + body[call:]
    return prefix + function + body + close + rest


def patch_generated_code(build):
    executable = Path(json.loads((build / 'coverage.json').read_text(encoding='utf-8'))['exe'])
    check_executable(executable)

    pending = dict(HOOKS)
    found_buffer_writer = False
    found_native_entry = False
    for source in sorted((build / 'gen').glob('funcs_*.c')):
        code = original = source.read_bytes()
        newline = b'\r\n' if b'\r\n' in code else b'\n'
        for function, address in list(pending.items()):
            signature = f'void F_{function}(CPU* __restrict c) {{'.encode()
            if signature not in code:
                continue
            label = f'L_{address}:'.encode() + newline
            before, match, after = code.partition(label)
            if not match:
                sys.exit(f'The translated UE3 package linker has no label at {address}.')
            if not after.startswith(b'    { static unsigned package_polls_;'):
                hook = newline.join((
                    b'    { static unsigned package_polls_;',
                    b'      if ((++package_polls_ & 255) == 0) {',
                    b'          extern void rt_hle_tick(CPU*);',
                    b'          rt_hle_tick(c);',
                    b'      }',
                    b'    }',
                    b'',
                ))
                code = before + label + hook + after
            del pending[function]
        if BUFFER_WRITER in code:
            code = note_scaleform_write(code, newline)
            found_buffer_writer = True
        if NATIVE_ENTRY in code:
            code = bind_vorbis_imports(code, newline)
            found_native_entry = True
        if code != original:
            source.write_bytes(code)
        if not pending and found_buffer_writer and found_native_entry:
            return
    missing = list(pending) + ([] if found_buffer_writer else ['Scaleform buffer writer'])
    if not found_native_entry:
        missing.append('native entry')
    sys.exit(f'The translated UE3 game is missing {", ".join(missing)}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('build', type=Path, nargs='?')
    action.add_argument('--check-exe', type=Path)
    args = parser.parse_args()
    if args.check_exe is not None:
        check_executable(args.check_exe)
    else:
        patch_generated_code(args.build)
