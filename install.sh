#!/usr/bin/env bash
set -euo pipefail

# Install roundtable skill for Codex, Antigravity, and/or Claude Code.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_SKILLS="${HOME}/.agents/skills"
CLAUDE_SKILLS="${HOME}/.claude/skills"
ANTIGRAVITY_SKILLS="${HOME}/.gemini/config/skills"
CODEX_SKILLS="${HOME}/.codex/skills"
COUNCIL_REPO="${COUNCIL_REPO_URL:-https://github.com/chaseai-yt/council.git}"

TARGETS=()
PROJECT_DIR=""
WITH_COUNCIL=0
FORCE_COPY=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

Options:
  --all             Install/link for Codex, Antigravity, and Claude Code (default)
  --codex           Install/link for OpenAI Codex (~/.agents/skills & ~/.codex/skills)
  --antigravity     Install/link for Google Antigravity (~/.gemini/config/skills)
  --claude          Install/link for Claude Code (~/.claude/skills)
  --project <dir>   Install into <dir>/.agents/skills/roundtable (workspace-local)
  --copy            Copy skill files instead of creating symlinks (useful on Windows)
  --with-council    Clone chaseai-yt/council alongside roundtable if ask.py is missing
  -h, --help        Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --all) TARGETS=("codex" "antigravity" "claude"); shift ;;
    --codex) TARGETS+=("codex"); shift ;;
    --antigravity) TARGETS+=("antigravity"); shift ;;
    --claude) TARGETS+=("claude"); shift ;;
    --project)
      [[ $# -ge 2 ]] || { echo "Error: --project requires a directory" >&2; exit 2; }
      PROJECT_DIR="$2"; shift 2 ;;
    --copy) FORCE_COPY=1; shift ;;
    --with-council) WITH_COUNCIL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
  esac
done

if [[ ${#TARGETS[@]} -eq 0 && -z "${PROJECT_DIR}" ]]; then
  TARGETS=("codex" "antigravity" "claude")
fi

link_or_copy_skill() {
  local src="$1"
  local dest_parent="$2"
  local name="$3"
  local dest="${dest_parent}/${name}"

  mkdir -p "${dest_parent}"

  # Resolve canonical parent to avoid self-clobbering when symlinks share a target
  local canon_src canon_parent canon_dest
  canon_src="$(cd "${src}" && pwd -P)"
  canon_parent="$(cd "${dest_parent}" && pwd -P)"
  canon_dest="${canon_parent}/${name}"

  if [[ "${canon_src}" == "${canon_dest}" ]]; then
    echo "ok  ${dest} (already in place)"
    return 0
  fi

  if [[ ${FORCE_COPY} -eq 0 && ( -L "${dest}" || ! -e "${dest}" ) ]]; then
    if ln -sfn "${canon_src}" "${dest}" 2>/dev/null; then
      echo "ok  ${dest} -> ${canon_src}"
      return 0
    fi
  fi

  if [[ -L "${dest}" ]]; then
    rm -f "${dest}"
  fi
  if [[ ! -e "${dest}" ]]; then
    cp -a "${canon_src}" "${dest}"
    rm -rf "${dest}/.git" "${dest}/__pycache__" "${dest}/scripts/__pycache__" "${dest}/tests/__pycache__"
    echo "ok  ${dest} (copied from ${canon_src})"
  elif [[ ${FORCE_COPY} -eq 1 && -f "${dest}/SKILL.md" ]]; then
    rm -rf "${dest}"
    cp -a "${canon_src}" "${dest}"
    rm -rf "${dest}/.git" "${dest}/__pycache__" "${dest}/scripts/__pycache__" "${dest}/tests/__pycache__"
    echo "ok  ${dest} (refreshed copy from ${canon_src})"
  else
    echo "skip ${dest} (existing directory; remove or verify contents manually)"
  fi
}

if [[ -n "${PROJECT_DIR}" ]]; then
  dest_root="${PROJECT_DIR%/}/.agents/skills"
  mkdir -p "${dest_root}"
  if [[ -e "${dest_root}/roundtable" ]]; then
    echo "skip ${dest_root}/roundtable (already exists)"
  else
    cp -a "${SCRIPT_DIR}" "${dest_root}/roundtable"
    rm -rf "${dest_root}/roundtable/.git" "${dest_root}/roundtable/__pycache__" \
           "${dest_root}/roundtable/scripts/__pycache__" "${dest_root}/roundtable/tests/__pycache__"
    echo "ok  copied to ${dest_root}/roundtable"
  fi
else
  # Canonical global store in ~/.agents/skills/roundtable
  link_or_copy_skill "${SCRIPT_DIR}" "${AGENTS_SKILLS}" "roundtable"
  BASE_SKILL="${AGENTS_SKILLS}/roundtable"
  [[ -e "${BASE_SKILL}/SKILL.md" ]] || BASE_SKILL="${SCRIPT_DIR}"

  for t in "${TARGETS[@]}"; do
    case "${t}" in
      codex)
        link_or_copy_skill "${BASE_SKILL}" "${AGENTS_SKILLS}" "roundtable"
        link_or_copy_skill "${BASE_SKILL}" "${CODEX_SKILLS}" "roundtable"
        ;;
      antigravity)
        link_or_copy_skill "${BASE_SKILL}" "${ANTIGRAVITY_SKILLS}" "roundtable"
        ;;
      claude)
        link_or_copy_skill "${BASE_SKILL}" "${CLAUDE_SKILLS}" "roundtable"
        ;;
    esac
  done
