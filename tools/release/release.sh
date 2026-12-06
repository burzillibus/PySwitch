#!/usr/bin/env bash
# Release the Mini6 / GX-100 firmware: backup of the firmware on the device
# (if connected), version bump, commit, push, merge to develop/master, zip
# artifact, upload to the device (or write install notes).
#
# Usage:
#   tools/release/release.sh -m "fix(gx100): ..." [-m "body/trailer" ...]
#   tools/release/release.sh --dry-run          # show what would happen
#   tools/release/release.sh --package-only     # bump-free: zip + upload/instructions for the current version
#
# Env:
#   MIDICAPTAIN_MOUNT   device mount point (default: /media/$USER/MIDICAPTAIN or /run/media/$USER/MIDICAPTAIN)
#   RELEASE_MAIN_BRANCH production branch (default master)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO"

VERSION_FILE="content/firmware_version.py"
ARTIFACT_DIR="$REPO/artifact"
BACKUP_DIR="$REPO/firmware-backup"
DEV_BRANCH="develop"
MAIN_BRANCH="${RELEASE_MAIN_BRANCH:-master}"
_USER="${USER:-$(id -un)}"
MOUNT="${MIDICAPTAIN_MOUNT:-}"
if [ -z "$MOUNT" ]; then
  MOUNT="/media/$_USER/MIDICAPTAIN"
  for candidate in "/media/$_USER/MIDICAPTAIN" "/run/media/$_USER/MIDICAPTAIN"; do
    if mountpoint -q "$candidate" 2>/dev/null; then MOUNT="$candidate"; break; fi
  done
fi
NAME_PREFIX="pyswitch-mini6-bossgx100"

MESSAGES=()
DRY_RUN=0
PACKAGE_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    -m|--message) MESSAGES+=("-m" "$2"); shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --package-only) PACKAGE_ONLY=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$*"; }
fail() { echo "RELEASE FAILED: $*" >&2; exit 1; }
run()  { if [ "$DRY_RUN" = 1 ]; then echo "  [dry-run] $*"; else "$@"; fi; }

current_version() {
  if [ -f "$VERSION_FILE" ]; then
    sed -n 's/^FIRMWARE_VERSION *= *"\([0-9.]*\)".*/\1/p' "$VERSION_FILE"
  fi
}

