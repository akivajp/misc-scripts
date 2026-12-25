"""cloud-sync のテスト（rclone は偽物。設定・状態・同期フォルダはすべて一時ディレクトリの中）。

実行: uv run --with pytest --with rich pytest tests
"""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import os
import sys
import threading
import time
from collections.abc import Iterator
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


# ---- 排他 ----


def test_mutually_exclusive_entries_do_not_deadlock(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """互いに exclusive_with で指した2つの項目が同時に始まっても、待ち合ったままにならず、同時にも動かない。"""
    cfg = config(root, entry(root, "a", 'exclusive_with = ["b"]') + entry(root, "b", 'exclusive_with = ["a"]'))
    set_rclone(root, f'mkdir "{root}/running" || echo overlap >> "{root}/overlap"; sleep 0.1; rmdir "{root}/running"')
    original = cs.locked

    @contextlib.contextmanager
    def slow_locked(name: str, *, blocking: bool) -> Iterator[None]:
        with original(name, blocking=blocking):
            time.sleep(0.2)  # 1つ目のロックを取った後に、もう片方が割り込む時間を作る
            yield

    monkeypatch.setattr(cs, "locked", slow_locked)
    codes: list[int] = []
    # 直っていないと終わらないので、daemon にして join の時間切れで判定する
    threads = [threading.Thread(target=lambda n=n: codes.append(cs.run_entry(cfg, n, dry_run=False, resync=False, max_delete=None)), daemon=True) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert not any(t.is_alive() for t in threads)
    # 相手が動いている間に始まったほうは「すでに動いている」で終わることもある
    assert 0 in codes and set(codes) <= {0, cs.EXIT_BUSY}
    assert not (root / "overlap").exists()


def test_same_entry_is_busy_while_running(root: Path) -> None:
    """同じ項目が動いている間の実行は、状態を書き換えずに「すでに動いている」で終わる。"""
    cfg = config(root, entry(root, "a", 'exclusive_with = ["b"]') + entry(root, "b"))
    set_rclone(root, f'touch "{root}/started"; while [ ! -e "{root}/go" ]; do sleep 0.05; done')
    t = threading.Thread(target=cs.run_entry, args=(cfg, "a"), kwargs={"dry_run": False, "resync": False, "max_delete": None})
    t.start()
    while not (root / "started").exists():
        pass
    assert cs.run_entry(cfg, "a", dry_run=False, resync=False, max_delete=None) == cs.EXIT_BUSY
    assert cs.run_entry(cfg, "b", dry_run=False, resync=False, max_delete=None) == cs.EXIT_BUSY
    assert cs.read_state("a")["state"] == "running"
    (root / "go").touch()
    t.join(timeout=10)
    assert cs.read_state("a")["state"] == "idle"


# ---- 失敗の判定 ----


def test_state_is_judged_from_this_run_only(root: Path) -> None:
    """前回の「--resync が必要」のログが残っていても、今回の別の失敗を needs_resync にしない。"""
    cfg = config(root, entry(root))
    log = 'while [ "$1" != --log-file ]; do shift; done; echo "$MSG" >> "$2"; exit 1'
    set_rclone(root, log)
    for msg, state in (("ERROR : Must run --resync to recover.", "needs_resync"), ("ERROR : network unreachable", "error")):
        os.environ["MSG"] = msg
        try:
            assert cs.run_entry(cfg, "a", dry_run=False, resync=False, max_delete=None) == 1
        finally:
            del os.environ["MSG"]
        s = cs.read_state("a")
        assert s["state"] == state
        assert s["message"] == msg.split(" : ")[1]


# ---- 復元 ----


def test_restore_keeps_current_file_when_copy_fails(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """--force で戻す途中に失敗しても（容量不足など）、今あるファイルを壊さない。"""
    config(root, entry(root))
    old = root / "history" / "a" / "2026-01-01T000000" / "f.txt"
    old.parent.mkdir(parents=True)
    old.write_text("old")
    cur = root / "local-a" / "f.txt"
    cur.parent.mkdir()
    cur.write_text("current")
    args = ["--config", str(root / "config.toml"), "restore", "a", "f.txt", "2026-01-01T000000"]
    assert cs.main(args) == 1  # --force なしでは上書きしない

    def broken(src: Any, dst: Any, **kwargs: Any) -> None:
        Path(dst).write_text("ol")
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(cs.shutil, "copy2", broken)
        with pytest.raises(OSError):
            cs.main([*args, "--force"])
    assert cur.read_text() == "current"
    assert [p.name for p in cur.parent.iterdir()] == ["f.txt"]
    assert cs.main([*args, "--force"]) == 0
    assert cur.read_text() == "old"
    assert cs.main([*args, "--to", str(root / "out.txt")]) == 0
    assert (root / "out.txt").read_text() == "old"
