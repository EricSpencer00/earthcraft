# Hosts

Any machine builds the atlas with `scripts/atlas_host.sh`, which updates itself from `main` between pages
and never stops. Token: `HF_TOKEN`, else `/etc/earthcraft/hf_token`, else `~/.config/earthcraft/hf_token`
(a Hugging Face token that can write to the dataset).

- `atlas_host.sh front`: the runner. It takes the next unfinished pages around the seed cities and writes the
  runner's ledger. One machine at a time. On a Mac, copy `configs/atlas-host.plist` to
  `~/Library/LaunchAgents/com.earthcraft.atlas.plist`, replace `REPO` with the checkout's path, and run
  `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.earthcraft.atlas.plist`.
  Log: `runs/scratch/atlas-host.log`.
- `atlas_host.sh`: a spare host. It builds pages far past the front, one at a time, and records them in the
  breadth ledger the map reads. Any number of these.

## Oracle Cloud (free)

1. Create a `VM.Standard.A1.Flex` instance (Ubuntu 24.04 aarch64, 4 OCPU, 24 GB, 100 GB boot volume) with
   `configs/oci/cloud-init.yaml` as its cloud-init script. "Out of capacity" is common: retry later.
2. `ssh ubuntu@<ip> 'sudo install -m 0600 /dev/stdin /etc/earthcraft/hf_token' < token-file`.
   The service starts as soon as the file exists.
3. `ssh ubuntu@<ip> journalctl -fu earthcraft-atlas`.
