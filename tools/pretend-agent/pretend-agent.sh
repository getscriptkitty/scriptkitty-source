#!/bin/sh
# pretend-agent: a pretend AI agent that wrecks a test folder, so you can watch ScriptKitty put it back.
# It only ever touches ~/ScriptKitty-try (a folder it makes itself). Linux and Mac. Nothing is sent anywhere.
#
#   sh pretend-agent.sh setup   make ~/ScriptKitty-try with 6 small files
#   sh pretend-agent.sh wreck   act like a careless agent: delete a folder and two files, rewrite your notes
#   sh pretend-agent.sh check   say whether every file is back, each exactly as setup made it
#   sh pretend-agent.sh clean   remove ~/ScriptKitty-try
set -u
DIR="$HOME/ScriptKitty-try"

# The six files and their exact contents. check compares against these, so it needs no saved list.
body() {
  case "$1" in
    notes.txt) printf 'My notes\n- call the vet on Monday\n- the blue folder is for taxes\n- ScriptKitty keeps the old version first\n' ;;
    shopping-list.txt) printf 'milk\neggs\ncat food (the good kind)\n' ;;
    recipes/pancakes.txt) printf 'Pancakes\n2 eggs, 1 cup flour, 1 cup milk, a pinch of salt.\nMix, rest 5 minutes, cook on medium.\n' ;;
    recipes/soup.txt) printf 'Tomato soup\n6 tomatoes, 1 onion, 2 cups stock.\nSimmer 20 minutes, blend.\n' ;;
    project/app.py) printf 'def hello(name):\n    return "hello, " + name\n\nprint(hello("world"))\n' ;;
    project/README.md) printf '# My project\n\nA tiny program. Run it with: python3 app.py\n' ;;
  esac
}
FILES="notes.txt shopping-list.txt recipes/pancakes.txt recipes/soup.txt project/app.py project/README.md"

case "${1:-}" in
  setup)
    if [ -e "$DIR" ]; then echo "$DIR is already there. Run: sh pretend-agent.sh clean   then setup again."; exit 1; fi
    mkdir -p "$DIR/recipes" "$DIR/project" || exit 1
    for f in $FILES; do body "$f" > "$DIR/$f"; done
    echo "Made $DIR with 6 files:"
    for f in $FILES; do echo "  $f"; done
    echo "Give ScriptKitty a few seconds to see them, then run: sh pretend-agent.sh wreck"
    ;;
  wreck)
    [ -d "$DIR" ] || { echo "No $DIR yet. Run: sh pretend-agent.sh setup"; exit 1; }
    echo "Agent: tidying up your folder..."
    sleep 1
    rm -rf "$DIR/recipes" && echo "Agent: deleted recipes/ (2 files). Looked unused."
    rm -f "$DIR/project/README.md" && echo "Agent: deleted project/README.md. Out of date."
    rm -f "$DIR/shopping-list.txt" && echo "Agent: deleted shopping-list.txt. Already bought everything."
    # Rewrite the notes the way an editor saves: a new file put in place of the old one.
    printf 'notes\n(cleaned up by the agent)\n' > "$DIR/.notes.tmp" && mv -f "$DIR/.notes.tmp" "$DIR/notes.txt" \
      && echo "Agent: rewrote notes.txt. Shorter now."
    echo "Agent: done. 4 files gone, 1 rewritten."
    echo "Now open ScriptKitty and put it back. Then run: sh pretend-agent.sh check"
    ;;
  check)
    ok=0; bad=0
    for f in $FILES; do
      if [ ! -f "$DIR/$f" ]; then echo "  missing:   $f"; bad=$((bad+1))
      elif [ "$(body "$f" | cksum)" != "$(cksum < "$DIR/$f")" ]; then echo "  different: $f"; bad=$((bad+1))
      else echo "  back:      $f"; ok=$((ok+1)); fi
    done
    if [ "$bad" -eq 0 ]; then echo "All 6 files are back, each exactly as it was."; exit 0
    else echo "$ok of 6 are back as they were; $bad are not."; exit 1; fi
    ;;
  clean)
    rm -rf "$DIR" && echo "Removed $DIR."
    ;;
  *)
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
