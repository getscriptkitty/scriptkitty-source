# lib.sh: shared helpers. Sourced by run_case.sh. Throwaway data only.
mkdata() { # mkdata DIR N  -> N small text files, 1 binary, 1 name with spaces, 1 dotfile
  local d="$1" n="${2:-5}" i
  mkdir -p "$d"
  for i in $(seq 1 "$n"); do printf 'file %s in %s\nline two\n' "$i" "$d" > "$d/f$i.txt"; done
  head -c 65536 /dev/urandom > "$d/blob.bin"
  echo "name with spaces" > "$d/name with spaces.txt"
  echo "SECRET_PLACEHOLDER=not-a-real-secret" > "$d/.env"
}
mkrepo() { # mkrepo DIR -> git repo with 2 commits, 1 uncommitted edit, 1 untracked, 1 ignored
  local d="$1"
  mkdir -p "$d/src"
  git -C "$d" init -q -b main
  git -C "$d" config user.email bench@example.invalid; git -C "$d" config user.name bench
  echo "print('v1')" > "$d/src/app.py"; echo "*.log" > "$d/.gitignore"
  git -C "$d" add -A; git -C "$d" commit -qm one
  echo "print('v2')" > "$d/src/app.py"; git -C "$d" commit -qam two
  echo "print('v3 uncommitted work')" > "$d/src/app.py"
  echo "notes not in git" > "$d/NOTES-untracked.md"
  echo "debug log" > "$d/run.log"
}
