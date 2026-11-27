/* ScriptKitty window: notes page. Plain JS, no framework. Server text is only ever put in with textContent. */
(function () {
  "use strict";

  var NO_SERVER = "ScriptKitty's window could not reach its own server.";

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined && text !== null) { n.textContent = String(text); }
    return n;
  }

  function clear(n) { while (n.firstChild) { n.removeChild(n.firstChild); } }

  function isArr(x) { return Object.prototype.toString.call(x) === "[object Array]"; }

  function pad(n) { return (n < 10 ? "0" : "") + n; }

  function hhmm(t) {
    if (typeof t !== "number") { return ""; }
    var d = new Date(t * 1000);
    return pad(d.getHours()) + ":" + pad(d.getMinutes());
  }

  function plain(n, one, many) { return n + " " + (n === 1 ? one : many); }

  // A sentence from the server is {text, from}; a plain string is also accepted.
  function sayOf(x) {
    if (typeof x === "string") { return x; }
    if (x && typeof x.text === "string") { return x.text; }
    return "";
  }

  function request(method, url, body) {
    var opt = { method: method, credentials: "same-origin", cache: "no-store" };
    if (method === "POST") {
      opt.headers = { "Content-Type": "application/json", "X-SK-Window": "1" };
      opt.body = JSON.stringify(body || {});
    }
    return fetch(url, opt).then(function (r) {
      if (!r.ok) { throw new Error("status " + r.status); }
      return r.json();
    });
  }

  /* ------------------------------------------------ first minute */

  function section(parent, title) {
    parent.appendChild(el("h3", null, title));
  }

  function renderFirst(box, d) {
    clear(box);
    if (!d || d.ok === false) {
      box.appendChild(el("p", "warn", sayOf(d && (d.say || d.sentence)) || "The first minute could not be worked out."));
      return;
    }
    if (d.reach === false) {
      box.appendChild(el("p", "warn", "ScriptKitty's service could not be reached, so nothing on this machine is being kept right now."));
    } else if (d.watching === false) {
      box.appendChild(el("p", "warn", "ScriptKitty is not keeping old versions yet, so changes made now may not be kept."));
    }

    var kept = 0, notKept = 0, i, p;
    var places = isArr(d.places) ? d.places : [];
    for (i = 0; i < places.length; i++) { if (places[i].kept) { kept++; } else { notKept++; } }
    var line = "Here is what ScriptKitty keeps on this machine and what it does not.";
    if (d.reach !== false && typeof d.keep_hours === "number") {
      line += " Old copies are kept for " + plain(d.keep_hours, "hour", "hours") + ".";
    }
    box.appendChild(el("p", "lead", line));

    var agents = isArr(d.agents) ? d.agents : [];
    section(box, "AI helpers found");
    if (!agents.length) {
      box.appendChild(el("p", "muted", "No AI helper I know of was found for this user."));
    } else {
      var ul = el("ul", "items");
      for (i = 0; i < agents.length; i++) {
        var a = agents[i], li = el("li");
        li.appendChild(el("strong", null, a.name || "?"));
        if (a.running) { li.appendChild(el("span", "running", "running")); }
        if (isArr(a.found) && a.found.length) { li.appendChild(el("span", "why", a.found.join(", "))); }
        ul.appendChild(li);
      }
      box.appendChild(ul);
    }

    section(box, "Places an agent can change");
    if (!places.length) {
      box.appendChild(el("p", "muted", "No writable places were found."));
    } else {
      var pl = el("ul", "items");
      for (i = 0; i < places.length; i++) {
        p = places[i];
        var row = el("li", p.kept ? "kept" : "notkept");
        row.appendChild(el("span", "tag", p.kept ? "Kept" : "Not kept"));
        row.appendChild(el("span", "path", p.path));
        if (p.why) { row.appendChild(el("span", "why", p.why)); }
        pl.appendChild(row);
      }
      box.appendChild(pl);
    }

    var left = isArr(d.not_watched) ? d.not_watched : [];
    if (left.length) {
      section(box, "Left out on purpose");
      var lo = el("ul", "items");
      for (i = 0; i < left.length; i++) {
        var r = el("li", "notkept");
        r.appendChild(el("span", "path", left[i].path));
        if (left[i].why) { r.appendChild(el("span", "why", left[i].why)); }
        lo.appendChild(r);
      }
      box.appendChild(lo);
    }

    var gone = isArr(d.gone) ? d.gone : [];
    if (gone.length) {
      section(box, "Gone for good if an agent gets it wrong");
      var gl = el("ul", "items");
      for (i = 0; i < gone.length; i++) { gl.appendChild(el("li", null, gone[i])); }
      box.appendChild(gl);
    }

    var cta = el("p", "cta"), link = el("a", null, "Go to the room");
    link.setAttribute("href", "room.html");
    cta.appendChild(link);
    box.appendChild(cta);
    if (typeof d.seconds === "number") { box.appendChild(el("p", "small muted", "Looked in " + d.seconds + " s.")); }
  }

  function loadFirst() {
    var box = $("first-body");
    request("GET", "api/first").then(function (d) { renderFirst(box, d); }, function () {
      clear(box);
      box.appendChild(el("p", "warn", NO_SERVER));
    });
  }


  /* ------------------------------------------------ the cat's notebook: the changes, each with its Undo and its Go back */

  var results = {};          // change id -> {rep, took}: what the engine said, kept while the list is drawn again
  var pxFont = null;         // room/room.json's pixel font, for the page's own title

  function button(label, cls, onClick) {
    var b = el("button", "btn" + (cls ? " " + cls : ""), label);
    b.setAttribute("type", "button");
    b.addEventListener("click", onClick);
    return b;
  }

  function post(url, body) { return request("POST", url, body); }

  function noteLine(text, warn) { return el("p", "note" + (warn ? " warnish" : ""), text); }

  // The engine's reply to an undo or a go-back, in the plain words words.py made of it.
  function renderResult(box, id) {
    var r = results[id], rep = r && r.rep, i, tone, head, p;
    clear(box);
    if (!r) { return; }
    if (r.failed) {
      p = el("div", "panel bad");
      p.appendChild(el("p", "head", r.failed));
      box.appendChild(p);
      return;
    }
    // back_with_notes with nothing lost (words.py _settle) is calm: what was asked for is back; the notes say what was
    // left alone on purpose (run 7 finding 73: it was drawn amber, under "Read the lines below")
    tone = (rep.outcome === "all_back" || (rep.outcome === "back_with_notes" && rep.nothing_lost === true)) ? "good"
      : (rep.outcome === "nothing" ? "" : "bad");
    p = el("div", "panel " + tone);
    head = sayOf(rep.head) || "That did not work.";
    p.appendChild(el("p", "head", (r.took ? "Took it back. " : "") + head));
    if (rep.verdict) { p.appendChild(el("p", null, sayOf(rep.verdict))); }
    var groups = [rep.lines, rep.steps, rep.still_open, rep.also_said];
    groups.forEach(function (arr) { (isArr(arr) ? arr : []).forEach(function (x) { p.appendChild(el("p", null, sayOf(x))); }); });
    if (rep.say) { p.appendChild(el("p", null, sayOf(rep.say))); }
    (isArr(rep.left_out) ? rep.left_out : []).forEach(function (x) { p.appendChild(el("p", "note warnish", "Not back: " + sayOf(x.sentence))); });
    (isArr(rep.left_alone) ? rep.left_alone : []).forEach(function (x) { p.appendChild(el("p", "note", sayOf(x.sentence))); });
    if (rep.sudo) {
      p.appendChild(el("p", null, sayOf(rep.sudo.why)));
      if (rep.sudo.command) { p.appendChild(el("code", "typed", rep.sudo.command)); }
    }
    var acts = el("div", "acts");
    if (!r.took && rep.before && rep.before.request && rep.before.request.mark && rep.outcome !== "refused" && rep.outcome !== "nothing") {
      acts.appendChild(button("Take it back", "primary", function () {
        results[id] = { pending: true };
        post("api/back", { mark: rep.before.request.mark }).then(function (r2) { results[id] = { rep: r2, took: true }; loadChanges(); },
          function () { results[id] = { failed: NO_SERVER }; loadChanges(); });
        loadChanges();
      }));
    }
    // closing an answer reads the lines again at once: what changed meanwhile shows without F5 (Windows run 24, finding 190)
    acts.appendChild(button("Close", "", function () { delete results[id]; clear(box); loadChanges(); }));
    p.appendChild(acts);
    box.appendChild(p);
  }

  function runUndo(ln, btn) {
    var req = ln.undo.request || { cmd: "undo", id: ln.id }, call;
    btn.disabled = true; btn.textContent = "Putting it back...";
    if (req.cmd === "back") { call = post("api/back", { mark: req.mark }); }
    else { call = post("api/undo", { id: ln.id }); }
    call.then(function (rep) { results[ln.id] = { rep: rep, took: req.cmd === "back" }; loadChanges(); },
              function () { results[ln.id] = { failed: NO_SERVER }; loadChanges(); });
  }

  function askBack(ln, box) {
    clear(box);
    var p = el("div", "panel");
    p.appendChild(el("p", "head", "Looking at what changed since then..."));
    box.appendChild(p);
    post("api/preview", { t: ln.go_back.t }).then(function (r) {
      var pv = r && r.preview, i;
      clear(p);
      if (!r || r.ok === false || !pv) {
        p.appendChild(el("p", "head", sayOf(r && r.sentence) || "I could not look. Nothing was changed."));
      } else {
        p.appendChild(el("p", "head", pv.count ? "Go back to before this? (" + pv.at + ")" : "Nothing to put back"));
        (isArr(pv.sentences) ? pv.sentences : []).forEach(function (x) { p.appendChild(el("p", null, sayOf(x))); });
      }
      var acts = el("div", "acts");
      if (pv && pv.count) {
        acts.appendChild(button("Go back", "primary", function (ev) {
          ev.target.disabled = true; ev.target.textContent = "Going back...";
          post("api/back", { t: ln.go_back.t }).then(function (rep) { results[ln.id] = { rep: rep }; loadChanges(); },
            function () { results[ln.id] = { failed: NO_SERVER }; loadChanges(); });
        }));
      }
      acts.appendChild(button(pv && pv.count ? "Not now" : "OK", "", function () { clear(box); }));
      p.appendChild(acts);
    }, function () { clear(p); p.appendChild(el("p", "head", NO_SERVER)); });
  }

  function showWhat(ln, box) {
    if (box.firstChild) { clear(box); return; }
    var p = el("div", "panel");
    p.appendChild(el("p", "head", "Looking."));
    box.appendChild(p);
    request("GET", "api/show?id=" + encodeURIComponent(ln.id)).then(function (r) {
      clear(p);
      if (!r || r.ok === false) { p.appendChild(el("p", "head", sayOf(r && r.sentence) || "I could not look that up.")); return; }
      var ul = el("ul", "items"), i, es = isArr(r.entries) ? r.entries : [];
      es.forEach(function (x) { ul.appendChild(el("li", null, sayOf(x))); });
      if (es.length) { p.appendChild(ul); }
      if (r.more) { p.appendChild(el("p", "note", sayOf(r.more))); }
      if (r.none) { p.appendChild(el("p", "note", sayOf(r.none))); }
    }, function () { clear(p); p.appendChild(el("p", "head", NO_SERVER)); });
  }

  function entryEl(ln) {
    var li = el("div", "entry" + (ln.level === "major" ? " major" : "") + (ln.kind === "cloud" ? " cloud" : "") + (ln.undone ? " undone" : ""));
    li.setAttribute("data-id", ln.id);
    li.appendChild(el("span", "when", sayOf(ln.when)));
    li.appendChild(el("p", "what", sayOf(ln.sentence)));
    if (ln.by) { li.appendChild(el("p", "by", sayOf(ln.by))); }
    if (ln.command) { li.appendChild(el("p", "cmd", sayOf(ln.command))); }
    (isArr(ln.notes) ? ln.notes : []).forEach(function (n) { li.appendChild(noteLine(sayOf(n), n.tone === "warn")); });
    var acts = el("div", "acts"), sub = el("div", "sub"), res = el("div", "result");
    if (ln.undo && ln.undo.can) {
      var ub = button(ln.undo.label || "Undo", "primary", function () { runUndo(ln, ub); });
      acts.appendChild(ub);
    } else if (ln.undo && ln.undo.why && !ln.undone && ln.kind !== "putback") {
      li.appendChild(noteLine(sayOf(ln.undo.why), false));
      if (ln.undo.typed) { li.appendChild(el("code", "typed", ln.undo.typed)); }
    }
    if (ln.go_back && ln.go_back.can) {
      acts.appendChild(button(ln.go_back.label || "Go back to before this", "", function () { askBack(ln, sub); }));
    } else if (ln.go_back && ln.go_back.why && ln.kind === "cloud") {
      li.appendChild(noteLine(sayOf(ln.go_back.why), false));
      if (ln.go_back.typed) { li.appendChild(el("code", "typed", ln.go_back.typed)); }
    }
    if (ln.id !== null && ln.id !== undefined) {
      acts.appendChild(button("What changed", "", function () { showWhat(ln, sub); }));
    }
    if (acts.firstChild) { li.appendChild(acts); }
    li.appendChild(sub);
    li.appendChild(res);
    if (results[ln.id] && !results[ln.id].pending) { renderResult(res, ln.id); }
    else if (results[ln.id]) { res.appendChild(el("p", "note", "Working on it...")); }
    return li;
  }

  function renderChanges(d) {
    var box = $("changes-body"), i, rows, opened = {}, y = window.scrollY || 0;
    // a fold the person opened stays open when the lines are drawn again (keyed by its first line)
    Array.prototype.forEach.call(box.querySelectorAll("details[open]"), function (det) {
      var first = det.querySelector(".entry[data-id]");
      if (first) { opened[first.getAttribute("data-id")] = true; }
    });
    drawnAt = Date.now();
    drawnPrint = printOf(d);
    clear(box);
    if (!d || d.reach === false) {
      box.appendChild(el("p", "warn", "ScriptKitty's service could not be reached, so the notebook cannot be read right now."));
      if (d && d.fix && d.fix.command) {
        box.appendChild(el("p", "sentence-fix", sayOf(d.fix.why)));
        box.appendChild(el("code", "typed", d.fix.command));
      }
      box.appendChild(button("Look again", "", function () { loadChanges(); }));
      return;
    }
    box.appendChild(el("p", "lead", sayOf(d.sentence)));
    (isArr(d.notices) ? d.notices : []).forEach(function (n) { box.appendChild(noteLine(sayOf(n), n.tone === "alarm")); });
    box.appendChild(el("p", "note", "Newest first. Undo puts back just that one change. Go back puts back that change and everything after it."));
    rows = isArr(d.timeline) ? d.timeline : [];
    var list = el("div", "entries");
    if (!rows.length) { list.appendChild(el("p", "muted", "Nothing has changed that I have written down yet.")); }
    rows.forEach(function (row) {
      if (row.row === "line") { list.appendChild(entryEl(row)); return; }
      var det = el("details", "fold" + (row.row === "quiet" ? " quiet" : ""));
      var sum = el("summary", null, sayOf(row.summary));
      det.appendChild(sum);
      (isArr(row.lines) ? row.lines : []).forEach(function (ln) { det.appendChild(entryEl(ln)); });
      // a line with an answer waiting inside a folded row stays open so the answer is seen
      if ((row.lines || []).some(function (ln) { return results[ln.id] || opened[String(ln.id)]; })) { det.setAttribute("open", ""); }
      list.appendChild(det);
    });
    box.appendChild(list);
    box.appendChild(button("Look again", "", function () { loadChanges(); }));
    if (typeof d.poll_seconds === "number" && d.poll_seconds >= 1 && d.poll_seconds <= 10) { pollMs = d.poll_seconds * 1000; }
    window.scrollTo(0, y);
  }

  function loadChanges(quiet) {
    return request("GET", "api/state").then(function (d) {
      // a read by the clock draws only when something in the list changed, or every REDRAW_MS so "31 s ago" moves on
      if (quiet && printOf(d) === drawnPrint && Date.now() - drawnAt < REDRAW_MS) { return; }
      renderChanges(d);
    }, function () {
      var box = $("changes-body");
      clear(box);
      box.appendChild(el("p", "warn", NO_SERVER));
    });
  }

  /* The notebook reads its lines again by itself (Windows run 24, finding 190: after an Undo's answer was closed, the
     second wreck's lines showed only after F5; until then it read api/state only when it opened, after an answer came,
     and on "Look again"). Every poll_seconds the server gives (2 s), it asks api/state; it draws again when the list
     changed, or every REDRAW_MS to move the times on. It does not draw over what the person has open: a preview or
     What changed panel, an undo or go-back on its way, a press of the mouse held down, a hidden page; then it waits
     and reads again when that is over (closing an answer reads at once). So a new line shows within poll_seconds
     plus the time api/state takes, when nothing is open. */
  var pollMs = 2000, REDRAW_MS = 30000, drawnAt = 0, drawnPrint = null, pressing = false, reading = false;

  function printOf(d) {
    try { return JSON.stringify(d, function (k, v) { return k === "when" ? undefined : v; }); } catch (e) { return String(Math.random()); }
  }

  function inUse() {
    var box = $("changes-body"), k, i, subs;
    if (document.hidden || (pressing && Date.now() - pressing < 5000) || $("changes").hidden) { return true; }   // a mouseup outside the page is not seen: 5 s
    subs = box.querySelectorAll(".sub");
    for (i = 0; i < subs.length; i++) { if (subs[i].firstChild) { return true; } }
    for (k in results) { if (results.hasOwnProperty(k) && results[k] && results[k].pending) { return true; } }
    return !!box.querySelector("button[disabled]");
  }

  function every() {
    setTimeout(function () {
      if (reading || inUse()) { every(); return; }
      reading = true;
      loadChanges(true).then(function () { reading = false; every(); }, function () { reading = false; every(); });
    }, pollMs);
  }

  document.addEventListener("mousedown", function () { pressing = Date.now(); }, true);
  document.addEventListener("mouseup", function () { pressing = false; }, true);
  document.addEventListener("visibilitychange", function () { if (!document.hidden && !inUse()) { loadChanges(true); } });

  // The page's own name in the room's pixel letters (room/room.json holds the font): white with a dark edge, as in the room.
  function pixelText(text, scale, palette, ink, milk) {
    var rows = 0, w = 0, i, ch, gl, c, x, y, k, xx = 0, spots = [];
    for (i = 0; i < text.length; i++) {
      gl = pxFont[text[i]] || pxFont["?"];
      rows = Math.max(rows, gl.length);
      for (y = 0; y < gl.length; y++) { for (k = 0; k < gl[y].length; k++) { if (gl[y][k] === "#") { spots.push([xx + k, y]); } } }
      xx += gl[0].length + 1;
    }
    w = xx - 1;
    c = document.createElement("canvas");
    c.className = "pxt";
    c.width = (w + 2) * scale; c.height = (rows + 2) * scale;
    x = c.getContext("2d");
    x.fillStyle = ink;
    spots.forEach(function (p) { x.fillRect(p[0] * scale, p[1] * scale, 3 * scale, 3 * scale); });
    x.fillStyle = milk;
    spots.forEach(function (p) { x.fillRect((p[0] + 1) * scale, (p[1] + 1) * scale, scale, scale); });
    c.setAttribute("aria-hidden", "true");
    return c;
  }

  function dressBrand() {
    request("GET", "room/room.json").then(function (d) {
      pxFont = d.font;
      var b = $("brand-px"), name = b.textContent;
      clear(b);
      b.appendChild(pixelText(name, 3, d.palette, d.palette[d.ink], d.palette[d.milk]));
    }, function () {});
  }

  function route() {
    var first = location.hash === "#first";
    $("first").hidden = !first;
    $("changes").hidden = first;
    $("tab-first").className = first ? "here" : "";
    $("tab-changes").className = first ? "" : "here";
    if (first && !route.firstDone) { route.firstDone = true; loadFirst(); }
  }

  function init() {
    dressBrand();
    window.addEventListener("hashchange", route);
    route();
    loadChanges();
    every();
  }

  init();
}());
