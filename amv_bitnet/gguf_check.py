# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Is a GGUF file whole? The engine library maps the file and crashes when a part of it is missing."""
import os
import struct
from typing import BinaryIO, Optional

_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_STRING, _ARRAY = 8, 9
# Bytes that n weights need at least, for the types in 1.58-bit files: F32, F16, I2_S.
_BYTES = {0: lambda n: 4 * n, 1: lambda n: 2 * n, 36: lambda n: n // 4}


class _Reader:
    def __init__(self, file: BinaryIO, size: int) -> None:
        self.file, self.size = file, size

    def take(self, form: str):
        data = self.file.read(struct.calcsize("<" + form))
        if len(data) < struct.calcsize("<" + form):
            raise EOFError
        return struct.unpack("<" + form, data)

    def skip(self, count: int) -> None:
        if count > self.size - self.file.tell():
            raise EOFError
        self.file.seek(count, 1)

    def text(self) -> bytes:
        length, = self.take("Q")
        if length > self.size - self.file.tell():
            raise EOFError
        return self.file.read(length)

    def value(self, kind: int, depth: int = 0) -> Optional[int]:
        """Reads past a value; returns it if it is a 32-bit number."""
        if kind == _STRING:
            self.skip(self.take("Q")[0])
        elif kind == _ARRAY and depth < 4:
            item, count = self.take("IQ")
            if item in _SCALAR:
                self.skip(_SCALAR[item] * count)
            else:
                for _ in range(count):
                    self.value(item, depth + 1)
        elif kind == 4:
            return self.take("I")[0]
        elif kind in _SCALAR:
            self.skip(_SCALAR[kind])
        else:
            raise ValueError
        return None


def problem_of(path: str) -> Optional[str]:
    """What is wrong with the file, or None. Reads only the head of the file."""
    size = os.path.getsize(path)
    with open(path, "rb") as file:
        reader = _Reader(file, size)
        try:
            magic, version, tensors, values = reader.take("4sIQQ")
            if magic != b"GGUF":
                return "it is not a GGUF file"
            if version not in (2, 3):
                return f"its GGUF version ({version}) is not supported"
            if not tensors:
                return "it holds no weights"
            alignment = 32
            for _ in range(values):
                name = reader.text()
                number = reader.value(reader.take("I")[0])
                if name == b"general.alignment" and number:
                    alignment = number
            needed = 0
            for _ in range(tensors):
                reader.text()
                dimensions, = reader.take("I")
                if not 1 <= dimensions <= 4:
                    raise ValueError
                count = 1
                for length in reader.take(f"{dimensions}Q"):
                    count *= length
                kind, offset = reader.take("IQ")
                needed = max(needed, offset + _BYTES.get(kind, lambda n: 1)(count))
        except EOFError:
            return f"it ends inside its table of contents ({size} bytes)"
        except ValueError:
            return "its table of contents is damaged"
        needed += (file.tell() + alignment - 1) // alignment * alignment
    if size < needed:
        return f"it is incomplete: {size} of at least {needed} bytes"
    return None
