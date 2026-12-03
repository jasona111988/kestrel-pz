# Pi setup files (copies, for rebuilding a unit)

These live outside `atlas_mini` on the Pi:

- `atlas_start.sh` -> `/home/atlasmini/atlas_start.sh`
- `atlas.service`, `atlas-bootstatic.service`, `atlas-btagent.service` -> `/etc/systemd/system/`

The Bluetooth pin file `/etc/bluetooth/atlas-pins` is not copied here.
