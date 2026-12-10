#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC_SKILL="$REPO_DIR/skills/gemitrans"

MODE="symlink"
FORCE=0
TARGETS=("${HOME}/.agents/skills")
ALSO_PI=0
ALSO_OPENCODE=0

usage() {
  cat <<'EOF'
Install GeminiTranslator (/gemitrans) skill.

Usage:
  ./scripts/install.sh [OPTIONS]

Options:
  --symlink         Create a symlink (default; `git pull` updates automatically)
  --copy            Copy skill files instead of symlinking
  --target DIR      Install into DIR/gemitrans (default: ~/.agents/skills; repeatable)
  --also-claude     Also install into ~/.claude/skills
  --also-codex      Also install into ~/.codex/skills
  --also-gemini     Also install into ~/.gemini/config/skills
  --also-dsh        Also install into $DSH_HOME/skills (default: ~/.dsh/skills)
  --also-pi         Also install into $PI_CODING_AGENT_DIR/skills (default ~/.pi/agent/skills; ignores OMP's root)
  --also-opencode   Also install into $OPENCODE_CONFIG_DIR/skills (default $XDG_CONFIG_HOME/opencode/skills)
  --force           Replace an existing gemitrans directory or symlink
  -h, --help        Show this help
EOF
}

CUSTOM_TARGET_SET=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --symlink) MODE="symlink"; shift ;;
    --copy) MODE="copy"; shift ;;
    --target)
      [[ $# -ge 2 ]] || { echo "ERROR: --target requires a directory" >&2; exit 2; }
      if [[ $CUSTOM_TARGET_SET -eq 0 ]]; then
        TARGETS=("$2")
        CUSTOM_TARGET_SET=1
      else
        TARGETS+=("$2")
      fi
      shift 2
      ;;
    --also-claude) TARGETS+=("${HOME}/.claude/skills"); shift ;;
    --also-codex) TARGETS+=("${HOME}/.codex/skills"); shift ;;
    --also-gemini) TARGETS+=("${HOME}/.gemini/config/skills"); shift ;;
    --also-dsh) TARGETS+=("${DSH_HOME:-${HOME}/.dsh}/skills"); shift ;;
    --also-pi) ALSO_PI=1; shift ;;
    --also-opencode) ALSO_OPENCODE=1; shift ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ $ALSO_PI -eq 1 ]]; then
  # Pi and OMP name the override identically. Resolve aliases before creating anything.
  pi_skills="$(python3 - "${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}" <<'PY'
import sys
from pathlib import Path

home = Path.home()
omp = (home / ".omp").resolve()
default = home / ".pi" / "agent"
root = Path(sys.argv[1]).expanduser()

def omp_path(path):
    return path.absolute().is_relative_to(home / ".omp") or path.resolve().is_relative_to(omp)

if omp_path(root) or omp_path(root / "skills"):
    root = default
if omp_path(root / "skills"):
    sys.exit("ERROR: Pi's default skills directory resolves into the OMP tree.")
print((root / "skills").resolve())
PY
)"
  TARGETS+=("$pi_skills")
fi
if [[ $ALSO_OPENCODE -eq 1 ]]; then
  opencode_config="${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}"
  TARGETS+=("$opencode_config/skills")
fi

if [[ ! -f "$SRC_SKILL/SKILL.md" ]]; then
  echo "ERROR: Missing $SRC_SKILL/SKILL.md" >&2
  exit 1
fi

for base in "${TARGETS[@]}"; do
  mkdir -p "$base"
  dest="$base/gemitrans"
  if [[ -e "$dest" || -L "$dest" ]]; then
    if [[ $FORCE -eq 1 ]]; then
      rm -rf "$dest"
    elif [[ "$MODE" == "symlink" && -L "$dest" && "$(readlink "$dest")" == "$SRC_SKILL" ]]; then
      echo "Already linked: $dest -> $SRC_SKILL"
      continue
    else
      echo "ERROR: $dest already exists. Re-run with --force to replace." >&2
      exit 1
    fi
  fi

  if [[ "$MODE" == "symlink" ]]; then
    ln -s "$SRC_SKILL" "$dest"
    echo "Linked: $dest -> $SRC_SKILL"
  else
    cp -R "$SRC_SKILL" "$dest"
    chmod +x "$dest/scripts/"*.py 2>/dev/null || true
    echo "Copied: $SRC_SKILL -> $dest"
  fi
done
