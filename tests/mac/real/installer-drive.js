// tests/mac/real/installer-drive.js: Installer.app's window through System Events (the Accessibility API), for row m5's
// last page. Run by real-installer.sh, bounded there:
//   osascript -l JavaScript installer-drive.js state          the window's name, its buttons (and whether each can be
//                                                              pressed), its texts, and any sheet; one item a line
//   osascript -l JavaScript installer-drive.js press NAME     AXPress on the first enabled button called NAME
//   osascript -l JavaScript installer-drive.js front          bring Installer to the front
//   osascript -l JavaScript installer-drive.js auth USER PW   the password box (SecurityAgent): fill it, press its OK button
// Measures and presses only; it never closes or quits anything.
function items(win) {
  let all = [];
  try { all = win.entireContents(); } catch (e) { return []; }
  return all;
}
function run(argv) {
  const se = Application("System Events");
  if (argv[0] === "front") {
    try { Application("Installer").activate(); return "Installer activated"; } catch (e) { return "activate failed: " + e; }
  }
  if (argv[0] === "auth") {
    const sa = se.processes.whose({ name: "SecurityAgent" });
    if (sa.length < 1) return "no SecurityAgent process";
    const w = sa[0].windows;
    if (w.length < 1) return "SecurityAgent has no window";
    const out = ["SecurityAgent window: " + w[0].name()];
    const all = items(w[0]);
    const fields = all.filter(e => { try { return e.role() === "AXTextField"; } catch (x) { return false; } });
    out.push(fields.length + " text field(s)");
    try { if (fields.length >= 2) { fields[0].value = argv[1]; fields[1].value = argv[2]; out.push("user and password set"); }
          else if (fields.length === 1) { fields[0].value = argv[2]; out.push("password set"); } } catch (e) { out.push("set failed: " + e); }
    for (const e of all) {
      try {
        if (e.role() === "AXButton" && /^(Install Software|Install|OK|Allow)$/.test(e.name())) { e.click(); out.push("pressed " + e.name()); break; }
      } catch (x) {}
    }
    return out.join("\n");
  }
  const ps = se.processes.whose({ name: "Installer" });
  if (ps.length < 1) return "no Installer process";
  const wins = ps[0].windows;
  if (wins.length < 1) return "Installer has no window";
  const win = wins[0];
  const all = items(win);
  if (argv[0] === "state") {
    const out = ["window: " + win.name()];
    for (const e of all) {
      let r;
      try { r = e.role(); } catch (x) { continue; }
      try {
        if (r === "AXButton") out.push("button: " + e.name() + (e.enabled() ? "" : " (cannot be pressed)"));
        else if (r === "AXStaticText") { const v = e.value(); if (v) out.push("text: " + String(v).replace(/\s+/g, " ").slice(0, 200)); }
        else if (r === "AXSheet") out.push("sheet");
      } catch (x) {}
    }
    return out.join("\n");
  }
  if (argv[0] === "press") {
    for (const e of all) {
      try {
        if (e.role() === "AXButton" && e.name() === argv[1] && e.enabled()) { e.click(); return "pressed " + argv[1]; }
      } catch (x) {}
    }
    return "no button " + argv[1] + " that can be pressed";
  }
  return "usage: state | press NAME | front | auth USER PW";
}
