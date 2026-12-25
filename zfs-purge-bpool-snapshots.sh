#!/bin/bash

# 最新の ${LEAVE_COUNT} 件だけ残して古い bpool/BOOT のスナップショットを削除
# (zsys が作った autozsys_<ID> だけが対象。手で作ったスナップショットは数えず、消さない)
set -euo pipefail

LEAVE_COUNT=${LEAVE_COUNT:-5}
if [[ ! ${LEAVE_COUNT} =~ ^[0-9]+$ ]]; then
    echo "LEAVE_COUNT must be a number: ${LEAVE_COUNT}" 1>&2
    exit 1
fi

# 既定の並びはデータセットの名前順なので、作成日時の順を明示する
# (OS を入れ直してデータセットが複数あると、新しいほうを消してしまう)
ids=$(zfs list -H -r -t snapshot -o name -s creation bpool/BOOT \
    | sed -n 's/^[^@]*@autozsys_\([A-Za-z0-9]*\)$/\1/p' | awk '!seen[$0]++' | head -n "-${LEAVE_COUNT}")

for id in ${ids}; do
    echo "[exec] sudo zsysctl state remove --system ${id}"
    sudo zsysctl state remove --system "${id}"
done
