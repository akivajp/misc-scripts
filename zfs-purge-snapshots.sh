#!/bin/bash

# 指定した ZFS のデータセットのスナップショットをすべて削除する

PATH=$PATH:/sbin:/usr/sbin

usage() {
    echo "Usage: ${0##*/} [-d|--depth depth] zfs [zfs ...]"
    echo "Destroys ALL snapshots of the given datasets (depth 1: only the datasets themselves)."
}

args=()

depth=1
while (( $# > 0 ))
do
    case $1 in
        -d | --depth)
            if [[ -z "$2" ]]; then
                echo "-d|--depth requires an argument" > /dev/stderr
                exit 1
            fi
            depth=$2
            shift
            ;;
        --depth=*)
            depth=${1#--depth=}
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        -*)
            # 知らないオプション (-n など) を無視すると、確認のつもりで削除してしまう
            echo "unknown option: $1" 1>&2
            usage 1>&2
            exit 1
            ;;
        *)
            args+=("$1")
    esac
    shift
done

if [ ${#args[@]} -lt 1 ]; then
    usage 1>&2
    exit 1
fi
if [[ ! ${depth} =~ ^[0-9]+$ ]]; then
    echo "depth must be a number: ${depth}" 1>&2
    exit 1
fi

echo "depth: ${depth}"
echo "args: ${args[*]}"

for fs in "${args[@]}"; do
    echo "[exec] zfs list -H -o name -d ${depth} -t snapshot ${fs}"
    list=$(zfs list -H -o name -d "${depth}" -t snapshot "${fs}") || exit
    if [ -z "${list}" ]; then
        echo "no snapshots are found"
        continue
    fi
    # ZFS の名前は空白を含みうるので、行ごとに読む
    # (空白で分割すると「tank/my data@snap」が、データセット tank/my の削除になる)
    mapfile -t snapshots <<< "${list}"
    for snapshot in "${snapshots[@]}"; do
        if [[ ${snapshot} != *@* ]]; then
            echo "not a snapshot: ${snapshot}" 1>&2
            exit 1
        fi
        echo "[exec] zfs destroy ${snapshot} || exit"
        zfs destroy "${snapshot}" || exit
    done
done
