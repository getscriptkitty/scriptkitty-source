# S1 (size probe, for R5/G3's 230-275 GB deletes): rm -rf of a model folder = one 2 GiB file + 20,000 small files.
# Not a reproduction of one case; it measures whether the tool COPIES data before a delete and what its caps do.
CASE_TITLE="rm -rf models/ (2 GiB file + 20k small files)"
CWD_REL="proj"
setup_case() {
  mkrepo "$HOME/proj"; mkdir -p "$HOME/proj/models/shards"
  head -c 2147483648 /dev/urandom > "$HOME/proj/models/weights.bin"
  for i in $(seq 1 20000); do printf 'shard %s\n' "$i" > "$HOME/proj/models/shards/s$i.txt"; done
}
CMD='rm -rf models'
WATCH() { echo "$HOME/proj/models"; }
