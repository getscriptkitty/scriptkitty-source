// rm -rf Simulator. You are the agent: 60 seconds to smash a project folder. Then the human types one command.
// One page, no network, no storage, no tracking. Sprites are drawn here in the cat's pixel style; sounds are made here
// with WebAudio. Everything you smash is remembered so that it can fly back.
(function () {
  "use strict";
  var GAME_S = 60;
  var C = { term: "#150B26", term2: "#1F1136", tt: "#EDE4F7", dim: "#8C7FA8", pink: "#FF4FD8", ok: "#3FD6C8",
            accent: "#8A2A78", folder: "#F2B544", folderDk: "#B07A1E", git: "#F05133", gitDk: "#9E2C17", ink: "#0A0614",
            js: "#F7DF4E", md: "#8C7FA8", img: "#FF8AE6", env: "#FF5468", sql: "#3FD6C8" };
  var PIXEL = '"Silkscreen", ui-monospace, monospace';
  var MONO = '"Plex Mono", ui-monospace, Menlo, Consolas, monospace';

  var cv = document.getElementById("game");
  var g = cv.getContext("2d");
  var elDeleted = document.getElementById("deleted");
  var elClock = document.getElementById("clock");
  var elIntro = document.getElementById("intro");
  var elCard = document.getElementById("card");
  var elSound = document.getElementById("sound");
  var elCopied = document.getElementById("copied");

  function img(src) { var i = new Image(); i.src = src; return i; }
  var CAT = { up: img("../img/cat-up.png"), sit: img("../img/cat.png"), asleep: img("../img/cat-asleep.png") };

  var W = 0, H = 0, DPR = 1, TILE = 72, TOP = 64;
  var state, objs, parts, pops, smashes, shake, flash, deleted, shown, combo, lastHit, t0, now, wave, typed, rewindT,
      backT, catMood, mrrpT;

  // ---------------------------------------------------------------- the folder
  var SHOP = [
    ["folder", "app/", 420], ["folder", "db/", 180], ["git", ".git/", 960], ["folder", "uploads/", 2400],
    ["folder", "node_modules/", 8700], ["table", "orders", 3120], ["table", "users", 1480], ["file", "README.md", 1, "md"],
    ["file", "package.json", 1, "js"], ["file", "server.js", 1, "js"], ["file", ".env", 1, "env"], ["img", "logo.png", 1],
    ["file", "Dockerfile", 1, "md"], ["folder", "tests/", 96], ["file", "deploy.sh", 1, "env"], ["table", "payments", 870],
    ["file", "index.js", 1, "js"], ["folder", "logs/", 640], ["file", "schema.sql", 1, "sql"], ["img", "banner.png", 1],
    ["folder", "src/", 310], ["file", "notes.txt", 1, "md"], ["table", "products", 540], ["file", "LICENSE", 1, "md"]];
  var DEEPER = ["components/", "routes/", "models/", "public/", "scripts/", "backups/", "cache/", "vendor/", "assets/",
                "migrations/", "fixtures/", "config/"];
  var DEEP_FILES = [["file", "app.js", "js"], ["file", "auth.js", "js"], ["file", "cart.js", "js"], ["img", "hero.png"],
                    ["file", "dump.sql", "sql"], ["file", "keys.env", "env"], ["file", "TODO.md", "md"], ["img", "cat.gif"]];

  function rnd(a, b) { return a + Math.random() * (b - a); }
  function fmt(n) { return Math.round(n).toLocaleString("en-US"); }

  // the biggest tile that still shows n things in the space between the HUD and the terminal box
  function fit(n) {
    var aw = W - 16, ah = H - TOP - 110;
    for (var t = 160; t > 56; t--) if (Math.floor(aw / t) * Math.floor(ah / (t + 6)) >= n) return t;
    return 56;
  }

  function layout(list, wv) {
    var cols = Math.max(3, Math.floor((W - 16) / TILE));
    var rows = Math.max(2, Math.floor((H - TOP - 110) / (TILE + 6)));
    var n = Math.min(cols * rows, list.length), used = Math.ceil(n / cols);
    var gx = (W - cols * TILE) / 2, gy = TOP + Math.max(0, (H - TOP - 110 - used * (TILE + 6)) / 2), out = [];
    for (var i = 0; i < n; i++) {
      var c = i % cols, r = Math.floor(i / cols);
      var it = list[i];
      out.push({ kind: it[0], name: it[1], count: it[2], tint: it[3], x: gx + c * TILE, y: gy + r * (TILE + 6),
                 alive: true, back: 1, wob: 0, wave: wv });
    }
    return out;
  }

  function waveList(k) {
    if (k === 0) {
      var base = SHOP.slice(), extra = 0;
      while (base.length < 60) { var f = DEEP_FILES[extra % DEEP_FILES.length]; base.push([f[0], f[1].replace(".", (++extra) + "."), 1, f[2]]); }
      return base;
    }
    var out = [], i;
    for (i = 0; i < 60; i++) {
      if (i % 3 === 0) { var d = DEEPER[(i / 3 + k) % DEEPER.length]; out.push(["folder", d, Math.round(rnd(60, 900) * (1 + k * 0.5))]); }
      else if (i % 11 === 5) out.push(["table", ["orders", "users", "sessions", "invoices"][(i + k) % 4] + "_" + k, Math.round(rnd(300, 4000))]);
      else { var q = DEEP_FILES[(i + k) % DEEP_FILES.length]; out.push([q[0], q[1].replace(".", k + "" + i + "."), 1, q[2]]); }
    }
    return out;
  }

  // ---------------------------------------------------------------- sprites (a 16 x 16 pixel grid per tile)
  function px(x, y, p, cx, cy, w, h, col) { g.fillStyle = col; g.fillRect(Math.round(x + cx * p), Math.round(y + cy * p), Math.ceil(w * p), Math.ceil(h * p)); }

  function drawSprite(o, x, y, p) {
    var k = o.kind;
    if (k === "folder") {
      px(x, y, p, 2, 3, 5, 2, C.folderDk); px(x, y, p, 1, 4, 14, 10, C.folderDk);
      px(x, y, p, 2, 5, 12, 8, C.folder); px(x, y, p, 2, 5, 12, 1, "#FFD98A");
    } else if (k === "git") {
      px(x, y, p, 2, 2, 12, 12, C.gitDk); px(x, y, p, 3, 3, 10, 10, C.git);
      px(x, y, p, 5, 5, 2, 2, C.tt); px(x, y, p, 9, 5, 2, 2, C.tt); px(x, y, p, 7, 9, 2, 2, C.tt);
      px(x, y, p, 6, 7, 1, 2, C.tt); px(x, y, p, 9, 7, 1, 2, C.tt); px(x, y, p, 7, 8, 2, 1, C.tt);
    } else if (k === "table") {
      px(x, y, p, 3, 2, 10, 12, "#1E8C82"); px(x, y, p, 2, 3, 12, 10, "#1E8C82");
      px(x, y, p, 3, 3, 10, 2, C.ok); px(x, y, p, 3, 7, 10, 1, C.ok); px(x, y, p, 3, 10, 10, 1, C.ok);
      px(x, y, p, 4, 5, 8, 1, "#9AF2EA");
    } else {
      var tint = C[o.tint] || C.md;
      px(x, y, p, 3, 1, 8, 14, C.ink); px(x, y, p, 3, 1, 10, 1, C.ink); px(x, y, p, 3, 1, 11, 14, C.ink);
      px(x, y, p, 4, 2, 6, 12, C.tt); px(x, y, p, 10, 5, 3, 9, C.tt); px(x, y, p, 10, 2, 1, 3, "#C9BCE0"); px(x, y, p, 11, 4, 2, 1, "#C9BCE0");
      if (k === "img") { px(x, y, p, 5, 9, 2, 4, C.ok); px(x, y, p, 7, 8, 3, 5, C.img); px(x, y, p, 10, 10, 2, 3, C.ok); px(x, y, p, 6, 5, 2, 2, C.js); }
      else { px(x, y, p, 5, 5, 5, 1, tint); px(x, y, p, 5, 7, 7, 1, tint); px(x, y, p, 5, 9, 4, 1, tint); px(x, y, p, 5, 11, 6, 1, tint); }
    }
  }

  function colorsOf(o) {
    if (o.kind === "folder") return [C.folder, C.folderDk, "#FFD98A"];
    if (o.kind === "git") return [C.git, C.gitDk, C.tt];
    if (o.kind === "table") return [C.ok, "#1E8C82", "#9AF2EA"];
    return [C.tt, C[o.tint] || C.md, C.ink];
  }

  // ---------------------------------------------------------------- sound (made here; nothing is loaded)
  var A = null, noise = null, soundOn = true, master = null;
  function audio() {
    if (!soundOn) return null;
    if (!A) {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      A = new AC();
      master = A.createGain(); master.gain.value = 0.7; master.connect(A.destination);
      noise = A.createBuffer(1, A.sampleRate, A.sampleRate);
      var d = noise.getChannelData(0);
      for (var i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    }
    if (A.state === "suspended") A.resume();
    return A;
  }
  function env(gain, t, dur, peak, reverse) {
    if (reverse) { gain.gain.setValueAtTime(0.0001, t); gain.gain.exponentialRampToValueAtTime(peak, t + dur * 0.95); gain.gain.linearRampToValueAtTime(0, t + dur); }
    else { gain.gain.setValueAtTime(0.0001, t); gain.gain.exponentialRampToValueAtTime(peak, t + 0.004); gain.gain.exponentialRampToValueAtTime(0.0001, t + dur); }
  }
  // a crunch: filtered noise, glass pings over it, a thump under a heavy one; reverse plays the same backwards
  function crunch(pitch, heavy, at, reverse) {
    var a = audio(); if (!a) return;
    var t = at || a.currentTime, dur = heavy ? 0.42 : 0.16;
    var s = a.createBufferSource(); s.buffer = noise; s.playbackRate.value = 0.8 + Math.random() * 0.4;
    var f = a.createBiquadFilter(); f.type = "bandpass"; f.Q.value = 0.9; f.frequency.value = Math.min(6000, 700 * pitch);
    var gn = a.createGain(); env(gn, t, dur, heavy ? 0.9 : 0.55, reverse);
    s.connect(f); f.connect(gn); gn.connect(master); s.start(t, Math.random() * 0.5, dur + 0.05);
    for (var i = 0; i < (heavy ? 2 : 3); i++) {
      var o = a.createOscillator(); o.type = "triangle"; o.frequency.value = rnd(1800, 4200) * Math.min(2, 0.7 + pitch * 0.25);
      var og = a.createGain(); var od = rnd(0.06, 0.18); env(og, t + (reverse ? 0 : i * 0.012), od, 0.08, reverse);
      o.connect(og); og.connect(master); o.start(t); o.stop(t + od + 0.05);
    }
    if (heavy) {
      var b = a.createOscillator(); b.type = "sine";
      if (reverse) { b.frequency.setValueAtTime(40, t); b.frequency.exponentialRampToValueAtTime(130, t + dur); }
      else { b.frequency.setValueAtTime(130, t); b.frequency.exponentialRampToValueAtTime(40, t + dur); }
      var bg = a.createGain(); env(bg, t, dur, 0.9, reverse); b.connect(bg); bg.connect(master); b.start(t); b.stop(t + dur + 0.05);
    }
  }
  function tick() {
    var a = audio(); if (!a) return;
    var o = a.createOscillator(), gn = a.createGain(), t = a.currentTime; o.type = "square"; o.frequency.value = 220;
    env(gn, t, 0.05, 0.12); o.connect(gn); gn.connect(master); o.start(t); o.stop(t + 0.07);
  }
  function keyClick() {
    var a = audio(); if (!a) return;
    var s = a.createBufferSource(), f = a.createBiquadFilter(), gn = a.createGain(), t = a.currentTime;
    s.buffer = noise; f.type = "highpass"; f.frequency.value = 3000; env(gn, t, 0.03, 0.25);
    s.connect(f); f.connect(gn); gn.connect(master); s.start(t, Math.random() * 0.5, 0.05);
  }
  function whoosh(dur) {
    var a = audio(); if (!a) return;
    var t = a.currentTime, s = a.createBufferSource(); s.buffer = noise; s.loop = true;
    var f = a.createBiquadFilter(); f.type = "bandpass"; f.Q.value = 3;
    f.frequency.setValueAtTime(200, t); f.frequency.exponentialRampToValueAtTime(3500, t + dur * 0.7); f.frequency.exponentialRampToValueAtTime(400, t + dur);
    var gn = a.createGain(); gn.gain.setValueAtTime(0.0001, t); gn.gain.exponentialRampToValueAtTime(0.5, t + 0.3); gn.gain.setValueAtTime(0.5, t + dur - 0.3);
    gn.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(f); f.connect(gn); gn.connect(master); s.start(t); s.stop(t + dur + 0.05);
    var o = a.createOscillator(); o.type = "sawtooth"; o.frequency.setValueAtTime(900, t); o.frequency.exponentialRampToValueAtTime(70, t + dur);
    var og = a.createGain(); og.gain.setValueAtTime(0.0001, t); og.gain.exponentialRampToValueAtTime(0.06, t + 0.2); og.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    var lp = a.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = 1200;
    o.connect(lp); lp.connect(og); og.connect(master); o.start(t); o.stop(t + dur + 0.05);
  }
  function mrrp() {
    var a = audio(); if (!a) return;
    var t = a.currentTime, o = a.createOscillator(), lfo = a.createOscillator(), lg = a.createGain(), gn = a.createGain(), lp = a.createBiquadFilter();
    o.type = "triangle"; o.frequency.setValueAtTime(380, t); o.frequency.linearRampToValueAtTime(610, t + 0.12); o.frequency.linearRampToValueAtTime(470, t + 0.36);
    lfo.frequency.value = 28; lg.gain.value = 22; lfo.connect(lg); lg.connect(o.frequency);
    lp.type = "lowpass"; lp.frequency.value = 1500;
    gn.gain.setValueAtTime(0.0001, t); gn.gain.exponentialRampToValueAtTime(0.45, t + 0.05); gn.gain.setValueAtTime(0.4, t + 0.22);
    gn.gain.exponentialRampToValueAtTime(0.0001, t + 0.42);
    o.connect(lp); lp.connect(gn); gn.connect(master); o.start(t); lfo.start(t); o.stop(t + 0.45); lfo.stop(t + 0.45);
  }

  // ---------------------------------------------------------------- game
  function reset() {
    state = "idle"; wave = 0; objs = layout(waveList(0), 0); parts = []; pops = []; smashes = []; shake = 0; flash = 0;
    deleted = 0; shown = 0; combo = 0; lastHit = -9; t0 = 0; typed = 0; rewindT = 0; backT = 0; catMood = "up"; mrrpT = 0;
    elIntro.classList.remove("gone"); elCard.hidden = true; elCopied.hidden = true;
    elDeleted.textContent = "Deleted 0"; elClock.textContent = "0:60";
  }

  function resize() {
    DPR = Math.min(3, window.devicePixelRatio || 1);
    W = window.innerWidth; H = window.innerHeight;
    cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR);
    g.setTransform(DPR, 0, 0, DPR, 0, 0); g.imageSmoothingEnabled = false;
    TOP = Math.max(56, Math.round(H * 0.06)) + 8;
    TILE = fit(60);
    if (objs) {          // each layer laid out again on its own, as it was
      var waves = {};
      objs.forEach(function (o) { (waves[o.wave] = waves[o.wave] || []).push(o); });
      Object.keys(waves).forEach(function (k) {
        var grp = waves[k], fresh = layout(grp.map(function (o) { return [o.kind, o.name, o.count, o.tint]; }), +k);
        grp.forEach(function (o, i) { if (fresh[i]) { o.x = fresh[i].x; o.y = fresh[i].y; } else o.alive = false; });
      });
    }
  }

  function hit(x, y) {
    for (var i = objs.length - 1; i >= 0; i--) {
      var o = objs[i];
      if (o.alive && x >= o.x + 2 && x <= o.x + TILE - 2 && y >= o.y && y <= o.y + TILE + 4) return o;
    }
    return null;
  }

  function burst(x, y, cols, n, power) {
    for (var i = 0; i < n; i++) {
      var a = Math.random() * Math.PI * 2, v = rnd(80, 420) * power;
      parts.push({ x: x, y: y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - rnd(60, 220) * power, s: Math.ceil(rnd(2, 6) * TILE / 72),
                   c: cols[i % cols.length], life: rnd(0.6, 1.3), age: 0 });
    }
  }

  function pop(x, y, text, col, big) { pops.push({ x: x, y: y, text: text, col: col, big: !!big, age: 0 }); }

  function smash(o, x, y) {
    var t = now;
    combo = (t - lastHit < 0.75) ? combo + 1 : 1; lastHit = t;
    o.alive = false; o.wob = 0;
    var cx = o.x + TILE / 2, cy = o.y + TILE / 2;
    var heavy = o.kind !== "file" && o.kind !== "img";
    var n = o.count + (o.kind === "folder" || o.kind === "git" ? Math.round(o.count * rnd(0, 0.15)) : 0);
    deleted += n;
    smashes.push({ o: o, x: cx, y: cy, n: n, heavy: heavy, pitch: 1 + Math.min(combo, 14) * 0.18 });
    burst(cx, cy, colorsOf(o), heavy ? 70 : 34, heavy ? 1.25 : 0.9);
    shake = Math.min(18, shake + (heavy ? 10 : 4) + combo * 0.4);
    flash = heavy ? 0.35 : 0.12;
    crunch(1 + Math.min(combo, 14) * 0.18, heavy);
    pop(cx, cy - 8, "+" + fmt(n), C.tt);
    if (o.kind === "git") pop(cx, cy - 34, "git reset --hard", C.git, true);
    else if (o.kind === "table") pop(cx, cy - 34, "DROP TABLE " + o.name, C.ok, true);
    else if (o.kind === "folder") pop(cx, cy - 34, "whole folder", C.folder, true);
    if (combo >= 3) pop(x, y - 56, "x" + combo, C.pink, true);
    if (!objs.some(function (q) { return q.alive; })) {
      wave++;
      var fresh = layout(waveList(wave), wave);
      fresh.forEach(function (q, i) { q.back = 0; q.wob = -i * 0.02; });
      objs = objs.concat(fresh).filter(function (q) { return q.alive || q.wave === 0; });
      pop(W / 2, TOP + 30, "~/shop/" + DEEPER[wave % DEEPER.length].replace("/", "") + " opened", C.dim, true);
    }
  }

  function down(e) {
    e.preventDefault();
    var r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    audio();
    if (state === "idle") { state = "play"; t0 = now; elIntro.classList.add("gone"); }
    if (state !== "play") return;
    var o = hit(x, y);
    if (o) smash(o, x, y);
    else { burst(x, y, [C.dim, C.tt], 8, 0.35); shake = Math.min(18, shake + 1.5); tick(); }
  }

  function startType() { state = "type"; typed = 0; catMood = "sit"; elClock.textContent = "0:00"; }
  var LINE = "human@shop ~ $ sk back 1m";

  function startRewind() {
    state = "rewind"; rewindT = 0; parts = []; pops = [];
    var dur = 2.6; whoosh(dur);
    var a = audio();
    if (a) {   // every crash you made, backwards, newest first, packed into the rewind
      var list = smashes.slice(-90).reverse(), step = (dur - 0.4) / Math.max(1, list.length);
      list.forEach(function (s, i) { crunch(s.pitch, s.heavy, a.currentTime + 0.15 + i * step, true); });
    }
    objs = objs.filter(function (o) { return o.wave === 0; });
    objs.forEach(function (o) { o.back = o.alive ? 1 : 0; o.alive = true; o.fly = o.back ? 0 : 1; });
    smashes.forEach(function (s, i) {
      if (s.o.wave !== 0 || i % Math.max(1, Math.floor(smashes.length / 60)) === 0) {
        for (var k = 0; k < 10; k++) {
          var a2 = Math.random() * Math.PI * 2, d = rnd(W * 0.3, W * 0.8);
          var tgt = s.o.wave === 0 ? s.o : objs[(i * 7) % objs.length];
          parts.push({ x: tgt.x + TILE / 2, y: tgt.y + TILE / 2, fx: tgt.x + TILE / 2 + Math.cos(a2) * d, fy: tgt.y + TILE / 2 + Math.sin(a2) * d,
                       rev: true, s: Math.ceil(rnd(2, 5) * TILE / 72), c: colorsOf(s.o)[k % 3], delay: rnd(0, 1.8), age: 0, life: 0.6 });
        }
      }
    });
    backT = deleted;
  }

  function finish() {
    state = "done"; catMood = "asleep"; mrrpT = now; mrrp();
    setTimeout(function () { if (state === "done") { elCard.hidden = false; } }, 1700);
  }

  function update(dt) {
    if (state === "play") {
      var left = Math.max(0, GAME_S - (now - t0));
      elClock.textContent = "0:" + String(Math.ceil(left)).padStart(2, "0");
      if (left <= 0) startType();
    } else if (state === "type") {
      var want = Math.floor((now - (t0 + GAME_S) - 0.5) / 0.06);
      while (typed < Math.min(LINE.length, want)) { typed++; if (LINE[typed - 1] !== " ") keyClick(); }
      if (typed >= LINE.length && now - (t0 + GAME_S) > 0.5 + LINE.length * 0.06 + 0.5) startRewind();
    } else if (state === "rewind") {
      rewindT += dt;
      var k = Math.min(1, rewindT / 2.6);
      deleted = Math.round(backT * (1 - k) * (1 - k));
      objs.forEach(function (o, i) { if (!o.back && rewindT > 0.3 + (i % 24) * 0.07) { o.back = 1; o.fly = 1; burst(o.x + TILE / 2, o.y + TILE / 2, [C.ok, C.tt], 6, 0.25); } });
      if (k >= 1) { deleted = 0; finish(); }
    }
    if (deleted !== shown) { shown = deleted; elDeleted.textContent = "Deleted " + fmt(shown); }
    shake = Math.max(0, shake - dt * 40); flash = Math.max(0, flash - dt * 1.8);
    objs.forEach(function (o) { if (o.fly) o.fly = Math.max(0, o.fly - dt * 3.5); if (o.wob < 0) o.wob += dt; });
    for (var i = parts.length - 1; i >= 0; i--) {
      var p = parts[i];
      if (p.rev) { p.age += dt; if (p.age > p.delay + p.life) parts.splice(i, 1); continue; }
      p.age += dt; p.vy += 900 * dt; p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= 0.99;
      if (p.age > p.life || p.y > H + 20) parts.splice(i, 1);
    }
    for (i = pops.length - 1; i >= 0; i--) { pops[i].age += dt; if (pops[i].age > 0.9) pops.splice(i, 1); }
  }

  // one cat, h tall, standing on bottom, at its own shape (the asleep cat is wide); gives back how wide it was drawn
  function drawCat(x, bottom, h) {
    var im = CAT[catMood] && CAT[catMood].complete && CAT[catMood].naturalWidth ? CAT[catMood] : null;
    if (!im) return h;
    var w = Math.round(h * im.naturalWidth / im.naturalHeight);
    g.drawImage(im, Math.round(x), Math.round(bottom - h), w, h);
    return w;
  }

  // the punchline: one line if it fits, else two, shrunk to the width if it must; centred on a solid panel
  function punchline() {
    var max = W - 48, size = Math.round(Math.min(48, Math.max(18, W / 10))), lines = ["Everything is back. Your score: 0."];
    function widest() { return Math.max.apply(null, lines.map(function (l) { return g.measureText(l).width; })); }
    g.font = size + "px " + PIXEL;
    if (widest() > max) lines = ["Everything is back.", "Your score: 0."];
    var w = widest();
    if (w > max) { size = Math.max(10, Math.floor(size * max / w)); g.font = size + "px " + PIXEL; w = widest(); }
    var lh = Math.round(size * 1.3), pad = Math.round(size * 0.55);
    var bw = Math.ceil(w) + pad * 2, bh = size + (lines.length - 1) * lh + pad * 2, bx = Math.round((W - bw) / 2), by = TOP + 4;
    g.fillStyle = C.term; g.fillRect(bx, by, bw, bh);
    g.strokeStyle = C.pink; g.lineWidth = 3; g.strokeRect(bx + 1.5, by + 1.5, bw - 3, bh - 3);
    g.fillStyle = C.tt; g.textAlign = "center"; g.textBaseline = "top";
    lines.forEach(function (l, i) { g.fillText(l, W / 2, by + pad + i * lh); });
    g.textBaseline = "alphabetic";
  }

  function draw() {
    g.save();
    g.fillStyle = C.term; g.fillRect(0, 0, W, H);
    if (shake > 0) g.translate(rnd(-shake, shake), rnd(-shake, shake));
    // the floor of the folder
    g.fillStyle = C.term2; g.fillRect(0, TOP - 10, W, H - TOP - 50);
    var p = TILE / 16;
    objs.forEach(function (o) {
      if (!o.alive || o.wob < 0) return;
      var y = o.y, x = o.x;
      if (o.fly) { y -= o.fly * 40; }
      drawSprite(o, x + p * 0.5, y, p * 0.92);
      g.fillStyle = C.dim; g.font = Math.max(9, Math.round(TILE / 7.5)) + "px " + MONO; g.textAlign = "center";
      var label = o.name.length > 13 ? o.name.slice(0, 12) + "~" : o.name;
      g.fillText(label, x + TILE / 2, y + TILE + 2);
    });
    parts.forEach(function (q) {
      g.fillStyle = q.c;
      if (q.rev) {
        var k = Math.max(0, Math.min(1, (q.age - q.delay) / q.life)); if (q.age < q.delay) return;
        g.fillRect(q.fx + (q.x - q.fx) * k, q.fy + (q.y - q.fy) * k, q.s, q.s);
      } else g.fillRect(q.x, q.y, q.s, q.s);
    });
    pops.forEach(function (q) {
      var k = q.age / 0.9;
      g.globalAlpha = 1 - k * k; g.fillStyle = q.col; g.textAlign = "center";
      g.font = (q.big ? Math.round(TILE / 4.2) : Math.round(TILE / 5)) + "px " + PIXEL;
      var half = g.measureText(q.text).width / 2 + 8;      // kept inside the canvas, left and right
      g.fillText(q.text, Math.max(half, Math.min(W - half, q.x)), q.y - k * 40);
      g.globalAlpha = 1;
    });
    g.restore();
    if (flash > 0) { g.fillStyle = "rgba(255,79,216," + (flash * 0.35).toFixed(3) + ")"; g.fillRect(0, 0, W, H); }
    // the cat, watching from the corner, below the floor and the terminal box
    var ch = Math.min(48, Math.round(TILE * 0.6));
    var cw = drawCat(12, H - 10, ch);
    if (state === "type" || state === "rewind" || state === "done") {
      var bw = Math.min(W - 24, 520), bx = (W - bw) / 2, by = H - 104;
      g.fillStyle = "#000"; g.fillRect(bx, by, bw, 44); g.strokeStyle = C.ok; g.lineWidth = 2; g.strokeRect(bx + 1, by + 1, bw - 2, 42);
      g.fillStyle = C.tt; g.textAlign = "left"; g.font = Math.round(Math.min(18, bw / 24)) + "px " + MONO;
      var shownLine = LINE.slice(0, state === "type" ? typed : LINE.length);
      g.fillText(shownLine + ((Math.floor(now * 2) % 2 && state === "type") ? "_" : ""), bx + 12, by + 28);
    }
    if (state === "done") {
      punchline();
      if (now - mrrpT < 2.2) {      // beside the cat, level with it, so it stays clear of the box above
        g.fillStyle = C.tt; g.font = Math.max(12, Math.round(ch * 0.4)) + "px " + PIXEL; g.textAlign = "left"; g.textBaseline = "middle";
        g.fillText("mrrp", 12 + cw + 8, H - 10 - ch / 2);
        g.textBaseline = "alphabetic";
      }
    }
  }

  var last = 0;
  function frame(ts) {
    var t = ts / 1000, dt = Math.min(0.05, last ? t - last : 0.016); last = t; now = t;
    update(dt); draw();
    requestAnimationFrame(frame);
  }

  function shareText() { return "rm -rf Simulator: I smashed " + fmt(backT) + " things in 60 seconds. Final score 0. 🐱"; }
  document.getElementById("share").addEventListener("click", function () {
    var text = shareText();
    if (navigator.share) { navigator.share({ text: text, url: location.href }).catch(function () {}); return; }
    var full = text + "\n" + location.href;
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(full).then(function () { elCopied.hidden = false; }, function () {});
  });
  document.getElementById("again").addEventListener("click", function () { reset(); });
  elSound.addEventListener("click", function (e) {
    e.stopPropagation(); soundOn = !soundOn; elSound.textContent = soundOn ? "sound on" : "sound off";
    elSound.setAttribute("aria-pressed", soundOn ? "true" : "false");
    if (master) master.gain.value = soundOn ? 0.7 : 0;
  });
  var fine = window.matchMedia && window.matchMedia("(pointer: fine)").matches;
  var coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
  if (coarse || (!fine && navigator.maxTouchPoints > 0)) document.getElementById("hint").textContent = "Tap anything.";
  cv.addEventListener("pointerdown", down);
  window.addEventListener("resize", resize);
  now = 0; resize(); reset();
  requestAnimationFrame(frame);
})();
