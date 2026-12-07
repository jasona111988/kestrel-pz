# Pi setup files (copies, for rebuilding a unit)

These live outside `atlas_mini` on the Pi:

- `atlas_start.sh` -> `/home/atlasmini/atlas_start.sh` (chmod +x). Since 2026-12-03 it also holds
  the **update guard** (auto-rollback, see below), so every unit / the master image needs this version.
- `atlas.service`, `atlas-bootstatic.service`, `atlas-btagent.service` -> `/etc/systemd/system/`

The Bluetooth pin file `/etc/bluetooth/atlas-pins` is not copied here.

- `atlas_lockdown.sh` (2026-12-05): run once with `sudo sh` on every unit. Keyboard lock-down: SysRq off,
  Ctrl+Alt+Del masked, no logins on tty2-6, keyboard power/sleep keys ignored. Atlas itself switches the
  console keyboard off while running (`common/console_lock.py`); `atlas.service` switches it back on when
  Atlas closes (hold Back 13 s on the intro still opens the console login).

## Software update (Settings > UPDATE), 2026-12-03

Code: `common/updater.py` (logic), `screens/settings.py` (UPDATE group), `main.py` (confirm timer).

- **CHECK FOR UPDATES**: over Wi-Fi, asks GitHub (`jasona111988/kestrel-pz`, renamed from atlas-mini
  2026-12-03) for the newest GitHub release, or if there is none the highest `vX.Y` git tag, and offers it
  if it differs from the installed one. Claude publishes versions for Jase by pushing a tag
  (`git tag -a v1.1 -m "..." && git push origin v1.1`); Jase never needs the GitHub website.
- UPDATE FROM USB was removed (Jase, 2026-12-03).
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
| `~/.atlas_update/installed.json` | installed version, e.g. `{"tag": "v1.0"}`; missing = shows DEV |
| `~/.atlas_update/backup/` | the previous version's changed files |

No key is needed: the repo is public (2026-12-03). The repo name lives in ONE place,
`REPO` near the top of `common/updater.py`; after renaming the repo on GitHub, change that line,
deploy/publish, and units follow the new name. (A key file at `~/.config/atlas/update_token` is
still honoured if the repo is ever made private again.)

### Master SD image recipe additions

Do these on the master Pi before taking the image, so all 10 units get them:

1. Copy `pi_setup/atlas_start.sh` to `/home/atlasmini/atlas_start.sh` and `chmod +x` it.
2. Install the release you are imaging (Settings > UPDATE > CHECK FOR UPDATES), or stamp it by hand:
   `mkdir -p ~/.atlas_update && echo '{"tag": "v1.0"}' > ~/.atlas_update/installed.json`.
3. Make sure no half-finished update is on the image:
   `rm -rf ~/.atlas_update/backup ~/.atlas_update/pending ~/.atlas_update/attempts`.
4. Passwordless sudo for `atlasmini` must stay (`/etc/sudoers.d/011_atlasmini`): the updater uses it to
   restart `atlas.service`.
5. RADIO MODEM (walkie-talkie fob): copy `pi_setup/bluealsa-override.conf` to
   `/etc/systemd/system/bluealsa.service.d/override.conf`, then `sudo systemctl daemon-reload`.
   Before imaging, delete `~/.atlas_radio_modem.json`, `~/.atlas_bt_own_addr` and
   `/boot/firmware/atlas_radio_modem.json` (boot-partition backup) (each unit keeps
   its own Pi address and sets up its own fob), and run Settings > BLUETOOTH > RADIO MODEM >
   REMOVE first if the master had one set up. PTT button: GPIO25 (pin 22) + GND (pin 20).
6. SPEECH-TO-TEXT (MIC on the T9 ring, TALK in the LoRa chat, 2026-12-07): as `atlasmini` (no sudo)
   run `sh ~/atlas_mini/pi_setup/install_speech.sh`. It pip-installs sherpa-onnx 2.0.3 with
   `--no-deps` (keeps the apt numpy) and puts the model (int8 files + tokens.txt, ~43 MB) in
   `~/atlas_models/sherpa-onnx-streaming-zipformer-en-20M-2023-02-17/` (not in git, not touched by
   updates). Offline: put `sherpa_onnx-2.0.3-*.whl`, `sherpa_onnx_core-2.0.3-*.whl` and the model
   `.tar.bz2` in one folder and pass it as the first argument. Without the model Atlas still runs;
   MIC / TALK just show NO SPEECH.
   The script also installs **earlyoom** with `pi_setup/earlyoom.default` (last-resort memory
   guard: kills the speech helper, never Atlas). The speech engine only loads when MIC / TALK is
   pressed and unloads 60 s after use (2026-12-07 freeze fix).
