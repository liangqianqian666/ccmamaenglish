#!/bin/sh
# 为一个新功能创建独立的 git worktree（Claude Code / Codex / 手动操作通用）。
#
# 用法: scripts/new-worktree.sh <name> [base-ref]
#   name      功能短名：worktree 在 .worktrees/<name>，分支为 feat/<name>
#   base-ref  基点，默认 integration/child-english-base（分支不存在时回退 HEAD）
#
# 做的事：建 worktree + 新分支；软链 .env 和 brand/（若主仓存在）；建独立 .venv
# 并装 .[dev]；确保 pre-commit hook 已启用。收尾用:
#   git worktree remove .worktrees/<name> && git branch -d feat/<name>
set -eu

if [ $# -lt 1 ] || [ -z "${1:-}" ]; then
  echo "usage: $0 <name> [base-ref]" >&2
  exit 2
fi

name=$1
base=${2:-}
root=$(git rev-parse --show-toplevel)
wt="$root/.worktrees/$name"
branch="feat/$name"

if [ -z "$base" ]; then
  if git -C "$root" rev-parse --verify --quiet refs/heads/integration/child-english-base >/dev/null 2>&1; then
    base=integration/child-english-base
  else
    base=HEAD
  fi
fi

if [ -e "$wt" ]; then
  echo "error: $wt already exists" >&2
  exit 1
fi

# Hook path lives in the shared repo config; enable it if this clone hasn't yet.
if ! git -C "$root" config --get core.hooksPath >/dev/null 2>&1; then
  git -C "$root" config core.hooksPath .githooks
fi

git -C "$root" worktree add -b "$branch" "$wt" "$base"

# Gitignored local files the worktree needs; symlinked, never copied into git.
if [ -f "$root/.env" ]; then
  ln -s "$root/.env" "$wt/.env"
fi
if [ -d "$root/brand" ]; then
  ln -s "$root/brand" "$wt/brand"
fi

# Each worktree owns its venv: the pre-commit hook and the cc-agent/cc-verify
# entry points resolve from the worktree root, not the main checkout.
python=${PYTHON:-}
if [ -z "$python" ]; then
  # Match the main checkout's interpreter version when that binary is on PATH.
  ver=$("$root/.venv/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
  if [ -n "$ver" ] && command -v "python$ver" >/dev/null 2>&1; then
    python="python$ver"
  else
    python=python3
  fi
fi
"$python" -m venv "$wt/.venv"
(cd "$wt" && .venv/bin/pip install -q -e '.[dev]')

echo "worktree ready: $wt (branch $branch, base $base)"
echo "  start a session there:  cd \"$wt\" && claude   # or codex"
echo "  clean up after merge:   git worktree remove .worktrees/$name && git branch -d $branch"
