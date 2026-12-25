"""シェルスクリプトのテスト（zfs・zsysctl・docker・virsh などは偽のコマンドに差し替え、本物には触れない）。

実行: uv run --with pytest --with rich pytest tests
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


class Fake:
    """PATH の先頭に置く偽のコマンドと、その呼び出しの記録。"""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.calls_file = root / "calls"
        self.home = root / "home"
        self.bin.mkdir()
        self.home.mkdir()

    def add(self, name: str, body: str = "") -> None:
        """偽のコマンドを作る。引数は <> で囲んで記録する。body はその後に動かす bash のコード。"""
        f = self.bin / name
        f.write_text(f'#!/bin/bash\n{{ printf "{name}"; printf " <%s>" "$@"; echo; }} >> "{self.calls_file}"\n{body}\n')
        f.chmod(0o755)

    @property
    def calls(self) -> list[str]:
        """記録した呼び出し。"""
        return self.calls_file.read_text().splitlines() if self.calls_file.exists() else []

    def run(self, script: str, *args: str) -> subprocess.CompletedProcess[str]:
        """リポジトリのスクリプトを、偽のコマンドとホームで動かす。"""
        return subprocess.run(["bash", str(REPO / script), *args], capture_output=True, text=True, timeout=60, cwd=self.home)


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    """偽のコマンドの置き場所。"""
    f = Fake(tmp_path)
    monkeypatch.setenv("PATH", f"{f.bin}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(f.home))
    return f


# ---- zfs-purge-snapshots.sh ----

ZFS = r"""
[ "$1" = list ] || exit 0
case "${@: -1}" in
  tank) echo "tank/my data@snap 1"; echo "tank/x@a" ;;
  tank/data) echo tank/data@a; echo tank/data@b ;;
  tank/empty) ;;
  *) exit 1 ;;
esac
"""


def destroyed(fake: Fake) -> list[str]:
    """zfs destroy に渡された引数。"""
    return [c.removeprefix("zfs <destroy> ") for c in fake.calls if "<destroy>" in c]


def test_zfs_purge_quotes_names_with_spaces(fake: Fake) -> None:
    """空白を含む名前を分割しない（「tank/my data@snap 1」が、データセット tank/my の削除になっていた）。"""
    fake.add("zfs", ZFS)
    assert fake.run("zfs-purge-snapshots.sh", "-d", "2", "tank").returncode == 0
    assert destroyed(fake) == ["<tank/my data@snap 1>", "<tank/x@a>"]


@pytest.mark.parametrize("args", [["-n", "tank/data"], ["--dry-run", "tank/data"], ["-d", "x", "tank/data"], ["-h", "tank/data"], ["-d"]])
def test_zfs_purge_rejects_unknown_options(fake: Fake, args: list[str]) -> None:
    """知らないオプションを無視して削除を始めない。"""
    fake.add("zfs", ZFS)
    res = fake.run("zfs-purge-snapshots.sh", *args)
    assert (res.returncode == 0) == (args[0] == "-h")
    assert fake.calls == []


def test_zfs_purge_reports_list_failure(fake: Fake) -> None:
    """一覧を取れなければ、スナップショットが無いことにせず止まる。"""
    fake.add("zfs", ZFS)
    assert fake.run("zfs-purge-snapshots.sh", "tank/none", "tank/data").returncode != 0
    assert destroyed(fake) == []
    assert fake.run("zfs-purge-snapshots.sh", "tank/empty", "--depth=1", "tank/data").returncode == 0
    assert destroyed(fake) == ["<tank/data@a>", "<tank/data@b>"]
