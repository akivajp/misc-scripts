#!/bin/bash

# 2つ以上のzsh historyファイルをマージして標準出力に書き出す
# (入力と同じファイルに > で書き出さないこと。読む前にシェルが空にしてしまう)

source_dir="$(cd "$(dirname "${BASH_SOURCE:-${(%):-%N}}")"; pwd)"
source ${source_dir}/common.sh

set -eo pipefail

if [ $# -lt 2 ]; then
    echo "Usage: $0 <history1> <history2> ... > <merged>  (<merged> must not be one of the inputs)"
    exit 1
fi

show-info "Merging history files: ${@}" > /dev/stderr

for history in "${@}"; do
    if [ -d "$history" ] || [ ! -r "$history" ]; then
        show-error "File not found: $history" > /dev/stderr
        exit 1
    fi
done

# 複数行のコマンドを1行にまとめる目印。前後の awk で同じ値を使う (別々に作ると、秒が変わったときに戻せない)
marker="WILL_NOT_APPEAR$(date +"%s")"
export LC_ALL=C

for history in "${@}"; do
    cat "$history"
    # 末尾に改行が無いと、次のファイルの最初の履歴とつながってしまう (余った空行は次の awk で捨てる)
    echo
done | \
    awk -v marker="$marker" '{c = sub(/\\$/,marker); if (c) printf "%s", $0; else if ($0 != "" || prev) print $0; prev = c}' | \
    sort -u | \
    awk -v marker="$marker" '{gsub(marker,"\\\n"); print $0}'
