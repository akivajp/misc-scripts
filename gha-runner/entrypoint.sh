#!/usr/bin/env bash
# gha-runner のコンテナの入口。JIT の設定を環境変数 GHA_RUNNER_JITCONFIG で受け取り、1ジョブだけ動かして終わる。
# 設定は docker run の引数に書かず（ホストの ps に出さないため）、-e GHA_RUNNER_JITCONFIG で渡す。
set -euo pipefail

# 作業フォルダのボリュームは dind のコンテナが先に付けるので root の持ち物になる。runner に渡す
sudo chown runner:runner /home/runner/work

if [[ -z "${GHA_RUNNER_JITCONFIG:-}" ]]; then
  echo "GHA_RUNNER_JITCONFIG が空。gha-runner launch から起動する" >&2
  exit 2
fi
jit="$GHA_RUNNER_JITCONFIG"
# ジョブの環境に残さない
unset GHA_RUNNER_JITCONFIG

# --jitconfig の runner は1ジョブで登録ごと消える（ephemeral）
exec ./run.sh --jitconfig "$jit"
