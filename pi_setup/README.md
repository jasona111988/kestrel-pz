# Pi setup files (copies, for rebuilding a unit)

These live outside `atlas_mini` on the Pi:

- `atlas_start.sh` -> `/home/atlasmini/atlas_start.sh` (chmod +x). Since 2026-12-03 it also holds
  the **update guard** (auto-rollback, see below), so every unit / the master image needs this version.
- `atlas.service`, `atlas-bootstatic.service`, `atlas-btagent.service` -> `/etc/systemd/system/`

The Bluetooth pin file `/etc/bluetooth/atlas-pins` is not copied here.

## Software update (Settings > UPDATE), 2026-12-03

Code: `common/updater.py` (logic), `screens/settings.py` (UPDATE group), `main.py` (confirm timer).

- **CHECK FOR UPDATES**: over Wi-Fi, asks GitHub for the newest *release* of
  `jasona111988/atlas-mini` and offers it if its tag differs from the installed one.
- **UPDATE FROM USB**: looks on a USB stick (root or one folder down) for the release's
  `Source code (tar.gz)` or `(zip)` file, e.g. `atlas-mini-1.3.tar.gz`. The version is read from the file name.
- **RESTORE PREVIOUS** (only shown when a backup exists): puts the version before the last update back.
- Never runs while SSTV/Teletype audio is in use or the mesh radio is sending.
- Only files that differ are replaced; each one is backed up first to `~/.atlas_update/backup`.
  Pictures, saves, chat history and `config/master.json` are never touched.
- After installing, Atlas restarts. `atlas_start.sh` counts start attempts while the update is
  unconfirmed; after 3 failed starts (crash, or no picture within 150 s) it copies the backup back
  and Settings > UPDATE says so. Atlas confirms the update 20 s after reaching the main menu.

### Files on each unit (not in the repo)

| Path | What |
|---|---|
| `~/.config/atlas/update_token` | the read-only GitHub key (chmod 600). Put it there with `set_update_token.ps1` from the PC. |
| `~/.atlas_update/installed.json` | installed version, e.g. `{"tag": "v1.0"}`; missing = shows DEV |
| `~/.atlas_update/backup/` | the previous version's changed files |

### Master SD image recipe additions

Do these on the master Pi before taking the image, so all 10 units get them:

1. Copy `pi_setup/atlas_start.sh` to `/home/atlasmini/atlas_start.sh` and `chmod +x` it.
2. On the PC: `powershell -ExecutionPolicy Bypass -File pi_setup\set_update_token.ps1` (paste the key when asked;
   it ends by testing the key from the Pi).
3. Install the release you are imaging (Settings > UPDATE > CHECK FOR UPDATES), or stamp it by hand:
   `echo '{"tag": "v1.0"}' > ~/.atlas_update/installed.json` (after `mkdir -p ~/.atlas_update`).
4. Make sure `~/.atlas_update/backup` and `~/.atlas_update/pending` are NOT on the image
   (`rm -rf ~/.atlas_update/backup ~/.atlas_update/pending ~/.atlas_update/attempts`).
5. Passwordless sudo for `atlasmini` must stay (`/etc/sudoers.d/011_atlasmini`): the updater uses it to
   restart `atlas.service` and to mount the USB stick.

The key is the same on every unit. If it ever leaks: delete it on GitHub (Settings > Developer settings >
Fine-grained tokens), make a new one, and run `set_update_token.ps1` against each unit.
