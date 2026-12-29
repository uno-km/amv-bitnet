# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Every `amv-bitnet ...` command in the READMEs is accepted by the real argument parser. Nothing is executed."""
import argparse
import re
import shlex
import sys
from pathlib import Path

import pytest

import amv_bitnet.cli as cli

ROOT = Path(__file__).resolve().parents[1]


class _Parsed(BaseException):
    pass


def _commands():
    found = []
    for name in ("README.md", "README.pypi.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        for block in re.findall(r"```bash\n(.*?)```", text, re.S):
            for line in block.replace("\\\n", " ").splitlines():
                if line.startswith("amv-bitnet "):
                    found.append(pytest.param(line, id=f"{name}: {line[:60]}"))
    return found


def test_readmes_have_commands():
    assert len(_commands()) >= 8


@pytest.mark.parametrize("line", _commands())
def test_command_parses(monkeypatch, line):
    real = argparse.ArgumentParser.parse_args

    def parse_and_stop(self, *args, **kwargs):
        raise _Parsed(real(self, *args, **kwargs))

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_and_stop)
    monkeypatch.setattr(sys, "argv", shlex.split(line, comments=True))
    with pytest.raises(_Parsed) as parsed:
        cli.main()
    assert parsed.value.args[0].command
