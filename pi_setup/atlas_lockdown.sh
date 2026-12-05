#!/bin/sh
# Keyboard lock-down for Atlas (Jase, 2026-12-05): a USB or Bluetooth keyboard
# must not get the user out of Atlas. Run once as root:
#     sudo sh ~/atlas_mini/pi_setup/atlas_lockdown.sh
# Safe to run again. Takes full effect after the next power-on.
#
# Together with common/console_lock.py (Atlas switches the console keyboard
# off while it runs, so Ctrl+Alt+F1..F12 / Alt+arrows / Ctrl+Alt+Del are
# ignored by the kernel) this stops:
#   - Magic SysRq key combos (Alt+PrtSc+letter: kill all, reboot, ...)
#   - Ctrl+Alt+Del rebooting the Pi
#   - logins on the other consoles (tty2-tty6)
#   - keyboard Power / Sleep / Hibernate / Reboot keys shutting the Pi down
# The hold-Back-13-s-on-the-intro door to the console login stays (Jase).
set -e

# 1. Magic SysRq off
echo 'kernel.sysrq = 0' > /etc/sysctl.d/90-atlas-no-sysrq.conf
sysctl -q -w kernel.sysrq=0

# 2. Ctrl+Alt+Del does nothing
systemctl mask ctrl-alt-del.target >/dev/null 2>&1 || true
mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nCtrlAltDelBurstAction=none\n' > /etc/systemd/system.conf.d/90-atlas-keys.conf

# 3. No logins on other consoles; keyboard power keys ignored
mkdir -p /etc/systemd/logind.conf.d
cat > /etc/systemd/logind.conf.d/90-atlas-keys.conf <<'CONF'
[Login]
NAutoVTs=0
ReserveVT=0
HandlePowerKey=ignore
HandlePowerKeyLongPress=ignore
HandleRebootKey=ignore
HandleRebootKeyLongPress=ignore
HandleSuspendKey=ignore
HandleSuspendKeyLongPress=ignore
HandleHibernateKey=ignore
HandleHibernateKeyLongPress=ignore
CONF

systemctl daemon-reload
echo "atlas lockdown: done (SysRq off, Ctrl+Alt+Del masked, no tty2-6 logins, power keys ignored)"
