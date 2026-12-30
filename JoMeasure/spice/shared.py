"""Small foreground ngspice binding for the fixed, local ideal-model scripts."""
from argparse import ArgumentParser
import ctypes as c
import json
import math
from pathlib import Path


class SpiceError(RuntimeError):
    pass


def require(condition, detail):
    if not condition:
        raise SpiceError(str(detail))


class CX(c.Structure):
    _fields_ = [('real', c.c_double), ('imag', c.c_double)]


class VI(c.Structure):
    _fields_ = [('name', c.c_char_p), ('type', c.c_int), ('flags', c.c_short),
                ('real', c.POINTER(c.c_double)), ('comp', c.POINTER(CX)),
                ('length', c.c_int)]


class Spice:
    """One foreground simulator per process; no background or concurrent calls."""
    def __init__(self):
        self.lib = c.CDLL('libngspice.so.0')
        lib = self.lib
        lib.ngSpice_Init.argtypes = [c.c_void_p] * 7
        lib.ngSpice_Init.restype = c.c_int
        lib.ngSpice_Circ.argtypes = [c.POINTER(c.c_char_p)]
        lib.ngSpice_Circ.restype = c.c_int
        lib.ngSpice_Command.argtypes = [c.c_char_p]
        lib.ngSpice_Command.restype = c.c_int
        lib.ngGet_Vec_Info.argtypes = [c.c_char_p]
        lib.ngGet_Vec_Info.restype = c.POINTER(VI)
        require(lib.ngSpice_Init(None, None, None, None, None, None, None) == 0,
                'ngspice initialization failed')

    def run(self, title, lines, analysis):
        lib = self.lib
        require(lib.ngSpice_Command(b'destroy all') == 0, 'ngspice reset failed')
        raw = [x.encode() for x in [title, *lines, '.end']] + [None]
        require(lib.ngSpice_Circ((c.c_char_p * len(raw))(*raw)) == 0,
                f'{title}: circuit rejected')
        require(lib.ngSpice_Command(analysis.encode()) == 0,
                f'{title}: analysis failed')

    def vector(self, name, *, complex_values=False):
        ptr = self.lib.ngGet_Vec_Info(name.encode())
        require(bool(ptr), f'missing vector {name}')
        v = ptr.contents
        require(1 < v.length <= 1_000_000, f'invalid vector size {name}')
        if complex_values and bool(v.comp):
            values = [complex(v.comp[i].real, v.comp[i].imag) for i in range(v.length)]
        else:
            require(bool(v.real), f'missing real vector data {name}')
            values = [v.real[i] for i in range(v.length)]
        require(all(math.isfinite(x.real) and math.isfinite(x.imag) for x in values),
                f'non-finite vector {name}')
        return values


def output_path(description):
    parser = ArgumentParser(description=description)
    parser.add_argument('--output', type=Path, required=True, help='new report file in an existing directory')
    path = parser.parse_args().output
    if path.exists() or path.is_symlink():
        parser.error('output already exists')
    if not path.parent.is_dir():
        parser.error('output parent must exist')
    return path


def write_report(path, data):
    # Exclusive even if a different process creates the destination meanwhile.
    encoded = json.dumps(data, indent=2, allow_nan=False) + '\n'
    with path.open('x', encoding='utf-8') as fp:
        fp.write(encoded)
