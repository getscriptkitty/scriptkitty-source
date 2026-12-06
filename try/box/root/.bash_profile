SK_TRY_BYE='Type exit to throw the box away.'; SK_TRY_END='exit throws the box away.'
if [ -e /etc/sk-try-codespace ]; then  # a GitHub codespace: exit only closes this terminal
  SK_TRY_BYE='This codespace runs on GitHub'"'"'s machine; delete it at github.com/codespaces when you are done.'; SK_TRY_END=$SK_TRY_BYE
fi
PS1='you \w $ '; [ "$PWD" = /root/shop ] || cd /root/shop 2>/dev/null
if ! mountpoint -q /root/shop || ! sk status >/dev/null 2>&1; then
  printf '\nThe box did not finish setting up. What it said:\n'; journalctl -b -u sk-try -u scriptkitty --no-pager -o cat | tail -15
  printf '\n%s\n\n' "$SK_TRY_BYE"; return 0 2>/dev/null
fi
printf '\n\033[1mScriptKitty is running in this throwaway box. ~/shop is a sample project on the box'"'"'s own disk.\033[0m\n'
printf '  1. fake-agent    an "agent" deletes app/ db/ uploads/ and rewrites README.md. Look: ls; cat README.md\n'
printf '  2. sk back 2m    then look again (shop-check compares every file byte for byte). %s\n\n' "$SK_TRY_END"
