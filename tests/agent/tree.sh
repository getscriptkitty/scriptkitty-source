#!/usr/bin/env bash
# tree.sh NAME: runs as root INSIDE the test VM. Writes $D/tree-NAME.{list,sum}:
# every entry under /home/dev/shop (type, mode, owner, path) and a sha256 of every file.
# tree.sh --diff A B: what differs between two saved trees.
set -euo pipefail
D=/run/sk-tree   # /run is never watched, so a go-back cannot rewind the test's own records
mkdir -p -m 700 $D
if [ "${1:-}" = "--diff" ]; then
  set +o pipefail   # head closes early; comm then gets SIGPIPE, which is fine here
  a=$2 b=$3
  echo "entries only in $a: $(comm -23 $D/tree-$a.list $D/tree-$b.list | wc -l)"
  echo "entries only in $b: $(comm -13 $D/tree-$a.list $D/tree-$b.list | wc -l)"
  echo "file hashes differing or missing: $(comm -23 $D/tree-$a.sum $D/tree-$b.sum | wc -l)"
  echo "--- first entries only in $a"; comm -23 $D/tree-$a.list $D/tree-$b.list | head -20
  echo "--- first entries only in $b"; comm -13 $D/tree-$a.list $D/tree-$b.list | head -20
  echo "--- first hashes only in $a"; comm -23 $D/tree-$a.sum $D/tree-$b.sum | head -20
  exit 0
fi
cd /home/dev
export LC_ALL=C
find shop -xdev \( -type f -o -type l -o -type d \) -printf '%y %m %U %p\n' | sort > $D/tree-$1.list
find shop -xdev -type f -print0 | sort -z | xargs -0 -r sha256sum | sort > $D/tree-$1.sum
echo "tree $1: $(wc -l < $D/tree-$1.list) entries, $(wc -l < $D/tree-$1.sum) files"
