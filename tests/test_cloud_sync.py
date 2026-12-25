"""cloud-sync のテスト（rclone は偽物。設定・状態・同期フォルダはすべて一時ディレクトリの中）。

実行: uv run --with pytest --with rich pytest tests
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "cloud-sync"


def load_module() -> ModuleType:
    """拡張子の無いスクリプトをモジュールとして読み込む。"""
    loader = importlib.machinery.SourceFileLoader("cloud_sync", str(SCRIPT))
    spec = importlib.util.spec_from_loader("cloud_sync", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cloud_sync"] = mod
    loader.exec_module(mod)
    return mod


cs = load_module()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """ホームと設定を一時ディレクトリに向け、偽の rclone を置く。"""
    for k, v in {"HOME": "", "XDG_CONFIG_HOME": "cfg", "XDG_STATE_HOME": "state"}.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    set_rclone(tmp_path, "")
    return tmp_path


def set_rclone(root: Path, body: str) -> None:
    """偽の rclone を作る（引数を calls に残し、body を動かす）。"""
    f = root / "rclone"
    f.write_text(f'#!/bin/bash\necho "$*" >> "{root}/calls"\n{body}\n')
    f.chmod(0o755)


def calls(root: Path) -> list[str]:
    """偽の rclone の呼び出し。"""
    return (root / "calls").read_text().splitlines() if (root / "calls").exists() else []


def config(root: Path, remotes: str, defaults: str = "") -> Any:
    """設定ファイルを書いて読み込む。"""
    p = root / "config.toml"
    p.write_text(f'[defaults]\nrclone = "{root}/rclone"\nhistory_dir = "{root}/history"\nlog_dir = "{root}/logs"\n{defaults}\n{remotes}\n')
    return cs.load_config(p)


def entry(root: Path, name: str = "a", extra: str = "") -> str:
    """設定の1項目。"""
    return f'[remotes.{name}]\nremote = "r:{name}"\nlocal = "{root}/local-{name}"\n{extra}\n'


# ---- 古い版の整理 ----


def test_prune_only_removes_its_own_directories(root: Path) -> None:
    """退避先に置かれた、cloud-sync のものでないフォルダ（年の名前など）を消さない。"""
    cfg = config(root, entry(root, extra='remote_history = "r:hist"'))
    base = root / "history" / "a"
    names = ["2019", "1st-album", "2020-01-01 trip", "2020-01-01T000000", "2999-01-01T000000"]
    for n in names:
        (base / n).mkdir(parents=True)
    set_rclone(root, '[ "$1" = lsf ] && printf "%s/\\n" ' + " ".join(f"'{n}'" for n in names))
    assert cs.prune(cfg, cfg.entries["a"], quiet=True) == 2
    assert sorted(p.name for p in base.iterdir()) == sorted(set(names) - {"2020-01-01T000000"})
    assert [c for c in calls(root) if c.startswith("purge")] == ["purge r:hist/a/2020-01-01T000000"]


# ---- 設定の誤り ----


@pytest.mark.parametrize("remotes", [
    '[remotes.a]\nlocal = "/x"\n',  # remote が無い
    '[remotes.a]\nremote = "r:"\nlocal = "/x"\nmode = "one-way"\n',  # 双方向として動いてしまっていた
])
def test_load_config_rejects_invalid_entries(root: Path, remotes: str) -> None:
    """項目の不足や mode の書き間違いは、メッセージを出して終了する。"""
    with pytest.raises(SystemExit) as e:
        config(root, remotes)
    assert "a" in str(e.value.code)


# ---- 一方向バックアップ ----


@pytest.mark.parametrize("local", ["missing", "empty"])
def test_sync_mode_refuses_missing_or_empty_source(root: Path, local: str) -> None:
    """外付けディスクが外れているときなどに、クラウド側を空にしない。"""
    cfg = config(root, entry(root, extra='mode = "sync"\nremote_history = "r:hist"'))
    if local == "empty":
        (root / "local-a").mkdir()
    assert cs.run_entry(cfg, "a", dry_run=False, resync=False, max_delete=None) != 0
    assert not [c for c in calls(root) if c.startswith("sync")]
    assert cs.read_state("a")["state"] == "error"
    (root / "local-a").mkdir(exist_ok=True)
    (root / "local-a" / "f").write_text("x")
    assert cs.run_entry(cfg, "a", dry_run=False, resync=False, max_delete=None) == 0
    assert [c for c in calls(root) if c.startswith("sync")]
