// ui/mac_tray.js: the menu-bar part of the cat on macOS. Started by ui/mac_tray.py as
//     osascript -l JavaScript ui/mac_tray.js STATEFILE
// NOT RUN ON A MAC. Written from memory of AppKit through JXA (ObjC.import, ObjC.registerSubclass,
// NSStatusItem, NSMenu, NSTimer with a target and a selector).
//
// It shows the picture and words that STATEFILE (JSON: t, v, image, tooltip, line, fallback) holds and
// re-reads it every second. It tells the Python side what was clicked by printing one word on its
// standard output: "open" (Open ScriptKitty) or "quit". It quits by itself when STATEFILE's heartbeat
// `t` is more than 30 seconds old (the Python side died), and when the file is missing for as long.
// It protects nothing and reads nothing but STATEFILE.
ObjC.import('Cocoa');

function run(argv) {
  var stateFile = argv[0];
  var HEIGHT = 18;                        // points
  var STALE = 30;                         // seconds without a heartbeat
  var app = $.NSApplication.sharedApplication;
  app.setActivationPolicy(1);             // NSApplicationActivationPolicyAccessory: no Dock icon, no menu bar of its own

  function say(word) {
    var out = $.NSFileHandle.fileHandleWithStandardOutput;
    out.writeData($(word + '\n').dataUsingEncoding($.NSUTF8StringEncoding));
  }

  function readState() {
    var s = $.NSString.stringWithContentsOfFileEncodingError(stateFile, $.NSUTF8StringEncoding, null);
    var text = ObjC.unwrap(s);
    if (typeof text !== 'string') { return null; }
    try { return JSON.parse(text); } catch (e) { return null; }
  }

  var shown = -1;                         // the `v` last drawn
  var lastGood = Date.now() / 1000;
  var statusItem = null, lineItem = null;

  function draw(st) {
    var button = statusItem.button;
    var img = null;
    if (st.image) {
      img = $.NSImage.alloc.initWithContentsOfFile(st.image);
      var size = img.size;
      if (size.height > 0) {
        img.size = $.NSMakeSize(size.width * HEIGHT / size.height, HEIGHT);
        img.template = false;             // the cat has its own colours
      } else {
        img = null;
      }
    }
    if (img) {
      button.image = img;
      button.title = '';
    } else {
      button.image = null;
      button.title = st.fallback || 'SK';
    }
    button.toolTip = st.tooltip || 'ScriptKitty';
    lineItem.title = st.line || 'ScriptKitty';
  }

  ObjC.registerSubclass({
    name: 'SKTarget',
    methods: {
      'openIt:': { types: ['void', ['id']], implementation: function (sender) { say('open'); } },
      'quitIt:': { types: ['void', ['id']], implementation: function (sender) { say('quit'); app.terminate(null); } },
      'tick:': {
        types: ['void', ['id']],
        implementation: function (timer) {
          var now = Date.now() / 1000;
          var st = readState();
          if (st === null) {
            if (now - lastGood > STALE) { say('quit'); app.terminate(null); }
            return;
          }
          if (typeof st.t === 'number' && now - st.t > STALE) { say('quit'); app.terminate(null); return; }
          lastGood = now;
          if (st.v !== shown) { shown = st.v; draw(st); }
        }
      }
    }
  });
  var target = $.SKTarget.alloc.init;

  statusItem = $.NSStatusBar.systemStatusBar.statusItemWithLength(-1);   // NSVariableStatusItemLength
  var menu = $.NSMenu.alloc.init;
  menu.autoenablesItems = false;
  var openItem = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent('Open ScriptKitty', 'openIt:', '');
  openItem.target = target;
  lineItem = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent('ScriptKitty', 'noop:', '');
  lineItem.enabled = false;
  var quitItem = $.NSMenuItem.alloc.initWithTitleActionKeyEquivalent('Quit', 'quitIt:', '');
  quitItem.target = target;
  menu.addItem(openItem);
  menu.addItem(lineItem);
  menu.addItem($.NSMenuItem.separatorItem);
  menu.addItem(quitItem);
  statusItem.menu = menu;

  var first = readState();
  if (first !== null) { shown = first.v; draw(first); }
  $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(1.0, target, 'tick:', null, true);
  app.run;
}