next_version() {
  local cur="$1" prefix build
  prefix="$(date +%y.%m)"
  if [[ "$cur" == "$prefix".* ]]; then
    build=$((10#${cur##*.} + 1))
  else
    build=1
  fi
  printf '%s.%03d' "$prefix" "$build"
}

write_version() {
  cat > "$VERSION_FILE" <<EOF
# Firmware build version for the Mini6 / BOSS GX-100 profile (YY.MM.BUILD).
# Updated by tools/release/release.sh - do not edit by hand.
FIRMWARE_VERSION = "$1"
EOF
}

merge_into() {  # merge_into <source> <target>
  local source="$1" target="$2"
  step "Merge $source -> $target"
  run git checkout "$target"
  run git pull --ff-only origin "$target"
  if [ "$DRY_RUN" = 0 ] && ! git merge --no-ff --no-edit "$source"; then
    git merge --abort || true
    git checkout "$BRANCH" || true
    fail "merge conflict merging $source into $target (merge aborted, back on $BRANCH)"
  fi
  if [ "$DRY_RUN" = 1 ]; then echo "  [dry-run] git merge --no-ff --no-edit $source"; fi
  run git push origin "$target"
}

package_and_upload() {
  local version="$1" zip_name tmp
  zip_name="$NAME_PREFIX-$version.zip"

  step "Create artifact artifact/$zip_name"
  run mkdir -p "$ARTIFACT_DIR"
  if [ "$DRY_RUN" = 0 ]; then
    tmp="$(mktemp -d)"
    ./copy_to_midicaptain.sh "$REPO/content" "$tmp/pkg" >/dev/null || { rm -rf "$tmp"; fail "packaging failed"; }
    rm -f "$ARTIFACT_DIR/$zip_name"
    (cd "$tmp/pkg" && python3 -m zipfile -c "$ARTIFACT_DIR/$zip_name" $(ls -A))
    rm -rf "$tmp"
    echo "  $(du -h "$ARTIFACT_DIR/$zip_name" | cut -f1)  $ARTIFACT_DIR/$zip_name"
  fi

  if mountpoint -q "$MOUNT" 2>/dev/null; then
    step "Device mounted at $MOUNT: uploading firmware $version"
    run ./copy_to_midicaptain.sh "$REPO/content" "$MOUNT"
    run sync
    echo "  Upload done. Eject the MIDICAPTAIN drive safely and power-cycle the Mini6."
  else
    local notes="$ARTIFACT_DIR/INSTALL-$NAME_PREFIX-$version.md"
    step "Device not mounted at $MOUNT: writing $notes"
    [ "$DRY_RUN" = 1 ] && return 0
    cat > "$notes" <<EOF
# Installare il firmware $version sulla MIDI Captain Mini6

Pacchetto: \`$zip_name\` (cartella \`artifact/\`).

1. Spegnere la Mini6. Tenere premuto il **pulsante 1** e accenderla: in questo
   modo \`boot.py\` lascia attivo il disco USB **MIDICAPTAIN**.
2. Collegare la Mini6 al computer via USB e attendere il montaggio del disco
   (su Linux: \`$MOUNT\`).
3. Opzione A (consigliata), dalla radice del repository:
   \`\`\`bash
   tools/release/release.sh --package-only
   \`\`\`
   oppure \`./copy_to_midicaptain.sh content "$MOUNT"\`.

   Opzione B, manuale: cancellare il contenuto del disco MIDICAPTAIN ed estrarre
   \`$zip_name\` nella sua radice (devono risultare \`code.py\`, \`boot.py\`,
   \`lib/\`, \`fonts/\` direttamente nella radice).
4. Espellere il disco in modo sicuro, scollegare e riaccendere la Mini6 senza
   premere pulsanti.
5. Verifica: all'avvio la Mini6 e' in **STOMP**; premere 1 per NAVI e
   controllare che il display mostri \`GX PC n\` della memoria attuale della GX-100.
EOF
    echo "  Written: $notes"
  fi
}

backup_device() {  # step 0: full copy of what is on the Mini6 now
  if ! mountpoint -q "$MOUNT" 2>/dev/null; then
    step "Step 0 - backup: device not mounted at $MOUNT, nothing to back up"
    return 0
  fi
  local dev_version dest
  dev_version="$(sed -n 's/^FIRMWARE_VERSION *= *"\([0-9.]*\)".*/\1/p' "$MOUNT/firmware_version.py" 2>/dev/null || true)"
  dest="$BACKUP_DIR/mini6-$(date +%Y%m%d-%H%M%S)-${dev_version:-unversioned}"
  step "Step 0 - backup current device firmware ${dev_version:-(no version file)} -> ${dest#$REPO/}"
  [ "$DRY_RUN" = 1 ] && { echo "  [dry-run] cp -a $MOUNT/. $dest"; return 0; }
  mkdir -p "$dest"
  cp -a "$MOUNT/." "$dest/" || fail "backup of $MOUNT failed - release aborted, nothing changed"
  printf 'source: %s\ndate: %s\nfirmware_version: %s\nrestore: ./copy_to_midicaptain.sh is NOT for backups; copy this folder content to the MIDICAPTAIN drive root\n' \
    "$MOUNT" "$(date -Iseconds)" "${dev_version:-unknown}" > "$dest.info"
  echo "  $(du -sh "$dest" | cut -f1)  $dest"
}

# --------------------------------------------------------------------------- main
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
[ "$BRANCH" != "HEAD" ] || fail "detached HEAD"
[ ! -e .git/MERGE_HEAD ] || fail "a merge is in progress"

backup_device

if [ "$PACKAGE_ONLY" = 1 ]; then
  VERSION="$(current_version)"
  [ -n "$VERSION" ] || fail "no version in $VERSION_FILE"
  package_and_upload "$VERSION"
  exit 0
fi

[ ${#MESSAGES[@]} -gt 0 ] || [ "$DRY_RUN" = 1 ] || fail "commit message required (-m)"

step "Git status (branch $BRANCH)"
git status --short
run git fetch origin

OLD="$(current_version)"
VERSION="$(next_version "$OLD")"
step "Version ${OLD:-<none>} -> $VERSION ($VERSION_FILE)"
[ "$DRY_RUN" = 1 ] || write_version "$VERSION"

step "Commit"
run git add -A
if [ "$DRY_RUN" = 0 ]; then
  git commit "${MESSAGES[@]}" -m "Firmware version: $VERSION"
  git log -1 --oneline
fi

step "Push $BRANCH"
run git push -u origin "$BRANCH"

if [ "$BRANCH" = "$DEV_BRANCH" ]; then
  merge_into "$DEV_BRANCH" "$MAIN_BRANCH"
elif [ "$BRANCH" = "$MAIN_BRANCH" ]; then
  merge_into "$MAIN_BRANCH" "$DEV_BRANCH"   # keep develop in sync with a hotfix on master
else
  merge_into "$BRANCH" "$DEV_BRANCH"
  merge_into "$DEV_BRANCH" "$MAIN_BRANCH"
fi
run git checkout "$BRANCH"

package_and_upload "$VERSION"

step "Release $VERSION complete (branch $BRANCH, merged into $DEV_BRANCH/$MAIN_BRANCH)"
