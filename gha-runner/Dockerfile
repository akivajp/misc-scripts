# gha-runner のイメージ: GitHub Actions の self-hosted runner を、GitHub の ubuntu-XX.04 の環境に寄せて動かす。
#   - ユーザー runner（uid 1001、パスワードなしの sudo）、ホーム /home/runner、作業フォルダ /home/runner/work
#   - actions/runner（ビルドの文脈に置いた tar.gz を展開。取得と SHA-256 の照合は gha-runner build-image が行う）
#   - docker の CLI と buildx（デーモンは別のコンテナの docker:dind。DOCKER_HOST で指す）
#   - rustup（ツールチェーンは入れない。ワークフローの dtolnay/rust-toolchain が入れる）
# 作り方: gha-runner build-image --ubuntu 24.04
ARG UBUNTU=24.04
FROM ubuntu:${UBUNTU}

ARG RUNNER_TGZ
# GitHub のイメージの ImageOS（ubuntu24・ubuntu22）。setup-* のアクションがキャッシュの鍵に使う
ARG IMAGE_OS=ubuntu24
ARG DEBIAN_FRONTEND=noninteractive

# 基本の道具。GitHub のイメージに最初から入っていて、ワークフローが黙って頼りがちなものを中心に入れる
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl wget git git-lfs jq sudo unzip zip xz-utils zstd file binutils \
      build-essential pkg-config libssl-dev python3 openssh-client rsync gnupg locales tzdata \
      lsb-release procps iproute2 netcat-openbsd \
 && locale-gen en_US.UTF-8 \
 && rm -rf /var/lib/apt/lists/*

# gh（cli.github.com の apt）と docker の CLI・buildx（download.docker.com の apt）
RUN install -m 0755 -d /etc/apt/keyrings \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli.gpg \
 && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
 && curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc \
 && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
      > /etc/apt/sources.list.d/docker.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends gh docker-ce-cli docker-buildx-plugin docker-compose-plugin \
 && rm -rf /var/lib/apt/lists/*

# ユーザー runner。ubuntu:24.04 には uid 1000 の ubuntu がいるので、GitHub の環境と同じ 1001 にする
RUN useradd -m -u 1001 -s /bin/bash runner \
 && echo 'runner ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/runner \
 && chmod 0440 /etc/sudoers.d/runner \
 && mkdir -p /home/runner/work /home/runner/actions-runner/_diag \
 && chown -R runner:runner /home/runner

# actions/runner を展開し、依存のライブラリ（libicu など）を入れる
COPY ${RUNNER_TGZ} /tmp/actions-runner.tar.gz
RUN tar -xzf /tmp/actions-runner.tar.gz -C /home/runner/actions-runner \
 && rm /tmp/actions-runner.tar.gz \
 && /home/runner/actions-runner/bin/installdependencies.sh \
 && rm -rf /var/lib/apt/lists/* \
 && chown -R runner:runner /home/runner/actions-runner

# Node.js（/usr/local に入れる）。GitHub のイメージには Node が最初から入っていて、
# setup-node より前に動くアクション（pnpm/action-setup の自己インストールなど）が PATH の node を使う。
# 版は major だけ決め、その系列の最新を取る。SHA-256 は同じ配布元の SHASUMS256.txt と照合する
ARG NODE_MAJOR=24
RUN curl -fsSLO "https://nodejs.org/dist/latest-v${NODE_MAJOR}.x/SHASUMS256.txt" \
 && f="$(grep -oE "node-v${NODE_MAJOR}\.[0-9.]+-linux-x64\.tar\.xz" SHASUMS256.txt | head -1)" \
 && curl -fsSLO "https://nodejs.org/dist/latest-v${NODE_MAJOR}.x/$f" \
 && grep " $f\$" SHASUMS256.txt | sha256sum -c - \
 && tar -xJf "$f" -C /usr/local --strip-components=1 --exclude='*.md' --exclude=LICENSE \
 && rm -f "$f" SHASUMS256.txt \
 && node --version

COPY entrypoint.sh /usr/local/bin/gha-runner-entrypoint
RUN chmod 0755 /usr/local/bin/gha-runner-entrypoint

USER runner
WORKDIR /home/runner/actions-runner
ENV HOME=/home/runner \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PATH=/home/runner/.cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    ImageOS=${IMAGE_OS}

# rustup だけ入れる（ツールチェーンはジョブが入れる。GitHub の環境と同じ ~/.cargo・~/.rustup）
RUN curl -fsSL https://sh.rustup.rs | sh -s -- -y --no-modify-path --default-toolchain none --profile minimal

ENTRYPOINT ["/usr/local/bin/gha-runner-entrypoint"]
