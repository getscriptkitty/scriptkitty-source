/* The room. One canvas of drawn pixels: the room at the hour shown, the cat, the things that can
   fall, the thread of wool that is the last 24 hours, and the one line the cat says. Everything on
   it comes from room/room.json and room/bg-*.png, which ui/room/export.py draws. What happened
   comes from api/room. */
(function () {
  "use strict";

  var cv = document.getElementById("room");
  var g = cv.getContext("2d");
  var said = document.getElementById("said");
  var TICK = 1000 / 12;           // twelve steps a second: the cat's pace
  var THINGS = ["plant", "books"];
  var D = null;                   // room.json
  var L = null, layout = "", W = 240, H = 135, scale = 1, zoom = 1;   // scale: page units a room pixel; zoom: screen pixels
  var bgs = [], spr = {};
  var M = null, fetchedAt = 0;    // the last answer of api/room and when it came

  var st = {
    T: null,                      // the time shown (seconds); null is now
    snapped: null,                // index of the moment the ball lies on, or null
    ballX: 0, ballTo: null, snapTo: null,
    drag: false, downAt: null,
    cat: { pose: "asleep", x: 0, base: 0, walking: false, dir: 1 },
    n: 0,                         // steps since the start
    undoing: false, reply: null, replyUntil: 0, hop: {},
    drawer: 0, drawerOpen: false,
    card: null,                   // the go-back note card: {kind, t, at, rows, btns, mark}; null when none
    hover: null, boxes: { sign: null, nb: null, undo: null, line: null, btns: [] }
  };

  // ------------------------------------------------------------ loading

  function getJSON(url, then, fail) {
    fetch(url, { cache: "no-store" }).then(function (r) { return r.json(); }).then(then).catch(fail || function () {});
  }

  function sheet(rows, flip) {
    var c = document.createElement("canvas");
    c.width = rows[0].length; c.height = rows.length;
    var x = c.getContext("2d"), im = x.createImageData(c.width, c.height), i, j, k, v, hex;
    for (j = 0; j < rows.length; j++) {
      for (i = 0; i < c.width; i++) {
        v = rows[j].charCodeAt(flip ? c.width - 1 - i : i) - 97;
        if (v < 0) { continue; }
        hex = D.palette[v]; k = (j * c.width + i) * 4;
        im.data[k] = parseInt(hex.substr(1, 2), 16); im.data[k + 1] = parseInt(hex.substr(3, 2), 16);
        im.data[k + 2] = parseInt(hex.substr(5, 2), 16); im.data[k + 3] = 255;
      }
    }
    x.putImageData(im, 0, 0);
    return c;
  }

  function build() {
    // the cat's notebook (a cat-faced book), drawn from the room's own palette letters: a = ink, j/k = pink, m = plum
    spr.notebook = { day: sheet([".aa....aa.", "ajjaaaajja", "ajjjjjjjja", "ajajjjjaja", "ajjjjjjjja", "ajjjkkjjja", "ammmmmmmma", "aaaaaaaaaa"], false) };
    Object.keys(D.sprites).forEach(function (name) {
      spr[name] = {};
      if (name.indexOf("walk") === 0) { spr[name + "L"] = {}; }
      Object.keys(D.sprites[name]).forEach(function (light) {
        spr[name][light] = sheet(D.sprites[name][light], false);
        if (name.indexOf("walk") === 0) { spr[name + "L"][light] = sheet(D.sprites[name][light], true); }
      });
    });
  }

  function fit() {
    var name = window.innerHeight > window.innerWidth ? "tall" : "wide";
    if (name !== layout) {
      layout = name; L = D.layouts[name]; W = L.size[0]; H = L.size[1];
      bgs = [];
      for (var h = 0; h < 24; h++) {
        var im = new Image();
        im.src = "room/bg-" + name + "-" + (h < 10 ? "0" : "") + h + ".png";
        bgs.push(im);
      }
      place(st.cat, goal());
    }
    // One room pixel is a whole number of the screen's own pixels, and the canvas holds every one of
    // them itself. Nothing is left to the browser to stretch: WebKitGTK smooths a stretched canvas
    // whatever the style sheet asks (seen in the sandbox, 2026-11-12).
    var dpr = window.devicePixelRatio || 1;
    zoom = Math.max(1, Math.floor(Math.min(window.innerWidth * dpr / W, window.innerHeight * dpr / H)));
    scale = zoom / dpr;
    if (cv.width !== W * zoom || cv.height !== H * zoom) { cv.width = W * zoom; cv.height = H * zoom; }
    cv.style.width = (W * scale) + "px"; cv.style.height = (H * scale) + "px";
    g.setTransform(zoom, 0, 0, zoom, 0, 0);
    g.imageSmoothingEnabled = false;
  }

  // ------------------------------------------------------------ time and the thread

  function nowT() { return M ? M.now + (performance.now() - fetchedAt) / 1000 : Date.now() / 1000; }
  function shownT() { return st.T === null ? nowT() : st.T; }
  function span() { return M ? M.span : 86400; }
  function xOf(t) { var y = L.yarn; return y[0] + Math.round((y[1] - y[0]) * (t - (nowT() - span())) / span()); }
  function tOf(x) { var y = L.yarn; return nowT() - span() + span() * (x - y[0]) / (y[1] - y[0]); }
  function moments() { return M ? M.moments : []; }

  // Where each moment's knot sits on the thread. The thread is 24 hours in about 100 to 200 pixels, so moments minutes apart
  // fall on one pixel and a click could not pick one of them. A knot is never nearer to its neighbour than their two sizes
  // plus a gap: the newer ones keep their place and the older ones step left (n25). Nothing is hidden; each knot is its own.
  function knotWidth(m) { return m.size === "big" ? 9 : 5; }
  function knotXs() {
    var ms = moments(), y = L.yarn, xs = [], i, d;
    for (i = 0; i < ms.length; i++) { xs.push(xOf(ms[i].t)); }
    for (i = 1; i < ms.length; i++) {                                   // older to newer: step right where they touch
      d = (knotWidth(ms[i - 1]) + knotWidth(ms[i])) / 2 + 2;
      if (xs[i] < xs[i - 1] + d) { xs[i] = xs[i - 1] + d; }
    }
    for (i = ms.length - 1; i >= 0; i--) {                              // then back from the end of the thread, so none is pushed off it
      if (xs[i] > y[1]) { xs[i] = y[1]; }
      if (i < ms.length - 1) {
        d = (knotWidth(ms[i]) + knotWidth(ms[i + 1])) / 2 + 2;
        if (xs[i] > xs[i + 1] - d) { xs[i] = xs[i + 1] - d; }
      }
    }
    return xs;
  }
  function here() { return st.snapped === null ? null : (moments()[st.snapped] || null); }

  // What lies on the floor in the room as shown: each thing whose big change before that time has not
  // been put back; at a moment, that moment's own things come first. {plant: id, books: id}
  function lying() {
    var out = {}, m = here(), t = shownT();
    (M ? M.changes : []).forEach(function (c) {
      if (c.thing && c.size === "big" && !c.undone && c.t <= t + 0.001) { out[c.thing] = c.id; }
    });
    if (m) { m.open.forEach(function (o) { out[o.thing] = o.id; }); }
    return out;
  }

  function anyLying() { var l = lying(); return l.plant !== undefined || l.books !== undefined; }

  function awakeAt(t) {
    var c = M ? M.changes : [], a = M ? M.rule.awake_seconds : 3600;
    for (var i = 0; i < c.length; i++) { if (c[i].t <= t + 0.001 && c[i].t >= t - a) { return true; } }
    return false;
  }

  // ------------------------------------------------------------ the cat

  // The cat has two places: its chair, and the floor beside a mess. It walks only to a mess (and home
  // again when all is quiet). For anything small it stays where it is and lifts its head and ears.
  function onChair(pose) { return pose === "asleep" || pose === "perk"; }

  function goal() {
    if (!L) { return { pose: "asleep", x: 0, base: 0 }; }
    var cat = st.cat, m = here();
    if (anyLying()) { return { pose: "sorry", x: L.spot_mess[0], base: L.spot_mess[1] + 26 }; }
    var noticed = m || st.reply || st.drawerOpen || awakeAt(shownT());
    if ((m || st.reply) && !onChair(cat.pose) && !cat.walking) { return { pose: "up", x: cat.x, base: cat.base }; }
    return { pose: noticed ? "perk" : "asleep", x: L.seat[0], base: L.seat[1] + 16 };
  }

  function place(cat, to) { cat.pose = to.pose; cat.x = to.x; cat.base = to.base; cat.walking = false; }

  function stepCat() {
    var cat = st.cat, to = goal();
    var foot = { x: L.chair_foot[0], base: L.chair_foot[1] + 26 };
    var floorTo = onChair(to.pose) ? foot : to;
    if (!cat.walking) {
      if (onChair(cat.pose) && onChair(to.pose)) { place(cat, to); return; }
      if (!onChair(cat.pose) && !onChair(to.pose) && Math.abs(cat.x - to.x) < 3) { place(cat, to); return; }
      if (onChair(cat.pose)) { cat.x = foot.x; cat.base = foot.base; }       // down from the chair
      cat.walking = true;
    }
    var dx = floorTo.x - cat.x;
    if (Math.abs(dx) <= 2) { place(cat, to); return; }
    cat.dir = dx > 0 ? 1 : -1;
    cat.x += cat.dir * 2;
    cat.base += Math.max(-1, Math.min(1, floorTo.base - cat.base));
  }

  function drawCat(light) {
    var cat = st.cat, n = st.n, name;
    if (cat.walking) {
      name = "walk" + (Math.floor(n / 2) % 2) + (cat.dir < 0 ? "L" : "");
      g.drawImage(spr[name][light], cat.dir < 0 ? cat.x : cat.x - 19, cat.base - 27);   // the head stays where the sitting cat's is
      return;
    }
    if (cat.pose === "asleep") { g.drawImage(spr["asleep" + (Math.floor(n / 14) % 2)][light], cat.x, cat.base - 16); return; }
    if (cat.pose === "perk") { g.drawImage(spr[n % 53 < 2 ? "asleep0" : "perk0"][light], cat.x, cat.base - 16); return; }
    var blink = n % 53 < 2;
    if (cat.pose === "sorry") { name = blink ? "sorryblink" : "sorry0"; }
    else { name = blink ? "upblink" : (n % 40 < 4 ? "up1" : "up0"); }
    g.drawImage(spr[name][light], cat.x, cat.base - 26);
  }

  // ------------------------------------------------------------ the words

  function glyph(ch) { return D.font[ch] || D.font["?"]; }

  function widthOf(s) { var w = 0; for (var i = 0; i < s.length; i++) { w += glyph(s[i])[0].length + 1; } return w - 1; }

  function wrap(s, max) {
    var out = [], line = "";
    s.split(" ").forEach(function (word) {
      var tryLine = line ? line + " " + word : word;
      if (line && widthOf(tryLine) > max) { out.push(line); line = word; } else { line = tryLine; }
    });
    if (line) { out.push(line); }
    return out;
  }

  function write(s, x, y) {
    var spots = [], i, r, k, gl;
    for (i = 0; i < s.length; i++) {
      gl = glyph(s[i]);
      for (r = 0; r < gl.length; r++) { for (k = 0; k < gl[r].length; k++) { if (gl[r][k] === "#") { spots.push([x + k, y + r]); } } }
      x += gl[0].length + 1;
    }
    g.fillStyle = D.palette[D.ink];
    spots.forEach(function (p) { g.fillRect(p[0] - 1, p[1] - 1, 3, 3); });
    g.fillStyle = D.palette[D.milk];
    spots.forEach(function (p) { g.fillRect(p[0], p[1], 1, 1); });
  }

  // Two rows at most, never smaller letters. Each choice is a list of rows; the first choice whose rows
  // all fit the room's width is said. If none fits, the last one is wrapped and cut at two rows.
  function pick(choices) {
    var max = W - 6, i, rows = [];
    for (i = 0; i < choices.length; i++) {
      rows = choices[i].filter(function (s) { return s; });
      if (rows.length <= 2 && rows.every(function (s) { return widthOf(s) <= max; })) { return rows; }
    }
    return wrap(rows.join(" "), max).slice(0, 2);
  }

  // One sentence, each choice wrapped: the first choice that wraps into two rows or fewer is said whole; if none does, the
  // last is wrapped and cut at two rows (tests/words/check-room-fit.py walks every sentence the room is given and fails on a cut).
  function pickLine(choices) {
    var max = W - 6, i, rows = [];
    for (i = 0; i < choices.length; i++) {
      rows = wrap(choices[i], max);
      if (rows.length <= 2) { return rows; }
    }
    return rows.slice(0, 2);
  }

  function tapWords(o) { return "Tap the " + o.thing + " to put " + (o.line.many ? "them" : "it") + " back."; }

  function lines() {
    var m, o, down, other;
    if (st.card) { return []; }
    if (st.reply && performance.now() < st.replyUntil) { return pick(st.reply); }
    st.reply = null;
    if (st.undoing) { return ["Putting it back..."]; }
    if (st.drawerOpen && st.drawer >= 4 && !st.cat.walking) {
      return pick([["My settings will be kept in here.", "Nothing in it works yet."]]);
    }
    if (st.cat.walking || st.drag || st.ballTo !== null) { return []; }
    m = here();
    if (m && m.open.length === 1) {
      o = m.open[0];
      return pick([[o.line.text, tapWords(o)], [o.line.short, tapWords(o)], [o.line.short, "Tap the " + o.thing + "."]]);
    }
    if (m && m.open.length > 1) { return pick([[m.line.text, "Tap the plant or the books."], [m.line.short, "Tap the plant or the books."]]); }
    if (m && m.kind === "cloud") {      // a cloud line is said as it is, whatever lies on the floor from a file change (n25)
      return pickLine(m.line.short ? [m.line.text, m.line.short] : [m.line.text]);
    }
    if (m) {
      down = lying();
      other = down.plant !== undefined ? "plant" : (down.books !== undefined ? "books" : null);
      if (other) { return pick([["Tap the " + other + " to see what fell."]]); }    // it fell at another moment
      return pick([[m.line.text], [m.line.short]]);
    }
    if (st.T === null && M && M.headline) { return pickLine(M.headline.short ? [M.headline.text, M.headline.short] : [M.headline.text]); }
    return [];
  }

  // ------------------------------------------------------------ the go-back sign, the note card, the notebook button

  var BTN_H = 15;

  function pal(i) { return D.palette[i]; }

  // a small pixel box: dark rim with the four corner pixels left off, a coloured edge, a fill
  function pbox(x, y, w, h, fill, edge) {
    g.fillStyle = pal(D.ink);
    g.fillRect(x + 1, y, w - 2, h); g.fillRect(x, y + 1, w, h - 2);
    g.fillStyle = pal(edge);
    g.fillRect(x + 2, y + 1, w - 4, h - 2); g.fillRect(x + 1, y + 2, w - 2, h - 4);
    g.fillStyle = pal(fill);
    g.fillRect(x + 2, y + 2, w - 4, h - 4);
  }

  function intersects(a, b, m) { return a[0] < b[0] + b[2] + m && a[0] + a[2] > b[0] - m && a[1] < b[1] + b[3] + m && a[1] + a[3] > b[1] - m; }

  // The time a "go back to here" means: the moment the ball is on (changes after it are what would be put back),
  // or the time the ball was let go at.
  function goBackTime() { var m = here(); return m ? m.t + 0.001 : shownT(); }

  function signShown() {
    return !!(M && L && st.T !== null && !st.drag && st.ballTo === null && !st.card && !st.undoing && !st.drawerOpen &&
              shownT() < nowT() - 60);
  }

  function drawSign() {
    st.boxes.sign = null;
    if (!signShown()) { return; }
    var label = "Go back to here", w = widthOf(label) + 10, h = 14, ty = L.say ? L.say[1] - 18 : L.yarn[2] - 8 - 5 - h;     // the upright room keeps the cat's line just above the thread: the sign goes over it
    var down = lying(), avoid = [];
    if (down.plant !== undefined) { avoid.push([L.mess[0], L.mess[1], 34, 12]); }
    if (down.books !== undefined) { avoid.push([L.books[0], L.books[1], 18, 9]); }
    var x = Math.max(2, Math.min(W - 2 - w, Math.round(st.ballX) - Math.floor(w / 2))), y = ty, i;
    for (var tries = 0; tries < 3; tries++) {                 // a tipped plant or books are never hidden by it: lift it over them
      var hit = false;
      for (i = 0; i < avoid.length; i++) { if (intersects([x, y, w, h], avoid[i], 2)) { hit = true; } }
      if (!hit || y < 16) { break; }
      y -= 14;
    }
    var hot = st.hover === "sign";
    if (!L.say) {                                              // the string from the ball up to the sign
      g.fillStyle = pal(8);
      g.fillRect(Math.round(st.ballX), y + h, 1, L.yarn[2] - 8 - (y + h));
    }
    pbox(x, y, w, h, hot ? 17 : 16, hot ? 14 : 10);
    write(label, x + 5, y + 4);
    st.boxes.sign = [x, y, w, h];
  }

  // A cloud moment has nothing to tap on the floor. When the ball is on one that can be put back, a button of its own stands
  // where the go-back sign stands (over it when both show): "Undo this" puts back that one line, the way the notebook's Undo does.
  function cloudAct() {
    var m = here();
    return m && m.kind === "cloud" && m.act && m.act.can && m.act.ids && m.act.ids.length ? m.act : null;
  }

  function undoShown() {
    return !!(M && L && cloudAct() && !st.drag && st.ballTo === null && !st.card && !st.undoing && !st.drawerOpen);
  }

  function drawUndoBtn() {
    st.boxes.undo = null;
    if (!undoShown()) { return; }
    var label = cloudAct().label || "Undo this", w = widthOf(label) + 10, h = 14;
    var y = L.say ? L.say[1] - 18 : L.yarn[2] - 8 - 5 - h;
    if (st.boxes.sign) { y = st.boxes.sign[1] - h - 2; }
    y = Math.max(3, y);
    var x = Math.max(2, Math.min(W - 2 - w, Math.round(st.ballX) - Math.floor(w / 2)));
    var hot = st.hover === "undo";
    pbox(x, y, w, h, hot ? 9 : 12, 10);
    write(label, x + 5, y + 4);
    st.boxes.undo = [x, y, w, h];
  }

  function drawNotebookBtn() {
    var label = "notebook", tw = widthOf(label), iw = 10, x1 = W - 3, x0 = x1 - iw - 4 - tw;
    if (st.card) { st.boxes.nb = null; return; }
    g.drawImage(spr.notebook.day, x1 - iw, 3);
    var hot = st.hover === "nb";
    if (hot) { g.fillStyle = pal(14); g.fillRect(x1 - iw, 12, iw, 1); }
    write(label, x0, 5);
    st.boxes.nb = [x0 - 2, 1, x1 - x0 + 4, 13];
  }

  // 1 px checker over the room: it dims without making a colour the palette does not have
  var dither = null;
  function drawDim() {
    if (!dither) {
      var c = document.createElement("canvas"), x = c.getContext("2d");
      c.width = 2; c.height = 2; x.fillStyle = pal(D.ink); x.fillRect(0, 0, 1, 1); x.fillRect(1, 1, 1, 1);
      dither = g.createPattern(c, "repeat");
    }
    g.fillStyle = dither; g.fillRect(0, 0, W, H);
  }

  function drawCard() {
    st.boxes.btns = [];
    var c = st.card;
    if (!c) { return; }
    drawDim();
    var cw = Math.min(W - 14, 196), inner = cw - 16, rows = [], i, h, x, y, bx, bw, tot;
    c.rows.forEach(function (s) { wrap(s, inner).forEach(function (r) { rows.push(r); }); });
    var btns = c.btns || [];
    h = 12 + rows.length * 10 + (btns.length ? 6 + BTN_H : 0) + 6;
    x = Math.floor((W - cw) / 2); y = Math.max(8, Math.floor((L.yarn[2] - 10 - h) / 2) + 2);
    pbox(x, y, cw, h, 3, 9);
    g.fillStyle = pal(14); g.fillRect(x + Math.floor(cw / 2) - 7, y - 2, 14, 5);           // a bit of tape
    g.fillStyle = pal(15); g.fillRect(x + Math.floor(cw / 2) - 7, y - 2, 14, 1);
    rows.forEach(function (r, k) { write(r, x + 8, y + 9 + k * 10); });
    if (btns.length) {
      tot = btns.reduce(function (a, b) { return a + widthOf(b.label) + 10; }, 0) + (btns.length - 1) * 5;
      bx = x + Math.floor((cw - tot) / 2);
      btns.forEach(function (b) {
        bw = widthOf(b.label) + 10;
        var hot = st.hover === "btn:" + b.id;
        pbox(bx, y + h - 6 - BTN_H, bw, BTN_H, b.main ? (hot ? 9 : 12) : (hot ? 6 : 5), b.main ? 10 : 7);
        write(b.label, bx + 5, y + h - 6 - BTN_H + 4);
        st.boxes.btns.push({ id: b.id, box: [bx, y + h - 6 - BTN_H, bw, BTN_H] });
        bx += bw + 5;
      });
    }
    var text = c.rows.join(" ") + (btns.length ? " Buttons: " + btns.map(function (b) { return b.label; }).join(", ") + "." : "");
    if (said.textContent !== text) { said.textContent = text; }
  }

  function closeCard() {
    st.card = null; st.boxes.btns = [];
    if (st.T !== null) { rollTo("now"); }
  }

  function openAsk() {
    if (!signShown() && !(st.T !== null && shownT() < nowT() - 60)) { return; }
    var t = goBackTime();
    st.card = { kind: "looking", t: t, rows: ["Looking at what changed since then..."], btns: [] };
    fetch("api/preview", { method: "POST", headers: { "Content-Type": "application/json", "X-SK-Window": "1" },
                           body: JSON.stringify({ t: t }) })
      .then(function (r) { return r.json(); })
      .then(function (r) {
        if (!st.card || st.card.kind !== "looking") { return; }
        var pv = r && r.preview;
        if (!r || r.ok === false || !pv) {
          st.card = { kind: "done", t: t, rows: [sayOf(r && r.sentence) || "I could not look. Nothing was changed."], btns: [{ id: "ok", label: "OK", main: true }] };
        } else if (!pv.count) {
          st.card = { kind: "done", t: t, rows: ["Nothing was recorded after this, so there is nothing to put back."], btns: [{ id: "ok", label: "OK", main: true }] };
        } else {
          var rows = ["Go back to " + pv.at + "?", sayOf(pv.sentences[0])];
          pv.sentences.slice(1).forEach(function (x) { if (sayOf(x).indexOf("system's own files") >= 0 || (x && x.tone === "alarm")) { rows.push(sayOf(x)); } });
          rows.push("I keep a bookmark first, so you can take it back.");
          st.card = { kind: "ask", t: t, rows: rows,
                      btns: [{ id: "go", label: "Go back", main: true }, { id: "no", label: "Not now" }] };
        }
      })
      .catch(function () { st.card = { kind: "done", t: t, rows: ["I could not reach ScriptKitty."], btns: [{ id: "ok", label: "OK", main: true }] }; });
  }

  function sayOf(x) { return typeof x === "string" ? x : (x && typeof x.text === "string" ? x.text : ""); }

  // the answer of api/back as card words
  function resultCard(rep, took) {
    var rows = [], btns = [], head = rep && rep.head ? sayOf(rep.head) : "That did not work.";
    if (rep && rep.outcome === "refused") { rows.push(head); }
    else if (rep && rep.outcome === "nothing") { rows.push(head); }
    else {
      rows.push(took ? "Took it back. " + head : head);
      if (rep && rep.outcome === "partly") { rows.push("Not everything came back."); }
      // row 13: where this go-back did not do just what its preview said, said here in the engine's words
      if (rep && Array.isArray(rep.differs)) { rep.differs.slice(0, 5).forEach(function (x) { rows.push(sayOf(x)); }); }
      if (rep && saidMore(rep)) { rows.push("There is more I can't show here. The notebook has it."); }
    }
    if (!took && rep && rep.before && rep.before.request && rep.before.request.mark && rep.outcome !== "refused" && rep.outcome !== "nothing") {
      btns.push({ id: "take", label: "Take it back", main: true, mark: rep.before.request.mark });
    }
    if (rep && (saidMore(rep) || rep.outcome === "partly")) { btns.push({ id: "nb", label: "Open the notebook" }); }
    btns.push({ id: "ok", label: "OK", main: btns.length === 0 });
    return { kind: "done", rows: rows, btns: btns };
  }

  function runBack(body, took) {
    st.card = { kind: "working", rows: [took ? "Taking it back..." : "Going back..."], btns: [] };
    fetch("api/back", { method: "POST", headers: { "Content-Type": "application/json", "X-SK-Window": "1" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json(); })
      .then(function (rep) { st.card = resultCard(rep, took); poll(); })
      .catch(function () { st.card = { kind: "done", rows: ["I could not reach ScriptKitty."], btns: [{ id: "ok", label: "OK", main: true }] }; });
  }

  function press(id) {
    var c = st.card, b = null;
    if (!c) { return; }
    (c.btns || []).forEach(function (x) { if (x.id === id) { b = x; } });
    if (!b) { return; }
    if (id === "go") { runBack({ t: c.t }, false); }
    else if (id === "take") { runBack({ mark: b.mark }, true); }
    else if (id === "nb") { location.href = "notes.html"; }
    else { closeCard(); }
  }

  function hoverAt(p) {
    var i, b;
    if (st.card) {
      for (i = 0; i < st.boxes.btns.length; i++) { b = st.boxes.btns[i]; if (inBox(p, b.box[0], b.box[1], b.box[2], b.box[3], 1)) { return "btn:" + b.id; } }
      return null;
    }
    if (st.boxes.undo && inBox(p, st.boxes.undo[0], st.boxes.undo[1], st.boxes.undo[2], st.boxes.undo[3], 1)) { return "undo"; }
    if (st.boxes.sign && inBox(p, st.boxes.sign[0], st.boxes.sign[1], st.boxes.sign[2], st.boxes.sign[3], 1)) { return "sign"; }
    if (st.boxes.nb && inBox(p, st.boxes.nb[0], st.boxes.nb[1], st.boxes.nb[2], st.boxes.nb[3], 0)) { return "nb"; }
    if (L.laptop && inBox(p, L.laptop[0], L.laptop[1], L.laptop[2], L.laptop[3], 1)) { return "laptop"; }
    return null;
  }

  // ------------------------------------------------------------ drawing

  function hourOf(t) { return new Date(t * 1000).getHours(); }

  function drawThread() {
    // The wool is the day: each stretch is dyed with the light of its hour, the colours the window shows.
    var y = L.yarn, x, dye, off, pat = D.thread;
    for (x = y[0]; x <= y[1]; x++) {
      dye = D.dye[hourOf(tOf(x))];
      off = pat[x % pat.length];
      g.fillStyle = D.palette[dye[0]];
      g.fillRect(x, y[2] + off, 1, 1);
      g.fillStyle = D.palette[x % 3 === 0 ? dye[1] : dye[0]];           // a second strand, flecked: it is wool, not a wire
      g.fillRect(x, y[2] + off + 1, 1, 1);
    }
    g.fillStyle = D.palette[D.dye[hourOf(tOf(y[0]))][0]];
    g.fillRect(y[0] - 1, y[2] - 1, 1, 1); g.fillRect(y[0] - 2, y[2] + 2, 1, 1);     // the frayed end
  }

  function drawThings(light) {
    var down = lying(), mlight = light === "night" ? "night" : "day";
    THINGS.forEach(function (thing) {
      var home = thing === "plant" ? L.plant : L.books_home, floor = thing === "plant" ? L.mess : L.books;
      var homeSpr = spr[thing][light], messSpr = spr[thing === "plant" ? "mess" : "booksmess"][mlight];
      var hop = st.hop[thing], k;
      if (hop) {
        k = (st.n - hop) / 10;
        if (k < 1) {                                                    // on its way back up to the shelf
          g.drawImage(homeSpr, Math.round(floor[0] + (home[0] - floor[0]) * k),
                      Math.round(floor[1] - 8 + (home[1] - floor[1] + 8) * k - Math.sin(k * Math.PI) * 14));
          return;
        }
        delete st.hop[thing];
      }
      if (down[thing] !== undefined) { g.drawImage(messSpr, floor[0], floor[1]); }
      else { g.drawImage(homeSpr, home[0], home[1]); }
    });
  }

  function draw() {
    if (!D || !L) { return; }
    var t = shownT(), hour = hourOf(t), light = D.lights[hour];
    var bg = bgs[hour], y = L.yarn[2];
    g.fillStyle = D.palette[D.ink]; g.fillRect(0, 0, W, H);
    if (bg && bg.complete && bg.naturalWidth) { g.drawImage(bg, 0, 0); }
    drawThings(light);
    drawDrawer(light);
    drawCat(light);
    drawThread();
    var kl = light === "night" ? "night" : "day";
    var knots = knotXs();
    moments().forEach(function (m, mi) {
      var kx = knots[mi];
      if (xOf(m.t) < L.yarn[0]) { return; }
      if (m.size === "big") { g.drawImage(spr.bigknot[kl], kx - 4, y - 5); } else { g.drawImage(spr.knot[kl], kx - 2, y - 3); }
      if (m.kind === "cloud") {         // a cloud change: a small cloud of the milk colour under its knot
        g.fillStyle = D.palette[D.milk]; g.fillRect(kx - 3, y + 6, 7, 2); g.fillRect(kx - 1, y + 4, 3, 2);
      }
    });
    g.drawImage(spr.ball[kl], Math.round(st.ballX) - 4, y - 8);
    // The line. In the upright room it has its own place on the bare floor under the rug; in the wide
    // room it floats over the cat's head, as in an old adventure game. No box, its own dark edge.
    var ls = lines(), cat = st.cat, head = cat.base - (onChair(cat.pose) ? 16 : 26);
    var top = Math.max(3, head - 2 - 10 * ls.length), mid = cat.x + 12;
    if (L.say) { mid = L.say[0]; top = L.say[1] + (ls.length === 1 ? 5 : 0); }
    else if (st.drawerOpen && L.drawer) { top = Math.max(3, L.drawer[1] - 12 - 10 * ls.length); mid = L.drawer[0] + 9; }
    drawSign();
    drawUndoBtn();
    // The Sign and the Undo button are placed first; the line then keeps clear of them (n26: "Undo this" sat on the end of a cloud
    // line). It goes up over the room's wall, or, with no room above, under the buttons. The words are never cut for it.
    var lw = 0; ls.forEach(function (s) { lw = Math.max(lw, widthOf(s)); });
    var lh = 10 * ls.length, lx = Math.max(3, Math.min(W - 3 - lw, mid - Math.floor(lw / 2)));
    var line0 = [lx, top, lw, lh];
    for (var tries = 0; tries < 3; tries++) {
      var hit = null;
      [st.boxes.undo, st.boxes.sign].forEach(function (bx) { if (bx && intersects([lx, top, lw, lh], bx, 2) && (!hit || bx[1] < hit[1])) { hit = bx; } });
      if (!hit) { break; }
      if (hit[1] - 3 - lh >= 3) { top = hit[1] - 3 - lh; }
      else { var low = Math.max(hit[1] + hit[3], (st.boxes.sign || hit)[1] + (st.boxes.sign || hit)[3]); top = Math.min(H - lh - 2, low + 3); }
    }
    ls.forEach(function (s, i) {
      var w = widthOf(s), x = Math.max(3, Math.min(W - 3 - w, mid - Math.floor(w / 2)));
      write(s, x, top + i * 10);
    });
    st.boxes.line = [lx, top, lw, lh]; st.boxes.line0 = line0;
    var text = ls.join(" ");
    if (!st.card && said.textContent !== text) { said.textContent = text; }
    drawNotebookBtn();
    drawCard();
    marks();
  }

  // Where the sign, the notebook button and the card's buttons are, in room pixels, written on the canvas element
  // (data-*) so a check can aim a real mouse click at them. Nothing reads them in the page.
  function marks() {
    var b = st.boxes, v = [["data-sign", b.sign ? b.sign.join(",") : ""], ["data-notebook", b.nb ? b.nb.join(",") : ""],
      ["data-buttons", b.btns.map(function (x) { return x.id + ":" + x.box.join(","); }).join(" ")], ["data-room", W + "," + H],
      ["data-undo", b.undo ? b.undo.join(",") : ""], ["data-line", b.line ? b.line.join(",") : ""], ["data-line0", b.line0 ? b.line0.join(",") : ""], ["data-knots", L ? knotXs().join(",") : ""]];
    v.forEach(function (kv) { if (cv.getAttribute(kv[0]) !== kv[1]) { cv.setAttribute(kv[0], kv[1]); } });
  }

  // ------------------------------------------------------------ the drawer (it opens; nothing inside works yet)

  function drawDrawer(light) {
    if (!L.drawer || !spr.drawer1) { return; }
    var d = L.drawer;
    if (st.drawerOpen && st.drawer < 4) { st.drawer++; }
    if (!st.drawerOpen && st.drawer > 0) { st.drawer--; }
    if (st.drawer > 0) { g.drawImage(spr["drawer" + st.drawer][light], d[0], d[1]); }
  }

  // ------------------------------------------------------------ one step

  function step() {
    st.n++;
    var y = L.yarn;
    if (st.ballTo !== null) {
      var dx = st.ballTo - st.ballX;
      if (Math.abs(dx) <= 3) {
        st.ballX = st.ballTo; st.ballTo = null;
        if (st.snapTo === "now") { st.T = null; st.snapped = null; }
        else if (st.snapTo !== null && moments()[st.snapTo]) { st.snapped = st.snapTo; st.T = moments()[st.snapTo].t; }
        st.snapTo = null;
      } else {
        st.ballX += dx > 0 ? 3 : -3;
        st.T = tOf(st.ballX);
      }
    } else if (!st.drag) {
      if (st.T === null) { st.ballX = y[1]; }
      else {
        if (here()) { st.T = here().t; }
        st.ballX = here() ? knotXs()[st.snapped] : xOf(st.T);
        if (xOf(st.T) < y[0]) { st.T = null; st.snapped = null; }      // that time has left the thread
      }
    }
    stepCat();
    draw();
  }

  // ------------------------------------------------------------ hands

  function at(ev) {
    var r = cv.getBoundingClientRect();
    return { x: (ev.clientX - r.left) / scale, y: (ev.clientY - r.top) / scale };
  }

  function onThread(p) { var y = L.yarn; return Math.abs(p.y - (y[2] - 2)) <= 10 && p.x >= y[0] - 8 && p.x <= y[1] + 8; }

  function inBox(p, x, y, w, h, m) { return p.x >= x - m && p.x <= x + w + m && p.y >= y - m && p.y <= y + h + m; }

  function rollTo(index) {
    var y = L.yarn;
    st.snapped = null; st.reply = null;
    if (index === "now") { st.ballTo = y[1]; st.snapTo = "now"; }
    else { st.ballTo = knotXs()[index]; st.snapTo = index; }
    if (st.T === null) { st.T = nowT(); }
  }

  function release(x) {
    var y = L.yarn, best = null, bd = 8, kx = knotXs();
    moments().forEach(function (m, i) { var d = Math.abs(kx[i] - x); if (d < bd) { bd = d; best = i; } });
    if (best !== null) { rollTo(best); }
    else if (x >= y[1] - 5) { rollTo("now"); }
    else { st.T = tOf(x); st.snapped = null; }
  }

  // A tap on a thing never does nothing. The thing stands for a MOMENT (its `ids`); a tap puts back that moment's own
  // lines, all of them. If the moment the thing stands for is not found (it is gone, or the id is in no moment), the tap
  // acts on the newest moment that is still down. Shown at "now" the thing on the floor is that newest moment, so the
  // tap undoes it at once; looking at another time, the first tap rolls there and shows what it is.
  function tapThing(thing) {
    var id = lying()[thing], m = here(), ms = moments(), found = null, i;
    if (id === undefined || st.undoing) { return; }
    for (i = 0; i < ms.length; i++) { if (ms[i].open.length && ms[i].ids.indexOf(id) >= 0) { found = i; } }
    if (found === null) { for (i = 0; i < ms.length; i++) { if (ms[i].open.length) { found = i; } } }   // the newest still down
    if (found === null) { return; }
    var o = ms[found].open[0];
    if (m === ms[found]) { if (!st.cat.walking) { undo(o.ids || [o.id], thing, o.line.many); } return; }
    if (m === null && st.T === null) {
      var newest = null;
      for (i = 0; i < ms.length; i++) { if (ms[i].open.length) { newest = i; } }
      if (found === newest) { if (!st.cat.walking) { undo(o.ids || [o.id], thing, o.line.many); } return; }
    }
    rollTo(found);                                                     // first show what it is
  }

  // The notebook line's own Undo, from the room: the same ids, the same request (api/undo, one id at a time).
  function undoCloud() {
    var a = cloudAct();
    if (a && !st.undoing) { undo(a.ids.slice(), null, false); }
  }

  // Is there anything in the answer that the room has no way to show? Then the cat says so.
  function saidMore(rep) {
    return !!(rep.say || rep.sudo || (rep.left_alone || []).length || (rep.left_out || []).length ||
              (rep.also_said || []).length || (rep.still_open || []).length || (rep.steps || []).length);
  }

  function isUndone(id) {
    var c = M ? M.changes : [];
    for (var i = 0; i < c.length; i++) { if (c[i].id === id) { return !!c[i].undone; } }
    return false;
  }

  // One tap puts back every line of the moment the thing stands for: one request each, one at a time (the engine
  // answers one undo at a time), and a line the engine already counts as put back by the one before it (Windows can
  // write one change as two lines) is not asked again. The words follow the worst answer.
  function undo(ids, thing, many) {
    var list = ids.slice(), reps = [], waits = 0;
    st.undoing = true;
    function finish() {
      var rep = reps[0] || {}, i, anyMore = false, wanted = false;
      reps.forEach(function (r) {
        if (r.outcome === "refused" || r.outcome === "partly") { if (rep.outcome !== "refused") { rep = r; } }
        if (saidMore(r)) { anyMore = true; }
      });
      // The words follow what the engine's own list says after the tap, not the look of the answer.
      // The engine said it put things back but its list has not caught up yet: look again a few times before
      // the cat speaks. "Nothing came back" is never said over an answer that says it did.
      (function look(tries) { poll(function () {
        var back = true, more = anyMore ? "There is more I can't show yet." : "", text;
        for (i = 0; i < ids.length; i++) { if (!isUndone(ids[i])) { back = false; } }
        for (i = 0; i < reps.length; i++) { if (reps[i].outcome === "all_back" || reps[i].outcome === "back_with_notes") { wanted = true; } }
        if (!back && tries < 4 && wanted && rep.outcome !== "refused" && rep.outcome !== "partly") {
          setTimeout(function () { look(tries + 1); }, 700);
          return;
        }
        st.undoing = false;
        if (rep.outcome === "partly") { text = "Only part of it came back."; }
        else if (rep.outcome === "refused") { text = rep.head && rep.head.text ? rep.head.text : "That did not work."; more = ""; }
        else if (!back) { text = "Nothing came back."; }
        else { text = thing === null ? "It is undone." : (many ? "They are back." : "It is back."); }
        if (thing !== null && back && lying()[thing] === undefined) { st.hop[thing] = st.n; }
        // "back" is never said over something still on the floor, unless there is more to tell
        if (!back || more || rep.outcome === "partly" || !anyLying() || thing === null) { say([[text, more], [text], ["That did not work."]], 8000); }
      }); }(0));
    }
    function next() {
      var id = list.shift();
      if (id === undefined) { finish(); return; }
      if (reps.length && isUndone(id)) { next(); return; }
      if (reps.length && waits < 2 && !isUndone(id)) {       // the list may not have caught up with the one before
        waits++; setTimeout(function () { list.unshift(id); poll(next); }, 500); return;
      }
      waits = 0;
      fetch("api/undo", { method: "POST", headers: { "Content-Type": "application/json", "X-SK-Window": "1" },
                          body: JSON.stringify({ id: id }) })
        .then(function (r) { return r.json(); })
        .then(function (rep) {
          reps.push(rep);
          if (!list.length || rep.outcome === "refused") { finish(); return; }
          poll(function () { next(); });                      // the list says which of the rest the engine counts as back
        })
        .catch(function () { st.undoing = false; say([["I could not reach ScriptKitty."]], 8000); });
    }
    next();
  }

  function say(list, ms) { st.reply = list; st.replyUntil = performance.now() + ms; }

  cv.addEventListener("pointerdown", function (ev) {
    if (!L) { return; }
    var p = at(ev);
    st.downAt = p;
    if (st.card) { ev.preventDefault(); return; }
    if (onThread(p) && hoverAt(p) !== "sign" && hoverAt(p) !== "undo") {
      st.drag = true; st.ballTo = null; st.snapTo = null; st.snapped = null; st.reply = null;
      cv.setPointerCapture(ev.pointerId);
      st.ballX = Math.max(L.yarn[0], Math.min(L.yarn[1], Math.round(p.x)));
      st.T = tOf(st.ballX);
    }
    ev.preventDefault();
  });
  cv.addEventListener("pointermove", function (ev) {
    var p = at(ev);
    if (L) { st.hover = hoverAt(p); cv.style.cursor = st.hover ? "pointer" : "default"; }
    if (!st.drag) { return; }
    st.ballX = Math.max(L.yarn[0], Math.min(L.yarn[1], Math.round(p.x)));
    st.T = tOf(st.ballX);
  });
  cv.addEventListener("pointerup", function (ev) {
    var p = at(ev), down = lying(), hit;
    if (st.drag) { st.drag = false; release(st.ballX); return; }
    if (!st.downAt || Math.abs(p.x - st.downAt.x) + Math.abs(p.y - st.downAt.y) > 6) { return; }
    hit = hoverAt(p);
    if (st.card) { if (hit && hit.indexOf("btn:") === 0) { press(hit.slice(4)); } return; }
    if (hit === "undo") { undoCloud(); return; }
    if (hit === "sign") { openAsk(); return; }
    if (hit === "nb") { location.href = "notes.html"; return; }
    if (down.plant !== undefined && inBox(p, L.mess[0], L.mess[1], 34, 12, 4)) { tapThing("plant"); return; }
    if (down.books !== undefined && inBox(p, L.books[0], L.books[1], 18, 9, 5)) { tapThing("books"); return; }
    if (L.laptop && inBox(p, L.laptop[0], L.laptop[1], L.laptop[2], L.laptop[3], 1)) { location.href = "notes.html"; return; }
    if (L.drawer && inBox(p, L.drawer[0], L.drawer[1], L.drawer[2], L.drawer[3], 2)) { st.drawerOpen = !st.drawerOpen; return; }
    if (st.drawerOpen) { st.drawerOpen = false; }
  });
  cv.addEventListener("pointercancel", function () { st.drag = false; });
  window.addEventListener("keydown", function (ev) {
    if (st.card) {                                  // a note card is open: Enter does its main button, Escape the other
      var main = null, other = null;
      (st.card.btns || []).forEach(function (b) { if (b.main) { main = b.id; } else if (!other) { other = b.id; } });
      if (ev.key === "Enter" && main) { press(main); }
      else if (ev.key === "Escape") { if (other) { press(other); } else if (main) { press(main); } }
      else { return; }
      ev.preventDefault(); return;
    }
    if (ev.key === "n" || ev.key === "?") { location.href = "notes.html"; return; }
    if (ev.key === "g" && signShown()) { openAsk(); ev.preventDefault(); return; }
    var ms = moments(), t = shownT(), i, to = null, down = lying();
    if (ev.key === "ArrowLeft") { for (i = 0; i < ms.length; i++) { if (ms[i].t < t - 1) { to = i; } } if (to !== null) { rollTo(to); } }
    else if (ev.key === "ArrowRight") {
      for (i = ms.length - 1; i >= 0; i--) { if (ms[i].t > t + 1) { to = i; } }
      rollTo(to === null ? "now" : to);
    }
    else if (ev.key === "End" || ev.key === "Escape") { rollTo("now"); }
    else if (ev.key === "Enter" || ev.key === " ") {
      if (cloudAct()) { undoCloud(); }
      else if (down.plant === undefined && down.books === undefined) { if (signShown()) { openAsk(); } }
      else { tapThing(down.plant !== undefined ? "plant" : "books"); }
    }
    else { return; }
    ev.preventDefault();
  });
  window.addEventListener("resize", function () { if (D) { fit(); } });

  // ------------------------------------------------------------ asking

  function poll(then) {
    getJSON("api/room", function (m) {
      if (m && m.ok) { M = m; fetchedAt = performance.now(); }
      if (then) { then(); }
    }, function () {
      if (M) { M.headline = { text: "I can't reach ScriptKitty." }; }
      if (then) { then(); }
    });
  }

  getJSON("room/room.json", function (d) {
    D = d;
    build();
    poll(function () {
      fit();
      st.ballX = L.yarn[1];
      place(st.cat, goal());
      setInterval(step, TICK);
      setInterval(function () { poll(); }, 2000);
    });
  });
}());
