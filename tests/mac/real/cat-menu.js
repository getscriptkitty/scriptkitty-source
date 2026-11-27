// osascript -l JavaScript cat-menu.js [open] [PID]: the cat's menu-bar item (an osascript process running ui/mac_tray.js puts
// it in its menu bar 2). Without "open" it clicks the cat so its menu shows; with "open" it presses "Open ScriptKitty".
// With PID (the cat's process id, from pgrep -f ui/mac_tray.js) only that process is tried; run 10 and 11 tried every
// process called osascript and System Events found no menu bar 2 in any (Accessibility was not allowed to it: row x5,
// tests/mac/real/real-x5.sh gives it that first).
function run(argv) {
  var se = Application('System Events'), out = [];
  var mode = argv[0] === 'open' ? 'open' : '', want = argv[mode ? 1 : 0] ? parseInt(argv[mode ? 1 : 0], 10) : 0;
  var ps = se.processes.whose({name: 'osascript'})();
  for (var i = 0; i < ps.length; i++) {
    try {
      if (want && ps[i].unixId() !== want) continue;
      var item = ps[i].menuBars[1].menuBarItems[0];
      if (mode === 'open') { item.menus[0].menuItems['Open ScriptKitty'].click(); return 'pressed Open ScriptKitty'; }
      item.click(); return 'clicked the cat (process ' + i + ' of ' + ps.length + ')';
    } catch (x) { out.push(String(x)); }
  }
  return 'no cat found: ' + out.join(' / ');
}
