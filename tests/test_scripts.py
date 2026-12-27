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


# ---- zfs-purge-bpool-snapshots.sh ----

# -H・-s creation を付けたときだけ、本物と同じく見出しなし・作成順で出す
ZFS_BPOOL = r"""
B=bpool/BOOT
old=($B/ubuntu_zzzzzz@autozsys_old001 $B/ubuntu_zzzzzz@autozsys_old002)
new=($B/ubuntu_aaaaaa@autozsys_new001 $B/ubuntu_aaaaaa@before-upgrade $B/ubuntu_aaaaaa@autozsys_new002)
[ -n "$FAKE_EMPTY" ] && old=() new=()
[[ "$*" == *-H* ]] || echo "NAME                                        USED"
if [[ "$*" == *"-s creation"* ]]; then printf '%s\n' "${old[@]}" "${new[@]}"; else printf '%s\n' "${new[@]}" "${old[@]}"; fi
"""


def test_bpool_purge_keeps_the_latest_by_creation(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    """データセットが複数あっても作成日時の新しいものを残し、autozsys でないスナップショットの名前を渡さない。"""
    fake.add("zfs", ZFS_BPOOL)
    fake.add("zsysctl")
    fake.add("sudo", 'exec "$@"')
    monkeypatch.setenv("LEAVE_COUNT", "2")
    assert fake.run("zfs-purge-bpool-snapshots.sh").returncode == 0
    assert [c for c in fake.calls if c.startswith("zsysctl")] == [f"zsysctl <state> <remove> <--system> <{i}>" for i in ("old001", "old002")]


@pytest.mark.parametrize("env", [{"FAKE_EMPTY": "1"}, {"LEAVE_COUNT": "all"}, {"LEAVE_COUNT": "-1"}])
def test_bpool_purge_does_nothing_without_targets(fake: Fake, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """対象が無いときや LEAVE_COUNT が不正なときに、zsysctl state remove を呼ばない。"""
    fake.add("zfs", ZFS_BPOOL)
    fake.add("zsysctl")
    fake.add("sudo", 'exec "$@"')
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    res = fake.run("zfs-purge-bpool-snapshots.sh")
    assert (res.returncode == 0) == ("LEAVE_COUNT" not in env)
    assert not [c for c in fake.calls if c.startswith("zsysctl")]


# ---- merge-zsh-histories.sh ----


def test_merge_histories_keeps_every_entry(fake: Fake) -> None:
    """末尾に改行の無いファイルや複数行のコマンドがあっても、履歴をつなげたり壊したりしない。"""
    # 呼ぶたびに違う秒を返す date（途中で秒が変わった場合の再現）
    fake.add("date", f'n=$(cat {fake.home}/n 2>/dev/null || echo 0); echo $((n + 1)) | tee {fake.home}/n')
    (fake.home / "h 1").write_bytes(b": 1:0;a\n: 3:0;c \x83\xa3")
    (fake.home / "h2").write_bytes(b": 2:0;b\n: 4:0;multi\\\nline2\n: 1:0;a\n")
    res = subprocess.run(["bash", str(REPO / "merge-zsh-histories.sh"), "h 1", "h2"], capture_output=True, timeout=30, cwd=fake.home)
    assert res.returncode == 0
    assert res.stdout == b": 1:0;a\n: 2:0;b\n: 3:0;c \x83\xa3\n: 4:0;multi\\\nline2\n"


def test_merge_histories_fails_when_input_cannot_be_read(fake: Fake) -> None:
    """読めない入力があるのに、欠けた結果を成功として返さない。"""
    (fake.home / "h1").write_text(": 1:0;a\n")
    (fake.home / "dir").mkdir()
    assert fake.run("merge-zsh-histories.sh", "h1", "dir").returncode != 0


# ---- run-docker.sh ----


def test_run_docker_keeps_spaces_in_volume_paths(fake: Fake) -> None:
    """空白を含むパスを -v に渡しても、別の引数に分かれない。"""
    fake.add("docker")
    assert fake.run("run-docker.sh", "--gpus", "-v", "/a b:/c", "-p", "1:1", "box", "img").returncode == 0
    assert fake.calls[-1] == "docker <run> <--gpus> <all> <--name> <box> <--hostname> <box> <-v> </a b:/c> <-p> <1:1> <-it> <img>"


@pytest.mark.parametrize("state, commands", [
    ("running", ["attach"]),
    ("exited", ["start", "attach"]),
    ("created", ["start", "attach"]),
    ("paused", ["unpause", "attach"]),
    ("restarting", None),
])
def test_run_docker_brings_up_an_existing_container(fake: Fake, state: str, commands: list[str] | None) -> None:
    """既にあるコンテナは、状態に応じて起動・再開してからつなぐ。扱えない状態なら、何もせず成功で終わらない。"""
    # 状態の絞り込みが無いか、一致するときだけ ID を出す
    fake.add("docker", f'[ "$1" = ps ] && {{ [[ "$*" != *status=* ]] || [[ "$*" == *status={state}* ]]; }} && echo 0123abcd; exit 0')
    res = fake.run("run-docker.sh", "box")
    assert (res.returncode == 0) == (commands is not None)
    assert [c for c in fake.calls if "<ps>" not in c] == [f"docker <{c}> <box>" for c in commands or []]


# ---- win11vm ----

# ボリュームをファイルで表した偽の virsh（仮想マシンは停止中）
VIRSH = r"""
V="$HOME/vols"; mkdir -p "$V"
case "$1" in
  domstate) echo "shut off" ;;
  vol-info) [ -e "$V/$4" ] ;;
  vol-delete) rm "$V/$4" ;;
  vol-clone) [ ! -e "$HOME/disk-full" ] && [ ! -e "$V/$5" ] && cp "$V/$4" "$V/$5" ;;
esac
"""


def test_win11vm_reset_can_be_retried(fake: Fake) -> None:
    """reset の複製が失敗しても（容量不足など）、もう一度 reset すれば戻せる。"""
    fake.add("virsh", VIRSH)
    vols = fake.home / "vols"
    vols.mkdir()
    (vols / "win11-eval.qcow2").write_text("used")
    (vols / "win11-eval-clean.qcow2").write_text("clean")
    (fake.home / "disk-full").touch()
    assert fake.run("win11vm/win11vm", "reset").returncode != 0
    (fake.home / "disk-full").unlink()
    res = fake.run("win11vm/win11vm", "reset")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (vols / "win11-eval.qcow2").read_text() == "clean"


def test_win11vm_reset_and_destroy_respect_the_in_use_mark(fake: Fake) -> None:
    """使用中の印があれば、同じプロジェクト名か --force を付けたときだけ、ディスクを消す操作に進む。"""
    fake.add("virsh", VIRSH)
    vols = fake.home / "vols"
    vols.mkdir()
    disk = vols / "win11-eval.qcow2"
    (vols / "win11-eval-clean.qcow2").write_text("clean")

    def reset(*args: str) -> bool:
        """reset が進んだか（断られたら、ディスクがそのまま残ることも確かめる）。"""
        disk.write_text("used")
        ok = fake.run("win11vm/win11vm", "reset", *args).returncode == 0
        assert disk.read_text() == ("clean" if ok else "used")
        return ok

    assert reset() and reset("mine")  # 印が無ければ今までどおり
    assert fake.run("win11vm/win11vm", "use", "mine").returncode == 0
    assert "reset mine" in fake.run("win11vm/win11vm", "reset").stderr
    assert not reset() and not reset("other") and not reset("--frce")
    assert reset("mine") and reset("--force") and reset("other", "--force")

    def destroy(*args: str) -> bool:
        """destroy が仮想マシンを消すところまで進んだか。"""
        fake.calls_file.unlink(missing_ok=True)
        ok = fake.run("win11vm/win11vm", "destroy", *args).returncode == 0
        assert ok == any("<undefine>" in c for c in fake.calls)
        return ok

    assert not destroy() and not destroy("mine") and not destroy("--force") and not destroy("--yes")
    assert destroy("--yes", "mine") and destroy("--yes", "--force")
    assert fake.run("win11vm/win11vm", "release").returncode == 0
    assert destroy("--yes")


def test_win11vm_download_recovers_from_interrupted_msi(fake: Fake) -> None:
    """MSI の取得が途中で切れたら、次の download で取り直す（途中のファイルを取得済みとみなさない）。"""
    fake.add("curl", 'while [ "$1" != -o ]; do shift; done; echo partial > "$2"; exit 18')
    for _ in range(2):
        assert fake.run("win11vm/win11vm", "download").returncode != 0
    assert len([c for c in fake.calls if c.startswith("curl")]) == 2


def test_win11vm_use_is_exclusive(fake: Fake) -> None:
    """同時に use しても、印を付けられるのは1つだけ。"""
    fake.add("virsh", VIRSH)
    script = str(REPO / "win11vm/win11vm")
    for _ in range(5):
        procs = [subprocess.Popen(["bash", script, "use", f"p{i}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(8)]
        assert [p.wait(timeout=30) for p in procs].count(0) == 1
        holder = (fake.home / "vms/win11-eval/in-use").read_text().splitlines()[0]
        assert fake.run("win11vm/win11vm", "use", holder).returncode == 0  # 同じ名前なら付け直せる
        assert fake.run("win11vm/win11vm", "release").returncode == 0


# ---- gha-runner ----


def test_gha_runner_reads_last_line_without_newline(fake: Fake) -> None:
    """設定ファイルの最後の行に改行が無くても読み落とさない（ラベルが付かず、ジョブが来なくなっていた）。"""
    conf = fake.home / ".config/gha-runner"
    conf.mkdir(parents=True)
    (conf / "proj.env").write_text("REPO=me/proj\nRUNNER_MEMORY=1g\nLABELS=proj-label")
    fake.add("docker")
    fake.add("gh", """[[ "$*" == *generate-jitconfig* ]] && echo '{"runner":{"id":7},"encoded_jit_config":"JIT-SECRET"}'""")
    res = fake.run("gha-runner/gha-runner", "launch", "proj-1")
    assert res.returncode == 0, res.stderr
    assert any("<labels[]=proj-label>" in c for c in fake.calls)
    assert "JIT-SECRET" not in "\n".join(fake.calls) + res.stdout + res.stderr
    # 片付けで消すのは、このインスタンスの名前だけ
    removed = {c for c in fake.calls if " <rm>" in c}
    assert removed == {"docker <rm> <-f> <gha-proj-1> <gha-proj-1-dind>", "docker <volume> <rm> <gha-proj-1-work>", "docker <network> <rm> <gha-proj-1>"}


@pytest.mark.parametrize("command", ["launch", "cleanup"])
def test_gha_runner_rejects_names_that_collide_with_dind(fake: Fake, command: str) -> None:
    """proj-dind を片付けると、proj の dind のコンテナを消してしまうので、その名前を断る。"""
    fake.add("docker")
    res = fake.run("gha-runner/gha-runner", command, "proj-dind")
    assert res.returncode != 0
    assert "-dind" in res.stderr
    assert fake.calls == []
    assert fake.run("gha-runner/gha-runner", "cleanup", "proj-dind-1").returncode == 0
