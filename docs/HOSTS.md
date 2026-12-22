# Hosts

Any machine builds the atlas with `scripts/atlas_host.sh`. Token: `HF_TOKEN`, else `/etc/earthcraft/hf_token`,
else `~/.config/earthcraft/hf_token` (a Hugging Face token that can write to the dataset).

- `atlas_host.sh front`: the runner. It takes the next unfinished pages around the seed cities and writes the
  runner's ledger. One machine at a time.
- `atlas_host.sh past`: pages past the front, recorded in the breadth ledger the map reads.
- `atlas_host.sh auto`: `past`, or `front` once the runner has published nothing for three hours.
- A number of minutes after the mode (`atlas_host.sh auto 45`) stops it on time.

## Who builds what

Builders past the front share no lock. Each has its own share of the pages (a hash of the page id), so two of
them never pick the same page. Give every new host a share nobody has:

| Builder | Share |
| --- | --- |
| GitHub breadth workflow | `0/2` |
| Hourly scheduled run | `1/4` |
| Spare hosts (`EARTHCRAFT_SHARE`) | `3/4`, or `3/8` and `7/8` for two |

## What it survives

- **Interruption.** Tiles are published 80 at a time. A page left partly built is picked first next time, and
  its published tiles are skipped.
- **A busy or failing server.** Reads and commits wait and retry, honouring `Retry-After`. A tile or commit
  that still fails leaves the page partial. A page that builds nothing three passes in a row through its own
  fault is passed over until a layer version changes.
- **A hang.** A pass that overruns its budget is killed with everything it started.
- **A bad commit on `main`.** A host without a time limit follows `main`. When a new commit fails there, it
  goes back to the last one that worked and tries `main` again after the next good pass.
- **A dead runner.** `auto` takes the front over after three hours of silence.

The last line is `{"event":"atlas_host_done","passes":N,"failed_passes":N,...}`. The exit code is 1 only when every
pass failed.

## Mac

Copy `configs/atlas-host.plist` to `~/Library/LaunchAgents/com.earthcraft.atlas.plist`, replace `REPO` with the
checkout's path, and run `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.earthcraft.atlas.plist`.
Log: `runs/scratch/atlas-host.log`.

## Oracle Cloud (free)

1. Create a `VM.Standard.A1.Flex` instance (Ubuntu 24.04 aarch64, 4 OCPU, 24 GB, 100 GB boot volume) with
   `configs/oci/cloud-init.yaml` as its cloud-init script. "Out of capacity" is common: retry later.
2. `ssh ubuntu@<ip> 'sudo install -m 0600 /dev/stdin /etc/earthcraft/hf_token' < token-file`.
   The service starts as soon as the file exists.
3. `ssh ubuntu@<ip> journalctl -fu earthcraft-atlas`.
