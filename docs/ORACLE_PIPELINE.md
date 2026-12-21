# Oracle Cloud host

A spare Oracle Cloud Always Free Ampere A1 instance builds atlas pages past the runner's front with
`scripts/atlas_host.sh`, one page at a time, and records them in the breadth ledger the map reads. It
never writes the runner's ledger. Cost: $0.

1. In the Oracle console, create a `VM.Standard.A1.Flex` instance (Ubuntu 24.04 aarch64, 4 OCPU,
   24 GB, 100 GB boot volume) with `configs/oci/cloud-init.yaml` as its cloud-init script.
   "Out of capacity" is common: retry later or in another availability domain.
2. Copy a Hugging Face token that can write to the dataset:
   `ssh ubuntu@<ip> 'sudo tee /etc/earthcraft/hf_token >/dev/null' < token-file`.
   The service starts as soon as the file exists.
3. Watch it: `ssh ubuntu@<ip> journalctl -fu earthcraft-atlas`.

Any other spare Linux machine runs the same loop: clone the repository and run `scripts/atlas_host.sh`.
