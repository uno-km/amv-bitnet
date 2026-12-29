# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""`download --force` reaches the downloader."""
import sys
from unittest.mock import patch

import amv_bitnet.cli as cli


def test_download_force_is_passed_on(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["amv-bitnet", "download", "bitnet-large", "--force"])
    with patch.object(cli, "download_model") as download:
        cli.main()
    assert download.call_args.kwargs["force"] is True
