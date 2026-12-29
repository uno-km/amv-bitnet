# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Byte symbols of GPT-2 style tokenizers.

The vocabulary of these models writes every byte that is not printable ASCII as another
character ("é" is stored as "Ã©"). The released engine library compares and returns the
vocabulary entries as they are, so text other than ASCII has to be written in these symbols
for it and read back from them. Without that every such character reaches the model as "!".
"""
import codecs
from typing import Dict


def _table() -> Dict[int, str]:
    printable = [*range(33, 127), *range(161, 173), *range(174, 256)]
    table = {byte: chr(byte) for byte in printable}
    for byte in range(256):
        if byte not in table:
            table[byte] = chr(256 + len(table) - len(printable))
    return table


_SYMBOL = _table()
_BYTE = {symbol: byte for byte, symbol in _SYMBOL.items() if ord(symbol) > 127}


def to_symbols(text: str) -> str:
    """Printable ASCII, spaces and line breaks stay: the engine handles them itself. Tabs are symbols too."""
    return "".join(c if 32 <= ord(c) < 127 or c == "\n" else "".join(_SYMBOL[b] for b in c.encode("utf-8", "replace")) for c in text)


def to_bytes(text: str) -> bytes:
    """Bytes of a text that is written in symbols."""
    return b"".join(bytes([_BYTE[c]]) if c in _BYTE else c.encode("utf-8", "replace") for c in text)


class Decoder:
    """Text from the pieces of the engine; a character can be spread over several pieces."""

    def __init__(self, symbols: bool) -> None:
        self._symbols = symbols
        self._pieces = codecs.getincrementaldecoder("utf-8")("replace")
        self._text = codecs.getincrementaldecoder("utf-8")("replace")

    def decode(self, piece: bytes, final: bool = False) -> str:
        text = self._pieces.decode(piece, final)
        return self._text.decode(to_bytes(text), final) if self._symbols else text