fi

# Check for companion council/scripts/ask.py
ASK_FOUND=""
for cand in \
  "${AGENTS_SKILLS}/council/scripts/ask.py" \
  "${CLAUDE_SKILLS}/council/scripts/ask.py" \
  "${ANTIGRAVITY_SKILLS}/council/scripts/ask.py" \
  "${CODEX_SKILLS}/council/scripts/ask.py"; do
  if [[ -f "${cand}" ]]; then
    ASK_FOUND="${cand}"
    break
  fi
done

if [[ -z "${ASK_FOUND}" && ${WITH_COUNCIL} -eq 1 ]]; then
  if command -v git >/dev/null 2>&1; then
    echo "Installing companion skill chaseai-yt/council into ${AGENTS_SKILLS}/council ..."
    mkdir -p "${AGENTS_SKILLS}"
    git clone --depth 1 "${COUNCIL_REPO}" "${AGENTS_SKILLS}/council"
    link_or_copy_skill "${AGENTS_SKILLS}/council" "${CODEX_SKILLS}" "council"
    link_or_copy_skill "${AGENTS_SKILLS}/council" "${CLAUDE_SKILLS}" "council"
    link_or_copy_skill "${AGENTS_SKILLS}/council" "${ANTIGRAVITY_SKILLS}" "council"
    ASK_FOUND="${AGENTS_SKILLS}/council/scripts/ask.py"
  else
    echo "warn: git not found; install ${COUNCIL_REPO} into ${AGENTS_SKILLS}/council manually" >&2
  fi
fi

echo ""
if [[ -n "${ASK_FOUND}" ]]; then
  echo "Companion council runner found: ${ASK_FOUND}"
  echo "Run connectivity check:"
  echo "  python3 \"${AGENTS_SKILLS}/roundtable/scripts/roundtable.py\" --check"
else
  echo "NOTE: council/scripts/ask.py was not found."
  echo "Install chaseai-yt/council alongside roundtable (or re-run with --with-council):"
  echo "  git clone --depth 1 ${COUNCIL_REPO} \"${AGENTS_SKILLS}/council\""
fi
echo ""
echo "Launch live Trace UI:"
echo "  python3 \"${AGENTS_SKILLS}/roundtable/scripts/ui.py\""
