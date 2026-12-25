# gha-runner

GitHub Actions の self-hosted runner を、**1ジョブごとに使い捨てるコンテナ**で動かすスクリプト。
runner のコンテナごとに専用の Docker デーモン（`docker:dind`）を組にし、ジョブが1本終わるたびに組ごと消して作り直す。
systemd --user のテンプレートユニットで常駐させる。sudo は要らない（docker グループに入っていればよい）。

## 形

```
systemd --user: gha-runner@<インスタンス>.service（Restart=always）
  └ gha-runner launch <インスタンス>
      ├ gh api で JIT の設定を1個もらう（ホスト側。gh のトークンはコンテナに入れない）
      ├ docker network create gha-<インスタンス>           … ほかのコンテナから dind の API に届かない専用のブリッジ
      ├ docker run -d gha-<インスタンス>-dind  docker:dind（--privileged。dockerd は 127.0.0.1:2375 だけで待ち受ける）
      └ docker run --rm gha-<インスタンス>  gha-runner:<Ubuntu の版>
            --network container:gha-<インスタンス>-dind     … dind とネットワークの名前空間を共有
            DOCKER_HOST=tcp://127.0.0.1:2375、run.sh --jitconfig …（1ジョブで終了）
  └ 終わったら コンテナ・作業フォルダのボリューム・ネットワーク・残った登録 を消す → systemd が次の周を起動
```

- イメージは GitHub の `ubuntu-24.04` / `ubuntu-22.04` の環境に寄せる: ユーザー `runner`（uid 1001、パスワードなしの sudo）、作業フォルダ `/home/runner/work`、`rustup`（ツールチェーンなし）、`gh`、docker の CLI と buildx。
  ワークフローの `sudo apt-get`・`services:`（`127.0.0.1:<ポート>` でつなぐ形）・`docker run -p`・Xvfb は、書き換えずに動く。
- ジョブが作るコンテナ（`services:`・`docker run`・buildx）は dind の中にでき、ホストの Docker には何も作られない。dind が公開したポートは runner から `127.0.0.1` で見え、ホストのポートとはぶつからない。
- 登録はリポジトリ単位の JIT（`generate-jitconfig`）。`config.sh` も登録トークンも使わず、毎周ちがう名前（`<ホスト名>-<インスタンス>-<UNIX 時刻>`）で登録し、1ジョブで GitHub が消す。ジョブを受けずに止めた周の登録は `cleanup` が消す。
- ホストのパス・docker.sock・ホームはマウントしない。

## 必要なもの

- Docker（rootful。実行するユーザーが docker グループに入っていること）
- `gh`（対象のリポジトリの admin 権限のあるトークンでログイン済み）、`jq`
- systemd --user で常駐させるなら、`loginctl enable-linger <ユーザー>`（再起動後も上がるように）

## 使い方

```sh
# 1. 設定ファイルを置く（秘密は書かない）。末尾の -<数字> を外した名前にすると、-1・-2 で共有できる
mkdir -p ~/.config/gha-runner
cp example.env ~/.config/gha-runner/myproj-2404.env && $EDITOR ~/.config/gha-runner/myproj-2404.env

# 2. イメージを作る（runner の最新版を取り、リリースノートの SHA-256 と照合する）
./gha-runner build-image --ubuntu 24.04

# 3. 試しに1周だけ前面で動かす（ジョブを1本受けて終わる。Ctrl-C で止めると登録も消す）
./gha-runner launch myproj-2404-1

# 4. 常駐させる（ユニットはこのスクリプトの絶対パスで ~/.config/systemd/user に置かれる）
./gha-runner install-units
systemctl --user enable --now gha-runner@myproj-2404-1 gha-runner@myproj-2404-2 gha-runner-image.timer
journalctl --user -u 'gha-runner@*' -f      # 起動・終了のログ（ジョブのログは GitHub にある）
./gha-runner status                          # コンテナ・ユニット・イメージ・登録された runner
```

ワークフローでは、設定ファイルの `LABELS` のラベルを `runs-on` に書く。リポジトリの変数で切り替えると、変数を消すだけで GitHub の環境に戻せる:

```yaml
runs-on: ${{ vars.CI_RUNNER_UBUNTU_2404 || 'ubuntu-24.04' }}
```

ラベルは GitHub の環境のもの（`ubuntu-24.04` など）と同じ名前にしない。

## 設定ファイル

`~/.config/gha-runner/<インスタンス>.env`、無ければ末尾の `-<数字>` を外した名前を読む。`KEY=VALUE` の行だけを読み、シェルとしては実行しない。
インスタンスの名前に使えるのは英数字と `-`。末尾の `-dind` は、別のインスタンスの dind のコンテナと名前がぶつかるので使えない（`myproj-dind-1` のように途中にあるのはよい）。

