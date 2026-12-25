"""Keep our own function and module documentation out of the running server's memory.

``src`` carries about 11 MB of docstrings and the server reads none of them. :func:`install` makes every module of ``src`` imported
after it load without them. Python's ``-OO`` does the same but also removes every ``assert``, in this code and in every installed
package, and the class docstrings that pydantic copies into a JSON schema; here both stay, and no installed package is touched.
A file that names ``__doc__`` keeps everything. The instructions and line tables stay python's own, so a traceback reads as before.

The compiled result has its own cache file beside python's (``x.cpython-312.opt-nodoc1.pyc``), checked against the source by python's
own rules, so a script or a helper process that imports the same module still gets the ordinary one.
"""

from __future__ import annotations

import opcode
import os
import re
import sys
from importlib.machinery import (
    BYTECODE_SUFFIXES,
    EXTENSION_SUFFIXES,
    SOURCE_SUFFIXES,
    ExtensionFileLoader,
    FileFinder,
    SourceFileLoader,
    SourcelessFileLoader,
)
from types import CodeType
from typing import Any

CACHE_TAG = "opt-nodoc1"
_SRC = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CO_OPTIMIZED = 0x1
_LOADS_CONST_0 = re.compile(rb"(?s)(?:..)*?[" + b"".join(re.escape(bytes([op])) for op in opcode.hasconst if op < 256) + rb"]\0")
_STORE_NAME_0 = bytes([opcode.opmap["STORE_NAME"], 0])


def strip(code: CodeType, module: bool = True) -> CodeType:
    consts = [strip(const, False) if isinstance(const, CodeType) else const for const in code.co_consts]
    if consts and isinstance(consts[0], str):
        load = _LOADS_CONST_0.match(code.co_code)
        if module:
            fills_doc = load and code.co_names[:1] == ("__doc__",) and code.co_code.startswith(_STORE_NAME_0, load.end())
            unused = fills_doc and not _LOADS_CONST_0.match(code.co_code, load.end())
        else:
            unused = code.co_flags & _CO_OPTIMIZED and not load
        if unused:
            consts[0] = None
    return code.replace(co_consts=tuple(consts))


class NoDocstringLoader(SourceFileLoader):

    def source_to_code(self, data: Any, path: Any, *args: Any, **kwargs: Any) -> CodeType:
        code = super().source_to_code(data, path, *args, **kwargs)
        return code if b"__doc__" in data else strip(code)

    def get_data(self, path: str) -> bytes:
        return super().get_data(_own_cache(path))

    def set_data(self, path: str, data: bytes, **mode: Any) -> None:
        super().set_data(_own_cache(path), data, **mode)


def _own_cache(path: str) -> str:
    return f"{path[:-4]}.{CACHE_TAG}.pyc" if path.endswith(".pyc") else path


def install(root: str = _SRC) -> None:
    finder = FileFinder.path_hook(
        (ExtensionFileLoader, EXTENSION_SUFFIXES),
        (NoDocstringLoader, SOURCE_SUFFIXES),
        (SourcelessFileLoader, BYTECODE_SUFFIXES),
    )

    def hook(path: str) -> Any:
        if path != root and not path.startswith(root + os.sep):
            raise ImportError("not our code", path=path)
        return finder(path)

    sys.path_hooks.insert(0, hook)
    for path in [p for p in sys.path_importer_cache if p == root or p.startswith(root + os.sep)]:
        del sys.path_importer_cache[path]
