// osascript -l JavaScript ui-find.js PROCESS NAME [click]: look through the windows of PROCESS (System Events) for a
// button named NAME and print what it found; with "click", press it. Used by mac-real, each call bounded by its caller.
function run(argv) {
  var se = Application('System Events');
  var proc = se.processes[argv[0]], want = argv[1], press = argv[2] === 'click', seen = [];
  function walk(e, d) {
    if (d > 14) return null;
    var kids;
    try { kids = e.uiElements(); } catch (x) { return null; }
    for (var i = 0; i < kids.length; i++) {
      var c = kids[i], role = '', name = '';
      try { role = c.role(); name = c.name() || ''; } catch (x) {}
      if (role === 'AXButton' && name) seen.push(name);
      if (role === 'AXButton' && name === want) return c;
      var r = walk(c, d + 1);
      if (r) return r;
    }
    return null;
  }
  var b = null;
  try { b = walk(proc.windows[0], 0); } catch (x) { return 'no window: ' + x; }
  if (!b) return 'no button "' + want + '"; buttons seen: ' + seen.slice(0, 40).join(' | ');
  if (press) { b.click(); return 'pressed "' + want + '"'; }
  return 'found "' + want + '"';
}
