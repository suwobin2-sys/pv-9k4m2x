#!/bin/sh
# ─────────────────────────────────────────────────────────────────────────────
# 배포는 이 한 길로만 — tools/deploy.sh
#
# ① 훅 확인·설치(pre-push)  ② 배포 전 검사(--local, 인터넷 없이)  ③ 실패면 즉시 중단
# ④ git add → commit → push (push 순간 pre-push 훅이 또 검사한다 — 이중 잠금)
# ⑤ 60~120초 기다린 뒤 라이브 주소 검사  ⑥ 실패면 크게 경고
#
# 쓰는 법:  tools/deploy.sh -m "커밋 메시지" [올릴 파일·폴더...]
#           (파일을 안 적으면 index.html tools .github 를 올린다 — 2026-12-10 옛 판 정리로 index-v40.html 등은 지웠다)
# 환경값:   PV_WAIT=90  (푸시 뒤 기다리는 초)
# ─────────────────────────────────────────────────────────────────────────────
set -eu

TOP=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "🔴 저장소 안에서 실행해야 합니다."; exit 1; }
cd "$TOP"
PY=${PYTHON:-python3}
WAIT=${PV_WAIT:-90}

MSG=""
FILES=""
while [ $# -gt 0 ]; do
    case "$1" in
        -m|--message) MSG=${2:-}; shift 2 ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) FILES="$FILES $1"; shift ;;
    esac
done
[ -n "$FILES" ] || FILES=" index.html tools .github"

echo "── ① 훅 확인·설치"
sh tools/install-hooks.sh

echo ""
echo "── ② 배포 전 검사 (tools/check_urls.py --local)"
if ! "$PY" tools/check_urls.py --local; then
    echo ""
    echo "=================================================================="
    echo "🔴 배포를 멈췄습니다 — 위 FAIL 항목 때문에 커밋도 push 도 하지 않았습니다."
    echo "   고친 뒤 다시 tools/deploy.sh 를 실행하십시오."
    echo "=================================================================="
    exit 1
fi

echo ""
echo "── ③ 올릴 파일 모으기:$FILES"
for f in $FILES; do
    [ -e "$f" ] || { echo "🔴 없는 파일·폴더입니다: $f — 멈춥니다."; exit 1; }
done
git add -A -- $FILES

UNPUSHED=$(git rev-list --count origin/main..HEAD 2>/dev/null || echo 0)
if git diff --cached --quiet; then
    echo "  · 새로 커밋할 변경은 없습니다."
else
    if [ -z "$MSG" ]; then
        echo "🔴 커밋 메시지가 없습니다 — -m \"메시지\" 로 무엇을·왜 바꿨는지 적어 주십시오. (커밋·push 하지 않았습니다)"
        git reset -q
        exit 1
    fi
    echo "── ④ 커밋"
    git commit -q -m "$MSG"
    echo "  · $(git log --oneline -1)"
    UNPUSHED=1
fi

if [ "$UNPUSHED" -eq 0 ]; then
    echo "  · 올릴 커밋이 없습니다 — push 하지 않습니다."
    exit 0
fi

echo ""
echo "── ⑤ push (pre-push 훅이 다시 검사합니다)"
if ! git push origin main; then
    echo ""
    echo "=================================================================="
    echo "🔴 push 가 되지 않았습니다. 위에 훅이 막은 이유가 있으면 그것을 고치고 다시 실행하십시오."
    echo "   «--no-verify» 로 우회하지 마십시오(우회는 사람이 직접 칠 때만)."
    echo "=================================================================="
    exit 1
fi
SHA=$(git rev-parse --short HEAD)
echo "  · push 완료 — 커밋 $SHA"

echo ""
echo "── ⑥ ${WAIT}초 기다린 뒤 라이브 검사 (GitHub Pages 반영 시간)"
sleep "$WAIT"

echo ""
echo "── 라이브 검사"
if "$PY" tools/check_urls.py --ledger tools/url-ledger.json; then
    echo ""
    echo "🟢 배포 뒤 라이브 검사 통과 — 커밋 $SHA"
    exit 0
fi

echo ""
echo "##################################################################"
echo "🔴 배포는 올라갔는데 라이브 검사가 통과하지 못했습니다 — 커밋 $SHA"
echo "   · GitHub Pages 반영이 늦었을 수 있습니다. 1~2분 뒤 다시:"
echo "       python3 tools/check_urls.py"
echo "   · 그래도 실패하면 위 FAIL 항목이 실제 화면의 문제입니다."
echo "##################################################################"
exit 2
