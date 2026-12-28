#!/usr/bin/env bash
# 販売用の karchitect.zip を作る。git に入っているファイルだけから選ぶ（data/ の中身・設定・添付は入れない）。
# 使い方: scripts/build_package.sh [出力先=outputs/karchitect.zip]
set -euo pipefail
cd "$(dirname "$0")/.."
out="$(realpath -m "${1:-outputs/karchitect.zip}")"
[[ -z "$(git ls-files data)" ]] || { echo "data/ が git に入っています。止めます" >&2; exit 1; }
[[ -z "$(git status --porcelain -- app static templates tests docs karchitect systemd ':(glob)*.md' requirements.txt)" ]] || { echo "commit していない変更があります" >&2; exit 1; }
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
root="$tmp/karchitect"; mkdir -p "$root/data" "$root/mcp" "$(dirname "$out")"
git ls-files -z -- app static templates tests docs karchitect systemd LICENSE DESIGN.md INSTALL.md README.md AGENTS.md CLAUDE.md THIRD_PARTY.md requirements.txt pytest.ini \
  | xargs -0 cp --parents -t "$root"
cp public/karchitect_mcp.php "$root/mcp/"
echo "ここに karchitect.db と uploads/ ができます。バックアップはこのフォルダごと取ってください。" > "$root/data/README.txt"
sed -i -E 's#/home/[^ ]*/karchitect#/opt/karchitect#g; s#0\.0\.0\.0#127.0.0.1#g' "$root/systemd/karchitect.service"
# 自社の AI サーバーの番地は、同じマシンの番地に置き換える（使わない人は未設定のまま）
grep -rlE '192\.168\.' "$root" -I --exclude-dir=vendor | xargs -r sed -i -E 's#\(?127\.0\.0\.1 = 192\.168\.0\.3\)?##g; s#192\.168\.0\.[0-9]+#127.0.0.1#g'
if grep -rnE '/home/kojima|192\.168\.|FTP_PASS' "$root" --include='*' -I | grep -v 'vendor/'; then echo "社内のパスか番地が残っています" >&2; exit 1; fi
if find "$root" -name '*.db*' -o -name '.env' -o -name '*_config.php' -o -path '*/uploads/*' | grep -q .; then echo "入れてはいけないファイルがあります" >&2; exit 1; fi
rm -f "$out"; (cd "$tmp" && zip -qrX "$out" karchitect)
unzip -l "$out" | tail -1; echo "$out"
