#!/bin/bash

set -eu

args=()
volumes=()
ports=()
gpus=""
while (( $# > 0 ))
do
    case $1 in
        --gpus)
            gpus="--gpus all"
            ;;
        -v)
            if [[ -z "$2" ]]; then
                echo "-v requires an argument" > /dev/stderr
                exit 1
            fi
            volumes+=(-v "$2")
            shift
            ;;
        -p)
            if [[ -z "$2" ]]; then
                echo "-p requires an argument" > /dev/stderr
                exit 1
            fi
            ports+=(-p "$2")
            shift
            ;;
        *)
            args+=("$1")
            ;;
    esac
    shift
done

if [ ${#args[@]} -lt 1 ]; then
    echo "usage: [--gpus] [-v host_dir:container_dir [-v ...] ...] [-p host_port:container_port [-p ...]] container_name [docker_image]" > /dev/stderr
    exit 1
fi

container_name=${args[0]}
echo "container: ${container_name}"

if [ ${#args[@]} -ge 2 ]; then
    docker_image=${args[1]}
    echo "image: ${docker_image}"
fi

if [ "$(docker ps -q -a -f name=/${container_name}$)" ]; then
    # 既にコンテナが存在
    echo "[exec] docker ps -a -f name=/${container_name}$"
    docker ps -a -f name=/${container_name}$
    #docker ps -a -f name=/${container_name}$ -f status=running
    #docker ps -a -f name=/${container_name}$ -f status=exited
    if [ "$(docker ps -q -a -f name=/${container_name}$ -f status=running)" ]; then
        # コンテナは稼働中
        echo "[exec] docker attach ${container_name}"
        docker attach ${container_name}
    elif [ "$(docker ps -q -a -f name=/${container_name}$ -f status=paused)" ]; then
        # コンテナは一時停止中
        echo "[exec] docker unpause ${container_name}"
        docker unpause ${container_name}
        echo "[exec] docker attach ${container_name}"
        docker attach ${container_name}
    elif [ "$(docker ps -q -a -f name=/${container_name}$ -f status=exited -f status=created)" ]; then
        # コンテナは停止中、または作成しただけで未起動
        echo "[exec] docker start ${container_name}"
        docker start ${container_name}
        echo "[exec] docker attach ${container_name}"
        docker attach ${container_name}
    else
        # 再起動の途中（restarting）や削除の途中など。何もしなかったことを成功として返さない
        echo "container ${container_name} is in a state that this script does not handle (see STATUS above)" > /dev/stderr
        exit 1
    fi
else
    # コンテナの作成と起動
    if [ ${#args[@]} -lt 2 ]; then
        echo "usage: [--gpus] [-v host_dir:container_dir [-v ...] ...] [-p host_port:container_port [-p ...]] container_name docker_image" > /dev/stderr
        exit 1
    fi
    echo "[exec] docker run ${gpus} --name ${container_name} --hostname ${container_name} ${volumes[@]} ${ports[@]} -it ${docker_image}"
    docker run ${gpus} --name "${container_name}" --hostname "${container_name}" "${volumes[@]}" "${ports[@]}" -it "${docker_image}"
fi

