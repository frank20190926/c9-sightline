(function () {
  'use strict';

  var COBALT = '#005BBB', TEAL = '#0D7A5F', VERM = '#C23B22';
  var INK = '#141921', INK2 = '#4D5766', INK3 = '#646C76', LINE = '#2B3440';
  var PAPER = '#F4F1EA', SHEET = '#FAF8F4', FLOOR = '#E7E2D6', RULE = '#D6D0C4';
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var AIM_NOTE = {
    projectile_ray: 'Dashed ray shows the cast aim direction only. Where the ability lands is unknown.',
    direct_place: 'Placed at this cell. Aim direction is not drawn.',
    map_or_astral: 'Origin cell only. Map-targeted casts do not show where they were aimed.',
    self_or_instant: 'Self-cast or instant. Origin cell only.'
  };
  var WINDOW_TEXT = { 'pre': 'before barrier drop', '0-20s': 'first 20 s after barrier drop' };
  var SIDE_TEXT = { defender: 'Defense', attacker: 'Attack', both: 'Both sides' };
  var SERIES_SCANNED = 857;   // series scanned before the validity filter (docs/SPEC-V2.1.md line 46); the bundle stores the 817 valid
  var DONT_VISIBLE = 4;
  // The bundle stores Haven with defenders on the left. Display it turned 90° clockwise so that
  // all three maps read defender spawn top / attacker spawn bottom, like the broadcast minimap.
  var ROTATE_CW = { haven: true };
  var VOD_REF = 'FlyQuest Red vs SRG, Stage 1 Playoffs LBF, Map 5 Haven, Round 3';
  // Orientation footnote, only for maps whose orientation was actually checked against a broadcast.
  var ORIENT_NOTE = { haven: 'Haven plate orientation cross-checked against official VCT Americas broadcast VOD, Stage 1 LBF Map 5, R3.' };
  // The two prep bars. Both also need at least 3 maps and 15 rounds (pipeline/baseline.py).
  var TIER = {
    signature_tendency: { name: 'Signature', bar: '≥50% team, ≤15% league' },
    notable_elevated: { name: 'Notably elevated', bar: '≥50% team, +35\u00a0pp over league' }
  };
  var BOTH_BARS = TIER.signature_tendency.name + ' (' + TIER.signature_tendency.bar + ') or ' + TIER.notable_elevated.name + ' (' + TIER.notable_elevated.bar + ')';

  var state = { bundle: null, briefIdx: 0, hide: true, reveal: false, sel: null, hov: null, model: null };
  var geoCache = {};
  var $ = function (s) { return document.querySelector(s); };

  /* ---------- helpers ---------- */
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return '&#' + c.charCodeAt(0) + ';';
    });
  }
  function pct(r) { return Math.round(r * 100) + '%'; }
  function pct1(r) { return (Math.round(r * 1000 + 1e-7) / 10).toFixed(1) + '%'; }
  function pp(r) { var n = Math.round(r * 100); return (n < 0 ? '−' : '+') + Math.abs(n) + '\u00a0pp'; }
  function ppRounded(teamRate, leagueRate) { var n = Math.round(teamRate * 100) - Math.round(leagueRate * 100); return (n < 0 ? '−' : '+') + Math.abs(n) + ' pp'; }
  function pct1Val(r) { return Math.round(r * 1000 + 1e-7) / 10; }
  function pp1Diff(a, b) { var d = Math.round((pct1Val(a) - pct1Val(b)) * 10) / 10; return (d < 0 ? '−' : '+') + Math.abs(d).toFixed(1) + ' pp'; }
  function pp1(r) { var a = Math.abs(r * 100).toFixed(1); return (r < 0 && a !== '0.0' ? '−' : '+') + a + '\u00a0pp'; }
  function cap(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : ''; }
  function ord(n) {
    var m = n % 100, d = n % 10;
    if (m >= 11 && m <= 13) return n + 'th';
    return n + (d === 1 ? 'st' : d === 2 ? 'nd' : d === 3 ? 'rd' : 'th');
  }
  function fmtDate(iso) { var p = String(iso).split('-'); return MONTHS[+p[1] - 1] + ' ' + (+p[2]); }
  function pad2(n) { return n < 10 ? '0' + n : String(n); }
  function plural(n, w) { return n + ' ' + w + (n === 1 ? '' : 's'); }
  function num(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function f1(n) { return (Math.round(n * 10) / 10).toFixed(1); }
  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
  function isSignal(c) { return c.prep_bucket === 'prep_focus' || c.prep_bucket === 'self_scout'; }
  function tierOf(c) { return TIER[c.classification]; }
  function isSolid(c) { return c.classification === 'signature_tendency'; }
  // Bundle prose says "9-13" and "games"; the page says "9–13" and "maps" everywhere.
  function tidy(s) {
    return String(s).replace(/(^|[^\d-])(\d{1,2})-(\d{1,2})(?![\d-])/g, '$1$2–$3').replace(/\bgames\b/g, 'maps');
  }

  /* ---------- display transform ---------- */
  function XY(mapName, u, v) {
    return ROTATE_CW[mapName] ? { x: (1 - v) * 1000, y: u * 1000 } : { x: u * 1000, y: v * 1000 };
  }
  function DIR(mapName, du, dv) {
    return ROTATE_CW[mapName] ? { dx: -dv, dy: du } : { dx: du, dy: dv };
  }

  /* ---------- geometry primitives ---------- */
  function rectOv(a, b) {
    var w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x), h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }
  function intersects(a, b, pad) {
    return !(a.x + a.w + pad <= b.x || b.x + b.w + pad <= a.x || a.y + a.h + pad <= b.y || b.y + b.h + pad <= a.y);
  }
  function segDist(px, py, x1, y1, x2, y2) {
    var dx = x2 - x1, dy = y2 - y1, l2 = dx * dx + dy * dy;
    var t = l2 ? clamp(((px - x1) * dx + (py - y1) * dy) / l2, 0, 1) : 0;
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  }
  function segHitsRect(s, r, pad) {
    for (var t = 0; t <= 1.0001; t += 0.03) {
      var x = s.x1 + (s.x2 - s.x1) * t, y = s.y1 + (s.y2 - s.y1) * t;
      if (x > r.x - pad && x < r.x + r.w + pad && y > r.y - pad && y < r.y + r.h + pad) return true;
    }
    return false;
  }
  function segsCross(p, q) {
    function o(ax, ay, bx, by, cx, cy) { return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax); }
    return o(p.x1, p.y1, p.x2, p.y2, q.x1, q.y1) * o(p.x1, p.y1, p.x2, p.y2, q.x2, q.y2) < 0 &&
      o(q.x1, q.y1, q.x2, q.y2, p.x1, p.y1) * o(q.x1, q.y1, q.x2, q.y2, p.x2, p.y2) < 0;
  }
  function bboxOf(pts) {
    var xs = pts.map(function (p) { return p[0]; }), ys = pts.map(function (p) { return p[1]; });
    var x = Math.min.apply(null, xs), y = Math.min.apply(null, ys);
    return { x: x, y: y, w: Math.max.apply(null, xs) - x, h: Math.max.apply(null, ys) - y };
  }
  function inFootprint(rings, x, y) {
    var inside = false;
    rings.forEach(function (ring) {
      for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        var xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
        if (((yi > y) !== (yj > y)) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside;
      }
    });
    return inside;
  }
  function ringPath(ring) {
    return 'M' + ring.map(function (p) { return f1(p[0]) + ' ' + f1(p[1]); }).join('L') + 'Z';
  }
  function polyPoints(pts) { return pts.map(function (p) { return f1(p[0]) + ',' + f1(p[1]); }).join(' '); }

  /* ---------- per-map display geometry ---------- */
  function mapGeo(name) {
    if (geoCache[name]) return geoCache[name];
    var m = state.bundle.maps[name];
    function P(p) { var q = XY(name, p[0], p[1]); return [q.x, q.y]; }
    function box(o, k) {
      var pts = o.polygon.map(P), c = P(o.center);
      return { k: k, pts: pts, rect: bboxOf(pts), cx: c[0], cy: c[1] };
    }
    var g = { rings: m.polygons.map(function (r) { return r.map(P); }), sites: [], spawns: [], labels: [] };
    g.path = g.rings.map(ringPath).join('');
    Object.keys(m.site_boxes).forEach(function (k) { g.sites.push(box(m.site_boxes[k], k)); });
    Object.keys(m.spawn_boxes).forEach(function (k) { g.spawns.push(box(m.spawn_boxes[k], k)); });
    m.labels.forEach(function (l) { var p = P(l.position); g.labels.push({ text: l.text, x: p[0], y: p[1] }); });

    // 5 m cell boundaries, for the neat-line ticks and registration crosses
    var step = Math.abs(m.projection.x_mul) * m.cell_size;
    function lines(add) {
      var out = [], k = Math.ceil((-0.05 - add) / step), v;
      for (; (v = add + k * step) <= 1.05; k++) out.push({ v: v, major: ((k % 4) + 4) % 4 === 0 });
      return out;
    }
    var us = lines(m.projection.x_add), vs = lines(m.projection.y_add);
    if (ROTATE_CW[name]) {
      g.gx = vs.map(function (o) { return { p: (1 - o.v) * 1000, major: o.major }; });
      g.gy = us.map(function (o) { return { p: o.v * 1000, major: o.major }; });
    } else {
      g.gx = us.map(function (o) { return { p: o.v * 1000, major: o.major }; });
      g.gy = vs.map(function (o) { return { p: o.v * 1000, major: o.major }; });
    }
    geoCache[name] = g;
    return g;
  }

  /* ---------- model ---------- */
  function buildModel(brief) {
    var mn = brief.map_name;
    function at(o) { var p = XY(mn, o.u, o.v); o.x = p.x; o.y = p.y; return o; }
    var signals = brief.cards.filter(isSignal).sort(function (a, b) { return b.lift - a.lift; });
    var dont = brief.cards.filter(function (c) { return c.prep_bucket === 'dont_over_prep'; });
    var seen = {}, noise = [], byId = {};
    function key(o) { return [o.u, o.v, o.agent, o.ability_label].join('|'); }
    dont.forEach(function (c) { seen[key(c)] = 1; noise.push(at(c)); });
    brief.routine_dots.forEach(function (d, i) {
      if (seen[key(d)]) return;
      seen[key(d)] = 1;
      noise.push(at(Object.assign({}, d, { id: 'dot:' + i, dot: true })));
    });
    signals.forEach(function (s, i) {
      at(s);
      s.idx = i + 1;
      if (s.eval_u != null) { var e = XY(mn, s.eval_u, s.eval_v); s.ex = e.x; s.ey = e.y; }
      if (s.aim_ray_uv) {
        var d = DIR(mn, s.aim_ray_uv.du, s.aim_ray_uv.dv);
        s.ray = { x1: s.x, y1: s.y, x2: s.x + d.dx * 140, y2: s.y + d.dy * 140 };
      }
      byId[s.id] = s;
    });
    noise.forEach(function (n) { byId[n.id] = n; });
    return { brief: brief, signals: signals, dont: dont, noise: noise, byId: byId };
  }
  function currentBrief() { return state.bundle.briefs[state.briefIdx]; }
  function isBacktest(b) { return b.mode === 'opponent_backtest'; }
  function shortLabel(b) {
    return b.team_name + ' · ' + cap(b.map_name) + (b.mode === 'self_scout' ? ' Self-Scout' : '');
  }
  function evalLabel(b) {
    var m = /(\d+)\D+(\d+)/.exec(b.eval_score || '');
    return m ? m[2] + '–' + m[1] : '';
  }
  function scoreLine(b) { return b.opponent_name + ' ' + evalLabel(b) + ' ' + b.team_name; }
  function statusColor(c) { return c.eval_status === 'confirmed' ? TEAL : VERM; }
  function statusWord(c) {
    return c.eval_status === 'confirmed' ? 'HIT' : String(c.eval_status || '').toUpperCase();
  }
  function hasShift(c) { return c.eval_status === 'adapted' && c.ex != null; }

  /* ---------- map annotation layout ---------- */
  // Site letter: box centre when it is clear of the signal marks, else the clearest inset corner on the floor.
  function glyphSpot(site, rings, marks) {
    var r = site.rect, ix = Math.min(46, r.w / 2), iy = Math.min(40, r.h / 2);
    var cands = [[site.cx, site.cy], [r.x + r.w - ix, r.y + iy], [r.x + ix, r.y + iy],
      [r.x + r.w - ix, r.y + r.h - iy], [r.x + ix, r.y + r.h - iy]];
    var best = cands[0], bd = -1;
    for (var i = 0; i < cands.length; i++) {
      var c = cands[i], d = Infinity;
      marks.forEach(function (p) { d = Math.min(d, Math.hypot(p.x - c[0], p.y - c[1])); });
      if (i === 0 && d >= 80) return c;
      if (i > 0 && !inFootprint(rings, c[0], c[1])) d -= 60;
      if (d > bd) { bd = d; best = c; }
    }
    return best;
  }

  // Shift vector for an adapted setup; the "25m shift" tag tries six offsets and keeps the clearest.
  function shiftGeom(c, base, avoid) {
    var dx = c.ex - c.x, dy = c.ey - c.y, len = Math.hypot(dx, dy) || 1;
    var seg = { x1: c.x + dx / len * 34, y1: c.y + dy / len * 34, x2: c.ex - dx / len * 24, y2: c.ey - dy / len * 24 };
    var mx = (seg.x1 + seg.x2) / 2, my = (seg.y1 + seg.y2) / 2;
    var txt = (c.shift_meters != null ? Math.round(c.shift_meters) : '?') + 'm shift', tw = txt.length * 9.6 + 16;
    var name = String(c.eval_callout || '').toUpperCase(), nw = name.length * 9 + 8;
    var tl = { x: clamp(c.ex - nw / 2, -30, 1030 - nw), y: c.ey + 27, w: nw, h: 20 };
    var offs = [[12, -13], [-12 - tw, -13], [12, -44], [-12 - tw, -44], [12, 18], [-12 - tw, 18]], best = null, bs = Infinity;
    offs.forEach(function (o) {
      var r = { x: mx + o[0], y: my + o[1], w: tw, h: 26 }, sc = 0;
      base.forEach(function (l) { if (rectOv(r, l.rect)) sc += l.hard ? 300 : 100; });
      if (r.x < -30 || r.x + r.w > 1030 || r.y < -30 || r.y + r.h > 1010) sc += 500;
      if (avoid) {
        avoid.rects.forEach(function (q) { if (rectOv(r, q)) sc += 1000; });
        avoid.leaders.forEach(function (ld) { if (segHitsRect(ld, r, 3)) sc += 1000; });
        avoid.marks.forEach(function (p) {
          if (Math.hypot(clamp(p.x, r.x, r.x + r.w) - p.x, clamp(p.y, r.y, r.y + r.h) - p.y) < 34) sc += 1000;
        });
      }
      if (sc < bs) { bs = sc; best = r; }
    });
    return { seg: seg, txt: txt, name: name, badge: best, tl: tl };
  }

  var DIRS = [[1, -1, 0], [-1, -1, 1], [1, 1, 0], [-1, 1, 1], [0, -1, 0.5], [0, 1, 0.5], [1, 0, 0], [-1, 0, 1],
    [0, 1, 0.85], [0, 1, 0.15], [0, -1, 0.85], [0, -1, 0.15]];
  var DISTS = [46, 78, 114, 158, 212, 272, 340];

  function calloutText(s, bt) {
    return {
      l1: pad2(s.idx) + ' ' + s.player + ' · ' + s.ability_label,
      l2: s.hit_rounds + '/' + s.team_rounds + ' · ' + pct(s.team_rate) + ' vs ' + pct(s.league_rate) + ' league',
      l3: bt && s.eval_status ? s.eval_hits + '/' + s.eval_rounds + ' ' + statusWord(s) : ''
    };
  }

  function placeOnce(sigs, bt, base) {
    var marks = [], fixed = [], segs = [], placed = [], leaders = [], out = {}, fails = 0, total = 0;
    sigs.forEach(function (s, i) {
      marks.push({ x: s.x, y: s.y, own: i, mk: true });
      if (s.ray) segs.push(s.ray);
      if (bt && hasShift(s)) {
        var g = shiftGeom(s, base);
        marks.push({ x: s.ex, y: s.ey, own: i, mk: false });
        fixed.push(g.tl);
        segs.push(g.seg);
      }
    });
    sigs.forEach(function (s, si) {
      var T = calloutText(s, bt), cx = s.x, cy = s.y;
      var w = Math.max(T.l1.length * 11.5, T.l2.length * 10.3, T.l3.length * 9.1) + 24, h = 56, tall = h + (T.l3 ? 28 : 0);
      var best = null, bs = Infinity, fb = null, fs = Infinity;
      DISTS.forEach(function (dist) {
        DIRS.forEach(function (d, k) {
          var ax = cx + d[0] * dist, ay = cy + d[1] * dist;
          var r = { x: ax - w * d[2], y: d[1] > 0 ? ay : d[1] < 0 ? ay - tall : ay - tall / 2, w: w, h: tall };
          if (r.x < -30 || r.y < -30 || r.x + r.w > 1030 || r.y + r.h > 1008) return;
          var j, m;
          for (j = 0; j < placed.length; j++) if (intersects(r, placed[j], 10)) return;
          for (j = 0; j < fixed.length; j++) if (intersects(r, fixed[j], 6)) return;
          for (j = 0; j < segs.length; j++) if (segHitsRect(segs[j], r, 10)) return;
          for (m = 0; m < marks.length; m++) {
            if (Math.hypot(clamp(marks[m].x, r.x, r.x + r.w) - marks[m].x, clamp(marks[m].y, r.y, r.y + r.h) - marks[m].y) < 40) return;
          }
          var nx = clamp(cx, r.x, r.x + r.w), ny = clamp(cy, r.y, r.y + tall);
          var dx = nx - cx, dy = ny - cy, len = Math.hypot(dx, dy) || 1;
          var lead = { x1: cx + dx / len * 25, y1: cy + dy / len * 25, x2: nx, y2: ny };
          var strict = true;
          // the leader keeps 45 units clear of every other mark and reveal target
          for (m = 0; m < marks.length && strict; m++) {
            if (marks[m].mk && marks[m].own === si) continue;
            if (segDist(marks[m].x, marks[m].y, cx, cy, nx, ny) < 45) strict = false;
          }
          for (j = 0; j < placed.length && strict; j++) if (segHitsRect(lead, placed[j], 4)) strict = false;
          for (j = 0; j < fixed.length && strict; j++) if (segHitsRect(lead, fixed[j], 2)) strict = false;
          for (j = 0; j < segs.length && strict; j++) if (segsCross(lead, segs[j])) strict = false;
          for (j = 0; j < leaders.length && strict; j++) {
            if (segsCross(lead, leaders[j]) || segHitsRect(leaders[j], r, 4)) strict = false;
          }
          var sc = dist + len * 0.4 + k * 2;
          base.forEach(function (l) {
            var ov = rectOv(r, l.rect);
            if (ov) sc += (l.hard ? 800 : 220) * Math.min(1, ov / (l.rect.w * l.rect.h) + 0.3);
            if (l.hard && segHitsRect(lead, l.rect, 2)) sc += 600;
          });
          if (strict) { if (sc < bs) { bs = sc; best = { r: r, lead: lead }; } }
          else if (sc < fs) { fs = sc; fb = { r: r, lead: lead }; }
        });
      });
      var pick = best || fb;
      total += best ? bs : (fb ? fs + 5000 : 20000);
      if (!best) fails++;
      if (!pick) {
        var rr = { x: clamp(cx + 48, -30, 1030 - w), y: clamp(cy - 90, -30, 1008 - tall), w: w, h: tall };
        var nx2 = clamp(cx, rr.x, rr.x + rr.w), ny2 = clamp(cy, rr.y, rr.y + tall), l2 = Math.hypot(nx2 - cx, ny2 - cy) || 1;
        pick = { r: rr, lead: { x1: cx + (nx2 - cx) / l2 * 25, y1: cy + (ny2 - cy) / l2 * 25, x2: nx2, y2: ny2 } };
      }
      placed.push(pick.r);
      leaders.push(pick.lead);
      // pre-match the box is two lines tall and hugs the leader end; the reveal adds a result line and fills the reserved rect
      var growUp = !!T.l3 && Math.abs(pick.lead.y2 - (pick.r.y + tall)) < 0.01;
      out[s.id] = { r: pick.r, lead: pick.lead, T: T, h: h, tall: tall, boxY: growUp ? pick.r.y + 28 : pick.r.y };
    });
    return { by: out, placed: placed, leaders: leaders, fails: fails, total: total };
  }
  // Greedy placement depends on order: try every order (first + reversed beyond 4 signals) and keep the cleanest.
  function placeLabels(sigs, bt, base) {
    var orders = [];
    function perm(a, k) {
      if (k === a.length) { orders.push(a.slice()); return; }
      for (var i = k; i < a.length; i++) {
        var t = a[k]; a[k] = a[i]; a[i] = t; perm(a, k + 1); t = a[k]; a[k] = a[i]; a[i] = t;
      }
    }
    if (sigs.length <= 4) perm(sigs.slice(), 0); else orders.push(sigs.slice(), sigs.slice().reverse());
    var best = null;
    orders.forEach(function (o) {
      var r = placeOnce(o, bt, base);
      if (!best || r.fails < best.fails || (r.fails === best.fails && r.total < best.total)) best = r;
    });
    return best;
  }

  /* ---------- SVG map ---------- */
  function renderMap(model) {
    // bt reserves room for the held-out result so the layout never jumps; rv draws it, and only once revealed
    var b = model.brief, g = mapGeo(b.map_name), bt = isBacktest(b), rv = bt && state.reveal, sigs = model.signals;
    var s = [], i;
    s.push('<defs>' +
      (rv ? '<marker id="ah-shift" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto"><path d="M0 0L10 5L0 10z" fill="' + VERM + '"/></marker>' : '') +
      '<marker id="ah-aim" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0L10 5L0 10z" fill="' + COBALT + '"/></marker>' +
      '</defs>');
    s.push('<rect x="-55" y="-55" width="1110" height="1110" fill="' + PAPER + '"/>');

    // neat line, 5 m cell ticks and registration crosses (every 4 cells)
    var gr = ['<g class="grid" stroke="' + RULE + '" stroke-width="1" fill="none">',
      '<rect x="-54.5" y="-54.5" width="1109" height="1109"/>'], d = [];
    g.gx.forEach(function (o) {
      var t = o.major ? 11 : 5;
      d.push('M' + f1(o.p) + ' -54.5v' + t + 'M' + f1(o.p) + ' 1054.5v-' + t);
    });
    g.gy.forEach(function (o) {
      var t = o.major ? 11 : 5;
      d.push('M-54.5 ' + f1(o.p) + 'h' + t + 'M1054.5 ' + f1(o.p) + 'h-' + t);
    });
    g.gx.forEach(function (ox) {
      if (!ox.major) return;
      g.gy.forEach(function (oy) {
        if (oy.major) d.push('M' + f1(ox.p - 6) + ' ' + f1(oy.p) + 'h12M' + f1(ox.p) + ' ' + f1(oy.p - 6) + 'v12');
      });
    });
    gr.push('<path d="' + d.join('') + '"/></g>');
    s.push(gr.join(''));

    // walkable floor: figure on paper ground, wall blocks carved out by the even-odd rule
    s.push('<path class="floor" d="' + g.path + '" fill="' + FLOOR + '" fill-rule="evenodd" stroke="' + LINE + '" stroke-width="1.6" stroke-linejoin="round"/>');
    g.sites.forEach(function (o) {
      s.push('<polygon points="' + polyPoints(o.pts) + '" fill="none" stroke="' + INK2 + '" stroke-width="1.1" stroke-dasharray="7 5" opacity="0.7"/>');
    });
    g.spawns.forEach(function (o) {
      s.push('<polygon points="' + polyPoints(o.pts) + '" fill="none" stroke="' + INK2 + '" stroke-width="1" opacity="0.6"/>');
    });

    // routine / league-default casts: taupe ink smudges
    s.push('<g class="noise-layer">');
    model.noise.forEach(function (n) {
      var r = 10 + 4 * (n.team_rate || 0);
      s.push('<g class="nzg" data-mark="' + esc(n.id) + '"><circle class="nz-halo" cx="' + f1(n.x) + '" cy="' + f1(n.y) + '" r="' + f1(r + 6) + '"/>' +
        '<circle class="nz" cx="' + f1(n.x) + '" cy="' + f1(n.y) + '" r="' + f1(r) + '"/></g>');
    });
    s.push('</g>');

    // base labels, drawn above the noise layer with a paper halo
    var marks = [];
    sigs.forEach(function (c) { marks.push({ x: c.x, y: c.y }); if (bt && hasShift(c)) marks.push({ x: c.ex, y: c.ey }); });
    var base = [];
    g.sites.forEach(function (o) {
      var p = glyphSpot(o, g.rings, marks);
      base.push({ kind: 'glyph', txt: o.k, x: p[0], y: p[1], hard: true, rect: { x: p[0] - 36, y: p[1] - 40, w: 72, h: 80 } });
    });
    g.labels.forEach(function (l) {
      if (/^[ABC]\s+SITE$/i.test(l.text)) return;                 // the big site letter already names the site
      var sp = /spawn/i.test(l.text);
      var txt = sp ? (/^attacker/i.test(l.text) ? 'ATK SPAWN' : 'DEF SPAWN') : l.text.toUpperCase();
      var w = txt.length * (sp ? 11 : 10.4) + 6;
      var x = clamp(l.x, 48 + w / 2, 952 - w / 2), y = clamp(l.y, 48, 952);
      // secondary callouts: left end, centre and right end must all sit on walkable floor
      if (!sp && ![x - w / 2 + 4, x, x + w / 2 - 4].every(function (px) { return inFootprint(g.rings, px, y - 5); })) return;
      base.push({ kind: sp ? 'sp' : 'ml', txt: txt, x: x, y: y, hard: sp, rect: { x: x - w / 2, y: y - 14, w: w, h: 20 } });
    });

    var place = placeLabels(sigs, bt, base), shifts = {};
    if (bt) sigs.forEach(function (c) {
      if (hasShift(c)) shifts[c.id] = shiftGeom(c, base, { rects: place.placed, leaders: place.leaders, marks: marks });
    });
    var always = place.placed.slice(), alwaysSeg = place.leaders.slice(), rvRects = [], rvSeg = [];
    sigs.forEach(function (c) { if (c.ray) alwaysSeg.push(c.ray); });
    Object.keys(shifts).forEach(function (k) { rvRects.push(shifts[k].badge, shifts[k].tl); rvSeg.push(shifts[k].seg); });
    function covered(l, rects, segs) {
      return rects.some(function (r) { return rectOv(l.rect, r) > 0; }) ||
        segs.some(function (sg) { return segHitsRect(sg, l.rect, 3); });
    }
    function nearMark(l) {
      return marks.some(function (p) {
        return Math.hypot(clamp(p.x, l.rect.x, l.rect.x + l.rect.w) - p.x, clamp(p.y, l.rect.y, l.rect.y + l.rect.h) - p.y) < 28;
      });
    }
    s.push('<g class="base-labels">');
    base.forEach(function (l) {
      if (l.kind === 'glyph') {
        s.push('<text class="site-glyph" x="' + f1(l.x) + '" y="' + f1(l.y) + '" text-anchor="middle" dominant-baseline="central" font-size="62">' + esc(l.txt) + '</text>');
        return;
      }
      if (l.kind === 'sp') {
        s.push('<text class="sp" x="' + f1(l.x) + '" y="' + f1(l.y) + '" text-anchor="middle" font-size="17">' + esc(l.txt.slice(0, 3)) + '<tspan class="sp-x">' + esc(l.txt.slice(3)) + '</tspan></text>');
        return;
      }
      if (covered(l, always, alwaysSeg) || nearMark(l)) return;   // never under a callout, leader or mark
      if (rv && covered(l, rvRects, rvSeg)) return;
      s.push('<text class="ml" x="' + f1(l.x) + '" y="' + f1(l.y) + '" text-anchor="middle" font-size="16">' + esc(l.txt) + '</text>');
    });
    s.push('</g>');
    s.push('<text class="plate-note" x="-40" y="1036" font-size="14">' + esc(b.map_name.toUpperCase()) + ' · ORIGINAL VECTOR FOOTPRINT · 5M CELLS · NOT TO SCALE</text>');

    // cast aim direction rays
    sigs.forEach(function (c) {
      if (!c.ray) return;
      s.push('<line class="ray" x1="' + f1(c.ray.x1) + '" y1="' + f1(c.ray.y1) + '" x2="' + f1(c.ray.x2) + '" y2="' + f1(c.ray.y2) + '" stroke="' + COBALT + '" stroke-width="2" stroke-dasharray="8 6" marker-end="url(#ah-aim)"/>');
    });

    // held-out result: shift vector to where the setup moved
    if (rv) {
      s.push('<g class="rv-layer">');
      sigs.forEach(function (c) {
        var sg = shifts[c.id];
        if (!sg) return;
        s.push('<line x1="' + f1(sg.seg.x1) + '" y1="' + f1(sg.seg.y1) + '" x2="' + f1(sg.seg.x2) + '" y2="' + f1(sg.seg.y2) + '" stroke="' + VERM + '" stroke-width="2.5" stroke-dasharray="10 7" marker-end="url(#ah-shift)"/>' +
          '<circle cx="' + f1(c.ex) + '" cy="' + f1(c.ey) + '" r="18" fill="' + SHEET + '" fill-opacity="0.6" stroke="' + VERM + '" stroke-width="2" stroke-dasharray="5 4"/>' +
          '<circle cx="' + f1(c.ex) + '" cy="' + f1(c.ey) + '" r="3.5" fill="' + VERM + '"/>' +
          '<g class="sh-badge"><rect x="' + f1(sg.badge.x) + '" y="' + f1(sg.badge.y) + '" width="' + f1(sg.badge.w) + '" height="26" fill="' + SHEET + '" stroke="' + VERM + '" stroke-width="1.2"/>' +
          '<text x="' + f1(sg.badge.x + 8) + '" y="' + f1(sg.badge.y + 18) + '" font-size="15" font-weight="600" fill="' + VERM + '">' + esc(sg.txt) + '</text>' +
          '<text class="halo" x="' + f1(sg.tl.x + sg.tl.w / 2) + '" y="' + f1(sg.tl.y + 15) + '" text-anchor="middle" font-size="14" font-weight="600" fill="' + VERM + '">' + esc(sg.name) + '</text></g>');
      });
      s.push('</g>');
    }

    // leaders + keynote boxes; the held-out result is line 1 of the box, coloured text on paper
    sigs.forEach(function (c) {
      var P = place.by[c.id], r = P.r, ld = P.lead, T = P.T, id = esc(c.id), res = rv && T.l3;
      var by = res ? r.y : P.boxY, ty = res ? r.y + 28 : P.boxY, sc = statusColor(c);
      s.push('<line class="ldr" data-mark="' + id + '" x1="' + f1(ld.x1) + '" y1="' + f1(ld.y1) + '" x2="' + f1(ld.x2) + '" y2="' + f1(ld.y2) + '"/>');
      s.push('<g class="lbl" data-mark="' + id + '">' +
        '<rect x="' + f1(r.x) + '" y="' + f1(by) + '" width="' + f1(r.w) + '" height="' + (res ? P.tall : P.h) + '"/>' +
        (res ? '<text x="' + f1(r.x + 12) + '" y="' + f1(r.y + 22) + '" font-size="17" font-weight="700" letter-spacing="0.5" fill="' + sc + '">' + esc(T.l3) + '</text>' : '') +
        '<text x="' + f1(r.x + 12) + '" y="' + f1(ty + 23) + '" font-size="19" font-weight="600" fill="' + INK + '"><tspan fill="' + COBALT + '" font-weight="700">' + pad2(c.idx) + '</tspan>' + esc(T.l1.slice(2)) + '</text>' +
        '<text x="' + f1(r.x + 12) + '" y="' + f1(ty + 45) + '" font-size="17" fill="' + INK2 + '">' + esc(T.l2) + '</text></g>');
      if (!res) return;
      // shape carries the result, not hue: HIT = solid double ring, ADAPTED = hollow diamond with a cross
      var x = c.x, y = c.y;
      if (c.eval_status === 'confirmed') {
        s.push('<g class="rv-layer"><g class="rv-d"><circle cx="' + f1(x) + '" cy="' + f1(y) + '" r="30.5" fill="none" stroke="' + sc + '" stroke-opacity="0.16" stroke-width="7"/>' +
          '<circle cx="' + f1(x) + '" cy="' + f1(y) + '" r="27" fill="none" stroke="' + sc + '" stroke-width="2.5"/>' +
          '<circle cx="' + f1(x) + '" cy="' + f1(y) + '" r="34" fill="none" stroke="' + sc + '" stroke-width="2.5"/></g>' +
          '<g class="rv-m"><circle cx="' + f1(x) + '" cy="' + f1(y) + '" r="29" fill="none" stroke="' + sc + '" stroke-width="2.2"/>' +
          '<circle cx="' + f1(x) + '" cy="' + f1(y) + '" r="33.5" fill="none" stroke="' + sc + '" stroke-width="2.2"/></g></g>');
      } else {
        s.push('<g class="rv-layer"><g class="rv-d"><path d="M' + f1(x) + ' ' + f1(y - 38) + 'l38 38l-38 38l-38 -38z" fill="none" stroke="' + sc + '" stroke-width="2.5" stroke-linejoin="miter"/>' +
          '<path d="M' + f1(x - 17) + ' ' + f1(y - 17) + 'l34 34M' + f1(x + 17) + ' ' + f1(y - 17) + 'l-34 34" stroke="' + sc + '" stroke-width="2.5"/></g>' +
          '<path class="rv-m" d="M' + f1(x) + ' ' + f1(y - 38) + 'l38 38l-38 38l-38 -38z" fill="none" stroke="' + sc + '" stroke-width="4"/></g>');
      }
    });

    // signal marks on top. Solid target = Signature, open target = Notably elevated; numbered disc on phones
    sigs.forEach(function (c) {
      var cx = c.x, cy = c.y, solid = isSolid(c), tier = tierOf(c);
      s.push('<g class="mk" data-mark="' + esc(c.id) + '" tabindex="0" role="button" aria-label="' + esc(pad2(c.idx) + ' ' + c.player + ' ' + c.ability_label + ', ' + c.callout + (tier ? ', ' + tier.name : '')) + '">' +
        '<circle class="hit" cx="' + f1(cx) + '" cy="' + f1(cy) + '" r="30"/>' +
        '<circle class="sel-ring" cx="' + f1(cx) + '" cy="' + f1(cy) + '" r="25" fill="none" stroke="' + INK + '" stroke-width="1.5" stroke-dasharray="4 4"/>' +
        '<g class="tg"><circle cx="' + f1(cx) + '" cy="' + f1(cy) + '" r="13" fill="' + (solid ? COBALT : SHEET) + '" stroke="' + COBALT + '" stroke-width="3"/>' +
        '<path d="M' + f1(cx - 22) + ' ' + f1(cy) + 'h14M' + f1(cx + 8) + ' ' + f1(cy) + 'h14M' + f1(cx) + ' ' + f1(cy - 22) + 'v14M' + f1(cx) + ' ' + f1(cy + 8) + 'v14" stroke="' + COBALT + '" stroke-width="2"/>' +
        (solid ? '' : '<circle cx="' + f1(cx) + '" cy="' + f1(cy) + '" r="3.5" fill="' + COBALT + '"/>') + '</g>' +
        '<g class="mi"><circle cx="' + f1(cx) + '" cy="' + f1(cy) + '" r="25" fill="' + (solid ? COBALT : SHEET) + '" stroke="' + (solid ? SHEET : COBALT) + '" stroke-width="' + (solid ? 3 : 5) + '"/>' +
        '<text x="' + f1(cx) + '" y="' + f1(cy) + '" text-anchor="middle" dominant-baseline="central" font-size="29" font-weight="700" fill="' + (solid ? SHEET : COBALT) + '" letter-spacing="-1.5">' + pad2(c.idx) + '</text></g></g>');
    });

    // phones have no keynote boxes, so the result word sits beside each disc on its clearest side
    if (rv) {
      var tags = [], pts = marks.slice();
      sigs.forEach(function (c) {
        if (!c.eval_status) return;
        var txt = statusWord(c), w = txt.length * 21 + 8, best = null, bs = Infinity;
        [[44, -16], [-44 - w, -16], [-w / 2, 44], [-w / 2, -74]].forEach(function (o, k) {
          var q = { x: c.x + o[0], y: c.y + o[1], w: w, h: 32 }, cost = k;
          if (q.x < -40 || q.x + q.w > 1040 || q.y < -40 || q.y + q.h > 1040) cost += 1000;
          pts.forEach(function (p) {
            if (p.x === c.x && p.y === c.y) return;
            if (Math.hypot(clamp(p.x, q.x, q.x + q.w) - p.x, clamp(p.y, q.y, q.y + q.h) - p.y) < 56) cost += 100;
          });
          tags.forEach(function (t) { if (intersects(q, t, 6)) cost += 100; });
          rvSeg.forEach(function (sg) { if (segHitsRect(sg, q, 4)) cost += 100; });
          base.forEach(function (l) { if (l.hard && rectOv(q, l.rect)) cost += 40; });
          if (cost < bs) { bs = cost; best = q; }
        });
        tags.push(best);
        s.push('<text class="rv-tag halo" x="' + f1(best.x + 4) + '" y="' + f1(best.y + 25) + '" font-size="32" font-weight="700" fill="' + statusColor(c) + '">' + esc(txt) + '</text>');
      });
    }
    $('#map').innerHTML = s.join('');
  }

  /* ---------- plate furniture: title block, legend, telemetry ---------- */
  function renderTitleblock(model) {
    var b = model.brief, m = state.bundle.maps[b.map_name];
    var rows = [
      ['Plate', esc(pad2(state.briefIdx + 1) + ' / ' + pad2(state.bundle.briefs.length))],
      ['Subject', esc(b.team_name) + '<br>' + esc(SIDE_TEXT[b.side] || b.side)],
      ['Sample', b.cards.length ? esc(b.cards[0].total_map_series_count + ' maps') + '<br>' + esc(m.game_count + ' league') : esc(m.game_count + ' league maps')],
      ['Data as of', esc(b.cutoff_date || 'All maps on file')]
    ];
    $('#titleblock').innerHTML =
      '<p class="tb-title"><span class="tb-map">' + esc(cap(b.map_name)) + '</span><span class="tb-sub">Tactical plate ' + pad2(state.briefIdx + 1) + '</span></p>' +
      '<dl>' + rows.map(function (r) { return '<div><dt>' + esc(r[0]) + '</dt><dd>' + r[1] + '</dd></div>'; }).join('') + '</dl>';
  }

  function renderLegend(model) {
    var b = model.brief, sigs = model.signals, items = [], sc;
    function target(solid) {
      return '<svg viewBox="0 0 22 14"><circle cx="11" cy="7" r="4.6" fill="' + (solid ? COBALT : 'none') + '" stroke="' + COBALT + '" stroke-width="1.8"/>' +
        (solid ? '' : '<circle cx="11" cy="7" r="1.5" fill="' + COBALT + '"/>') + '<path d="M1 7h4M17 7h4" stroke="' + COBALT + '" stroke-width="1.4"/></svg>';
    }
    var rays = sigs.filter(function (c) { return c.ray; });
    Object.keys(TIER).forEach(function (k) {
      if (sigs.some(function (c) { return c.classification === k; })) items.push([target(k === 'signature_tendency'), TIER[k].name + ': ' + TIER[k].bar, '']);
    });
    if (model.noise.length) items.push(['<svg viewBox="0 0 22 14"><circle cx="11" cy="7" r="6.5" fill="#7A756B" opacity="0.14"/><circle cx="11" cy="7" r="4" fill="#7A756B" opacity="0.62"/></svg>', 'Routine / league default', 'nzl']);
    if (rays.length) items.push(['<svg viewBox="0 0 22 14"><line x1="1" y1="7" x2="20" y2="7" stroke="' + COBALT + '" stroke-width="1.6" stroke-dasharray="4 3"/></svg>', 'Cast aim direction (landing unknown)', '']);
    if (isBacktest(b) && state.reveal) {
      sc = TEAL;
      if (sigs.some(function (c) { return c.eval_status === 'confirmed'; })) items.push(['<svg viewBox="0 0 22 14"><circle cx="11" cy="7" r="3.4" fill="none" stroke="' + sc + '" stroke-width="1.4"/><circle cx="11" cy="7" r="6" fill="none" stroke="' + sc + '" stroke-width="1.4"/></svg>', fmtDate(b.eval_date) + ' HIT · confirmed', '']);
      sc = VERM;
      if (sigs.some(hasShift)) items.push(['<svg viewBox="0 0 22 14"><path d="M7 1l6 6l-6 6l-6 -6z" fill="none" stroke="' + sc + '" stroke-width="1.4"/><path d="M4.5 4.5l5 5M9.5 4.5l-5 5" stroke="' + sc + '" stroke-width="1.2"/><line x1="14" y1="7" x2="22" y2="7" stroke="' + sc + '" stroke-width="1.6" stroke-dasharray="3 2"/></svg>', fmtDate(b.eval_date) + ' ADAPTED · shift vector', '']);
    }
    $('#legend').innerHTML = items.map(function (i) { return '<li' + (i[2] ? ' class="' + i[2] + '"' : '') + '>' + i[0] + '<span>' + esc(i[1]) + '</span></li>'; }).join('');
  }

  function renderInspector() {
    var id = state.hov || state.sel, el = $('#inspector');
    var it = id && state.model.byId[id];
    if (!it) {
      el.innerHTML = '<p class="idle">Select a mark, an index row or a dossier entry to read it here. Marks are 5 m cast-origin cells; nothing shows where an ability landed.</p>';
      return;
    }
    var win = WINDOW_TEXT[it.time_window];
    var series = it.series_count != null
      ? it.series_count + ' of ' + it.roster_series_count + ' roster maps · ' + plural(it.total_map_series_count, 'map') + ' on file'
      : 'aggregate over ' + cap(state.model.brief.map_name) + ' maps';
    if (it.idx && tierOf(it)) series = tierOf(it).name + ' · ' + series;
    var note = it.ray ? AIM_NOTE.projectile_ray : it.aim_vector_mode && it.aim_vector_mode !== 'projectile_ray' ? AIM_NOTE[it.aim_vector_mode] : 'Origin cell only. Aim direction and landing spot are unknown.';
    var tag = it.classification === 'league_default' ? ' <span class="stamp">League default</span>' : '';
    el.innerHTML =
      '<p class="insp-row"><span class="insp-id" style="color:' + (it.idx ? COBALT : INK3) + '">' + (it.idx ? pad2(it.idx) : '··') + '</span>' +
      '<span class="insp-v"><b>' + esc((it.player ? it.player + ' · ' : '') + cap(it.agent) + ' · ' + it.ability_label) + '</b></span>' +
      '<span class="insp-v">' + esc(it.callout) + (win ? ' · ' + esc(win) : '') + '</span>' +
      '<span class="insp-v num">' + it.hit_rounds + '/' + it.team_rounds + ' · ' + pct(it.team_rate) + ' vs ' + pct(it.league_rate) + ' league' + tag + '</span>' +
      '</p><p class="insp-note"><span class="num">' + esc(series) + '</span> · ' + esc(note) + '</p>';
  }

  /* ---------- lede column ---------- */
  function smallStamp(c) {
    return c.team_rounds < 15 ? '<i class="small-n">small sample · n=' + c.team_rounds + '</i>' : '';
  }
  function ctxText(b, model) {
    var sn = b.sniper_card;
    if (b.team_name !== 'Cloud9 GC' || b.mode === 'self_scout' || !sn || model.signals.length) {
      var ctx = tidy(b.matchup_context);
      // the held-out score stays out of the page until the reveal
      return isBacktest(b) && !state.reveal ? ctx.replace(/[A-Za-z]+ \d+[–-]\d+,\s*/g, '') : ctx;
    }
    return plural(sn.map_series_count, 'map') + ' on file on ' + cap(b.map_name) + ' · no habit clears either prep bar · ' + sn.player + ' opening sniper ' + pct1(sn.opening_rounds / sn.team_rounds) +
      ' (' + ord(Math.round(sn.percentile)) + ' pct' + (sn.map_series_count <= 3 ? ', small sample' : '') + ')';
  }
  function jumpHtml() {
    var m = state.bundle.meta;
    return '<p class="v-jump"><a class="link" href="#algorithm-proof">Across ' + num(m.corpus_stats.valid_series_count) + ' series: ' + pp1(m.rolling_backtest.by_tier.focus_combined.mean_realized_lift) + ' out-of-sample lift →</a></p>';
  }
  // Pre-match the verdict is sealed; the held-out numbers are written into the page only after the reveal.
  function verdictHtml(model) {
    var b = model.brief, conf = [], adapt = [];
    if (!state.reveal) {
      return '<section class="verdict"><div class="v-num"><span class="v-of">?/' + model.signals.length + '</span></div>' +
        '<div><p class="kicker">Held-out verdict · sealed</p><p class="v-txt">This brief was frozen on ' + esc(fmtDate(b.cutoff_date)) + '. The ' + esc(fmtDate(b.eval_date)) + ' match was never shown to it. ' +
        '<button type="button" class="link" data-reveal-go>Reveal the result →</button></p></div>' + jumpHtml() + '</section>';
    }
    model.signals.forEach(function (c) {
      if (c.eval_status === 'confirmed') conf.push(c);
      else if (c.eval_status === 'adapted') adapt.push(c);
    });
    var parts = [];
    if (conf.length) parts.push('<span class="t-teal">' + plural(conf.length, 'setup') + ' confirmed (' + conf.map(function (c) { return c.eval_hits + '/' + c.eval_rounds; }).join(', ') + ')</span>');
    if (adapt.length) parts.push('<span class="t-verm">' + adapt.length + ' adapted ' + adapt.map(function (c) { return c.shift_meters != null ? Math.round(c.shift_meters) + ' m' : '?'; }).join(', ') + ' away</span>');
    return '<section class="verdict">' +
      '<div class="v-num"><span class="t-teal">' + conf.length + '</span><span class="v-of">/' + model.signals.length + '</span></div>' +
      '<div><p class="kicker">Held-out verdict</p><p class="v-txt">' + esc(fmtDate(b.cutoff_date) + ' brief vs ' + fmtDate(b.eval_date) + ' match (' + scoreLine(b) + '): ') + parts.join('; ') + '.</p></div>' + jumpHtml() + '</section>';
  }
  // Second headline slot for the briefs without a held-out match: the one number worth remembering.
  function keyStatHtml(model) {
    var b = model.brief, c = model.signals[0], s = b.sniper_card;
    if (c) {
      return '<section class="verdict stack"><p class="kicker">Our own tell' + (tierOf(c) ? ' · ' + esc(tierOf(c).name) : '') + '</p>' +
        '<div class="v-num"><span class="t-cobalt">' + pct(c.team_rate) + '</span><span class="v-vs">vs</span><span class="v-of">' + pct(c.league_rate) + '</span></div>' +
        '<p class="v-txt">' + esc(c.player + ' · ' + c.ability_label + ' from ' + c.callout + ', ' + (WINDOW_TEXT[c.time_window] || c.time_window)) + ': ' + c.hit_rounds + ' of ' + c.team_rounds + ' ' + esc((SIDE_TEXT[c.side] || '').toLowerCase()) + ' rounds. The league runs it in ' + pct(c.league_rate) + '.</p>' + jumpHtml() + '</section>';
    }
    if (!s) return '';
    var small = s.map_series_count <= 3;
    return '<section class="verdict stack"><p class="kicker">Opening sniper rate' + (small ? ' <i class="small-n">small sample · ' + plural(s.map_series_count, 'map') + '</i>' : '') + '</p>' +
      '<div class="v-num"><span>' + pct1(s.opening_rounds / s.team_rounds) + '</span><span class="v-vs">vs</span><span class="v-of">' + pct1(s.median) + '</span></div>' +
      '<p class="v-txt">' + esc(s.player) + ': ' + s.opening_rounds + ' of ' + s.team_rounds + ' rounds, ' + ord(Math.round(s.percentile)) + ' percentile of ' + s.league_teams + ' teams on ' + esc(cap(b.map_name)) + ' (league median ' + pct1(s.median) + '). ' +
      (small ? 'Only ' + plural(s.map_series_count, 'map') + ' on file: a lead for VOD review, not a habit.' : plural(s.map_series_count, 'map') + ' on file.') + '</p>' + jumpHtml() + '</section>';
  }
  function renderLede(model) {
    var b = model.brief, bt = isBacktest(b), rv = bt && state.reveal;
    var html = '<header class="lede-head">' +
      '<p class="kicker"><span class="k-no">Brief ' + pad2(state.briefIdx + 1) + '</span>' + (bt ? 'Opponent Backtest' : 'Self-Scout Audit') + '</p>' +
      '<h2 class="lede-title">' + esc(b.team_name) + '</h2>' +
      '<p class="lede-sub">' + esc(b.label.split(' · ').slice(1).join(' · ')) + '</p>' +
      '<p class="deck">' + esc(ctxText(b, model)) + '</p></header>';

    html += '<section class="count-block"><p class="kicker">Naive habits → prep signals</p>' +
      '<div id="dn-head" aria-live="polite"></div>' +
      '<p class="gloss">1 habit = same player, same utility, same 5 m zone, same round phase.</p></section>';

    html += bt ? verdictHtml(model) : keyStatHtml(model);

    html += '<section class="sig-index"><p class="kicker">Signal index' + (model.signals.length ? '<span class="k-hint">select a row to locate it · pp = percentage points above league</span>' : '') + '</p>';
    if (model.signals.length) {
      html += '<ol>' + model.signals.map(function (c) {
        return '<li><button type="button" class="ix-row" data-mark="' + esc(c.id) + '">' +
          '<span class="ix-no">' + pad2(c.idx) + '</span>' +
          '<span class="ix-name">' + esc(c.player + ' · ' + c.ability_label) + '<span class="ix-call">' + esc(c.callout + ' · ' + (WINDOW_TEXT[c.time_window] || c.time_window)) + '</span></span>' +
          '<span class="ix-val num">' + (rv && c.eval_status
            ? '<span style="color:' + statusColor(c) + '"><b>' + c.eval_hits + '/' + c.eval_rounds + ' ' + esc(statusWord(c)) + '</b><span class="ix-lift">' + esc(fmtDate(b.eval_date)) + ' held-out rounds</span></span>'
            : '<b>' + ppRounded(c.team_rate, c.league_rate) + '</b>') +
          '</span></button></li>';
      }).join('') + '</ol>';
    } else {
      html += '<p class="ix-empty">No habit clears either prep bar on this map (' + plural(b.cards[0].total_map_series_count, 'map') + ' on file). The sniper context and the routine items below are the honest read.</p>';
    }
    html += '</section>';
    $('#summary').innerHTML = html;
  }

  /* ---------- dossier body ---------- */
  function outcomeHtml(c, b) {
    if (c.eval_status == null) return '';
    var word = c.eval_status === 'adapted' ? 'Adapted' : c.eval_status === 'confirmed' ? 'Confirmed' : 'Partial';
    var txt = '<span class="e-out-k">' + esc(fmtDate(b.eval_date)) + ' held-out</span>' +
      '<span class="num">' + c.eval_hits + '/' + c.eval_rounds + ' rounds · ' + pct(c.eval_rate) + '</span>' +
      '<span class="stamp ' + (c.eval_status === 'confirmed' ? 'teal' : 'verm') + '">' + word + '</span>';
    if (hasShift(c) && c.shift_meters != null) txt += '<span>moved ' + Math.round(c.shift_meters) + ' m to ' + esc(c.eval_callout) + '</span>';
    return '<span class="e-out">' + txt + '</span>';
  }
  function entryHtml(c, b, rv) {
    return '<button type="button" class="entry" data-mark="' + esc(c.id) + '">' +
      '<span class="e-no">' + pad2(c.idx) + '</span>' +
      '<span class="e-body"><span class="e-name">' + esc(c.player) + '<span class="e-agent">' + esc(cap(c.agent) + ' · ' + c.ability_label) + '</span></span>' +
      '<span class="e-call">' + (tierOf(c) ? '<span class="e-tier">' + esc(tierOf(c).name) + '</span>' : '') + esc(c.callout) + ' · ' + esc(WINDOW_TEXT[c.time_window] || c.time_window) + ' · <span class="num">' + c.series_count + '/' + c.roster_series_count + '</span> roster maps ' + smallStamp(c) + '</span>' +
      '<span class="e-vod"><b>VOD check</b>' + esc(c.vod_hint) + '</span></span>' +
      '<span class="e-metric"><span class="e-ratio">' + c.hit_rounds + '/' + c.team_rounds + '</span>' +
      '<span class="e-rate">' + pct(c.team_rate) + ' vs ' + pct(c.league_rate) + ' league</span>' +
      '<span class="e-lift">' + ppRounded(c.team_rate, c.league_rate) + '</span></span>' +
      (rv ? outcomeHtml(c, b) : '') + '</button>';
  }
  function dontHtml(c) {
    var def = c.classification === 'league_default';
    return '<button type="button" class="dont-row" data-mark="' + esc(c.id) + '">' +
      '<span class="d-who"><span class="d-name">' + esc(c.player + ' · ' + cap(c.agent) + ' · ' + c.ability_label) + '</span>' +
      '<span class="d-call">' + esc(c.callout) + ' · ' + esc(WINDOW_TEXT[c.time_window] || c.time_window) + '</span></span>' +
      '<span class="d-metric num">' + c.hit_rounds + '/' + c.team_rounds + ' · ' + pct(c.team_rate) + ' vs ' + pct(c.league_rate) + ' league · ' + ppRounded(c.team_rate, c.league_rate) + '</span>' +
      '<span class="d-stamps">' + (def ? '<span class="stamp">League default</span>' : '<span class="stamp quiet">Routine</span>') + smallStamp(c) + '</span></button>';
  }

  function renderMain(model) {
    var b = model.brief, rv = isBacktest(b) && state.reveal, self = b.mode === 'self_scout', sigs = model.signals;
    var h1 = '<header class="sec-head"><p class="kicker">Section I</p><h2>' +
      (self && sigs.length ? 'Our Own Tell · ' + esc(cap(b.map_name) + ' ' + (SIDE_TEXT[sigs[0].side] || '')) : 'Prep Focus') + '</h2>' +
      '<p class="sec-deck">' + (!sigs.length
        ? 'Checked against the league baseline across ' + plural(b.cards[0].total_map_series_count, 'map') + ' on file.'
        : self
          ? 'The setup an opposing analyst would circle first, far above the league rate and so easy to prepare for.'
        : 'High-lift ' + esc(b.team_name) + ' habits ranked above league baseline, paired with priority VOD checks.') + '</p></header>';
    if (sigs.length) {
      h1 += '<div class="entries">' + sigs.map(function (c) { return entryHtml(c, b, rv); }).join('') + '</div>';
    } else {
      h1 += '<p class="empty">No habit clears either prep bar: ' + BOTH_BARS + ', across ≥3 maps. Both bars also need ≥15 rounds. ' +
        esc(b.team_name) + ' has ' + plural(b.cards[0].total_map_series_count, 'map') + ' on file on ' + esc(cap(b.map_name)) + ', and a sample that thin cannot support a claim. Nothing is promoted to fill the page.</p>';
    }
    $('#col-prep').innerHTML = h1;

    var list = model.dont.slice().sort(function (a, z) {
      var da = a.classification === 'league_default' ? 1 : 0, dz = z.classification === 'league_default' ? 1 : 0;
      return dz - da || z.team_rate - a.team_rate;
    });
    var h2 = '<header class="sec-head"><p class="kicker">Section II</p><h2>Don’t Over-Prep</h2>' +
      '<p class="sec-deck"><b>Defaults &amp; lower-priority noise.</b> A league default is something most teams run, so seeing it says nothing about this team. A routine cast is real but sits below both prep bars, so it earns a glance in VOD review, not a prep block.</p></header>';
    h2 += '<div class="dont-list">' + list.slice(0, DONT_VISIBLE).map(dontHtml).join('') + '</div>';
    if (list.length > DONT_VISIBLE) {
      h2 += '<details class="more"><summary>Show ' + (list.length - DONT_VISIBLE) + ' more lower-priority ' + (list.length - DONT_VISIBLE === 1 ? 'item' : 'items') + '</summary><div class="dont-list">' + list.slice(DONT_VISIBLE).map(dontHtml).join('') + '</div></details>';
    }
    var extra = model.noise.length - model.dont.length;
    if (extra > 0) h2 += '<p class="note">Plus <span class="num">' + extra + '</span> smaller routine casts, drawn as taupe marks on the plate when the filter is off.</p>';
    $('#col-dont').innerHTML = h2;
  }

  function renderProof(model) {
    var b = model.brief, m = state.bundle.meta, rb = m.rolling_backtest, t = rb.by_tier;
    var all = t.all_naive_habits, fc = t.focus_combined, ld = t.league_default, sn = b.sniper_card;
    // Habits that are neither focus signals nor league defaults. Tier means are per-prediction means,
    // so this tier's means are the weighted remainder of the three published tiers.
    var bn = all.predictions - fc.predictions - ld.predictions;
    function rest(k) { return (all[k] * all.predictions - fc[k] * fc.predictions - ld[k] * ld.predictions) / bn; }
    var below = { predictions: bn, mean_next_match_rate: rest('mean_next_match_rate'), mean_league_rate: rest('mean_league_rate') };
    below.mean_realized_lift = below.mean_next_match_rate - below.mean_league_rate;
    function row(name, sub, o, cls, tr) {
      return '<tr' + (tr ? ' class="' + tr + '"' : '') + '><td>' + name + '<span class="sub">n=' + num(o.predictions) + (sub ? ' · ' + sub : '') + '</span></td>' +
        '<td>' + pct1(o.mean_next_match_rate) + '</td><td class="c-lg">' + pct1(o.mean_league_rate) + '</td>' +
        '<td' + (cls ? ' class="' + cls + '"' : '') + '>' + pp1Diff(o.mean_next_match_rate, o.mean_league_rate) + '</td></tr>';
    }
    $('#algorithm-proof').innerHTML =
      '<p class="kicker">Algorithm proof · corpus-wide rolling backtest</p>' +
      '<h3>' + (isBacktest(b) ? 'Is ' + esc(b.team_name) + ' cherry-picked?' : 'Does this filter hold across the whole corpus?') + '</h3>' +
      '<p class="block-deck">The same brief was rebuilt for every team before every match day, using only maps played strictly before it, then scored against the held-out match.</p>' +
      '<p class="facts num">' + num(m.corpus_stats.valid_series_count) + ' valid series · ' + rb.unique_teams_evaluated + ' teams scored · ' + rb.unique_dates_evaluated + ' match days · ' + num(rb.evaluated_team_maps) + ' held-out team-maps</p>' +
      '<table class="rt"><thead><tr><th>Tier</th><th>Next match</th><th class="c-lg">League</th><th>Lift vs league</th></tr></thead><tbody>' +
      row('Focus signals', 'kept · ' + t.signature_tendency.predictions + ' ' + TIER.signature_tendency.name.toLowerCase() + ' + ' + t.notable_elevated.predictions + ' ' + TIER.notable_elevated.name.toLowerCase(), fc, 'pos') +
      row('Below prep bar', 'filtered', below, '') +
      row('League defaults', 'filtered', ld, 'nil') +
      row('All naive habits', num(fc.predictions) + ' + ' + num(bn) + ' + ' + num(ld.predictions), all, '', 'sum') +
      '</tbody></table>' +
      '<p class="punch">' + pct1(m.rolling_backtest.noise_reduction.noise_filtered_share) + ' of ' + num(all.predictions) + ' naive habits filtered out (' + num(bn) + ' + ' + num(ld.predictions) + '); the ' + num(fc.predictions) + ' kept signals run ' + pp1(fc.mean_realized_lift) + ' above league in the next match.</p>' +
      '<details class="proof-details"><summary>Definitions &amp; verification notes</summary>' +
      '<p class="note">Next match = share of held-out rounds in which the habit recurred. Lift vs league = next-match rate minus league rate, out of sample, in percentage points (pp). League defaults recur in ' + pct1(ld.mean_next_match_rate) + ' of next-match rounds yet sit ' + pp1(ld.mean_realized_lift) + ' against the league: no team specificity.</p>' +
      '<p class="note"><span class="num">' + rb.unique_teams_evaluated + '</span> teams scored = every team with ≥3 earlier maps on a map-side before a held-out match day.' +
      (sn ? ' The sniper context below ranks all <span class="num">' + sn.league_teams + '</span> teams with ' + esc(cap(b.map_name)) + ' on file, whether or not they were scored here.' : '') + '</p>' +
      (ORIENT_NOTE[b.map_name] ? '<p class="note">' + esc(ORIENT_NOTE[b.map_name]) + '</p>' : '') +
      '</details>';
  }

  function renderSelf(model) {
    var b = model.brief, h = state.bundle.self_scout_highlight, hb = null, hbIdx = -1, opIdx = -1, op = null;
    state.bundle.briefs.forEach(function (x, i) {
      if (x.id === h.brief_id) { hb = x; hbIdx = i; }
      if (opIdx < 0 && x.mode === 'opponent_backtest') { opIdx = i; op = x; }
    });
    var html = '<p class="kicker">Self-scout</p><h3>Our Own Tells (Cloud9 GC)</h3>';
    if (b.mode === 'self_scout') {
      html += '<p class="block-deck">This plate is the self-scout: ' + esc(h.player) + '’s ' + esc(cap(h.map_name) + ' ' + (SIDE_TEXT[h.side] || '').toLowerCase() + ' ' + h.ability_label) + ' is entry 01 in Section I.</p>' +
        (op ? '<button type="button" class="link" data-switch-brief="' + opIdx + '">Compare vs Opponent Backtest (' + esc(cap(op.map_name)) + ') →</button>' : '');
    } else if (b.team_name === 'Cloud9 GC') {
      // already a Cloud9 GC plate: one cross-reference line, not a second copy of another map's entry
      html += '<p class="block-deck">' + (model.signals.length ? '' : 'No ' + esc(cap(b.map_name)) + ' setup clears the prep bar. ') +
        'Cloud9 GC’s main self-scout exposure is on ' + esc(cap(h.map_name) + ' ' + (SIDE_TEXT[h.side] || '')) +
        ' (' + esc(h.player + ' ' + h.ability_label) + ' · ' + h.hit_rounds + '/' + h.team_rounds + ' · ' + pct(h.team_rate) + ' vs ' + pct(h.league_rate) + ' league).</p>' +
        '<button type="button" class="link" data-switch-brief="' + hbIdx + '" data-select="' + esc(h.card_id) + '">Open ' + esc(cap(h.map_name)) + ' Self-Scout →</button>';
    } else {
      html += '<p class="block-deck">What an opponent running this same method would read about us.</p>' +
        '<div class="tell"><p class="tell-name">' + esc(h.player) + '<span class="e-agent">' + esc(cap(h.map_name) + ' ' + (SIDE_TEXT[h.side] || '') + ' · ' + h.ability_label) + '</span></p>' +
        '<p class="tell-call">' + esc(h.callout) + '</p>' +
        '<p class="tell-metric num"><span class="tell-big">' + h.hit_rounds + '/' + h.team_rounds + '</span> ' + pct(h.team_rate) + ' vs ' + pct(h.league_rate) + ' league · ' + ppRounded(h.team_rate, h.league_rate) + '</p></div>' +
        '<button type="button" class="link" id="btn-self" data-switch-brief="' + hbIdx + '" data-select="' + esc(h.card_id) + '">Open ' + esc(cap(h.map_name)) + ' Self-Scout →</button>';
    }
    $('#rail-self').innerHTML = html;
  }

  function renderSniper(model) {
    var b = model.brief, s = b.sniper_card, el = $('#rail-sniper');
    el.hidden = !s;
    if (!s) return;
    var rate = s.opening_rounds / s.team_rounds, own = b.team_name === 'Cloud9 GC';
    var html = '<p class="kicker">Context</p><h3>' + (own ? 'Cloud9 GC Sniper Context' : 'Opponent Sniper Context — ' + esc(b.team_name)) + '</h3>' +
      '<p class="block-deck">' + esc(s.player) + ' · opening-round sniper rate on ' + esc(cap(b.map_name)) + ' · <span class="num">' + s.opening_rounds + '/' + s.team_rounds + ' rounds</span></p>' +
      '<table class="rt"><thead><tr><th>Benchmark</th><th>Rate</th><th>vs Player</th></tr></thead><tbody>' +
      '<tr class="me"><td>' + esc(s.player) + '<span class="sub">' + ord(Math.round(s.percentile)) + ' percentile</span></td><td>' + pct1(rate) + '</td><td>baseline</td></tr>' +
      '<tr><td>League median</td><td>' + pct1(s.median) + '</td><td>' + pp1Diff(s.median, rate) + '</td></tr>' +
      '<tr><td>League P75</td><td>' + pct1(s.p75) + '</td><td>' + pp1Diff(s.p75, rate) + '</td></tr>' +
      '<tr><td>League P90</td><td>' + pct1(s.p90) + '</td><td>' + pp1Diff(s.p90, rate) + '</td></tr></tbody></table>' +
      '<p class="note">vs Player = benchmark rate minus the player’s rate. Ranked among <span class="num">' + s.league_teams + '</span> teams on ' + esc(cap(b.map_name)) + '. Sample: <span class="num">' + plural(s.map_series_count, 'map') + '</span> on file.</p>';
    if (s.map_series_count <= 3) html += '<p class="note"><i class="small-n">small sample · ' + plural(s.map_series_count, 'map') + '</i>. Treat the rate as a lead for VOD review, not as a stable habit.</p>';
    el.innerHTML = html;
  }

  /* ---------- state application ---------- */
  function applyFlags() {
    var bt = isBacktest(currentBrief()), app = $('#app');
    app.setAttribute('data-hide', state.hide ? '1' : '0');
    app.setAttribute('data-reveal', bt && state.reveal ? '1' : '0');
    $('#toggle-hide-defaults').setAttribute('aria-checked', state.hide ? 'true' : 'false');
    $('#toggle-backtest').hidden = !bt;
    $('#bt-pre').setAttribute('aria-pressed', state.reveal ? 'false' : 'true');
    $('#bt-reveal').setAttribute('aria-pressed', state.reveal ? 'true' : 'false');
    if (bt) {
      var cb = currentBrief();
      $('#bt-reveal').textContent = state.reveal ? fmtDate(cb.eval_date) + ' Result (' + scoreLine(cb) + ')' : 'Reveal ' + fmtDate(cb.eval_date) + ' Result';
    }
    var sig = state.model.signals.length, noise = state.model.noise.length, tot = sig + noise;
    var own = sig ? '' : ' zero';
    $('#dn-head').innerHTML = state.hide
      ? '<p class="dn-big">' + tot + '<span class="arr">→</span><span class="sg' + own + '">' + sig + '</span></p>' +
        '<p class="dn-cap">' + noise + ' routine &amp; league defaults stripped · ' + plural(sig, 'high-lift signal') + ' remain' + (sig === 1 ? 's' : '') + '</p>'
      : '<p class="dn-big">' + tot + '<span class="arr sl">/</span>' + tot + '</p>' +
        '<p class="dn-cap">Every cast habit on the plate · switch on Hide League Defaults to strip the noise</p>';
    $('#denoise-count').textContent = state.hide
      ? plural(sig, 'signal') + ' shown · ' + noise + ' of ' + tot + ' hidden'
      : 'all ' + tot + ' cast habits shown';
  }

  function applyActive() {
    var els = document.querySelectorAll('[data-mark]');
    for (var i = 0; i < els.length; i++) {
      var e = els[i], id = e.getAttribute('data-mark');
      e.classList.toggle('is-sel', id === state.sel);
      e.classList.toggle('is-hov', id === state.hov);
    }
    renderInspector();
  }

  function renderBrief() {
    var b = currentBrief();
    state.model = buildModel(b);
    state.sel = null; state.hov = null;
    $('#brief-switch').innerHTML = state.bundle.briefs.map(function (x, i) {
      return '<button type="button" data-switch-brief="' + i + '" class="' + (i === state.briefIdx ? 'on' : '') + '" aria-pressed="' + (i === state.briefIdx) + '"><span class="tab-no">' + pad2(i + 1) + '</span>' + esc(shortLabel(x)) + '</button>';
    }).join('');
    if (isBacktest(b)) {
      $('#bt-pre').textContent = 'Pre-Match Brief (' + fmtDate(b.cutoff_date) + ')';
    }
    renderViews();
  }
  // Everything that depends on the brief or on the reveal state. Held-out results exist in the page only after the reveal.
  function renderViews() {
    renderMap(state.model);
    renderTitleblock(state.model);
    renderLegend(state.model);
    renderLede(state.model);
    renderMain(state.model);
    renderProof(state.model);
    renderSelf(state.model);
    renderSniper(state.model);
    applyFlags();
    applyActive();
  }
  function setReveal(on) {
    if (state.reveal === on) return;
    state.reveal = on;
    renderViews();
  }

  function select(id) {
    var it = state.model.byId[id];
    if (!it) return;
    if (!it.idx && state.hide) { state.hide = false; applyFlags(); }   // a routine item is only visible with the filter off
    state.sel = state.sel === id ? null : id;
    applyActive();
  }

  /* ---------- methodology dialog ---------- */
  function renderMethod() {
    var m = state.bundle.meta, cs = m.corpus_stats, rb = m.rolling_backtest, t = rb.by_tier;
    function row(name, o) {
      return '<tr><td>' + name + '</td><td>' + num(o.predictions) + '</td><td>' + pct1(o.confirmed_rate) + '</td><td>' + pct1(o.partial_or_confirmed_rate) + '</td>' +
        '<td>' + pct1(o.mean_next_match_rate) + '</td><td>' + pct1(o.mean_league_rate) + '</td><td>' + pp1Diff(o.mean_next_match_rate, o.mean_league_rate) + '</td></tr>';
    }
    $('#method-body').innerHTML =
      '<h3>Four data honesty rules</h3><ol>' + m.methodology.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ol>' +
      '<h3>Corpus</h3><p><span class="num">' + num(cs.valid_series_count) + '</span> valid series of <span class="num">' + SERIES_SCANNED + '</span> scanned (<span class="num">' + (SERIES_SCANNED - cs.valid_series_count) + '</span> excluded as invalid series), <span class="num">' + num(cs.valid_map_side_team_groups_count) + '</span> map-side-team groups. In the full-corpus snapshot, <span class="num">' + cs.total_naive_habits + '</span> naive habits split into <span class="num">' + cs.league_default_habits + '</span> league defaults (' + pct1(cs.league_default_share) + '), <span class="num">' + cs.signature_habits + '</span> Signature habits (' + pct1(cs.signature_share) + ') and <span class="num">' + cs.notable_elevated_habits + '</span> Notably elevated habits.</p>' +
      '<p>Two prep bars, each needing at least 15 rounds across at least 3 maps. Signature: team rate ≥ 50% and league rate ≤ 15%. Notably elevated: team rate ≥ 50% and at least 35 percentage points (pp) above league. League default: league rate ≥ 50%. “Maps on file” counts played maps: one per series in which the team played that map.</p>' +
      '<h3>Rolling backtest protocol</h3><p>Match days are replayed in date order. For each day, every brief is built only from maps played strictly before it (no leakage), for team-map-sides with at least 3 earlier maps, then scored against that day’s held-out rounds: <span class="num">' + num(rb.evaluated_team_maps) + '</span> held-out team-maps, <span class="num">' + rb.unique_teams_evaluated + '</span> teams scored, <span class="num">' + rb.unique_dates_evaluated + '</span> match days. Confirmed = the habit recurred in ≥ 50% of held-out rounds; partial = ≥ 25%; adapted = below 25%.</p>' +
      '<div class="rt-scroll"><table class="rt"><thead><tr><th>Tier</th><th>n</th><th>Confirmed</th><th>≥ 25%</th><th>Next match</th><th>League</th><th>Lift</th></tr></thead><tbody>' +
      row('Signature', t.signature_tendency) + row('Notably elevated', t.notable_elevated) + row('All focus signals', t.focus_combined) +
      row('League defaults (filtered)', t.league_default) + row('All naive habits', t.all_naive_habits) + '</tbody></table></div>' +
      '<p>The remaining <span class="num">' + num(t.all_naive_habits.predictions - t.focus_combined.predictions - t.league_default.predictions) + '</span> habits sit below both prep bars and are filtered as routine.</p>' +
      '<h3>Map orientation</h3><p>Every plate reads defender spawn at the top and attacker spawn at the bottom. Haven is turned 90° clockwise from its stored orientation to match; the result (C left, B centre, A right) was cross-checked against the official VCT Americas broadcast minimap (' + esc(VOD_REF) + ').</p>' +
      '<h3>Data licence and map provenance</h3><p>The public bundle holds only 5 m cell aggregates, league baselines and round counts, produced under the GRID Hackathon Data License. It contains no event-level records. Map footprints are original vector drawings generated from walkable-occupancy aggregates. No Riot or third-party game artwork is used, and this page makes no third-party requests.</p>';
  }

  /* ---------- events ---------- */
  function wire() {
    document.addEventListener('click', function (e) {
      var sb = e.target.closest('[data-switch-brief]');
      if (sb) {
        state.briefIdx = +sb.getAttribute('data-switch-brief');
        renderBrief();
        var want = sb.getAttribute('data-select');
        if (want && state.model.byId[want]) { state.sel = want; applyActive(); }
        if (!sb.closest('#brief-switch')) window.scrollTo(0, 0);
        return;
      }
      if (e.target.closest('[data-reveal-go]')) { setReveal(true); $('#bt-reveal').focus(); return; }
      var mk = e.target.closest('[data-mark]');
      if (mk) select(mk.getAttribute('data-mark'));
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      var mk = e.target.closest && e.target.closest('g[data-mark]');
      if (mk) { e.preventDefault(); select(mk.getAttribute('data-mark')); }
    });
    function over(e) {
      var mk = e.target.closest && e.target.closest('[data-mark]');
      var id = mk ? mk.getAttribute('data-mark') : null;
      if (id !== state.hov && (id || state.hov)) { state.hov = id; applyActive(); }
    }
    document.addEventListener('mouseover', over);
    document.addEventListener('focusin', over);
    document.addEventListener('focusout', function () { if (state.hov) { state.hov = null; applyActive(); } });
    $('#toggle-hide-defaults').addEventListener('click', function () { state.hide = !state.hide; applyFlags(); });
    $('#bt-pre').addEventListener('click', function () { setReveal(false); });
    $('#bt-reveal').addEventListener('click', function () { setReveal(true); });
    var dlg = $('#method-dialog');
    $('#btn-methodology').addEventListener('click', function () {
      if (!state.bundle) return;
      renderMethod();
      if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
    });
    dlg.addEventListener('click', function (e) { if (e.target === dlg) dlg.close(); });
  }

  /* ---------- boot ---------- */
  function fail(msg) {
    var n = $('#load-note');
    n.className = 'load-note err';
    n.textContent = msg;
  }
  function boot() {
    wire();
    fetch('data/demo_bundle.json').then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (data) {
      state.bundle = data;
      var q = new URLSearchParams(location.search);
      var bi = parseInt(q.get('brief') || '0', 10);
      state.briefIdx = bi >= 0 && bi < data.briefs.length ? bi : 0;
      if (q.get('hide') === '0') state.hide = false;
      if (q.get('reveal') === '1') state.reveal = true;
      $('#load-note').hidden = true;
      $('#hero').hidden = false;
      $('#cols').hidden = false;
      var cs = data.meta.corpus_stats;
      $('#foot-corpus').textContent = 'C9 Sightline · ' + num(cs.valid_series_count) + ' valid series of ' + SERIES_SCANNED + ' scanned (' + (SERIES_SCANNED - cs.valid_series_count) + ' excluded as invalid series)';
      renderBrief();
    }).catch(function (err) {
      fail('Could not load data/demo_bundle.json (' + err.message + '). Serve this folder over HTTP, for example: python3 -m http.server, then open http://localhost:8000/. Opening index.html directly from disk blocks the data request.');
    });
  }
  boot();
})();
