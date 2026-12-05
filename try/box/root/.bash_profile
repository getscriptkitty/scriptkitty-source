PS1='you \w $ '; [ "$PWD" = /root/shop ] || cd /root/shop 2>/dev/null
if ! mountpoint -q /root/shop || ! sk status >/dev/null 2>&1; then
  printf '\nThe box did not finish setting up. What it said:\n'; journalctl -b -u sk-try -u scriptkitty --no-pager -o cat | tail -15
  printf '\nType exit to throw the box away.\n\n'; return 0 2>/dev/null
fi
printf '\n\033[1mScriptKitty is running in this throwaway box. ~/shop is a sample project on the box'"'"'s own disk.\033[0m\n'
printf '  1. fake-agent    an "agent" deletes app/ db/ uploads/ and rewrites README.md. Look: ls; cat README.md\n'
printf '  2. sk back 2m    then look again (shop-check compares every file byte for byte). exit throws the box away.\n\n'
