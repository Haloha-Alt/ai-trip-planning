/* ============================================================================
   校园 3D 沙盘 · 页面逻辑（viewer）
   引擎在 campus3d.js，这里只管 UI：工具条、楼栋列表、游线卡片、比例尺。
   ========================================================================== */
(function () {
  'use strict';

  // 数据集：默认「校方接口真实轮廓版」；?dataset=plan 平面图剖分版；?dataset=schematic 旧示意版
  var qs = location.search;
  var DATA = window.CAMPUS3D_PORTAL || window.CAMPUS3D_PLAN || window.CAMPUS3D_DATA;
  if (/[?&]dataset=plan\b/.test(qs) && window.CAMPUS3D_PLAN) DATA = window.CAMPUS3D_PLAN;
  if (/[?&]dataset=schematic\b/.test(qs) && window.CAMPUS3D_DATA) DATA = window.CAMPUS3D_DATA;

  // 顶栏标明当前数据集，避免"看到的是哪个版本"搞混
  var $ = function (id) { return document.getElementById(id); };
  (function () {
    var tag = $('dataTag');
    if (!tag) return;
    if (DATA === window.CAMPUS3D_PORTAL) tag.textContent = '校方接口 · ' + (DATA.buildings || []).length + ' 栋';
    else if (DATA === window.CAMPUS3D_PLAN) tag.textContent = '平面图版';
    else tag.textContent = '示意版';
  })();
  var err = $('err');

  function fail(msg) {
    if (!err) return;
    err.hidden = false;
    err.textContent = msg;
    console.error(msg);
  }

  if (!DATA) { fail('没找到数据：campus3d-data.js 没加载上。先跑 tools/build_campus3d.py 生成。'); return; }

  // 出错别白屏：把消息挂到左下角的错误框里（也写 console）
  window.addEventListener('error', function (e) {
    fail('脚本报错：' + e.message + '\n@ ' + String(e.filename || '').split('/').pop() + ':' + e.lineno
      + (e.error && e.error.stack ? '\n' + e.error.stack : ''));
  });

  var rawById = {};
  (DATA.buildings || []).forEach(function (b) { rawById[b.id] = b; });

  var viewer;
  try {
    viewer = window.Campus3D.create($('stage'), DATA, { palette: 'day' });
  } catch (err) {
    fail('3D 引擎初始化失败：' + (err && err.message) + '\n' + (err && err.stack ? err.stack : ''));
    return;
  }

  // 有底图就贴上（校方平面图剖分版）
  (function () {
    var tex = DATA.ground && DATA.ground.tex;
    if (!tex || !tex.src) return;
    var img = new Image();
    img.onload = function () { viewer.setTextureImage(img); };
    img.onerror = function () { fail('底图加载失败：' + tex.src); };
    img.src = tex.src;
  })();
  var CAT_NAME = window.Campus3D.CAT_NAME;
  var SRC_NAME = window.Campus3D.SRC_NAME;

  /* ------------------------------------------------------------ URL 参数 */
  var qs = new URLSearchParams(location.search);
  var tourTimer = null;

  function findBuilding(token) {
    var b = viewer.scene.byPoi[token] || viewer.scene.byId[token];
    if (b) return b;
    var list = viewer.scene.buildings, i;
    for (i = 0; i < list.length; i++) if (list[i].name === token) return list[i];
    for (i = 0; i < list.length; i++) {
      if (list[i].name && (list[i].name.indexOf(token) >= 0 || token.indexOf(list[i].name) >= 0)) return list[i];
    }
    return null;
  }

  function readPins() {
    var raw = (qs.get('stops') || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    if (!raw.length) return [];
    var days = (qs.get('days') || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    var colors = ['#A8431D', '#2F6B4F', '#2F5F8A', '#7A4E8C', '#8A5A12', '#2F6B7A'];
    return raw.map(function (poi, i) {
      var b = findBuilding(poi);
      var pt = b ? [b.cx, b.cy] : [0, 0];
      if (!b) {
        for (var k = 0; k < viewer.scene.pois.length; k++) {
          if (viewer.scene.pois[k].poi_id === poi) { pt = viewer.scene.pois[k].p; break; }
        }
      }
      var d = days[i] ? (parseInt(days[i], 10) - 1) % colors.length : 0;
      return { poi: poi, b: b, pt: pt, seq: i + 1, color: colors[d] };
    });
  }

  var pins = readPins();
  if (pins.length) {
    viewer.setPins(pins);
    var first = pins[0];
    if (first.b) viewer.select(first.b.id, false);
  }

  /* --------------------------------------------------------------- 顶栏 */
  function seg(id, attr, fn) {
    var box = $(id);
    if (!box) return;
    box.addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (!btn) return;
      Array.prototype.forEach.call(box.querySelectorAll('button'), function (b) { b.classList.toggle('on', b === btn); });
      fn(btn.getAttribute(attr));
    });
  }
  seg('segProj', 'data-p', function (v) { viewer.setProjection(v); });
  seg('segLight', 'data-l', function (v) { viewer.setPalette(v); document.body.classList.toggle('night', v === 'night'); });

  $('btnLabels').addEventListener('click', function () {
    var on = this.getAttribute('aria-pressed') !== 'true';
    this.setAttribute('aria-pressed', String(on));
    viewer.setLabels(on);
  });
  $('btnContext').addEventListener('click', function () {
    var on = this.getAttribute('aria-pressed') !== 'true';
    this.setAttribute('aria-pressed', String(on));
    viewer.setContext(on);
  });
  $('btnStyle').addEventListener('click', function () {
    var vivid = viewer.style !== 'vivid';
    viewer.setStyle(vivid ? 'vivid' : 'paper');
    this.setAttribute('aria-pressed', String(vivid));
    this.textContent = vivid ? '实景' : '纸模';
  });
  // 没有游线就把巡游按钮收起来，别点了没反应
  if (!viewer.scene.routes.length && $('btnTour')) $('btnTour').hidden = true;

  $('btnTour').addEventListener('click', function () {
    if (viewer.tour) { stopTour(); this.textContent = '▶ 巡游'; return; }
    var first = viewer.scene.routes[0];
    if (!first) return;
    startTour(first.id);
  });
  $('btnPanel').addEventListener('click', function () { $('panel').classList.toggle('open'); });

  /* --------------------------------------------------------------- 页签 */
  document.querySelectorAll('.tabs button').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.tabs button').forEach(function (x) { x.classList.toggle('on', x === b); });
      document.querySelectorAll('.pane').forEach(function (p) { p.classList.toggle('on', p.id === 'pane-' + b.dataset.tab); });
    });
  });

  /* --------------------------------------------------------------- 楼栋列表 */
  var filterCat = 'all', keyword = '';

  function catOf(b) { return b.cat === 'context' ? 'context' : b.cat; }

  function renderList() {
    var box = $('list');
    var items = viewer.scene.buildings.filter(function (b) {
      if (!b.name) return false;
      if (filterCat !== 'all' && b.cat !== filterCat) return false;
      if (keyword && b.name.indexOf(keyword) < 0) return false;
      return true;
    }).sort(function (a, b) {
      return (b.area || 0) - (a.area || 0);
    });

    if (!items.length) { box.innerHTML = '<li style="color:var(--sub);cursor:default">没找到。换个词试试。</li>'; return; }
    box.innerHTML = items.map(function (b) {
      var raw = rawById[b.id] || {};
      var srcLabel = SRC_NAME[b.src] || b.src;
      return '<li data-id="' + b.id + '"' + (viewer.selectedId === b.id ? ' class="on"' : '') + '>'
        + '<span class="dot ' + b.src + '" title="' + srcLabel + '"></span>'
        + '<span class="nm"><b>' + b.name + '</b>'
        + '<span>' + (CAT_NAME[b.cat] || b.cat) + ' · ' + (b.floors || '?') + ' 层'
        + (b.area ? ' · ' + Math.round(b.area / 100) * 100 + ' ㎡' : '') + '</span></span>'
        + '</li>';
    }).join('');
  }

  $('list').addEventListener('click', function (e) {
    var li = e.target.closest('li[data-id]');
    if (!li) return;
    viewer.focus(li.getAttribute('data-id'));
    if (window.innerWidth <= 900) $('panel').classList.remove('open');
  });

  $('search').addEventListener('input', function () { keyword = this.value.trim(); renderList(); });

  document.querySelectorAll('#filters .chip').forEach(function (c) {
    c.addEventListener('click', function () {
      filterCat = c.dataset.cat;
      document.querySelectorAll('#filters .chip').forEach(function (x) { x.classList.toggle('on', x === c); });
      renderList();
    });
  });

  /* --------------------------------------------------------------- 详情 */
  function detailHtml(b) {
    if (!b) {
      return '<div class="card"><div class="kicker">怎么看</div>'
        + '<h3>点一栋楼</h3>'
        + '<p class="desc">左键拖动旋转视角，滚轮缩放，Shift 拖动平移；点楼栋看名字、层数和数据出处。'
        + '右边「游线」里有三条现成路线，跟着镜头走一圈最快。</p>'
        + '<div class="row"><button class="btn" data-act="tour">播放「新生第一天」</button></div></div>';
    }
    var raw = rawById[b.id] || {};
    var srcCls = b.src === 'osm' || b.src === 'gaode' ? 'ok' : (b.src === 'seed' ? 'warn' : '');
    var stopOf = viewer.scene.routes.filter(function (r) {
      return r.stops.some(function (s) { return s.b && s.b.id === b.id; });
    }).map(function (r) { return r.name; });
    var unnamed = !b.name;

    return '<div class="card">'
      + '<div class="kicker">' + (unnamed ? '背景体量 · 未命名' : (CAT_NAME[b.cat] || b.cat))
      + (stopOf.length ? ' · 在「' + stopOf[0] + '」里' : '') + '</div>'
      + '<h3>' + (unnamed ? '未命名建筑' : b.name) + '</h3>'
      + '<div class="meta">'
      + '<span class="tag ' + srcCls + '">' + (SRC_NAME[b.src] || b.src) + '</span>'
      + '<span class="tag">' + (b.floors || '?') + ' 层 · 约 ' + Math.round(b.height) + ' m</span>'
      + '<span class="tag">' + Math.round(b.area / 100) * 100 + ' ㎡</span>'
      + (b.poi_id ? '<span class="tag">' + b.poi_id + '</span>' : '')
      + '</div>'
      + (b.note ? '<p class="desc">' + b.note + '</p>' : '')
      + (unnamed ? '<p class="desc">这栋是按街区肌理补的体量，公开数据里没有它的名字。'
        + '去「画图工具」里点中它，就能改名、改层数、改轮廓。</p>' : '')
      + '<p class="desc">楼位坐标 ' + (raw.center ? raw.center[1].toFixed(6) + ', ' + raw.center[0].toFixed(6) + '（GCJ-02）' : '—') + '</p>'
      + '<div class="row">'
      + '<button class="btn" data-act="zoom">飞到这儿</button>'
      + '<button class="btn" data-act="orbit">绕它转一圈</button>'
      + '</div></div>';
  }

  function showDetail(b) {
    $('detail').innerHTML = detailHtml(b);
    var bar = $('pickbar');
    if (!b) { bar.classList.remove('show'); return; }
    bar.innerHTML = '<b>' + b.name + '</b><em>' + (CAT_NAME[b.cat] || b.cat) + ' · ' + (b.floors || '?') + ' 层 · '
      + (SRC_NAME[b.src] || '') + '</em>'
      + '<button class="btn" data-act="zoom">飞到</button>'
      + '<button class="x" data-act="close" title="取消选中">×</button>';
    bar.classList.add('show');
    if (viewer.tour) bar.classList.remove('show');
  }

  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-act]');
    if (!btn) return;
    var act = btn.getAttribute('data-act');
    var b = viewer.selectedId ? viewer.scene.byId[viewer.selectedId] : null;
    if (act === 'zoom' && b) viewer.focus(b.id);
    if (act === 'orbit' && b) {
      viewer.setCamera({ tx: b.cx, ty: b.cy, dist: 430, pitch: 28 * Math.PI / 180, yaw: viewer.cam.yaw + Math.PI * 0.75 }, 1400);
    }
    if (act === 'close') { viewer.select(null); }
    if (act === 'tour') startTour(viewer.scene.routes[0].id);
    if (act === 'play') startTour(btn.getAttribute('data-route'));
  });

  viewer.on('select', function (b) {
    showDetail(b);
    renderList();
    Array.prototype.forEach.call(document.querySelectorAll('#list li'), function (li) {
      li.classList.toggle('on', b && li.getAttribute('data-id') === b.id);
    });
  });

  /* --------------------------------------------------------------- 游线 */
  function routeMinutes(route) {
    var m = 0;
    for (var i = 1; i < route.stops.length; i++) {
      var a = route.stops[i - 1].pt, b = route.stops[i].pt;
      m += Math.hypot(b[0] - a[0], b[1] - a[1]) / 78;     // 78 m/min 步行
    }
    return Math.max(1, Math.round(m));
  }

  function renderRoutes() {
    if (!viewer.scene.routes.length) {
      $('routes').innerHTML = '<p class="muted" style="padding:14px 4px;line-height:1.7">'
        + '这个数据集还没有游线。<br>游线是挂在具名 POI 上的，平面图剖分版暂时没有名字，'
        + '所以这里空着；切回 <a href="?dataset=schematic">示意版</a> 可以看三条游线。</p>';
      return;
    }
    $('routes').innerHTML = viewer.scene.routes.map(function (r) {
      return '<div class="route" data-route="' + r.id + '">'
        + '<h3><i style="background:' + r.color + '"></i>' + r.name + '</h3>'
        + '<p>' + r.blurb + '</p>'
        + '<div class="facts"><span>' + r.stops.length + ' 站</span><span>步行约 ' + routeMinutes(r) + ' 分钟</span></div>'
        + '<div class="acts"><button class="btn primary" data-act="play" data-route="' + r.id + '">播放这条</button>'
        + '<button class="btn" data-act="open" data-route="' + r.id + '">看站点</button></div>'
        + '<div class="stops"><ol>' + r.stops.map(function (s) {
          return '<li data-route="' + r.id + '" data-poi="' + s.poi + '">' + s.title + '</li>';
        }).join('') + '</ol></div></div>';
    }).join('');
  }

  $('routes').addEventListener('click', function (e) {
    var li = e.target.closest('li[data-poi]');
    if (li) {
      var b = viewer.scene.byPoi[li.getAttribute('data-poi')];
      if (b) viewer.focus(b.id);
      return;
    }
    var btn = e.target.closest('button');
    if (!btn) return;
    var card = btn.closest('.route');
    if (btn.getAttribute('data-act') === 'open') {
      card.classList.toggle('open');
      btn.textContent = card.classList.contains('open') ? '收起' : '看站点';
    }
  });

  function startTour(id) {
    var route = viewer.scene.routes.filter(function (r) { return r.id === id; })[0];
    if (!route) return;
    viewer.setTour(route);
    $('tourbar').classList.add('show');
    $('pickbar').classList.remove('show');
    $('btnTour').textContent = '■ 停止';
    autoAdvance(true);
  }

  function stopTour() {
    viewer.setTour(null);
    $('tourbar').classList.remove('show');
    $('btnTour').textContent = '▶ 巡游';
    autoAdvance(false);
  }

  function autoAdvance(on) {
    if (tourTimer) { clearTimeout(tourTimer); tourTimer = null; }
    if (!on) return;
    tourTimer = setTimeout(function () {
      if (!viewer.tour) return;
      viewer.nextStop();
      autoAdvance(viewer.tour && viewer.tour.playing);
    }, 9000);
  }

  viewer.on('tour', function (t) { if (!t) autoAdvance(false); });

  viewer.on('tourstop', function (ev) {
    var t = ev.tour, s = ev.stop;
    $('tourbar').querySelector('.tb-route').textContent = t.name;
    $('tourbar').querySelector('.tb-step').textContent = '第 ' + (ev.index + 1) + ' / ' + t.stops.length + ' 站';
    $('tourbar').querySelector('h3').textContent = s.title;
    $('tourbar').querySelector('p').textContent = s.text;
    $('tourbar').querySelector('.dots').innerHTML = t.stops.map(function (_, i) {
      return '<i class="' + (i === ev.index ? 'on' : (i < ev.index ? 'done' : '')) + '"></i>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('#routes li[data-poi]'), function (li) {
      li.classList.toggle('on', li.getAttribute('data-poi') === s.poi);
    });
    viewer.tour && viewer.tour.playing && autoAdvance(true);
  });

  $('tourbar').addEventListener('click', function (e) {
    var b = e.target.closest('[data-tour]');
    if (!b) return;
    var act = b.getAttribute('data-tour');
    if (act === 'next') { viewer.nextStop(); autoAdvance(true); }
    if (act === 'prev') { viewer.prevStop(); autoAdvance(true); }
    if (act === 'play') {
      viewer.toggleTour();
      b.textContent = viewer.tour.playing ? '⏸' : '▶';
      autoAdvance(viewer.tour.playing);
    }
    if (act === 'close') stopTour();
  });

  /* --------------------------------------------------------------- 比例尺 */
  function niceLen(m) {
    var p = Math.pow(10, Math.floor(Math.log(m) / Math.LN10));
    var c = [1, 2, 2.5, 5, 10];
    for (var i = 0; i < c.length; i++) if (c[i] * p >= m * 0.55) return c[i] * p;
    return 10 * p;
  }

  var lastHud = 0;
  viewer.on('frame', function () {
    var now = performance.now();
    if (now - lastHud < 90) return;
    lastHud = now;
    var mpp = viewer.getScale();
    var target = 96 * mpp;
    var len = niceLen(target);
    var px = len / mpp;
    var bar = $('sbBar');
    if (bar) bar.style.width = px.toFixed(0) + 'px';
    $('sbTxt').textContent = len >= 1000 ? (len / 1000) + ' km' : len + ' m';
    var needle = $('needle');
    if (needle) needle.style.transform = 'rotate(' + (viewer.cam.yaw * 180 / Math.PI).toFixed(1) + 'deg)';
  });

  /* --------------------------------------------------------------- 键盘 */
  document.addEventListener('keydown', function (e) {
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea') return;
    var k = e.key.toLowerCase();
    if (k === 'arrowright' || k === 'n') { viewer.nextStop(); autoAdvance(true); }
    if (k === 'arrowleft' || k === 'p') { viewer.prevStop(); autoAdvance(true); }
    if (k === 'r') viewer.reset();
    if (k === 'o') viewer.setProjection(viewer.projection === 'ortho' ? 'persp' : 'ortho');
    if (k === '1') viewer.setPalette('day');
    if (k === '2') viewer.setPalette('dusk');
    if (k === '3') viewer.setPalette('night');
    if (k === 'escape') { stopTour(); viewer.select(null); }
  });

  /* --------------------------------------------------------------- 启动 */
  renderList();
  renderRoutes();
  showDetail(pins.length && pins[0].b ? pins[0].b : null);

  // 深链：?light=night|dusk|day &proj=persp|ortho &style=paper|vivid
  (function () {
    var light = qs.get('light');
    if (light && ['day', 'dusk', 'night'].indexOf(light) >= 0) {
      viewer.setPalette(light);
      Array.prototype.forEach.call($('segLight').querySelectorAll('button'), function (b) {
        b.classList.toggle('on', b.getAttribute('data-l') === light);
      });
    }
    var st = qs.get('style');
    if (st === 'paper' || st === 'vivid') {
      viewer.setStyle(st);
      $('btnStyle').setAttribute('aria-pressed', String(st === 'vivid'));
      $('btnStyle').textContent = st === 'vivid' ? '实景' : '纸模';
    }
    if (qs.get('proj') === 'ortho' || qs.get('proj') === 'persp') {
      viewer.setProjection(qs.get('proj'));
      Array.prototype.forEach.call($('segProj').querySelectorAll('button'), function (b) {
        b.classList.toggle('on', b.getAttribute('data-p') === qs.get('proj'));
      });
    }
    // 投影按钮跟当前状态对齐（默认是等距）
    Array.prototype.forEach.call($('segProj').querySelectorAll('button'), function (b) {
      b.classList.toggle('on', b.getAttribute('data-p') === viewer.projection);
    });
  })();

  // 数据出处统计
  (function () {
    var counts = {}, total = 0, named = 0;
    viewer.scene.buildings.forEach(function (b) {
      counts[b.src] = (counts[b.src] || 0) + 1;
      total++;
      if (b.name) named++;
    });
    var rows = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; }).map(function (k) {
      return '<tr><td><span class="dot ' + k + '" style="display:inline-block;vertical-align:middle;margin-right:6px"></span>'
        + (SRC_NAME[k] || k) + '</td><td>' + counts[k] + ' 栋</td></tr>';
    });
    rows.push('<tr><td>具名 / 未命名</td><td>' + named + ' 栋 / ' + (total - named) + ' 栋</td></tr>');
    rows.push('<tr><td>合计</td><td>' + total + ' 栋 · 树 ' + (DATA.trees || []).length + ' 棵 · 道路 '
      + ((DATA.ground && DATA.ground.roads) || []).length + ' 条</td></tr>');
    rows.push('<tr><td>数据来源</td><td>校园地图服务 <code>/openmap/mapi/bd/v1/bound</code>（公开接口，无需登录）</td></tr>');
    rows.push('<tr><td>构建</td><td>v13.4 · 2026-12-02 · 442 栋真实轮廓</td></tr>');
    $('srcTable').innerHTML = rows.join('');
  })();

  if (qs.get('tour')) {
    startTour(qs.get('tour'));
  } else if (qs.get('focus')) {
    viewer.focus(qs.get('focus'));
  } else if (pins.length) {
    var fb = pins[0].b;
    viewer.setCamera({ tx: fb ? fb.cx : 0, ty: fb ? fb.cy : 0, dist: 900, pitch: 34 * Math.PI / 180 }, 0);
  } else {
    // 先定视角（方位/俯角），再取景 —— 反过来的话 fit 算的是另一个角度的包围盒，会把边角切掉
    viewer.setCamera({ yaw: 26 * Math.PI / 180, pitch: 33 * Math.PI / 180 }, 0);
    viewer.fit(null, 0);
  }

  // 窗口尺寸变化 → 重设画布
  if (window.ResizeObserver) {
    new ResizeObserver(function () { viewer.resize(); viewer.dirty = true; }).observe($('stage').parentNode);
  }

  // 调试：?debug=1 时在左上角显示相机/场景状态
  if (qs.get('debug') === '1') {
    var dbg = document.createElement('div');
    dbg.style.cssText = 'position:fixed;left:8px;top:68px;z-index:60;background:rgba(0,0,0,.82);color:#8f8;'
      + 'font:11px/1.45 ui-monospace,Consolas,monospace;padding:7px 9px;border-radius:7px;white-space:pre-wrap';
    document.body.appendChild(dbg);
    setInterval(function () {
      var c = viewer.cam;
      dbg.textContent = 'proj=' + viewer.projection + '  canvas=' + viewer.w + '×' + viewer.h
        + '\ndist=' + c.dist.toFixed(1) + '  target=' + c.tx.toFixed(0) + ',' + c.ty.toFixed(0)
        + '\nyaw=' + (c.yaw * 180 / Math.PI).toFixed(1) + '°  pitch=' + (c.pitch * 180 / Math.PI).toFixed(1) + '°'
        + '\nscale=' + viewer.getScale().toFixed(3) + ' px/m  plates=' + viewer.scene.plates.length;
    }, 250);
  }

  var hint = $('hint');
  hint.classList.add('show');
  setTimeout(function () { hint.classList.remove('show'); }, 5200);

  // 调试用：把 view 挂出去，方便控制台里玩
  window.__viewer = viewer;
})();
