#!/bin/sh
# 저장소 안 훅 사본(tools/git-hooks/*)을 .git/hooks/ 에 설치한다.
#  왜 필요한가: .git/hooks 는 git 이 따라다니지 않아 저장소를 새로 받으면 사라진다. 그래서 사본을 저장소에 두고 여기서 복사한다.
#  tools/deploy.sh 가 push 전에 이 스크립트를 먼저 부르므로, 배포 길목에서 훅이 빠져 있을 수 없다.
set -eu

TOP=$(git rev-parse --show-toplevel)
SRC="$TOP/tools/git-hooks"
DST="$TOP/.git/hooks"

[ -d "$SRC" ] || { echo "🔴 훅 사본 폴더가 없습니다 — $SRC"; exit 1; }
mkdir -p "$DST"

for f in "$SRC"/*; do
    [ -f "$f" ] || continue
    name=$(basename "$f")
    cp "$f" "$DST/$name"
    chmod +x "$DST/$name"
    echo "  · 훅 설치: .git/hooks/$name"
done
