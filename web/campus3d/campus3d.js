/* ============================================================================
   校园 3D 沙盘引擎 · campus3d.js
   零依赖、纯 Canvas 2D：自己算投影 + 画家算法，不引 three.js / Cesium。

   为什么不用现成 3D 库
   --------------------
   1) 断网也要能跑（答辩现场网络不可控）；
   2) 场景就 100 来个体块，Canvas 2D 足够 60fps，包体积 0；
   3) 要的是"建筑模型"的干净观感，不是贴图写实 —— 反而更好做。

   用法
   ----
     var viewer = Campus3D.create(canvas, window.CAMPUS3D_DATA, { palette: 'day' });
     viewer.focus('DL003');
     viewer.setTour('newbie');
     viewer.on('select', function (b) { ... });
   ========================================================================== */
(function (global) {
  'use strict';

  var D2R = Math.PI / 180;

  /* ---------------------------------------------------------------- 小工具 */
  function clamp(v, a, b) { return v < a ? a : (v > b ? b : v); }
  function lerp(a, b, t) { return a + (b - a) * t; }
  function ease(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }

  function hex2rgb(h) {
    h = h.replace('#', '');
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    var n = parseInt(h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgb2css(c, a) {
    return a == null ? 'rgb(' + (c[0] | 0) + ',' + (c[1] | 0) + ',' + (c[2] | 0) + ')'
      : 'rgba(' + (c[0] | 0) + ',' + (c[1] | 0) + ',' + (c[2] | 0) + ',' + a + ')';
  }
  function shade(hex, k) {              // k>1 变亮，k<1 变暗
    var c = hex2rgb(hex);
    return rgb2css([clamp(c[0] * k, 0, 255), clamp(c[1] * k, 0, 255), clamp(c[2] * k, 0, 255)]);
  }
  function mixHex(a, b, t) {
    var A = hex2rgb(a), B = hex2rgb(b);
    return rgb2css([lerp(A[0], B[0], t), lerp(A[1], B[1], t), lerp(A[2], B[2], t)]);
  }
  function hashStr(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
    return (h >>> 0);
  }
  function rnd01(seed) {              // 确定性伪随机：同一栋楼每次画都一样
    var x = Math.sin(seed * 12.9898) * 43758.5453;
    return x - Math.floor(x);
  }
  function polyArea(pts) {
    // 用第一条边做局部原点，避免大坐标相乘后相减丢精度
    var ox = pts[0][0], oy = pts[0][1], s = 0;
    for (var i = 0; i < pts.length; i++) {
      var p = pts[i], q = pts[(i + 1) % pts.length];
      s += (p[0] - ox) * (q[1] - oy) - (q[0] - ox) * (p[1] - oy);
    }
    return s / 2;
  }
  function pointInPoly(px, py, pts) {
    var inside = false;
    for (var i = 0, j = pts.length - 1; i < pts.length; j = i++) {
      var xi = pts[i][0], yi = pts[i][1], xj = pts[j][0], yj = pts[j][1];
      if (((yi > py) !== (yj > py)) && (px < (xj - xi) * (py - yi) / (yj - yi + 1e-12) + xi)) inside = !inside;
    }
    return inside;
  }
  function hull(points) {             // 凸包：画影子用
    var ps = points.slice().sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
    var cross = function (o, a, b) { return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]); };
    var lower = [], upper = [], i;
    for (i = 0; i < ps.length; i++) {
      while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], ps[i]) <= 0) lower.pop();
      lower.push(ps[i]);
    }
    for (i = ps.length - 1; i >= 0; i--) {
      while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], ps[i]) <= 0) upper.pop();
      upper.push(ps[i]);
    }
    return lower.slice(0, -1).concat(upper.slice(0, -1));
  }

  /* ---------------------------------------------------------------- 配色 */
  var PALETTE = {
    day: {
      sky: ['#f6f8f8', '#e7edee'], horizon: '#eef2f2',
      plate: '#fffdf8', plateEdge: '#b9b1a2', plateSide: '#d8cfbc', plateSideDark: '#c4baa4',
      green: '#d8e2cd', greenEdge: '#bccbb0',
      water: '#c8dfe4', waterEdge: '#a9c4cc',
      road: '#e6e0d4', roadEdge: '#d5cbb9', roadDash: 'rgba(255,255,255,.85)',
      path: '#e2dbcd',
      track: '#c8836a', trackInner: '#cfd9c2', court: '#ccd4c9', plaza: '#eee9de',
      shadow: 'rgba(86,74,56,.18)', shadowSoft: 'rgba(86,74,56,.09)',
      label: '#3b352d', labelHalo: 'rgba(255,253,248,.92)', muted: '#8b8478',
      accent: '#b3462c', accent2: '#2f6b53',
      window: 'rgba(92,116,124,.30)', windowLit: 'rgba(255,214,150,.95)',
      buildingEdge: 'rgba(74,64,50,.42)', night: false,
      grassDot: 'rgba(120,140,105,.35)',
    },
    dusk: {
      sky: ['#f9e7cf', '#e9d3bd'], horizon: '#f3dcc4',
      plate: '#fff8ed', plateEdge: '#b6a48c', plateSide: '#d3c0a6', plateSideDark: '#bda88c',
      green: '#d6ddc6', greenEdge: '#bcc7ab',
      water: '#d3dfe2', waterEdge: '#b0c4c8',
      road: '#e8ddcd', roadEdge: '#d8cab6', roadDash: 'rgba(255,250,240,.8)',
      path: '#e2d6c2',
      track: '#c98868', trackInner: '#cdd3ba', court: '#c9d0c2', plaza: '#eee5d6',
      shadow: 'rgba(96,66,44,.22)', shadowSoft: 'rgba(96,66,44,.10)',
      label: '#41352a', labelHalo: 'rgba(255,248,238,.92)', muted: '#8d7d6a',
      accent: '#a83f27', accent2: '#2f6b53',
      window: 'rgba(110,110,110,.26)', windowLit: 'rgba(255,200,120,.95)',
      buildingEdge: 'rgba(74,58,44,.45)', night: false,
      grassDot: 'rgba(120,130,95,.35)',
    },
    night: {
      sky: ['#131c2a', '#22303f'], horizon: '#2b3a4a',
      plate: '#2f3742', plateEdge: '#1e242c', plateSide: '#28303a', plateSideDark: '#20272f',
      green: '#31453c', greenEdge: '#27372f',
      water: '#23424e', waterEdge: '#39697a',
      road: '#454d58', roadEdge: '#5a636e', roadDash: 'rgba(255,236,190,.66)',
      path: '#3f4751',
      track: '#6d4a3d', trackInner: '#37453a', court: '#3b453f', plaza: '#454b54',
      shadow: 'rgba(0,0,0,.38)', shadowSoft: 'rgba(0,0,0,.20)',
      label: '#e8e4da', labelHalo: 'rgba(24,32,42,.85)', muted: '#93a0ae',
      accent: '#e0714f', accent2: '#6fb694',
      window: 'rgba(120,140,150,.25)', windowLit: 'rgba(255,206,140,.92)',
      buildingEdge: 'rgba(10,14,20,.55)', night: true,
      grassDot: 'rgba(90,120,95,.3)',
    },
  };

  var CAT_COLOR = {
    library: { wall: '#e2ece5', roof: '#4e6a5f' },
    teaching: { wall: '#efe6d4', roof: '#7e6f5b' },
    canteen: { wall: '#f3ddc4', roof: '#9c5f45' },
    dorm: { wall: '#ece0cd', roof: '#8a7a62' },
    gym: { wall: '#dfe7ea', roof: '#5c6f78' },
    activity: { wall: '#eddfe8', roof: '#80667a' },
    medical: { wall: '#f2ebe3', roof: '#847767' },
    museum: { wall: '#ecdfc5', roof: '#6f5c43' },
    service: { wall: '#eae4d9', roof: '#8f887b' },
    gate: { wall: '#d8c2a2', roof: '#96795a' },
    main: { wall: '#eadfcb', roof: '#6b5a45' },
    context: { wall: '#e6e0d4', roof: '#8b8375' },
  };

  /* 实景材质：照着校方那套 3D 截图的观感配的（红砖墙 / 灰色平屋顶 / 青色厂房 / 红瓦宿舍） */
  var CAT_COLOR_VIVID = {
    library: { wall: '#e7dfd0', roof: '#9aa4aa' },
    teaching: { wall: '#bd7358', roof: '#b7bcc4' },
    canteen: { wall: '#c98a6a', roof: '#b9bec5' },
    dorm: { wall: '#c98d7c', roof: '#b0564a' },
    gym: { wall: '#dfe7ea', roof: '#4f9fb0' },
    activity: { wall: '#d8b39d', roof: '#8fa6b8' },
    medical: { wall: '#efe8de', roof: '#a8adb3' },
    museum: { wall: '#d8c6a8', roof: '#8e7a5e' },
    service: { wall: '#c9b8a8', roof: '#b7bbc0' },
    gate: { wall: '#cbb797', roof: '#a08363' },
    main: { wall: '#c9b39b', roof: '#a9adb4' },
    context: { wall: '#bb8c78', roof: '#c2c5c9' },
  };

  /* 材质风格对地面的影响（实景版：更绿、更暗的路、更亮的水） */
  var STYLE_LAND = {
    paper: {},
    vivid: {
      plate: '#edf2dd', plateEdge: '#8d9282', plateSide: '#d2d7c3', plateSideDark: '#bfc4ae',
      green: '#8cc16f', greenEdge: '#6ea958',
      water: '#2f9cc4', waterEdge: '#2384a6',
      road: '#4b515a', roadEdge: '#868c93', roadDash: 'rgba(255,255,255,.78)',
      path: '#c8cdbe',
      track: '#c25a48', trackInner: '#5f9e50', court: '#5f8f7f', plaza: '#e9e5da',
      shadow: 'rgba(46,56,44,.26)', shadowSoft: 'rgba(46,56,44,.12)',
      buildingEdge: 'rgba(55,50,45,.44)',
      window: 'rgba(70,90,100,.32)',
    },
  };

  var CAT_NAME = {
    library: '图书馆', teaching: '教学', canteen: '食堂', dorm: '宿舍', gym: '体育馆',
    activity: '活动中心', medical: '医疗', museum: '展馆', service: '生活服务',
    gate: '校门', main: '主楼', context: '背景体量',
  };
  var SRC_NAME = { osm: 'OSM 实测楼位', gaode: '高德点位', seed: '待校正（手填近似值）', inferred: '按地址推断', context: '示意体量' };

  /* 楼名太长会把沙盘糊满：去掉校区前缀、限制字数 */
  function displayName(b) {
    var n = b.name;
    if (!n) return '';
    n = n.replace(/^大连理工大学/, '').replace(/[（(]凌水校区[）)]/g, '').replace(/^-+/, '');
    if (b.cat === 'service' && n.length > 12) n = n.slice(0, 11) + '…';
    else if (n.length > 14) n = n.slice(0, 13) + '…';
    return n;
  }

  /* ---------------------------------------------------------------- 场景 */
  function buildScene(data) {
    var c = data.campus;
    var lon0 = c.center[0], lat0 = c.center[1];
    var kx = 111320 * Math.cos(lat0 * D2R), ky = 110540;

    function xy(p) { return [(p[0] - lon0) * kx, (p[1] - lat0) * ky]; }
    function ll(p) { return [lon0 + p[0] / kx, lat0 + p[1] / ky]; }

    var buildings = (data.buildings || []).map(function (b) {
      var poly = b.poly.map(xy);
      if (polyArea(poly) < 0) poly.reverse();
      var xs = poly.map(function (p) { return p[0]; });
      var ys = poly.map(function (p) { return p[1]; });
      var minX = Math.min.apply(null, xs), maxX = Math.max.apply(null, xs);
      var minY = Math.min.apply(null, ys), maxY = Math.max.apply(null, ys);
      var seed = hashStr(b.id || b.name || 'x');
      return {
        id: b.id, poi_id: b.poi_id, name: b.name || '', cat: b.cat, kind: b.kind || 'building',
        floors: b.floors, height: b.height, poly: poly, src: b.src, note: b.note || '',
        area: b.area || (maxX - minX) * (maxY - minY),
        sport: b.sport || null,
        cx: (minX + maxX) / 2, cy: (minY + maxY) / 2,
        minX: minX, maxX: maxX, minY: minY, maxY: maxY,
        seed: seed, hue: (seed % 100) / 100,
      };
    });

    var byPoi = {}, byId = {};
    buildings.forEach(function (b) {
      if (b.poi_id) byPoi[b.poi_id] = b;
      byId[b.id] = b;
    });

    var ground = data.ground || {};
    var scene = {
      data: data, lon0: lon0, lat0: lat0, kx: kx, ky: ky, xy: xy, ll: ll,
      buildings: buildings, byPoi: byPoi, byId: byId,
      plate: null,
      plates: (function () {
        var src = ground.plates || data.plates || [ground.plate || data.plate || []];
        var out = [];
        for (var i = 0; i < src.length; i++) {
          var p = (src[i] || []).map(xy);
          if (p.length < 3) continue;
          if (polyArea(p) < 0) p.reverse();
          out.push(p);
        }
        return out;
      })(),
      green: (ground.green || []).map(function (g) { return { poly: g.poly.map(xy), name: g.name }; }),
      water: (ground.water || []).map(function (w) { return { poly: w.poly.map(xy), name: w.name }; }),
      lakes: (ground.lakes || []).map(function (l) {
        return {
          name: l.name,
          poly: (l.poly || []).map(xy),
          islands: (l.islands || []).map(function (a) { return a.map(xy); }),
          bridges: (l.bridges || []).map(function (b) { return { pts: b.pts.map(xy), w: b.w || 7 }; }),
        };
      }),
      roads: (ground.roads || []).map(function (r) {
        return { name: r.name, w: r.w, pts: r.pts.map(xy) };
      }),
      paths: (ground.paths || []).map(function (r) { return { w: r.w || 3.6, pts: r.pts.map(xy) }; }),
      sports: (ground.sports || []).map(function (s) {
        return { id: s.id, name: s.name, kind: s.kind, poly: s.poly.map(xy),
                 center: s.center ? xy(s.center) : null, size: s.size, rot: s.rot || 0 };
      }),
      parking: (ground.parking || []).map(xy),
      trees: (data.trees || []).map(function (t) { return { x: 0, y: 0, s: t[2] || 1, p: xy([t[0], t[1]]) }; }),
      gates: (data.gates || []).map(function (g) { return { name: g.name, id: g.id, p: xy(g.pt) }; }),
      pois: (data.pois || []).map(function (p) { return { name: p.name, poi_id: p.poi_id, p: xy(p.pt), host: p.host }; }),
      zones: (data.zones || []).map(function (z) { return { name: z.name, p: xy(z.pt) }; }),
      routes: [],
    };
    scene.trees.forEach(function (t) { t.x = t.p[0]; t.y = t.p[1]; });

    // 游线：把 POI 编号解析成场景里的楼 / 点
    scene.routes = (data.routes || []).map(function (r) {
      var stops = [];
      (r.stops || []).forEach(function (s) {
        var b = byPoi[s.poi] || byId[s.poi];
        var pt = b ? [b.cx, b.cy] : null;
        if (!pt) {
          for (var i = 0; i < scene.pois.length; i++) {
            if (scene.pois[i].poi_id === s.poi) { pt = scene.pois[i].p; break; }
          }
        }
        if (!pt) {
          for (var gi = 0; gi < scene.gates.length; gi++) {
            if (scene.gates[gi].id === s.poi) { pt = scene.gates[gi].p; break; }
          }
        }
        if (!pt) return;
        stops.push({
          title: s.title || (b ? b.name : ''), text: s.text || '',
          b: b || null, pt: pt, poi: s.poi,
        });
      });
      return { id: r.id, name: r.name, color: r.color || '#b3462c', blurb: r.blurb || '', stops: stops };
    });

    // 场景包围盒
    var bx = [], by = [];
    scene.plates.forEach(function (pl) { pl.forEach(function (p) { bx.push(p[0]); by.push(p[1]); }); });
    buildings.forEach(function (b) { bx.push(b.minX, b.maxX); by.push(b.minY, b.maxY); });
    scene.bounds = {
      minX: Math.min.apply(null, bx), maxX: Math.max.apply(null, bx),
      minY: Math.min.apply(null, by), maxY: Math.max.apply(null, by),
    };
    scene.center = [(scene.bounds.minX + scene.bounds.maxX) / 2, (scene.bounds.minY + scene.bounds.maxY) / 2];
    return scene;
  }

  /* ---------------------------------------------------------------- 视图 */
  function Viewer(canvas, scene, opts) {
    opts = opts || {};
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.scene = scene;
    this.paletteName = opts.palette || 'day';
    this.style = opts.style || 'vivid';
    this.pal = this._palette();
    this._applyDataTheme();
    this.projection = opts.projection || 'ortho';
    this.labels = opts.labels !== false;
    this.contextOn = opts.context !== false;
    this.listeners = {};
    this.hoverId = null;
    this.selectedId = null;
    this.tour = null;
    this.tourIndex = -1;
    this.pins = [];
    this.autoRotate = false;
    this.show = { green: true, water: true, roads: true, trees: true, zones: true };

    var s = scene;
    var cx = s.center[0], cy = s.center[1];
    this.cam = { tx: cx, ty: cy, tz: 0, yaw: 30 * D2R, pitch: 39 * D2R, dist: 1500, fov: 34 * D2R };
    this.goal = null;             // 相机动画目标
    this.anim = null;
    this.sun = { az: 132 * D2R, el: 42 * D2R, x: 0, y: 0, k: 1 };
    this._setSun(this.paletteName === 'night' ? 210 : 132, this.paletteName === 'night' ? 30 : 42);

    this.dpr = Math.min(2, global.devicePixelRatio || 1);
    this.w = 0; this.h = 0;
    this._bindEvents();
    this.resize();
    this._loop = this._loop.bind(this);
    this.raf = 0;
    this.dirty = true;
    this.render();
    this.raf = requestAnimationFrame(this._loop);
  }

  Viewer.prototype.on = function (evt, fn) {
    (this.listeners[evt] = this.listeners[evt] || []).push(fn);
    return this;
  };
  Viewer.prototype.emit = function (evt, arg) {
    (this.listeners[evt] || []).forEach(function (f) { try { f(arg); } catch (e) { console.error(e); } });
  };

  Viewer.prototype.resize = function () {
    var r = this.canvas.getBoundingClientRect();
    var w = Math.max(320, Math.round(r.width)), h = Math.max(240, Math.round(r.height));
    var changed = (w !== this.w) || (h !== this.h);
    this.dpr = Math.min(2, global.devicePixelRatio || 1);
    this.canvas.width = Math.round(w * this.dpr);
    this.canvas.height = Math.round(h * this.dpr);
    this.w = w; this.h = h;
    this.dirty = true;
    // 首次布局时取景可能算在 0×0 的画布上：等真实尺寸出来再取一次
    if (changed && this._autoFrame && this._lastFit !== undefined) {
      try { this.fit(this._lastFit, 0); } catch (e) { /* 取景失败就保持原样 */ }
    }
    // 改 canvas 尺寸会把画布清空：立刻补一帧，避免出现"空白一下"的闪
    if (this.scene && this.ctx) {
      try { this.render(); } catch (e) { console.error(e); }
    }
  };

  Viewer.prototype._setSun = function (azDeg, elDeg) {
    var az = azDeg * D2R, el = elDeg * D2R;
    this.sun.az = az; this.sun.el = el;
    // 太阳方向（水平投影）与"影子走多远（每米高）"
    this.sun.x = Math.sin(az);
    this.sun.y = Math.cos(az);
    this.sun.k = Math.cos(el);
    this.sun.len = 1 / Math.tan(Math.max(8 * D2R, el));
  };

  Viewer.prototype._palette = function () {
    var base = PALETTE[this.paletteName] || PALETTE.day;
    var extra = STYLE_LAND[this.style] || {};
    if (base.night) return base;
    var out = {};
    for (var k in base) out[k] = base[k];
    for (var e in extra) out[e] = extra[e];
    return out;
  };
  Viewer.prototype._mat = function () {
    return this.style === 'vivid' ? CAT_COLOR_VIVID : CAT_COLOR;
  };
  /* 数据集自带的主题：ground.base === 'lawn' 时底板当草地，而不是奶油色 */
  Viewer.prototype._applyDataTheme = function () {
    var g = this.scene && this.scene.data && this.scene.data.ground;
    if (!g || g.base !== 'lawn') return;
    var p = this.pal;
    p.plate = p.night ? '#2b3a2c' : '#8dbb68';
    p.plateEdge = p.night ? '#1c2620' : '#5c8a45';
    p.plateSide = p.night ? '#3a3a32' : '#a1936f';
    p.plateSideDark = p.night ? '#2a2a24' : '#7d7052';
    p.roadEdge = p.night ? '#4d555f' : 'rgba(96,104,112,.65)';
  };

  Viewer.prototype.setStyle = function (s) {
    if (s !== 'vivid' && s !== 'paper') return;
    this.style = s;
    this.pal = this._palette();
    this._applyDataTheme();
    this.dirty = true;
  };

  Viewer.prototype.setPalette = function (name) {
    if (!PALETTE[name]) return;
    this.paletteName = name;
    this.pal = this._palette();
    if (name === 'night') this._setSun(215, 28);
    else if (name === 'dusk') this._setSun(252, 16);
    else this._setSun(132, 42);
    this.dirty = true;
  };

  Viewer.prototype.setProjection = function (p) {
    if (p !== 'ortho' && p !== 'persp') return;
    this.projection = p;
    this.fit(null, 0);          // 换投影后重新取景，保证整块底板都在画面里
    this.dirty = true;
  };
  Viewer.prototype.setLabels = function (v) { this.labels = !!v; this.dirty = true; };
  Viewer.prototype.setContext = function (v) { this.contextOn = !!v; this.dirty = true; };

  Viewer.prototype.setCamera = function (o, ms) {
    var to = {
      tx: o.tx != null ? o.tx : this.cam.tx,
      ty: o.ty != null ? o.ty : this.cam.ty,
      tz: o.tz != null ? o.tz : this.cam.tz,
      yaw: o.yaw != null ? o.yaw : this.cam.yaw,
      pitch: o.pitch != null ? o.pitch : this.cam.pitch,
      dist: o.dist != null ? o.dist : this.cam.dist,
    };
    if (ms === 0) { Object.keys(to).forEach(function (k) { this.cam[k] = to[k]; }, this); this.anim = null; this.dirty = true; return; }
    this.anim = { from: Object.assign({}, this.cam), to: to, t0: performance.now(), ms: ms || 900 };
    this.dirty = true;
  };

  /* 取景：透视用"投影量一遍再修正"，等距直接解析算（不会迭代发散）。
     （透视下"近大远小"，只按公式估会切掉近侧的角） */
  Viewer.prototype.fit = function (box, ms) {
    box = box || this.scene.bounds;
    this._lastFit = box;
    this._autoFrame = true;
    var pts = [];
    this.scene.plates.forEach(function (pl) { pts = pts.concat(pl); });
    if (!pts.length) this.scene.buildings.forEach(function (b) { pts = pts.concat(b.poly); });
    if (!pts.length) return;
    var prev = { tx: this.cam.tx, ty: this.cam.ty, dist: this.cam.dist };
    var target;

    if (this.projection === 'ortho') {
      // 等距：屏幕位置 = 相机基上的投影 × scale，线性，直接解
      var cc = this._cam();
      var r = cc.r, u = cc.u;
      var cx = (box.minX + box.maxX) / 2, cy = (box.minY + box.maxY) / 2;
      var minA = 1e9, maxA = -1e9, minB = 1e9, maxB = -1e9;
      for (var i = 0; i < pts.length; i++) {
        var x = pts[i][0] - cx, y = pts[i][1] - cy;
        var a = x * r[0] + y * r[1];
        var b = x * u[0] + y * u[1];
        if (a < minA) minA = a;
        if (a > maxA) maxA = a;
        if (b < minB) minB = b;
        if (b > maxB) maxB = b;
      }
      var padX = this.w * 0.06, padY = this.h * 0.07;
      var scale = Math.min((this.w - padX * 2) / Math.max(1, maxA - minA),
        (this.h - padY * 2) / Math.max(1, maxB - minB));
      var focal = (this.h / 2) / Math.tan(this.cam.fov / 2);
      var dist = clamp(focal / Math.max(1e-4, scale), 120, 12000);
      // 把投影中心移回屏幕中心：解 [r0 r1; u0 u1] · d = -中心偏移
      var ma = (minA + maxA) / 2, mb = (minB + maxB) / 2;
      var det = r[0] * u[1] - r[1] * u[0];
      var dx = 0, dy = 0;
      if (Math.abs(det) > 1e-9) {
        dx = (u[1] * ma - r[1] * mb) / det;
        dy = (-u[0] * ma + r[0] * mb) / det;
      }
      target = { tx: cx + dx, ty: cy + dy, dist: dist };
    } else {
      var aspect = Math.max(0.5, this.w / Math.max(1, this.h));
      var vfov = this.cam.fov;
      var hfov = 2 * Math.atan(Math.tan(vfov / 2) * aspect);
      var sinP = Math.max(0.35, Math.sin(this.cam.pitch));
      var w = box.maxX - box.minX, h = box.maxY - box.minY;
      var d0 = Math.max((w * 1.1) / (2 * Math.tan(hfov / 2)),
        (h * 1.1 * sinP) / (2 * Math.tan(vfov / 2)), 320);
      this.cam.tx = (box.minX + box.maxX) / 2;
      this.cam.ty = (box.minY + box.maxY) / 2;
      this.cam.dist = d0;
      var padX2 = this.w * 0.06, padY2 = this.h * 0.07;
      for (var it = 0; it < 8; it++) {
        var cc2 = this._cam();
        var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, j;
        for (j = 0; j < pts.length; j++) {
          var s = this._sp(cc2, this._cp(cc2, pts[j][0], pts[j][1], 0));
          if (!s) continue;
          if (s[0] < x0) x0 = s[0];
          if (s[0] > x1) x1 = s[0];
          if (s[1] < y0) y0 = s[1];
          if (s[1] > y1) y1 = s[1];
        }
        if (x1 < x0) break;
        var bw = Math.max(1, x1 - x0), bh = Math.max(1, y1 - y0);
        var k = Math.min((this.w - padX2 * 2) / bw, (this.h - padY2 * 2) / bh);
        var ox = (x0 + x1) / 2 - this.w / 2;
        var oy = (y0 + y1) / 2 - this.h / 2;
        // 局部线性化：世界 +100 m 在屏幕上怎么动 → 反解出该平移多少
        var p0 = this._sp(cc2, this._cp(cc2, this.cam.tx, this.cam.ty, 0));
        var px = this._sp(cc2, this._cp(cc2, this.cam.tx + 100, this.cam.ty, 0));
        var py = this._sp(cc2, this._cp(cc2, this.cam.tx, this.cam.ty + 100, 0));
        if (p0 && px && py) {
          var ax = (px[0] - p0[0]) / 100, ay = (px[1] - p0[1]) / 100;
          var bx = (py[0] - p0[0]) / 100, by = (py[1] - p0[1]) / 100;
          var det2 = ax * by - bx * ay;
          if (Math.abs(det2) > 1e-9) {
            this.cam.tx += (ox * by - bx * oy) / det2;
            this.cam.ty += (ax * oy - ox * ay) / det2;
          }
        }
        this.cam.dist = clamp(this.cam.dist / Math.max(0.05, k), 120, 12000);
        if (Math.abs(k - 1) < 0.01 && Math.abs(ox) < 2 && Math.abs(oy) < 2) break;
      }
      target = { tx: this.cam.tx, ty: this.cam.ty, dist: this.cam.dist };
    }

    this.cam.tx = prev.tx; this.cam.ty = prev.ty; this.cam.dist = prev.dist;
    if (!target || !isFinite(target.tx) || !isFinite(target.ty) || !isFinite(target.dist) ||
        target.dist < 50 || target.dist > 20000) {
      this.dirty = true;
      return;
    }
    this.setCamera(target, ms == null ? 1000 : ms);
  };

  Viewer.prototype.reset = function () {
    this.tour = null; this.tourIndex = -1;
    this.selectedId = null; this.hoverId = null;
    this._autoFrame = true;
    var c = this.scene.center;
    this.setCamera({ tx: c[0], ty: c[1], tz: 0, yaw: 30 * D2R, pitch: 39 * D2R, dist: 1450 }, 800);
    this.emit('tour', null);
    this.emit('select', null);
  };

  /* ---------------------------------------------------------------- 相机数学 */
  Viewer.prototype._cam = function () {
    var c = this.cam, w = this.w, h = this.h;
    var cp = Math.cos(c.pitch), sp = Math.sin(c.pitch);
    var cy = Math.cos(c.yaw), sy = Math.sin(c.yaw);
    var off = [sy * cp, -cy * cp, sp];
    var eye = [c.tx + off[0] * c.dist, c.ty + off[1] * c.dist, c.tz + off[2] * c.dist];
    var f = [-off[0], -off[1], -off[2]];
    var r = [f[1], -f[0], 0];
    var rl = Math.hypot(r[0], r[1]) || 1;
    r = [r[0] / rl, r[1] / rl, 0];
    var u = [r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0]];
    var focal = (h / 2) / Math.tan(c.fov / 2);
    return {
      eye: eye, f: f, r: r, u: u, focal: focal,
      scale: focal / c.dist,           // 等距投影用的比例（和透视在目标处一致）
      w: w, h: h, ortho: this.projection === 'ortho',
    };
  };

  Viewer.prototype._cp = function (cc, x, y, z) {
    var dx = x - cc.eye[0], dy = y - cc.eye[1], dz = z - cc.eye[2];
    return [
      dx * cc.r[0] + dy * cc.r[1] + dz * cc.r[2],
      dx * cc.u[0] + dy * cc.u[1] + dz * cc.u[2],
      dx * cc.f[0] + dy * cc.f[1] + dz * cc.f[2],
    ];
  };
  Viewer.prototype._sp = function (cc, p) {
    if (cc.ortho) return [cc.w / 2 + p[0] * cc.scale, cc.h / 2 - p[1] * cc.scale, p[2]];
    if (p[2] < 0.5) return null;
    return [cc.w / 2 + cc.focal * p[0] / p[2], cc.h / 2 - cc.focal * p[1] / p[2], p[2]];
  };
  Viewer.prototype.project = function (x, y, z) {
    var cc = this._cc || (this._cc = this._cam());
    return this._sp(cc, this._cp(cc, x, y, z));
  };

  /* 3D 多边形 → 屏幕点（近平面裁剪） */
  Viewer.prototype._poly = function (cc, pts) {
    var cps = [], i, p;
    for (i = 0; i < pts.length; i++) {
      p = this._cp(cc, pts[i][0], pts[i][1], pts[i][2]);
      cps.push(p);
    }
    // 近平面裁剪（zc >= 0.5）
    var out = [], NEAR = 0.5;
    for (i = 0; i < cps.length; i++) {
      var a = cps[i], b = cps[(i + 1) % cps.length];
      var ain = a[2] >= NEAR, bin = b[2] >= NEAR;
      if (ain) out.push(a);
      if (ain !== bin) {
        var t = (NEAR - a[2]) / (b[2] - a[2]);
        out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, NEAR]);
      }
    }
    if (out.length < 3) return null;
    var scr = [], depth = 0;
    for (i = 0; i < out.length; i++) {
      var s = this._sp(cc, out[i]);
      if (!s) return null;
      scr.push(s);
      depth += out[i][2];
    }
    scr.depth = depth / out.length;
    return scr;
  };

  /* ---------------------------------------------------------------- 绘制 */
  Viewer.prototype._loop = function (ts) {
    var need = this.dirty || this.anim || this.autoRotate || (this.tour && this.tour.playing);
    if (need) {
      if (this.anim) {
        var k = clamp((ts - this.anim.t0) / this.anim.ms, 0, 1), e = ease(k);
        var f = this.anim.from, t = this.anim.to;
        ['tx', 'ty', 'tz', 'yaw', 'pitch', 'dist'].forEach(function (key) {
          if (key === 'yaw') {
            var d = t.yaw - f.yaw;
            while (d > Math.PI) d -= Math.PI * 2;
            while (d < -Math.PI) d += Math.PI * 2;
            this.cam.yaw = f.yaw + d * e;
          } else {
            this.cam[key] = f[key] + (t[key] - f[key]) * e;
          }
        }, this);
        if (k >= 1) this.anim = null;
      }
      if (this.autoRotate && !this.anim && !(this.tour && this.tour.playing)) {
        this.cam.yaw += 0.0016;
      }
      this.render();
      this.dirty = false;
    }
    this.raf = requestAnimationFrame(this._loop);
  };

  Viewer.prototype.render = function () {
    var ctx = this.ctx, pal = this.pal, w = this.w, h = this.h;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    var cc = this._cam();
    this._cc = cc;

    // 天空
    var sky = ctx.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, pal.sky[0]);
    sky.addColorStop(0.62, pal.sky[1]);
    sky.addColorStop(1, pal.horizon);
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, w, h);

    this._drawGroundPlate(cc);
    this._drawGround(cc);
    this._drawShadows(cc);
    this._drawBuildings(cc);
    this._drawTrees(cc);
    this._drawGates(cc);
    this._drawRoute(cc);
    this._drawPins(cc);
    this._drawLabels(cc);
    this._drawZoneLabels(cc);
    this._drawCompassHint(cc);
    this._vignette(cc);
    this.emit('frame');
  };

  /* 暗角 + 一点空气感，压住边缘、托住中间的模型 */
  Viewer.prototype._vignette = function (cc) {
    var ctx = this.ctx, w = this.w, h = this.h, pal = this.pal;
    if (!w || !h) return;
    var g = ctx.createRadialGradient(w * 0.5, h * 0.46, Math.min(w, h) * 0.30,
      w * 0.5, h * 0.5, Math.max(w, h) * 0.82);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(1, pal.night ? 'rgba(0,0,0,.40)' : 'rgba(72,58,34,.07)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  };

  Viewer.prototype._plateClipPath = function (cc) {
    var ctx = this.ctx, plates = this.scene.plates, any = false;
    ctx.beginPath();
    for (var i = 0; i < plates.length; i++) {
      var scr = this._poly(cc, plates[i].map(function (p) { return [p[0], p[1], 0]; }));
      if (!scr || scr.length < 3) continue;
      ctx.moveTo(scr[0][0], scr[0][1]);
      for (var k = 1; k < scr.length; k++) ctx.lineTo(scr[k][0], scr[k][1]);
      ctx.closePath();
      any = true;
    }
    return any;
  };

  Viewer.prototype._drawGroundPlate = function (cc) {
    var ctx = this.ctx, pal = this.pal, scene = this.scene;
    var D = 46;
    var px = cc.ortho ? cc.scale : 1;

    for (var pi = 0; pi < scene.plates.length; pi++) {
      var plate = scene.plates[pi];
      var scr0 = this._poly(cc, plate.map(function (p) { return [p[0], p[1], 0]; }));
      if (!scr0) continue;

      // 1) 落地软阴影：几层同心椭圆，比 shadowBlur 更"实"
      var bx0 = 1e9, by0 = 1e9, bx1 = -1e9, by1 = -1e9, k;
      for (k = 0; k < scr0.length; k++) {
        if (scr0[k][0] < bx0) bx0 = scr0[k][0];
        if (scr0[k][0] > bx1) bx1 = scr0[k][0];
        if (scr0[k][1] < by0) by0 = scr0[k][1];
        if (scr0[k][1] > by1) by1 = scr0[k][1];
      }
      var ccx = (bx0 + bx1) / 2, ccy = (by0 + by1) / 2;
      var crx = (bx1 - bx0) / 2, cry = (by1 - by0) / 2;
      // 一层很淡的落影就够，多了会发脏
      ctx.globalAlpha = pal.night ? 0.22 : 0.10;
      ctx.fillStyle = pal.night ? '#000000' : '#5a4c34';
      ctx.beginPath();
      ctx.ellipse(ccx, ccy + D * 0.7 * px, crx * 1.02, cry * 1.05, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;

      // 2) 侧面：统一的"模型土"色，上沿再压一道高光
      var sideTop = pal.night ? '#3d4753' : '#cbbfa6';
      var sideBot = pal.night ? '#232a33' : '#8d826c';
      for (var i = 0; i < plate.length; i++) {
        var p = plate[i], q = plate[(i + 1) % plate.length];
        var ex = q[0] - p[0], ey = q[1] - p[1];
        var len = Math.hypot(ex, ey);
        if (len < 1) continue;
        var nx = ey / len, ny = -ex / len;
        var mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
        if (nx * (cc.eye[0] - mx) + ny * (cc.eye[1] - my) <= 0) continue;
        var quad = this._poly(cc, [[p[0], p[1], 0], [q[0], q[1], 0], [q[0], q[1], -D], [p[0], p[1], -D]]);
        if (!quad) continue;
        var gy0 = Math.min(quad[0][1], quad[1][1]);
        var gy1 = Math.max(quad[2][1], quad[3][1]);
        if (!(gy1 > gy0 + 0.5)) { gy1 = gy0 + 1; }
        var g = ctx.createLinearGradient(0, gy0, 0, gy1);
        var lit = (nx * this.sun.x + ny * this.sun.y) > -0.2;
        g.addColorStop(0, lit ? sideTop : sideBot);
        g.addColorStop(1, lit ? sideBot : sideTop);
        ctx.fillStyle = g;
        this._fillPoly(quad, g);
      }

      // 3) 顶面：柔光 + 高光上沿（倒角）
      ctx.save();
      ctx.shadowColor = pal.night ? 'rgba(0,0,0,.50)' : 'rgba(74,60,38,.26)';
      ctx.shadowBlur = 26;
      ctx.shadowOffsetY = 10;
      this._fillPoly(scr0, pal.plate);
      ctx.restore();
      this._strokePoly(scr0, pal.night ? 'rgba(150,170,190,.28)' : 'rgba(255,255,255,.62)', 2.2);
      this._strokePoly(scr0, pal.plateEdge, 1);
    }
  };

  Viewer.prototype._fillPoly = function (pts, color) {
    var ctx = this.ctx;
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (var i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  };
  Viewer.prototype._strokePoly = function (pts, color, lw) {
    var ctx = this.ctx;
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (var i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    ctx.closePath();
    ctx.strokeStyle = color;
    ctx.lineWidth = lw || 1;
    ctx.stroke();
  };
  /* 世界坐标折线 → 带宽度的四边形条带（透视下宽度才准） */
  Viewer.prototype._band = function (cc, pts, widthM, color, z) {
    if (!pts || pts.length < 2) return;
    var ctx = this.ctx, i;
    z = z || 0.05;
    ctx.fillStyle = color;
    for (i = 0; i < pts.length - 1; i++) {
      var p = pts[i], q = pts[i + 1];
      var ex = q[0] - p[0], ey = q[1] - p[1];
      var len = Math.hypot(ex, ey);
      if (len < 0.01) continue;
      var nx = -ey / len * widthM / 2, ny = ex / len * widthM / 2;
      var quad = this._poly(cc, [[p[0] + nx, p[1] + ny, z], [q[0] + nx, q[1] + ny, z],
        [q[0] - nx, q[1] - ny, z], [p[0] - nx, p[1] - ny, z]]);
      if (quad) this._fillPoly(quad, color);
    }
    // 拐角补圆
    for (i = 1; i < pts.length - 1; i++) {
      var c = this.project(pts[i][0], pts[i][1], z);
      if (!c) continue;
      var r = widthM / 2 * (cc.ortho ? cc.scale : cc.focal / c[2]);
      ctx.beginPath();
      ctx.arc(c[0], c[1], Math.max(0.5, r), 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
    }
  };

  /* 把校方平面图按经纬度矩形贴到底板上。轴测下这是精确的仿射变换。 */
  Viewer.prototype._drawPlanTexture = function (cc) {
    var g = this.scene && this.scene.data && this.scene.data.ground;
    var tex = g && g.tex;
    if (!tex || !this._texImg || !cc.ortho) return false;
    var r = tex.rect;
    if (!r || r.length < 4) return false;
    // project() 吃的是世界坐标（米），经纬度要先转；返回的是复用数组，必须立刻取值
    var xy = this.scene.xy;
    var q0 = xy([r[0], r[3]]), q1 = xy([r[2], r[3]]), q2 = xy([r[0], r[1]]);
    var p0 = this.project(q0[0], q0[1], 0.006);
    if (!p0) return false;
    var nwx = p0[0], nwy = p0[1];
    var p1 = this.project(q1[0], q1[1], 0.006);
    if (!p1) return false;
    var nex = p1[0], ney = p1[1];
    var p2 = this.project(q2[0], q2[1], 0.006);
    if (!p2) return false;
    var swx = p2[0], swy = p2[1];
    var img = this._texImg;
    var iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
    if (!iw || !ih) return false;
    var ctx = this.ctx;
    ctx.save();
    ctx.transform((nex - nwx) / iw, (ney - nwy) / iw, (swx - nwx) / ih, (swy - nwy) / ih, nwx, nwy);
    ctx.imageSmoothingEnabled = true;
    try { ctx.drawImage(img, 0, 0); } catch (e) { /* 图未就绪 */ }
    ctx.restore();
    return true;
  };

  Viewer.prototype.setTextureImage = function (img) {
    this._texImg = img || null;
    if (this.w && this.h) this.render();
  };

  /* 地面底色：几团很大的柔和色斑（暖沙 / 冷绿 / 浅灰）+ 一层细颗粒，
     让"一整块死白"变成有材质的场地。只在实景材质下画。 */
  Viewer.prototype._groundWash = function (cc) {
    if (this.style !== 'vivid' || this.pal.night) return;
    var ctx = this.ctx, b = this.scene.bounds;
    var cx = (b.minX + b.maxX) / 2, cy = (b.minY + b.maxY) / 2;
    var half = Math.max(b.maxX - b.minX, b.maxY - b.minY) / 2;
    var spots = [
      [cx - half * 0.35, cy - half * 0.22, half * 0.80, '#cfe3b2', 0.22],
      [cx + half * 0.32, cy + half * 0.18, half * 0.85, '#c3ddaa', 0.20],
      [cx + half * 0.08, cy - half * 0.45, half * 0.62, '#dce9c8', 0.20],
      [cx - half * 0.45, cy + half * 0.42, half * 0.72, '#d4e2b8', 0.18],
      [cx + half * 0.02, cy + half * 0.02, half * 0.55, '#e6e8cf', 0.16],
    ];
    spots.forEach(function (s) {
      var c = this.project(s[0], s[1], 0.012);
      if (!c) return;
      var r = s[2] * (cc.ortho ? cc.scale : cc.focal / c[2]);
      if (r < 4) return;
      var g = ctx.createRadialGradient(c[0], c[1], r * 0.05, c[0], c[1], r);
      g.addColorStop(0, s[3]);
      g.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.globalAlpha = s[4];
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.ellipse(c[0], c[1], r, r * 0.72, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }, this);

    if (!this._noise && typeof document !== 'undefined' && ctx.createPattern) {
      var nc = document.createElement('canvas');
      nc.width = nc.height = 96;
      var ng = nc.getContext('2d');
      for (var i = 0; i < 1100; i++) {
        ng.fillStyle = 'rgba(58,48,30,' + (0.02 + Math.random() * 0.05).toFixed(3) + ')';
        ng.fillRect(Math.floor(Math.random() * 96), Math.floor(Math.random() * 96), 1, 1);
      }
      this._noise = ctx.createPattern(nc, 'repeat');
    }
    if (this._noise) {
      ctx.globalAlpha = 0.5;
      ctx.fillStyle = this._noise;
      ctx.fillRect(0, 0, this.w, this.h);
      ctx.globalAlpha = 1;
    }
  };

  /* 草坪：从浅到深的渐变 + 割草纹 */
  Viewer.prototype._fillGrass = function (cc, scr) {
    var ctx = this.ctx, pal = this.pal;
    if (this.style !== 'vivid' || pal.night) { this._fillPoly(scr, pal.green); return; }
    var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, i, p;
    for (i = 0; i < scr.length; i++) {
      p = scr[i];
      if (p[0] < x0) x0 = p[0];
      if (p[0] > x1) x1 = p[0];
      if (p[1] < y0) y0 = p[1];
      if (p[1] > y1) y1 = p[1];
    }
    ctx.beginPath();
    ctx.moveTo(scr[0][0], scr[0][1]);
    for (i = 1; i < scr.length; i++) ctx.lineTo(scr[i][0], scr[i][1]);
    ctx.closePath();
    var g = ctx.createLinearGradient(x0, y0, x1, y1);
    g.addColorStop(0, '#a8d68a');
    g.addColorStop(0.55, '#8cc46f');
    g.addColorStop(1, '#74b25c');
    ctx.fillStyle = g;
    ctx.fill();

    ctx.save();
    ctx.clip();
    var band = Math.max(4, (y1 - y0) / 11);
    ctx.fillStyle = 'rgba(255,255,255,.09)';
    for (var yy = y0; yy < y1; yy += band * 2) ctx.fillRect(x0 - 2, yy, (x1 - x0) + 4, band);
    ctx.restore();
  };

  Viewer.prototype._drawGround = function (cc) {
    var ctx = this.ctx, pal = this.pal, scene = this.scene;

    // 底板裁剪：地面上的东西都不许画出底板外
    if (!this._plateClipPath(cc)) return;
    ctx.save();
    ctx.clip();

    // 20 m 网格：纸模型的底纹
    this._grid(cc);

    // 校方平面图当底图（逐像素贴在底板上，楼体从同一张图剖出来，天然对齐）
    var texDrawn = this._drawPlanTexture(cc);

    // 地面底色：大块柔和色斑 + 细颗粒（实景材质下才画）
    if (!texDrawn) this._groundWash(cc);

    // 绿地（有底图时不画，底图上已经有）
    if (this.show.green && !texDrawn) {
      scene.green.forEach(function (g) {
        var pts = g.poly.map(function (p) { return [p[0], p[1], 0.02]; });
        var scr = this._poly(cc, pts);
        if (scr) { this._fillGrass(cc, scr); this._strokePoly(scr, pal.greenEdge, 1); }
      }, this);
    }

    // 水系
    if (this.show.water && !texDrawn) {
      scene.water.forEach(function (wv) {
        this._band(cc, wv.poly, 19, pal.water, 0.03);
        var scr = this._poly(cc, wv.poly.map(function (p) { return [p[0], p[1], 0.03]; }));
        if (scr) {
          ctx.beginPath();
          ctx.moveTo(scr[0][0], scr[0][1]);
          for (var k = 1; k < scr.length; k++) ctx.lineTo(scr[k][0], scr[k][1]);
          ctx.strokeStyle = pal.waterEdge;
          ctx.lineWidth = 1.2;
          ctx.stroke();
        }
      }, this);
    }

    // 湖面（截图里那种"湖 + 岛 + 白桥"）
    if (this.show.water && !texDrawn) {
      scene.lakes.forEach(function (lk) {
        var scr = this._poly(cc, lk.poly.map(function (p) { return [p[0], p[1], 0.028]; }));
        if (scr) {
          var lx0 = 1e9, ly0 = 1e9, lx1 = -1e9, ly1 = -1e9, k2;
          for (k2 = 0; k2 < scr.length; k2++) {
            if (scr[k2][0] < lx0) lx0 = scr[k2][0];
            if (scr[k2][0] > lx1) lx1 = scr[k2][0];
            if (scr[k2][1] < ly0) ly0 = scr[k2][1];
            if (scr[k2][1] > ly1) ly1 = scr[k2][1];
          }
          if (pal.night) {
            this._fillPoly(scr, pal.water);
          } else {
            var lg = ctx.createRadialGradient((lx0 + lx1) / 2, (ly0 + ly1) / 2, Math.max(2, (lx1 - lx0) * 0.08),
              (lx0 + lx1) / 2, (ly0 + ly1) / 2, Math.max(4, (lx1 - lx0) * 0.62));
            lg.addColorStop(0, '#79d3e2');
            lg.addColorStop(0.6, pal.water);
            lg.addColorStop(1, '#1f7fa6');
            this._fillPoly(scr, lg);
          }
          this._strokePoly(scr, pal.night ? 'rgba(180,220,235,.35)' : 'rgba(255,255,255,.55)', 1.2);
        }
        lk.islands.forEach(function (isl) {
          var s2 = this._poly(cc, isl.map(function (p) { return [p[0], p[1], 0.04]; }));
          if (s2) {
            this._fillPoly(s2, mixHex(pal.green, '#ffffff', 0.12));
            this._strokePoly(s2, pal.waterEdge, 1);
          }
        }, this);
        lk.bridges.forEach(function (br) {
          this._band(cc, br.pts, br.w, '#efe9dd', 0.45);
          this._band(cc, br.pts, br.w * 0.62, '#fbf7ef', 0.47);
        }, this);
      }, this);
    }

    // 运动场地
    if (!texDrawn) scene.sports.forEach(function (s) { this._drawSport(cc, s); }, this);

    // 停车场 + 几辆车
    if (!texDrawn) scene.parking.forEach(function (p, idx) {
      var c = this.project(p[0], p[1], 0.04);
      if (!c) return;
      var px = cc.ortho ? cc.scale : cc.focal / c[2];
      var r = 11 * px;
      ctx.fillStyle = pal.court;
      ctx.fillRect(c[0] - r, c[1] - r * 0.55, r * 2, r * 1.1);
      if (this.style === 'vivid' && r > 6) {
        var carCols = ['#c9534b', '#4a7fc1', '#d8d8d8', '#3f4552', '#8a8f96'];
        for (var k = 0; k < 6; k++) {
          var ang = (idx * 37 + k * 61) % 180 * Math.PI / 180;
          var dx = Math.cos(ang) * (r * 0.55) * Math.sin(k * 1.7);
          var dy = Math.sin(ang) * (r * 0.30) * Math.sin(k * 2.3);
          var cw = Math.max(2, r * 0.16), ch = Math.max(1, r * 0.28);
          ctx.fillStyle = carCols[(idx + k) % carCols.length];
          ctx.fillRect(c[0] + dx - cw / 2, c[1] + dy - ch / 2, cw, ch);
        }
      }
    }, this);

    // 道路
    if (this.show.roads && !texDrawn) {
      scene.roads.forEach(function (r) {
        this._band(cc, r.pts, r.w + 2.0, pal.roadEdge, 0.05);
        this._band(cc, r.pts, r.w, pal.road, 0.06);
        if (r.w * (cc.ortho ? cc.scale : 1) > 4) this._dashLine(cc, r.pts, pal.roadDash, 0.07);
      }, this);
      scene.paths.forEach(function (p) {
        this._band(cc, p.pts, p.w + 1.2, pal.roadEdge, 0.045);
        this._band(cc, p.pts, p.w, pal.path, 0.05);
      }, this);
    }

    ctx.restore();
  };

  Viewer.prototype._grid = function (cc) {
    if (this.style === 'vivid') return;      // 实景材质不要工程网格
    var ctx = this.ctx, pal = this.pal, b = this.scene.bounds;
    var step = 25, i;
    ctx.strokeStyle = pal.night ? 'rgba(255,255,255,.035)' : 'rgba(120,105,80,.075)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (i = Math.ceil(b.minX / step) * step; i < b.maxX; i += step) {
      var a = this.project(i, b.minY, 0.01), c = this.project(i, b.maxY, 0.01);
      if (a && c) { ctx.moveTo(a[0], a[1]); ctx.lineTo(c[0], c[1]); }
    }
    for (i = Math.ceil(b.minY / step) * step; i < b.maxY; i += step) {
      var a2 = this.project(b.minX, i, 0.01), c2 = this.project(b.maxX, i, 0.01);
      if (a2 && c2) { ctx.moveTo(a2[0], a2[1]); ctx.lineTo(c2[0], c2[1]); }
    }
    ctx.stroke();
  };

  Viewer.prototype._dashLine = function (cc, pts, color, z) {
    var ctx = this.ctx, path = [];
    for (var i = 0; i < pts.length; i++) {
      var s = this.project(pts[i][0], pts[i][1], z || 0.07);
      if (s) path.push(s);
    }
    if (path.length < 2) return;
    ctx.save();
    ctx.setLineDash([7, 9]);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(path[0][0], path[0][1]);
    for (var k = 1; k < path.length; k++) ctx.lineTo(path[k][0], path[k][1]);
    ctx.stroke();
    ctx.restore();
  };

  /* 体育场形（两段直道 + 两个半圆）的世界坐标点 */
  function stadiumPts(cx, cy, w, d, rot, inset) {
    var r = Math.max(2, (d - inset * 2) / 2);
    var L = Math.max(0, (w - inset * 2) / 2 - r);
    var seg = 10, pts = [], i, a, x, y;
    for (i = 0; i <= seg; i++) {
      a = -Math.PI / 2 + Math.PI * i / seg;
      pts.push([L + r * Math.cos(a), r * Math.sin(a)]);
    }
    for (i = 0; i <= seg; i++) {
      a = Math.PI / 2 + Math.PI * i / seg;
      pts.push([-L + r * Math.cos(a), r * Math.sin(a)]);
    }
    var c = Math.cos(rot), s = Math.sin(rot);
    return pts.map(function (p) {
      return [cx + p[0] * c - p[1] * s, cy + p[0] * s + p[1] * c];
    });
  }

  Viewer.prototype._drawSport = function (cc, s) {
    var ctx = this.ctx, pal = this.pal;
    var scr = this._poly(cc, s.poly.map(function (p) { return [p[0], p[1], 0.03]; }));
    if (!scr) return;

    if (s.kind === 'track' && s.center) {
      var w = s.size[0], d = s.size[1], rot = s.rot * D2R;
      var outer = this._poly(cc, stadiumPts(s.center[0], s.center[1], w, d, rot, 0)
        .map(function (p) { return [p[0], p[1], 0.03]; }));
      if (outer) this._fillPoly(outer, pal.track);
      var inner = this._poly(cc, stadiumPts(s.center[0], s.center[1], w, d, rot, 11)
        .map(function (p) { return [p[0], p[1], 0.035]; }));
      if (inner) this._fillPoly(inner, pal.trackInner);
      for (var k = 1; k <= 3; k++) {
        var lane = this._poly(cc, stadiumPts(s.center[0], s.center[1], w, d, rot, k * 3.2)
          .map(function (p) { return [p[0], p[1], 0.04]; }));
        if (lane) this._strokePoly(lane, 'rgba(255,255,255,.55)', 1);
      }
      if (outer) {
        if (s.rim) {
          // 截图里两条跑道分别是蓝沿和红沿
          this._strokePoly(outer, s.rim, 3.2);
        }
        this._strokePoly(outer, mixHex(pal.track, '#000000', 0.18), 1.2);
      }
      return;
    }

    var col = s.kind === 'court' ? pal.court : (s.kind === 'plaza' ? pal.plaza : pal.trackInner);
    this._fillPoly(scr, col);
    this._strokePoly(scr, mixHex(col, '#000000', 0.18), 1);

    if (s.kind === 'field' || s.kind === 'court') {
      var cx = 0, cy = 0, i;
      for (i = 0; i < s.poly.length; i++) { cx += s.poly[i][0]; cy += s.poly[i][1]; }
      cx /= s.poly.length; cy /= s.poly.length;
      var inner = this._poly(cc, s.poly.map(function (p) {
        return [cx + (p[0] - cx) * 0.93, cy + (p[1] - cy) * 0.93, 0.04];
      }));
      if (inner) {
        this._strokePoly(inner, 'rgba(255,255,255,.6)', 1);
        // 中线 + 中圈
        var cs = this.project(cx, cy, 0.045);
        if (cs) {
          var best = 0, bi = 0;
          for (i = 0; i < s.poly.length; i++) {
            var a2 = s.poly[i], b2 = s.poly[(i + 1) % s.poly.length];
            var L = Math.hypot(b2[0] - a2[0], b2[1] - a2[1]);
            if (L > best) { best = L; bi = i; }
          }
          var p1 = this.project(s.poly[bi][0], s.poly[bi][1], 0.045);
          var p2 = this.project(s.poly[(bi + 1) % s.poly.length][0], s.poly[(bi + 1) % s.poly.length][1], 0.045);
          if (p1 && p2) {
            var dx = p2[0] - p1[0], dy = p2[1] - p1[1], LL = Math.hypot(dx, dy) || 1;
            dx /= LL; dy /= LL;
            var halfL = best * (cc.ortho ? cc.scale : cc.focal / cs[2]) * 0.28;
            ctx.strokeStyle = 'rgba(255,255,255,.65)';
            ctx.lineWidth = 1.3;
            ctx.beginPath();
            ctx.moveTo(cs[0] - dy * halfL, cs[1] + dx * halfL);
            ctx.lineTo(cs[0] + dy * halfL, cs[1] - dx * halfL);
            ctx.stroke();
            var rr = halfL * 0.58;
            ctx.beginPath();
            ctx.arc(cs[0], cs[1], rr, 0, Math.PI * 2);
            ctx.stroke();
          }
        }
      }
    }
    if (s.kind === 'plaza') {
      for (var j = 1; j <= 3; j++) {
        var c = this.project(s.center[0], s.center[1], 0.04);
        if (!c) continue;
        var r = j * 6 * (cc.ortho ? cc.scale : cc.focal / c[2]);
        ctx.beginPath();
        ctx.arc(c[0], c[1], r, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(120,150,160,.5)';
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
  };

  Viewer.prototype._shadowPoly = function (b) {
    var len = this.sun.len;
    var dx = -this.sun.x * len, dy = -this.sun.y * len;
    var pts = [];
    for (var i = 0; i < b.poly.length; i++) {
      pts.push(b.poly[i]);
      pts.push([b.poly[i][0] + dx * b.height, b.poly[i][1] + dy * b.height]);
    }
    return hull(pts);
  };

  Viewer.prototype._drawShadows = function (cc) {
    var ctx = this.ctx, pal = this.pal, scene = this.scene;
    if (!this._plateClipPath(cc)) return;
    ctx.save();
    ctx.clip();
    ctx.fillStyle = pal.shadow;

    scene.buildings.forEach(function (b) {
      if (b.kind === 'context' && !this.contextOn) return;
      var sp = this._shadowPoly(b);
      var scr = this._poly(cc, sp.map(function (p) { return [p[0], p[1], 0.02]; }));
      if (!scr) return;
      // 软的半影：同形状放大一圈、很淡
      var cx = 0, cy = 0, i;
      for (i = 0; i < scr.length; i++) { cx += scr[i][0]; cy += scr[i][1]; }
      cx /= scr.length; cy /= scr.length;
      var halo = scr.map(function (p) { return [cx + (p[0] - cx) * 1.14, cy + (p[1] - cy) * 1.14]; });
      this._fillPoly(halo, pal.shadowSoft);
      this._fillPoly(scr, pal.shadow);
    }, this);
    scene.trees.forEach(function (t) {
      var c = this.project(t.x, t.y, 0.02);
      if (!c) return;
      var r = (this.style === 'vivid' ? 3.2 : 2.7) * t.s * (cc.ortho ? cc.scale : cc.focal / c[2]);
      ctx.beginPath();
      ctx.ellipse(c[0] + r * 1.1, c[1] + r * 0.35, r * 1.15, r * 0.5, 0, 0, Math.PI * 2);
      ctx.fillStyle = pal.shadowSoft;
      ctx.fill();
    }, this);
    ctx.restore();
  };

  Viewer.prototype._drawBuildings = function (cc) {
    var list = [];
    this.scene.buildings.forEach(function (b) {
      if (b.kind === 'context' && !this.contextOn) return;
      var c = this.project(b.cx, b.cy, b.height / 2);
      if (!c) return;
      list.push({ b: b, d: c[2] });
    }, this);
    list.sort(function (a, b) { return b.d - a.d; });     // 远的先画

    // 运动场先铺（平贴地面），再画楼
    for (var k = 0; k < list.length; k++) {
      if (list[k].b.sport) this._drawSportGround(cc, list[k].b);
    }

    this._proxies = [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].b.sport) continue;
      this._drawBuilding(cc, list[i].b);
    }
  };

  /* 操场/球场：平铺在草地上，画跑道圈、场地线——截图里最显眼的就是它们 */
  Viewer.prototype._drawSportGround = function (cc, b) {
    var ctx = this.ctx;
    var poly = b.poly;
    if (!poly || poly.length < 3) return;
    var isTrack = b.sport === 'track';
    var scr = this._poly(cc, poly.map(function (p) { return [p[0], p[1], 0.12]; }));
    if (!scr) return;
    this._fillPoly(scr, isTrack ? '#c2553f' : '#4f8f74');
    this._strokePoly(scr, 'rgba(255,255,255,.55)', 1.2);

    var cx = 0, cy = 0, i;
    for (i = 0; i < poly.length; i++) { cx += poly[i][0]; cy += poly[i][1]; }
    cx /= poly.length; cy /= poly.length;

    function shrink(f, z) {
      return poly.map(function (p) { return [cx + (p[0] - cx) * f, cy + (p[1] - cy) * f, z]; });
    }
    var inner = this._poly(cc, shrink(0.74, 0.2));
    if (inner) {
      this._fillPoly(inner, isTrack ? '#63a855' : '#86c07a');
    }
    if (isTrack) {
      // 跑道分道线
      for (var r = 0; r < 4; r++) {
        var ring = this._poly(cc, shrink(0.78 + r * 0.055, 0.22));
        if (ring) this._strokePoly(ring, 'rgba(255,255,255,.72)', 1);
      }
      // 场地白线（足球场中圈）
      var mid = this._poly(cc, shrink(0.55, 0.24));
      if (mid) this._strokePoly(mid, 'rgba(255,255,255,.6)', 1);
    } else {
      var line = this._poly(cc, shrink(0.86, 0.22));
      if (line) {
        this._strokePoly(line, 'rgba(255,255,255,.7)', 1);
        var cScr = this.project(cx, cy, 0.24);
        if (cScr) {
          var rr = Math.max(4, Math.abs(scr[0][0] - cScr[0]) * 0.18);
          ctx.strokeStyle = 'rgba(255,255,255,.7)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(cScr[0], cScr[1], rr, 0, Math.PI * 2);
          ctx.stroke();
        }
      }
    }
  };

  Viewer.prototype._drawBuilding = function (cc, b) {
    var ctx = this.ctx, pal = this.pal;
    var col = this._mat()[b.cat] || this._mat().context;
    var isCtx = b.kind === 'context';
    var sel = (b.id === this.selectedId), hov = (b.id === this.hoverId);
    var h = b.height, n = b.poly.length;

    // 侧面
    var faces = [];
    var pick = [];
    for (var i = 0; i < n; i++) {
      var p = b.poly[i], q = b.poly[(i + 1) % n];
      var ex = q[0] - p[0], ey = q[1] - p[1];
      var len = Math.hypot(ex, ey);
      if (len < 0.6) continue;
      var nx = ey / len, ny = -ex / len;
      var mx = (p[0] + q[0]) / 2 - cc.eye[0], my = (p[1] + q[1]) / 2 - cc.eye[1];
      if (nx * mx + ny * my <= 0) continue;
      var quad = this._poly(cc, [[p[0], p[1], 0], [q[0], q[1], 0], [q[0], q[1], h], [p[0], p[1], h]]);
      if (!quad) continue;
      pick.push(quad);
      var lit = Math.max(0, nx * this.sun.x + ny * this.sun.y) * this.sun.k;
      var k = pal.night ? (0.42 + 0.5 * lit) : (0.78 + 0.22 * lit);
      var wall = pal.night ? mixHex(col.wall, '#2a3440', 0.55) : col.wall;
      faces.push({ pts: quad, color: shade(wall, k), p: p, q: q, len: len, depth: quad.depth, lit: lit });
    }
    faces.sort(function (a, b2) { return b2.depth - a.depth; });

    for (var f = 0; f < faces.length; f++) {
      var face = faces[f];
      this._fillPoly(face.pts, face.color);
      // 墙面加一层很淡的上亮下暗：体块立刻有体积感，不用贴图
      if (face.pts.length >= 4) {
        var fy0 = Math.min(face.pts[0][1], face.pts[1][1]);
        var fy1 = Math.max(face.pts[2][1], face.pts[3][1]);
        if (fy1 > fy0 + 3) {
          var wg = ctx.createLinearGradient(0, fy0, 0, fy1);
          wg.addColorStop(0, 'rgba(255,255,255,.10)');
          wg.addColorStop(0.5, 'rgba(255,255,255,0)');
          wg.addColorStop(1, 'rgba(0,0,0,.16)');
          ctx.fillStyle = wg;
          ctx.fill();
        }
      }
      // 楼层线 + 窗带：屏幕上太小就不画，省一半绘制量
      var faceH = face.pts.length >= 4 ? Math.abs(face.pts[3][1] - face.pts[0][1]) : 0;
      if (!isCtx && b.floors >= 2 && h > 5 && faceH > 14) this._facade(cc, b, face);
      this._strokePoly(face.pts, pal.buildingEdge, b.area > 2000 ? 1.1 : 0.8);
    }

    // 屋顶
    var roofPts = this._poly(cc, b.poly.map(function (p) { return [p[0], p[1], h]; }));
    if (roofPts) {
      pick.push(roofPts);
      var roofCol = pal.night ? mixHex(col.roof, '#1d2530', 0.5) : col.roof;
      if (this.style === 'vivid' && b.kind === 'context') {
        // 截图里有青顶厂房、蓝顶棚、灰顶楼混着，按楼随机分一下
        var hv = b.seed % 100;
        roofCol = hv < 10 ? '#4f9fb0' : (hv < 19 ? '#3f8fd0' : '#c9ccd2');
      }
      var roofTint = pal.night ? 1 : (0.93 + b.hue * 0.13);
      var rk = (pal.night ? 0.75 : 0.97) * roofTint;
      this._fillPoly(roofPts, shade(roofCol, rk));
      this._strokePoly(roofPts, pal.buildingEdge, b.area > 2000 ? 1.2 : 0.9);
      // 女儿墙：屋顶内收一圈
      if (!isCtx && b.area > 420) {
        var cxs = 0, cys = 0;
        for (var v = 0; v < b.poly.length; v++) { cxs += b.poly[v][0]; cys += b.poly[v][1]; }
        cxs /= b.poly.length; cys /= b.poly.length;
        var inset = b.poly.map(function (p) {
          var dx = cxs - p[0], dy = cys - p[1], L = Math.hypot(dx, dy) || 1;
          var m = Math.min(1.4, L * 0.2);
          return [p[0] + dx / L * m, p[1] + dy / L * m, h + 0.35];
        });
        var inScr = this._poly(cc, inset);
        if (inScr) this._strokePoly(inScr, shade(roofCol, 1.12), 1);
      }
      // 屋顶纹理：红瓦垄 / 金属板缝 / 砾石点阵——不用贴图，靠线条和点
      if (!isCtx && roofPts.length >= 3) {
        var qx0 = 1e9, qy0 = 1e9, qx1 = -1e9, qy1 = -1e9;
        for (var q3 = 0; q3 < roofPts.length; q3++) {
          if (roofPts[q3][0] < qx0) qx0 = roofPts[q3][0];
          if (roofPts[q3][0] > qx1) qx1 = roofPts[q3][0];
          if (roofPts[q3][1] < qy0) qy0 = roofPts[q3][1];
          if (roofPts[q3][1] > qy1) qy1 = roofPts[q3][1];
        }
        var rwPx = qx1 - qx0, rhPx = qy1 - qy0;
        if (rwPx > 26 && rhPx > 20) {
          ctx.save();
          ctx.beginPath();
          ctx.moveTo(roofPts[0][0], roofPts[0][1]);
          for (var q4 = 1; q4 < roofPts.length; q4++) ctx.lineTo(roofPts[q4][0], roofPts[q4][1]);
          ctx.closePath();
          ctx.clip();
          if (b.cat === 'dorm') {
            ctx.strokeStyle = 'rgba(0,0,0,.12)';
            ctx.lineWidth = 1;
            for (var rx = qx0; rx < qx1; rx += 4.5) {
              ctx.beginPath(); ctx.moveTo(rx, qy0); ctx.lineTo(rx, qy1); ctx.stroke();
            }
          } else if (b.cat === 'gym' || b.sport) {
            ctx.strokeStyle = 'rgba(255,255,255,.16)';
            ctx.lineWidth = 1;
            for (var gx = qx0; gx < qx1; gx += 8) {
              ctx.beginPath(); ctx.moveTo(gx, qy0); ctx.lineTo(gx, qy1); ctx.stroke();
            }
          } else {
            ctx.fillStyle = 'rgba(0,0,0,.055)';
            for (var gy = qy0; gy < qy1; gy += 5) {
              for (var gx2 = qx0 + (gy % 10 ? 2.5 : 0); gx2 < qx1; gx2 += 5) ctx.fillRect(gx2, gy, 1, 1);
            }
          }
          ctx.restore();
        }
      }
      // 屋顶设备：屏幕上太小的不画
      if (!isCtx && b.area > 700) {
        var rw = 0;
        for (var q2 = 0; q2 < roofPts.length; q2++) {
          var n2 = roofPts[(q2 + 1) % roofPts.length];
          rw = Math.max(rw, Math.abs(n2[0] - roofPts[q2][0]));
        }
        if (rw > 34) this._roofUnits(cc, b, roofCol);
      }
    }

    if (sel || hov) {
      var outline = this._poly(cc, b.poly.map(function (p) { return [p[0], p[1], h]; }));
      if (outline) {
        this._strokePoly(outline, sel ? pal.accent : 'rgba(255,255,255,.85)', sel ? 2.4 : 1.8);
      }
      if (sel) {
        var base = this._poly(cc, b.poly.map(function (p) { return [p[0], p[1], 0.1]; }));
        if (base) this._strokePoly(base, pal.accent, 1.6);
      }
    }
    if (pick.length) this._proxies.push({ b: b, faces: pick });
  };

  Viewer.prototype._facade = function (cc, b, face) {
    var ctx = this.ctx, pal = this.pal;
    var floors = Math.max(1, b.floors | 0);
    var fh = b.height / (floors + 0.35);
    var p = face.p, q = face.q;
    var ex = q[0] - p[0], ey = q[1] - p[1];
    var len = Math.hypot(ex, ey) || 1;
    var inset = 0.08;
    var a = [p[0] + ex * inset, p[1] + ey * inset];
    var bb = [q[0] - ex * inset, q[1] - ey * inset];

    // 底层：勒脚一圈略深，楼才"站"在地上
    var base = this._poly(cc, [[a[0], a[1], 0], [bb[0], bb[1], 0], [bb[0], bb[1], 2.4], [a[0], a[1], 2.4]]);
    if (base) this._fillPoly(base, pal.night ? 'rgba(0,0,0,.28)' : 'rgba(92,78,58,.14)');

    for (var f = 1; f <= floors; f++) {
      var z0 = fh * (f - 0.74), z1 = fh * (f - 0.20);
      var quad = this._poly(cc, [[a[0], a[1], z0], [bb[0], bb[1], z0], [bb[0], bb[1], z1], [a[0], a[1], z1]]);
      if (!quad) continue;
      var litWin = pal.night ? rnd01(b.seed + f * 31.7) > 0.40 : false;
      this._fillPoly(quad, pal.night && litWin ? pal.windowLit : pal.window);
    }

    // 竖向分隔：每 6–9 m 一根，别太密
    var step = Math.max(6, len / Math.max(2, Math.round(len / 8)));
    var n = Math.floor(len / step);
    if (n >= 2) {
      ctx.beginPath();
      for (var k = 1; k < n; k++) {
        var t = k / n;
        var x = a[0] + (bb[0] - a[0]) * t, y = a[1] + (bb[1] - a[1]) * t;
        var s1 = this.project(x, y, 2.6), s2 = this.project(x, y, b.height - 0.6);
        if (s1 && s2) { ctx.moveTo(s1[0], s1[1]); ctx.lineTo(s2[0], s2[1]); }
      }
      ctx.strokeStyle = pal.night ? 'rgba(0,0,0,.35)' : 'rgba(90,76,58,.18)';
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  };

  Viewer.prototype._roofUnits = function (cc, b, roofCol) {
    var ctx = this.ctx;
    var seed = b.seed;
    var n = 2 + (seed % 3);
    for (var i = 0; i < n; i++) {
      var rx = lerp(b.minX, b.maxX, 0.22 + 0.56 * rnd01(seed + i * 7.3));
      var ry = lerp(b.minY, b.maxY, 0.22 + 0.56 * rnd01(seed + i * 11.9));
      var w = 5 + rnd01(seed + i * 3.1) * 7;
      var d = 4 + rnd01(seed + i * 5.7) * 5;
      var hh = 1.6 + rnd01(seed + i * 2.3) * 2.4;
      var top = b.height + hh;
      var bottom = b.height;
      var quad = this._poly(cc, [[rx - w / 2, ry - d / 2, bottom], [rx + w / 2, ry - d / 2, bottom],
        [rx + w / 2, ry - d / 2, top], [rx - w / 2, ry - d / 2, top]]);
      var quad2 = this._poly(cc, [[rx + w / 2, ry - d / 2, bottom], [rx + w / 2, ry + d / 2, bottom],
        [rx + w / 2, ry + d / 2, top], [rx + w / 2, ry - d / 2, top]]);
      var roof = this._poly(cc, [[rx - w / 2, ry - d / 2, top], [rx + w / 2, ry - d / 2, top],
        [rx + w / 2, ry + d / 2, top], [rx - w / 2, ry + d / 2, top]]);
      if (quad) this._fillPoly(quad, shade(roofCol, 0.88));
      if (quad2) this._fillPoly(quad2, shade(roofCol, 0.78));
      if (roof) { this._fillPoly(roof, shade(roofCol, 1.12)); this._strokePoly(roof, 'rgba(60,52,40,.35)', 0.8); }
    }
  };

  Viewer.prototype._drawTrees = function (cc) {
    if (!this.show.trees) return;
    // 有底图贴图时，图上已经有真树了，再撒一遍会像麻点
    if (this.scene.data && this.scene.data.ground && this.scene.data.ground.tex) return;
    var ctx = this.ctx, pal = this.pal;
    var arr = [];
    this.scene.trees.forEach(function (t) {
      var c = this.project(t.x, t.y, 0);
      if (!c) return;
      if (c[0] < -60 || c[0] > this.w + 60 || c[1] < -60 || c[1] > this.h + 60) return;
      arr.push({ t: t, c: c, d: c[2] });
    }, this);
    arr.sort(function (a, b) { return b.d - a.d; });
    var leafA = pal.night ? '#31513f' : (this.style === 'vivid' ? '#6fae52' : '#a9bd93');
    var leafB = pal.night ? '#22402f' : (this.style === 'vivid' ? '#3f7a35' : '#8fa87c');
    for (var i = 0; i < arr.length; i++) {
      var c = arr[i].c, t = arr[i].t;
      var r = (this.style === 'vivid' ? 6.0 : 2.7) * t.s * (cc.ortho ? cc.scale : cc.focal / c[2]);
      if (r < 1.0) continue;
      var topY = c[1] - r * 1.9;
      // 树干
      if (r > 2.2) {
        ctx.beginPath();
        ctx.moveTo(c[0], c[1]);
        ctx.lineTo(c[0], topY + r * 0.6);
        ctx.strokeStyle = pal.night ? 'rgba(20,16,12,.8)' : 'rgba(104,86,62,.55)';
        ctx.lineWidth = Math.max(1, r * 0.22);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(c[0], topY, r, 0, Math.PI * 2);
      var g = ctx.createRadialGradient(c[0] - r * 0.35, topY - r * 0.35, r * 0.15, c[0], topY, r);
      g.addColorStop(0, leafA);
      g.addColorStop(1, leafB);
      ctx.fillStyle = g;
      ctx.fill();
      if (r > 3) {
        ctx.strokeStyle = 'rgba(50,60,40,.22)';
        ctx.lineWidth = 0.8;
        ctx.stroke();
      }
    }
  };

  Viewer.prototype._drawGates = function (cc) {
    var ctx = this.ctx, pal = this.pal;
    this.scene.gates.forEach(function (g) {
      var c = this.project(g.p[0], g.p[1], 0);
      if (!c) return;
      var r = 3.2 * (cc.ortho ? cc.scale : cc.focal / c[2]);
      ctx.beginPath();
      ctx.arc(c[0], c[1], Math.max(2, r), 0, Math.PI * 2);
      ctx.fillStyle = pal.accent2;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(c[0], c[1], Math.max(2, r), 0, Math.PI * 2);
      ctx.strokeStyle = 'rgba(255,255,255,.8)';
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }, this);
  };

  Viewer.prototype._drawRoute = function (cc) {
    if (!this.tour || !this.tour.stops.length) return;
    var ctx = this.ctx, pal = this.pal;
    var path = [], i;
    for (i = 0; i < this.tour.stops.length; i++) {
      var pt = this.tour.stops[i].pt;
      var s = this.project(pt[0], pt[1], 1.2);
      if (s) path.push(s);
    }
    if (path.length < 2) return;
    ctx.save();
    ctx.setLineDash([9, 8]);
    ctx.lineDashOffset = -(performance.now() / 90) % 17;
    ctx.strokeStyle = this.tour.color;
    ctx.globalAlpha = 0.75;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(path[0][0], path[0][1]);
    for (i = 1; i < path.length; i++) ctx.lineTo(path[i][0], path[i][1]);
    ctx.stroke();
    ctx.restore();
  };

  Viewer.prototype.setPins = function (pins) {
    this.pins = (pins || []).slice();
    this.dirty = true;
  };

  Viewer.prototype._drawPins = function (cc) {
    var ctx = this.ctx, pal = this.pal;
    var list = (this.pins || []).slice();
    if (this.tour && this.tour.stops) {
      for (var i = 0; i < this.tour.stops.length; i++) {
        var s = this.tour.stops[i];
        list.push({
          b: s.b, pt: s.pt, seq: i + 1, color: this.tour.color,
          small: true, current: i === this.tour.index,
        });
      }
    }
    list.forEach(function (p) {
      var b = p.b || null;
      var x = b ? b.cx : p.pt[0], y = b ? b.cy : p.pt[1];
      var z = b ? b.height + 4 : 4;
      var foot = this.project(x, y, 0.2);
      var head = this.project(x, y, z);
      if (!head || !foot) return;
      var r = p.small ? (p.current ? 9 : 6) : 8;
      ctx.beginPath();
      ctx.moveTo(foot[0], foot[1]);
      ctx.lineTo(head[0], head[1]);
      ctx.strokeStyle = p.color || pal.accent;
      ctx.lineWidth = p.small ? 1.1 : 1.4;
      ctx.globalAlpha = p.small && !p.current ? 0.55 : 1;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(head[0], head[1], r, 0, Math.PI * 2);
      ctx.fillStyle = p.current ? (p.color || pal.accent) : (p.small ? 'rgba(255,253,248,.92)' : (p.color || pal.accent));
      ctx.fill();
      ctx.strokeStyle = p.current ? pal.labelHalo : (p.color || pal.accent);
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.globalAlpha = 1;
      ctx.fillStyle = p.small && !p.current ? (p.color || pal.accent) : '#fff';
      ctx.font = '700 ' + (p.small ? 9 : 10) + 'px ui-sans-serif,system-ui,"PingFang SC","Microsoft YaHei",sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(String(p.seq), head[0], head[1] + 0.5);
    }, this);
  };

  Viewer.prototype._drawLabels = function (cc) {
    if (!this.labels) return;
    var ctx = this.ctx, pal = this.pal;
    var self = this;
    var items = [];
    this.scene.buildings.forEach(function (b) {
      if (b.kind === 'context') return;
      if (!b.name) return;
      var c = self.project(b.cx, b.cy, b.height);
      if (!c) return;
      if (c[0] < 8 || c[0] > self.w - 8 || c[1] < 8 || c[1] > self.h - 8) return;
      var zoom = cc.ortho ? cc.scale : cc.focal / c[2];
      var pri = b.area > 2500 ? 3 : (b.area > 900 ? 2 : 1);
      if (b.id === self.selectedId) pri = 9;
      if (self.tour && self.tour.stops && self.tour.stops.some(function (s) { return s.b === b; })) pri = Math.max(pri, 6);
      // 缩得远时只留大房子和正在讲的房子，别把画面糊满
      var minZoom = pri >= 6 ? 0 : (pri >= 3 ? 0.62 : (pri >= 2 ? 0.95 : 1.35));
      if (zoom < minZoom) return;
      items.push({ b: b, c: c, pri: pri, zoom: zoom });
    });
    items.sort(function (a, b) { return b.pri - a.pri || b.zoom - a.zoom; });
    if (items.length > 46) items = items.slice(0, 46);

    var boxes = [];
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    for (var i = 0; i < items.length; i++) {
      var it = items[i], b = it.b;
      var name = displayName(b);
      if (!name) continue;
      var fs = clamp(11 + it.zoom * 1.8, 11, 14.5);
      ctx.font = '600 ' + fs.toFixed(1) + 'px ui-sans-serif,system-ui,"PingFang SC","Microsoft YaHei",sans-serif';
      var tw = ctx.measureText(name).width;
      var padX = 4, padY = 2.5;
      var bx = it.c[0] + 5, by = it.c[1] - 8 - fs * 0.6;
      if (bx + tw + padX > this.w - 4) bx = this.w - 4 - tw - padX;
      if (bx < 4) bx = 4;
      if (by < fs) by = fs;
      var box = { x1: bx - padX, y1: by - fs / 2 - padY, x2: bx + tw + padX, y2: by + fs / 2 + padY };
      var hit = false;
      for (var k = 0; k < boxes.length; k++) {
        var o = boxes[k];
        if (box.x1 < o.x2 && o.x1 < box.x2 && box.y1 < o.y2 && o.y1 < box.y2) { hit = true; break; }
      }
      if (hit) continue;
      boxes.push(box);
      // 引线
      ctx.beginPath();
      ctx.moveTo(it.c[0], it.c[1]);
      ctx.lineTo(bx - 1, by + fs * 0.32);
      ctx.strokeStyle = pal.night ? 'rgba(230,230,220,.25)' : 'rgba(90,78,60,.30)';
      ctx.lineWidth = 0.9;
      ctx.stroke();
      ctx.lineJoin = 'round';
      ctx.lineWidth = 3.2;
      ctx.strokeStyle = pal.labelHalo;
      ctx.strokeText(name, bx, by);
      ctx.fillStyle = b.id === this.selectedId ? pal.accent : pal.label;
      ctx.fillText(name, bx, by);
    }
  };

  Viewer.prototype._drawZoneLabels = function (cc) {
    if (!this.labels) return;
    var ctx = this.ctx, pal = this.pal;
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    this.scene.zones.forEach(function (z) {
      var c = this.project(z.p[0], z.p[1], 0);
      if (!c) return;
      if (c[0] < 60 || c[0] > this.w - 60 || c[1] < 40 || c[1] > this.h - 40) return;
      var fs = 13;
      ctx.font = '700 ' + fs + 'px ui-sans-serif,system-ui,"PingFang SC","Microsoft YaHei",sans-serif';
      var txt = z.name.split('').join(' ');
      ctx.globalAlpha = 0.55;
      ctx.lineWidth = 4;
      ctx.strokeStyle = pal.labelHalo;
      ctx.strokeText(txt, c[0], c[1]);
      ctx.fillStyle = pal.muted;
      ctx.fillText(txt, c[0], c[1]);
      ctx.globalAlpha = 1;
    }, this);
    ctx.restore();
  };

  Viewer.prototype._drawCompassHint = function (cc) {
    // 空：指北针放在页面 DOM 里，canvas 只负责沙盘本身
  };

  /* ---------------------------------------------------------------- 交互 */
  Viewer.prototype._bindEvents = function () {
    var self = this, canvas = this.canvas;
    var drag = null;

    function pos(e) {
      var r = canvas.getBoundingClientRect();
      var t = e.touches ? e.touches[0] : e;
      return [t.clientX - r.left, t.clientY - r.top];
    }

    function down(e) {
      if (e.button === 2) return;
      self._autoFrame = false;
      var p = pos(e);
      drag = { x: p[0], y: p[1], yaw: self.cam.yaw, pitch: self.cam.pitch, tx: self.cam.tx, ty: self.cam.ty, moved: 0, pan: e.shiftKey || e.button === 1 };
      self.anim = null;
      if (e.preventDefault) e.preventDefault();
    }
    function move(e) {
      var p = pos(e);
      if (!drag) {
        self._hover(p[0], p[1]);
        return;
      }
      var dx = p[0] - drag.x, dy = p[1] - drag.y;
      drag.moved = Math.max(drag.moved, Math.abs(dx) + Math.abs(dy));
      if (drag.pan) {
        var k = self.cam.dist / self.h * 0.9;
        var cy = Math.cos(self.cam.yaw), sy = Math.sin(self.cam.yaw);
        self.cam.tx = drag.tx - (dx * cy + dy * sy) * k;
        self.cam.ty = drag.ty - (-dx * sy + dy * cy) * k;
      } else {
        self.cam.yaw = drag.yaw - dx * 0.006;
        self.cam.pitch = clamp(drag.pitch + dy * 0.004, 12 * D2R, 82 * D2R);
      }
      self.dirty = true;
    }
    function up(e) {
      if (drag && drag.moved < 4) {
        var p = pos(e);
        self._click(p[0], p[1]);
      }
      drag = null;
    }
    canvas.addEventListener('mousedown', down);
    global.addEventListener('mousemove', move);
    global.addEventListener('mouseup', up);
    canvas.addEventListener('contextmenu', function (e) { e.preventDefault(); });
    canvas.addEventListener('wheel', function (e) {
      e.preventDefault();
      self._autoFrame = false;
      var f = Math.exp(clamp(e.deltaY, -120, 120) * 0.0016);
      self.cam.dist = clamp(self.cam.dist * f, 120, 12000);
      self.dirty = true;
    }, { passive: false });
    canvas.addEventListener('touchstart', function (e) {
      if (e.touches.length === 1) down(e);
    }, { passive: true });
    canvas.addEventListener('touchmove', function (e) {
      if (e.touches.length === 1) { move(e); e.preventDefault(); }
    }, { passive: false });
    canvas.addEventListener('touchend', up);
    global.addEventListener('resize', function () { self.resize(); self.dirty = true; });
  };

  Viewer.prototype._hit = function (sx, sy) {
    if (!this._proxies) return null;
    // 从近到远找第一个命中的
    var list = this._proxies;
    for (var i = list.length - 1; i >= 0; i--) {
      var pr = list[i];
      for (var k = 0; k < pr.faces.length; k++) {
        if (pointInPoly(sx, sy, pr.faces[k])) return pr.b;
      }
    }
    return null;
  };

  Viewer.prototype._hover = function (sx, sy) {
    var b = this._hit(sx, sy);
    var id = b ? b.id : null;
    if (id !== this.hoverId) {
      this.hoverId = id;
      this.canvas.style.cursor = b ? 'pointer' : 'grab';
      this.dirty = true;
      this.emit('hover', b);
    }
  };

  Viewer.prototype._click = function (sx, sy) {
    var b = this._hit(sx, sy);
    this.selectedId = b ? b.id : null;
    this.dirty = true;
    this.emit('select', b);
  };

  Viewer.prototype.select = function (id, fly) {
    this.selectedId = id;
    var b = this.scene.byId[id];
    if (b && fly) {
      this.setCamera({ tx: b.cx, ty: b.cy, dist: Math.max(260, Math.min(this.cam.dist, 520)),
        pitch: 32 * D2R, yaw: this.cam.yaw }, 800);
    }
    this.dirty = true;
    this.emit('select', b || null);
  };

  Viewer.prototype.focus = function (id, ms) {
    var b = this.scene.byId[id] || this.scene.byPoi[id];
    if (!b) return false;
    this.selectedId = b.id;
    this.setCamera({ tx: b.cx, ty: b.cy, dist: 420, pitch: 34 * D2R }, ms == null ? 950 : ms);
    this.emit('select', b);
    return true;
  };

  /* ---------------------------------------------------------------- 游线播放 */
  Viewer.prototype.setTour = function (route) {
    if (typeof route === 'string') {
      var self = this;
      route = this.scene.routes.filter(function (r) { return r.id === route; })[0] || null;
    }
    this.tour = route ? { id: route.id, name: route.name, color: route.color, blurb: route.blurb, stops: route.stops,
      playing: false, index: -1, t0: 0 } : null;
    this.tourIndex = -1;
    if (this.tour) {
      this.goStop(0, 0);
      this.tour.playing = true;
      this.emit('tour', this.tour);
    } else {
      this.emit('tour', null);
    }
    this.dirty = true;
    return this.tour;
  };

  Viewer.prototype.goStop = function (i, ms) {
    if (!this.tour || !this.tour.stops.length) return;
    var n = this.tour.stops.length;
    i = ((i % n) + n) % n;
    this.tour.index = i;
    var s = this.tour.stops[i];
    var b = s.b;
    var dist = b ? (b.area > 3000 ? 640 : (b.area > 900 ? 500 : 400)) : 340;
    this.setCamera({
      tx: s.pt[0], ty: s.pt[1],
      dist: dist, pitch: 34 * D2R,
      yaw: this.cam.yaw + 0.10,
    }, ms == null ? 1600 : ms);
    this.emit('tourstop', { tour: this.tour, index: i, stop: s });
    if (b) {
      this.selectedId = b.id;
      this.emit('select', b);
    }
  };

  Viewer.prototype.nextStop = function () { if (this.tour) this.goStop(this.tour.index + 1); };
  Viewer.prototype.prevStop = function () { if (this.tour) this.goStop(this.tour.index - 1); };
  Viewer.prototype.toggleTour = function (on) {
    if (!this.tour) return;
    this.tour.playing = on == null ? !this.tour.playing : !!on;
    this.emit('tour', this.tour);
  };

  Viewer.prototype.getScale = function () {           // 目标处 1 像素 = 多少米
    var cc = this._cc || this._cam();
    return 1 / (cc.ortho ? cc.scale : cc.focal / this.cam.dist);
  };

  Viewer.prototype.destroy = function () {
    cancelAnimationFrame(this.raf);
  };

  /* ---------------------------------------------------------------- 导出 */
  global.Campus3D = {
    create: function (canvas, data, opts) { return new Viewer(canvas, buildScene(data), opts); },
    buildScene: buildScene,
    PALETTE: PALETTE,
    CAT_COLOR: CAT_COLOR,
    CAT_NAME: CAT_NAME,
    SRC_NAME: SRC_NAME,
    version: '13.2',
  };
})(window);
