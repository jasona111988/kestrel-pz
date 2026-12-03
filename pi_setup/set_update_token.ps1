# Puts the read-only GitHub update key on an Atlas (run on the PC, MOTHER).
#   powershell -ExecutionPolicy Bypass -File set_update_token.ps1            (Pi called atlasmini)
#   powershell -ExecutionPolicy Bypass -File set_update_token.ps1 -PiHost ATLAS-03.local
# The key is typed hidden, sent over SSH straight into
# ~/.config/atlas/update_token on the Pi (readable only by the Atlas user),
# and never saved on the PC or in the code folder / GitHub.
param([string]$PiHost = "atlasmini")

$sec = Read-Host "Paste the Atlas update key (github_pat_...), it will not show" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $tok = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr).Trim() }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }

if (-not $tok.StartsWith("github_pat_")) {
    Write-Host "That doesn't look like a fine-grained key (they start with github_pat_). Nothing saved."
    exit 1
}

$tok | ssh $PiHost "umask 077; mkdir -p ~/.config/atlas; tr -d '\r\n' > ~/.config/atlas/update_token; chmod 600 ~/.config/atlas/update_token; echo Key saved on the Pi."
$tok = $null

Write-Host "Testing the key from the Pi..."
ssh $PiHost "cd ~ && python3 -m atlas_mini.common.updater"