| 項目 | 既定 | 意味 |
|---|---|---|
| `REPO` | （必須） | 対象のリポジトリ `owner/repo` |
| `UBUNTU` | `24.04` | イメージの版（`gha-runner:<版>`） |
| `LABELS` | 空 | 足すラベル（カンマ区切り）。`self-hosted,linux,x64` は自動で付く |
| `RUNNER_CPUS` / `RUNNER_MEMORY` | `10` / `16g` | runner のコンテナの上限（cargo は cgroup の CPU の上限を見て並列数を決める） |
| `DIND_CPUS` / `DIND_MEMORY` | `2` / `4g` | dind のコンテナの上限（`services:` の DB やビルドのコンテナが使う） |
| `RUNNER_GROUP_ID` | `1` | runner のグループ（リポジトリ単位なら 1 = Default） |

状態は `~/.local/share/gha-runner/`（`GHA_RUNNER_HOME`）に置く: `build/`（runner の tar.gz）、`logs/`（イメージのビルドのログ）、`run/`（登録中の runner の ID）。
runner の `_diag` はボリューム `gha-runner-diag` に残り、14日で消える。

## 更新

- `gha-runner-image.timer` が週1回（日曜 04:00）`build-image` を動かす。動いている周には影響せず、次の周から新しいイメージになる。runner の自動更新はコンテナを消すので効かない。GitHub は古すぎる runner にジョブを渡さなくなるので、ジョブが待ったままになったら、まず `./gha-runner build-image` を手で動かす。
- dind のイメージ `gha-runner-dind:latest` は `Dockerfile.dind`（`docker:dind` に procps-ng を足しただけ）から `build-image` が作る。
  `docker top <コンテナ> -eo pid,uid` は dind の中の ps で動くが、Alpine の busybox の ps はこの書式を受け付けないため。
  ベースの `docker:dind` はダイジェストまで固定している。上げるときは `docker pull docker:29-dind && docker inspect docker:29-dind --format '{{index .RepoDigests 0}}'` の値に `FROM` を書き換える（環境変数 `GHA_RUNNER_DIND_IMAGE` で別のイメージにもできる）。

## 外す

```sh
systemctl --user disable --now 'gha-runner@*' gha-runner-image.timer
./gha-runner prune-registrations owner/repo    # このホストの名前で始まる、オフラインの登録を消す
docker image rm gha-runner:24.04 gha-runner-dind:latest; docker volume rm gha-runner-diag
rm ~/.config/systemd/user/gha-runner@.service ~/.config/systemd/user/gha-runner-image.{service,timer}
systemctl --user daemon-reload
```

## セキュリティ

- dind は `--privileged` で動く。ジョブのコードは、悪意があればホストの root に届く（ホストの docker.sock を渡す形と同じ）。
  組ごとに分けるのは事故（ほかのコンテナ・ボリューム・ポートに触れる）を防ぐためで、悪意のあるコードを閉じ込めるためではない。
- **公開リポジトリには使わない**。fork からの PR のコードがこの機械で動く。非公開のリポジトリを公開するときは、その前にユニットを止め、登録を消し、ワークフローの変数を消す。
- コンテナに渡すのは JIT の設定（その runner 1個の資格）だけ。gh のトークンはホストの `gha-runner` だけが使う。
- コンテナからは、ホストが `0.0.0.0` や Docker のブリッジで待ち受けているサービスと LAN には届く。
- secrets や書き込みの権限（`contents: write`・`id-token: write` など）を持つジョブは self-hosted に出さないほうがよい。

## 分かっていること

- Ubuntu 26.04（`kernel.apparmor_restrict_unprivileged_userns = 1`）・Docker 29・cgroup v2 のホストで、コンテナの中の WebKitGTK（Tauri）の Xvfb での起動、`services: postgres`、`docker run -p`・buildx が動くことを確かめた（2026-11-26）。
- GitHub のイメージとの差で、足したもの:
  - Node.js（`/usr/local`）。`pnpm/action-setup` は `setup-node` より前に動き、PATH の `node` を使う（無いと `node: not found` で失敗する）。
  - dind の procps-ng（上の「更新」）。
  - runner のコンテナの `--init`。`run.sh`（bash）が PID 1 だと SIGTERM を受け付けず、`systemctl stop` が `TimeoutStopSec` まで待たされる。
- `cpus` の上限はコンテナの中の `nproc` には出ない（32 のまま）。cargo は cgroup の `cpu.max` を見て並列数を決める。
- Ubuntu のミラーが同期中だと `apt-get update` が「File has unexpected size」で失敗することがある（一時的。GitHub の環境は Azure のミラーを使う）。
