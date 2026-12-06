---
name: update-device
description: Release and install the Mini6 / BOSS GX-100 firmware (backs up the firmware on the connected device first). Use when the user asks to update/upload/flash the device, release a new firmware version, or "aggiornare la pedaliera". Bumps the YY.MM.BUILD version, commits, pushes, merges into develop and master, builds artifact/pyswitch-mini6-bossgx100-<version>.zip and uploads to the connected Mini6 (or writes install instructions).
---

# Update device (release flow)

All mechanical steps are in `tools/release/release.sh`. Your job is to check the change is ready, write the commit message, run the script, and report.

## 1. Pre-flight (stop and report if any fails)
1. `git status` and `git diff --stat`: show what will be released. If the tree is clean **and** the user expected changes, ask before releasing just a version bump.
2. Make sure nothing secret or accidental is staged (`artifact/`, `__pycache__`, `screenlog*` are ignored; check anything else unusual).
3. Tests must be green. If `qa` hasn't already passed these exact changes, run:
   - `PYTHONPATH=content python3 -m unittest discover -t test -s test/pyswitch`
   - `python3 tools/mini6_emulator/emulator.py --quiet --script-file tools/mini6_emulator/scenarios/smoke.txt`
4. `tools/release/release.sh --dry-run`: check the branch, the merge path and the next version.

## 2. Commit message
Use Conventional Commits, matching the change, in English:
`<type>(<scope>): <summary>` (types: feat, fix, refactor, docs, test, chore; scope e.g. `gx100`, `mini6`, `display`, `emulator`, `release`), then a blank line and 1–5 bullet lines on what changed and why.
Add the attribution trailer lines required by the current session's instructions as a final `-m`.
The script adds `Firmware version: <version>` itself.

## 3. Run
```bash
tools/release/release.sh -m "fix(gx100): ..." -m "- bullet 1
- bullet 2" -m "Co-Authored-By: ..."
```
What it does, in order:
0. **Backup of the firmware on the device.** If the Mini6 drive is mounted, the whole drive is copied to `firmware-backup/mini6-<YYYYmmdd-HHMMSS>-<device version|unversioned>/`, with a `.info` file next to it (source, date, version). This happens before any git change; if the backup fails, the release stops with nothing changed. `firmware-backup/` is git-ignored. It also runs with `--package-only`. If no device is mounted, it is skipped.
1. Shows git status, fetches origin.
2. Bumps `content/firmware_version.py`: `YY.MM.BUILD`, where YY.MM is the current build year/month; BUILD is +1 within the same month and resets to `001` in a new month. The bump goes into the same commit, so the released commit contains its version.
3. `git add -A`, commit, `git push -u origin <branch>`.
4. Merge: on `develop` → merge into `master`. On another branch → merge into `develop`, push, then `develop` into `master`, push. (On `master` → merge back into `develop`.) All merges are `--no-ff`; on conflict it aborts the merge, returns to the original branch and fails. The repo's production branch is `master` (there is no `main`); override with `RELEASE_MAIN_BRANCH`.
5. Builds `artifact/pyswitch-mini6-bossgx100-<version>.zip` with exactly the files `copy_to_midicaptain.sh` installs.
6. If the Mini6 drive is mounted (`/media/$USER/MIDICAPTAIN` or `/run/media/$USER/MIDICAPTAIN`, override `MIDICAPTAIN_MOUNT`), uploads the firmware with `copy_to_midicaptain.sh`. Otherwise writes `artifact/INSTALL-pyswitch-mini6-bossgx100-<version>.md` (Italian) with the steps: hold switch 1 at power-on to expose the USB drive, copy, eject.

Restore a backup: mount the Mini6 drive (hold switch 1 at power-on), empty the drive and copy the content of the chosen `firmware-backup/mini6-*/` folder to the drive root (`cp -a firmware-backup/mini6-.../. /media/$USER/MIDICAPTAIN/`), then eject. Don't use `copy_to_midicaptain.sh` for this; it copies from `content/`.

Upload-only for the current version (e.g. the device was connected later): `tools/release/release.sh --package-only`.

## 4. On failure
Report the exact failing step and output. Don't force-push, don't `reset --hard`, don't retry merges with `-X` strategies. If the version file was bumped but the commit failed, say so (the working tree contains the bump).

## 5. Report to the user
Backup path (or "no device, no backup"), version, commit hash, branches pushed and merged, artifact path, and either "uploaded to device: eject and power-cycle" or the path of the install instructions. Remind them what can only be checked on the real device (RAM, display, GX-100 settings).
