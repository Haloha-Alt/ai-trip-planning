/* ============================================================================
   描楼工具 · 2D 平面编辑 + 实时 3D 预览
   - 数据就是 campus3d.json（和 3D 页面同一份）
   - 点一下加一栋方块，或者画多边形；拖顶点 / 整栋移动 / 旋转 / 缩放
   - 底图：把卫星截图拖进来，对齐后沿着屋顶点
   ========================================================================== */
(function () {
  'use strict';

  var DATA = window.CAMPUS3D_DATA;
  var $ = function (id) { return document.getElementById(id); };
  if (!DATA) {
    document.body.innerHTML = '<pre style="padding:24px">缺少 campus3d-data.js：先跑 tools/build_campus3d.py。</pre>';
    return;
  }

  var LON0 = DATA.campus.center[0], LAT0 = DATA.campus.center[1];
  var KX = 111320 * Math.cos(LAT0 * Math.PI / 180), KY = 110540;
  function toXY(p) { return [(p[0] - LON0) * KX, (p[1] - LAT0) * KY]; }
  function toLL(p) { return [LON0 + p[0] / KX, LAT0 + p[1] / KY]; }
  function r6(v) { return Math.round(v * 1e6) / 1e6; }

  var model = JSON.parse(JSON.stringify(DATA));
  var selId = null;
  var mode = 'select';
  var draft = [];                 // 多边形草稿（米）
  var undoStack = [], redoStack = [];
  var bg = null;                  // {img, opacity, pxPerM, cx, cy}

  /* ------------------------------------------------------------ 视图 */
  var canvas = $('map2d');
  var ctx = canvas.getContext('2d');
  var W = 0, H = 0, dpr = 1;
  var view = { cx: 0, cy: 0, scale: 0.3 };
  var didFit = false;

  function resize() {
    var r = canvas.parentNode.getBoundingClientRect();
    dpr = Math.min(2, window.devicePixelRatio || 1);
    W = Math.max(320, Math.round(r.width));
    H = Math.max(240, Math.round(r.height));
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    // 首次拿到真实尺寸时再取一次景（脚本刚跑时布局可能还是 0）
    if (!didFit && W > 400 && H > 300) {
      didFit = true;
      fitView();
    }
    dirty2d = true;
  }

  function w2s(x, y) { return [(x - view.cx) * view.scale + W / 2, H / 2 - (y - view.cy) * view.scale]; }
  function s2w(sx, sy) { return [(sx - W / 2) / view.scale + view.cx, (H / 2 - sy) / view.scale + view.cy]; }

  function fitView() {
    var pts = [];
    (model.plates || [model.plate || []]).forEach(function (pl) {
      pl.forEach(function (p) { pts.push(toXY(p)); });
    });
    if (!pts.length) return;
    var xs = pts.map(function (p) { return p[0]; }), ys = pts.map(function (p) { return p[1]; });
    var minX = Math.min.apply(null, xs), maxX = Math.max.apply(null, xs);
    var minY = Math.min.apply(null, ys), maxY = Math.max.apply(null, ys);
    view.cx = (minX + maxX) / 2;
    view.cy = (minY + maxY) / 2;
    view.scale = Math.min((W - 80) / Math.max(1, maxX - minX), (H - 80) / Math.max(1, maxY - minY));
    dirty2d = true;
  }

  /* ------------------------------------------------------------ 几何 */
  function areaOf(poly) {
    var s = 0;
    for (var i = 0; i < poly.length; i++) {
      var a = toXY(poly[i]), b = toXY(poly[(i + 1) % poly.length]);
      s += a[0] * b[1] - b[0] * a[1];
    }
    return Math.abs(s) / 2;
  }
  function centerOf(poly) {
    var x = 0, y = 0;
    for (var i = 0; i < poly.length; i++) { var p = toXY(poly[i]); x += p[0]; y += p[1]; }
    return toLL([x / poly.length, y / poly.length]);
  }
  function recalc(b) {
    b.area = Math.round(areaOf(b.poly));
    b.center = centerOf(b.poly).map(r6);
    b.height = Math.round((b.floors * 3.7 + 1.4) * 10) / 10;
  }
  function pointInPoly(px, py, polyXY) {
    var inside = false;
    for (var i = 0, j = polyXY.length - 1; i < polyXY.length; j = i++) {
      var xi = polyXY[i][0], yi = polyXY[i][1], xj = polyXY[j][0], yj = polyXY[j][1];
      if (((yi > py) !== (yj > py)) && (px < (xj - xi) * (py - yi) / (yj - yi + 1e-12) + xi)) inside = !inside;
    }
    return inside;
  }
  function bboxOf(b) {
    var xs = b.poly.map(function (p) { return toXY(p)[0]; });
    var ys = b.poly.map(function (p) { return toXY(p)[1]; });
    b.minX = Math.min.apply(null, xs); b.maxX = Math.max.apply(null, xs);
    b.minY = Math.min.apply(null, ys); b.maxY = Math.max.apply(null, ys);
  }
  function transform(b, fn) {
    b.poly = b.poly.map(function (p) { return toLL(fn(toXY(p))); });
    recalc(b); bboxOf(b);
  }
  function rotate(b, deg) {
    var c = toXY(b.center), a = deg * Math.PI / 180, ca = Math.cos(a), sa = Math.sin(a);
    transform(b, function (p) {
      var dx = p[0] - c[0], dy = p[1] - c[1];
      return [c[0] + dx * ca - dy * sa, c[1] + dx * sa + dy * ca];
    });
  }
  function scaleBy(b, k) {
    var c = toXY(b.center);
    transform(b, function (p) { return [c[0] + (p[0] - c[0]) * k, c[1] + (p[1] - c[1]) * k]; });
  }

  /* ------------------------------------------------------------ 撤销 */
  function snapshot() { return JSON.stringify(model); }
  function pushUndo() {
    undoStack.push(snapshot());
    if (undoStack.length > 40) undoStack.shift();
    redoStack.length = 0;
    updateUndoBtn();
  }
  function undo() {
    if (!undoStack.length) return;
    redoStack.push(snapshot());
    model = JSON.parse(undoStack.pop());
    selId = null;
    afterChange();
    updateUndoBtn();
  }
  function redo() {
    if (!redoStack.length) return;
    undoStack.push(snapshot());
    model = JSON.parse(redoStack.pop());
    selId = null;
    afterChange();
    updateUndoBtn();
  }
  function updateUndoBtn() {
    var b = $('btnUndo');
    b.textContent = '撤销（Ctrl+Z）' + (undoStack.length ? ' · ' + undoStack.length : '');
    b.disabled = !undoStack.length;
    b.style.opacity = undoStack.length ? 1 : .45;
  }

  /* ------------------------------------------------------------ 2D 绘制 */
  var dirty2d = true;

  var CAT_FILL = {
    library: '#c9d6ce', teaching: '#e0d7c5', canteen: '#e7d1ba', dorm: '#ddd2c1',
    gym: '#ccd4d8', activity: '#dacdd5', medical: '#e5dcd4', museum: '#dbcfb7',
    service: '#dbd6cc', gate: '#d8c2a2', main: '#d8cdba', context: '#dfd9cc',
  };

  function draw() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#f7f4ec';
    ctx.fillRect(0, 0, W, H);

    // 底图（可平移 / 缩放 / 旋转）
    if (bg && bg.img) {
      var iw = bg.img.width / bg.pxPerM, ih = bg.img.height / bg.pxPerM;
      var c0 = w2s(bg.cx, bg.cy);
      ctx.save();
      ctx.globalAlpha = bg.opacity;
      ctx.translate(c0[0], c0[1]);
      ctx.rotate((bg.rot || 0) * Math.PI / 180);
      ctx.scale(view.scale, view.scale);
      ctx.drawImage(bg.img, -iw / 2, -ih / 2, iw, ih);
      ctx.restore();
    }

    // 底板
    var plates = model.plates || [model.plate || []];
    plates.forEach(function (pl) {
      if (!pl.length) return;
      ctx.beginPath();
      pl.forEach(function (p, i) {
        var s = w2s.apply(null, toXY(p));
        if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]);
      });
      ctx.closePath();
      ctx.fillStyle = 'rgba(255,253,248,.72)';
      ctx.fill();
      ctx.strokeStyle = '#b9b1a2';
      ctx.lineWidth = 1.4;
      ctx.stroke();
    });

    // 绿地 / 水 / 路
    var g = model.ground || {};
    (g.green || []).forEach(function (gr) {
      ctx.beginPath();
      gr.poly.forEach(function (p, i) { var s = w2s.apply(null, toXY(p)); if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]); });
      ctx.closePath();
      ctx.fillStyle = '#dbe4d3';
      ctx.fill();
    });
    (g.water || []).forEach(function (wv) {
      ctx.beginPath();
      wv.poly.forEach(function (p, i) { var s = w2s.apply(null, toXY(p)); if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]); });
      ctx.strokeStyle = '#cfe0e5';
      ctx.lineWidth = Math.max(2, 19 * view.scale);
      ctx.lineJoin = 'round';
      ctx.stroke();
    });
    (g.roads || []).forEach(function (rd) {
      ctx.beginPath();
      rd.pts.forEach(function (p, i) { var s = w2s.apply(null, toXY(p)); if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]); });
      ctx.strokeStyle = '#e6e0d4';
      ctx.lineWidth = Math.max(1.5, rd.w * view.scale);
      ctx.lineJoin = 'round';
      ctx.stroke();
    });

    // 楼
    model.buildings.forEach(function (b) {
      if (!b.poly || b.poly.length < 3) return;
      var on = b.id === selId;
      ctx.beginPath();
      b.poly.forEach(function (p, i) {
        var s = w2s.apply(null, toXY(p));
        if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]);
      });
      ctx.closePath();
      ctx.fillStyle = on ? '#f3ddd2' : (CAT_FILL[b.cat] || '#ddd');
      ctx.fill();
      ctx.strokeStyle = on ? '#A8431D' : 'rgba(74,64,50,.55)';
      ctx.lineWidth = on ? 2 : 1;
      ctx.stroke();

      // 名字（够大才画）
      var wpx = (bboxOf(b), (b.maxX - b.minX) * view.scale);
      if (wpx > 46 && b.name) {
        var c = w2s.apply(null, toXY(b.center));
        ctx.font = '600 11px ui-sans-serif,system-ui,"PingFang SC","Microsoft YaHei",sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.lineWidth = 3;
        ctx.strokeStyle = 'rgba(255,253,248,.9)';
        var nm = b.name.length > 12 ? b.name.slice(0, 11) + '…' : b.name;
        ctx.strokeText(nm, c[0], c[1]);
        ctx.fillStyle = on ? '#A8431D' : '#3b352d';
        ctx.fillText(nm, c[0], c[1]);
      }
    });

    // 选中：顶点手柄
    var sel = selId ? model.buildings.filter(function (b) { return b.id === selId; })[0] : null;
    if (sel) {
      sel.poly.forEach(function (p, i) {
        var s = w2s.apply(null, toXY(p));
        ctx.beginPath();
        ctx.arc(s[0], s[1], 5.5, 0, Math.PI * 2);
        ctx.fillStyle = '#fff';
        ctx.fill();
        ctx.strokeStyle = '#A8431D';
        ctx.lineWidth = 2;
        ctx.stroke();
        ctx.fillStyle = '#A8431D';
        ctx.font = '700 9px var(--mono)';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(String(i + 1), s[0], s[1]);
      });
    }

    // 多边形草稿
    if (draft.length) {
      ctx.beginPath();
      draft.forEach(function (p, i) { var s = w2s(p[0], p[1]); if (i === 0) ctx.moveTo(s[0], s[1]); else ctx.lineTo(s[0], s[1]); });
      ctx.strokeStyle = '#2f6b53';
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 5]);
      ctx.stroke();
      ctx.setLineDash([]);
      draft.forEach(function (p) {
        var s = w2s(p[0], p[1]);
        ctx.beginPath();
        ctx.arc(s[0], s[1], 4, 0, Math.PI * 2);
        ctx.fillStyle = '#2f6b53';
        ctx.fill();
      });
    }

    // 比例尺
    var target = 110 / view.scale;
    var pow = Math.pow(10, Math.floor(Math.log(target) / Math.LN10));
    var nice = [1, 2, 5, 10].map(function (k) { return k * pow; }).filter(function (v) { return v <= target; }).pop() || pow;
    var bw = nice * view.scale;
    ctx.strokeStyle = '#5d574c';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(16, H - 18);
    ctx.lineTo(16 + bw, H - 18);
    ctx.moveTo(16, H - 23); ctx.lineTo(16, H - 13);
    ctx.moveTo(16 + bw, H - 23); ctx.lineTo(16 + bw, H - 13);
    ctx.stroke();
    ctx.fillStyle = '#5d574c';
    ctx.font = '600 11px ui-monospace,Consolas,monospace';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'alphabetic';
    ctx.fillText(nice >= 1000 ? (nice / 1000) + ' km' : nice + ' m', 16, H - 26);
  }

  function loop() {
    if (dirty2d) { dirty2d = false; draw(); }
    requestAnimationFrame(loop);
  }

  /* ------------------------------------------------------------ 命中 */
  function hitBuilding(sx, sy) {
    var w = s2w(sx, sy);
    for (var i = model.buildings.length - 1; i >= 0; i--) {
      var b = model.buildings[i];
      if (!b.poly || b.poly.length < 3) continue;
      bboxOf(b);
      if (w[0] < b.minX || w[0] > b.maxX || w[1] < b.minY || w[1] > b.maxY) continue;
      if (pointInPoly(w[0], w[1], b.poly.map(toXY))) return b;
    }
    return null;
  }
  function hitVertex(b, sx, sy) {
    if (!b) return -1;
    for (var i = 0; i < b.poly.length; i++) {
      var s = w2s.apply(null, toXY(b.poly[i]));
      if (Math.hypot(s[0] - sx, s[1] - sy) < 9) return i;
    }
    return -1;
  }

  /* ------------------------------------------------------------ 交互 */
  var drag = null;

  canvas.addEventListener('mousedown', function (e) {
    var r = canvas.getBoundingClientRect();
    var sx = e.clientX - r.left, sy = e.clientY - r.top;
    var w = s2w(sx, sy);

    if (mode === 'poly') {
      if (e.detail > 1 && draft.length >= 3) { finishPoly(); return; }
      draft.push(w);
      dirty2d = true;
      return;
    }
    if (mode === 'rect') {
      addRect(w);
      return;
    }
    if (e.altKey) { drag = { kind: 'bg', sx: sx, sy: sy, cx: bg ? bg.cx : 0, cy: bg ? bg.cy : 0 }; return; }

    var sel = selId ? model.buildings.filter(function (b) { return b.id === selId; })[0] : null;
    var vi = hitVertex(sel, sx, sy);
    if (vi >= 0) { pushUndo(); drag = { kind: 'vertex', b: sel, i: vi }; return; }

    var b = hitBuilding(sx, sy);
    if (b) {
      selId = b.id;
      syncFields();
      pushUndo();
      drag = { kind: 'move', b: b, sx: sx, sy: sy, orig: b.poly.slice() };
      dirty2d = true;
      updatePreview();
      return;
    }
    selId = null;
    syncFields();
    drag = { kind: 'pan', sx: sx, sy: sy, cx: view.cx, cy: view.cy };
    dirty2d = true;
    updatePreview();
  });

  window.addEventListener('mousemove', function (e) {
    var r = canvas.getBoundingClientRect();
    var sx = e.clientX - r.left, sy = e.clientY - r.top;
    var inCanvas = sx >= 0 && sy >= 0 && sx <= W && sy <= H;
    if (inCanvas) {
      var ll = toLL(s2w(sx, sy));
      $('mapInfo').textContent = '光标 ' + ll[1].toFixed(6) + ', ' + ll[0].toFixed(6) + '（GCJ-02） · 缩放 '
        + view.scale.toFixed(2) + ' px/m';
    }
    if (!drag) return;

    if (drag.kind === 'pan') {
      view.cx = drag.cx - (sx - drag.sx) / view.scale;
      view.cy = drag.cy + (sy - drag.sy) / view.scale;
      dirty2d = true;
    } else if (drag.kind === 'bg' && bg && !$('bgLock').checked) {
      bg.cx = drag.cx - (sx - drag.sx) / view.scale;
      bg.cy = drag.cy + (sy - drag.sy) / view.scale;
      dirty2d = true;
    } else if (drag.kind === 'move') {
      var dx = (sx - drag.sx) / view.scale, dy = -(sy - drag.sy) / view.scale;
      drag.b.poly = drag.orig.map(function (p) {
        var xy = toXY(p);
        return toLL([xy[0] + dx, xy[1] + dy]);
      });
      recalc(drag.b); bboxOf(drag.b);
      dirty2d = true;
    } else if (drag.kind === 'vertex') {
      var w = s2w(sx, sy);
      drag.b.poly[drag.i] = toLL(w);
      recalc(drag.b); bboxOf(drag.b);
      dirty2d = true;
    }
  });

  window.addEventListener('mouseup', function () {
    if (!drag) return;
    if (drag.kind === 'move' || drag.kind === 'vertex') {
      updatePreview();
      syncFields();
    } else if (drag.kind === 'bg') {
      dirty2d = true;
    }
    drag = null;
  });

  canvas.addEventListener('wheel', function (e) {
    e.preventDefault();
    var r = canvas.getBoundingClientRect();
    var sx = e.clientX - r.left, sy = e.clientY - r.top;
    var before = s2w(sx, sy);
    view.scale = Math.max(0.05, Math.min(6, view.scale * Math.exp(-e.deltaY * 0.0015)));
    var after = s2w(sx, sy);
    view.cx += before[0] - after[0];
    view.cy += before[1] - after[1];
    dirty2d = true;
  }, { passive: false });

  /* ------------------------------------------------------------ 操作 */
  function defaultSize(cat) {
    var t = { library: [64, 44], canteen: [46, 30], dorm: [56, 16], gym: [76, 56], teaching: [72, 24], service: [16, 12] };
    return t[cat] || [42, 22];
  }

  function addRect(w) {
    var cat = $('fCat').value;
    var sz = defaultSize(cat);
    var rot = 0;
    var cx = w[0], cy = w[1], hw = sz[0] / 2, hd = sz[1] / 2;
    var pts = [[-hw, -hd], [hw, -hd], [hw, hd], [-hw, hd]].map(function (p) {
      var c = Math.cos(rot), s = Math.sin(rot);
      return toLL([cx + p[0] * c - p[1] * s, cy + p[0] * s + p[1] * c]);
    });
    var b = {
      id: 'NEW' + Date.now().toString(36), poi_id: $('fPoi').value.trim(), name: ($('fName').value.trim() || '新楼'),
      cat: cat, kind: 'building', floors: parseInt($('fFloors').value, 10) || 4, height: 0,
      poly: pts, src: 'draft', note: $('fNote').value.trim(),
    };
    recalc(b); bboxOf(b);
    pushUndo();
    model.buildings.push(b);
    selId = b.id;
    setMode('select');
    syncFields();
    afterChange();
  }

  function finishPoly() {
    if (draft.length < 3) { draft = []; dirty2d = true; return; }
    var b = {
      id: 'NEW' + Date.now().toString(36), poi_id: $('fPoi').value.trim(), name: ($('fName').value.trim() || '新楼'),
      cat: $('fCat').value, kind: 'building', floors: parseInt($('fFloors').value, 10) || 4, height: 0,
      poly: draft.map(toLL), src: 'draft', note: $('fNote').value.trim(),
    };
    recalc(b); bboxOf(b);
    draft = [];
    pushUndo();
    model.buildings.push(b);
    selId = b.id;
    setMode('select');
    syncFields();
    afterChange();
  }

  function deleteSel() {
    if (!selId) return;
    var i = model.buildings.findIndex(function (b) { return b.id === selId; });
    if (i < 0) return;
    pushUndo();
    model.buildings.splice(i, 1);
    selId = null;
    syncFields();
    afterChange();
  }

  function setMode(m) {
    mode = m;
    $('btnSelect').setAttribute('aria-pressed', String(m === 'select'));
    $('btnRect').setAttribute('aria-pressed', String(m === 'rect'));
    $('btnPoly').setAttribute('aria-pressed', String(m === 'poly'));
    var tip = $('mapTip');
    if (m === 'rect') { tip.style.display = 'block'; tip.textContent = '点一下放一栋，放完自动切回选择'; }
    else if (m === 'poly') { tip.style.display = 'block'; tip.textContent = '依次点轮廓顶点，双击闭合（≥3 点）'; }
    else { tip.style.display = 'none'; }
    canvas.style.cursor = m === 'select' ? 'default' : 'crosshair';
    dirty2d = true;
  }

  /* ------------------------------------------------------------ 表单 */
  function current() {
    return selId ? model.buildings.filter(function (b) { return b.id === selId; })[0] : null;
  }
  function syncFields() {
    var b = current();
    // 没选中时，这几个输入框就是"下一栋"的默认值，所以不禁用
    if (!b) return;
    $('fName').value = b.name || '';
    $('fCat').value = b.cat || 'teaching';
    $('fFloors').value = b.floors || 4;
    $('fPoi').value = b.poi_id || '';
    $('fNote').value = b.note || '';
  }

  ['fName', 'fPoi', 'fNote'].forEach(function (id) {
    var key = { fName: 'name', fPoi: 'poi_id', fNote: 'note' }[id];
    $(id).addEventListener('focus', function () { if (current()) pushUndo(); });
    $(id).addEventListener('input', function () {
      var b = current(); if (!b) return;
      b[key] = this.value;
      dirty2d = true; updatePreview();
    });
  });
  $('fCat').addEventListener('change', function () {
    var b = current();
    if (!b) return;
    pushUndo();
    b.cat = this.value; dirty2d = true; updatePreview();
  });
  $('fFloors').addEventListener('focus', function () { if (current()) pushUndo(); });
  $('fFloors').addEventListener('input', function () {
    var b = current(); if (!b) return;
    b.floors = Math.max(1, parseInt(this.value, 10) || 1);
    recalc(b); dirty2d = true; updatePreview();
  });

  /* ------------------------------------------------------------ 预览 */
  var preview = null;

  function updatePreview() {
    if (!preview) return;
    try {
      preview.scene = window.Campus3D.buildScene(model);
      preview.selectedId = selId;
      preview.dirty = true;
    } catch (e) { console.error(e); }
  }

  function afterChange() {
    dirty2d = true;
    updatePreview();
  }

  /* ------------------------------------------------------------ 参考截图 */
  function applyRef(src) {
    var img = new Image();
    img.onload = function () {
      bg = {
        img: img,
        opacity: parseInt($('bgOpacity').value, 10) / 100,
        pxPerM: img.width / 1600,
        cx: view.cx, cy: view.cy,
        rot: parseInt($('bgRot').value, 10) || 0,
      };
      dirty2d = true;
    };
    img.src = src;
  }

  (function renderRefStrip() {
    var list = window.C3D_REFS || [];
    var strip = $('refStrip');
    if (!strip) return;
    if (!list.length) {
      strip.innerHTML = '<span class="hintline">还没有参考截图：直接把图片拖进画布也行。</span>';
      return;
    }
    strip.innerHTML = list.map(function (r, i) {
      return '<button type="button" class="refthumb" data-src="' + r.src + '" title="' + (r.label || '') + '">'
        + '<img src="' + r.src + '" alt="" loading="lazy"><i>' + (i + 1) + '</i></button>';
    }).join('');
    strip.addEventListener('click', function (e) {
      var b = e.target.closest('.refthumb');
      if (!b) return;
      applyRef(b.getAttribute('data-src'));
      Array.prototype.forEach.call(strip.querySelectorAll('.refthumb'), function (x) {
        x.classList.toggle('on', x === b);
      });
    });
  })();

  /* ------------------------------------------------------------ 底图 */
  $('bgFile').addEventListener('change', function () {
    var f = this.files && this.files[0];
    if (!f) return;
    var img = new Image();
    img.onload = function () {
      bg = { img: img, opacity: parseInt($('bgOpacity').value, 10) / 100, pxPerM: img.width / 1600, cx: view.cx, cy: view.cy, rot: parseInt($('bgRot').value, 10) || 0 };
      dirty2d = true;
    };
    img.src = URL.createObjectURL(f);
  });
  $('bgOpacity').addEventListener('input', function () { if (bg) { bg.opacity = parseInt(this.value, 10) / 100; dirty2d = true; } });
  $('bgRot').addEventListener('input', function () { if (bg) { bg.rot = parseInt(this.value, 10) || 0; dirty2d = true; } });
  $('bgScale').addEventListener('input', function () {
    if (!bg) return;
    var base = bg.img.width / 1600;
    bg.pxPerM = base * (parseInt(this.value, 10) / 100);
    dirty2d = true;
  });

  // 直接把图片拖到画布上也能用
  ['dragover', 'drop'].forEach(function (ev) {
    canvas.addEventListener(ev, function (e) {
      e.preventDefault();
      if (ev !== 'drop') return;
      var f = e.dataTransfer.files && e.dataTransfer.files[0];
      if (!f || !/^image\//.test(f.type)) return;
      var img = new Image();
      img.onload = function () {
        bg = { img: img, opacity: parseInt($('bgOpacity').value, 10) / 100, pxPerM: img.width / 1600, cx: view.cx, cy: view.cy, rot: parseInt($('bgRot').value, 10) || 0 };
        dirty2d = true;
      };
      img.src = URL.createObjectURL(f);
    });
  });

  /* ------------------------------------------------------------ 文件 */
  function download(name, text, type) {
    var blob = new Blob([text], { type: type || 'application/json' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  $('btnExport').addEventListener('click', function () {
    model.campus.built = new Date().toISOString().slice(0, 10);
    download('campus3d.json', JSON.stringify(model, null, 1));
  });

  $('btnGeo').addEventListener('click', function () {
    var fc = { type: 'FeatureCollection', name: 'campus3d-buildings', features: [] };
    model.buildings.forEach(function (b) {
      fc.features.push({
        type: 'Feature',
        properties: { name: b.name, cat: b.cat, floors: b.floors, poi_id: b.poi_id || '', src: b.src || '' },
        geometry: { type: 'Polygon', coordinates: [b.poly.concat([b.poly[0]])] },
      });
    });
    download('buildings.geojson', JSON.stringify(fc));
  });

  $('btnImport').addEventListener('click', function () { $('fileImport').click(); });
  $('fileImport').addEventListener('change', function () {
    var f = this.files && this.files[0];
    if (!f) return;
    var rd = new FileReader();
    rd.onload = function () {
      try {
        var d = JSON.parse(rd.result);
        if (!d.buildings || !d.campus) throw new Error('不是 campus3d.json');
        model = d;
        selId = null;
        undoStack.length = 0; redoStack.length = 0;
        updateUndoBtn();
        fitView(); syncFields(); afterChange();
      } catch (e) {
        alert('导入失败：' + e.message);
      }
    };
    rd.readAsText(f);
  });

  $('btnReset').addEventListener('click', function () {
    if (!confirm('恢复成默认数据？当前改动会丢（先导出就不丢）。')) return;
    model = JSON.parse(JSON.stringify(DATA));
    selId = null;
    undoStack.length = 0; redoStack.length = 0;
    updateUndoBtn();
    fitView(); syncFields(); afterChange();
  });

  /* ------------------------------------------------------------ 按钮 */
  $('btnSelect').addEventListener('click', function () { setMode('select'); });
  $('btnRect').addEventListener('click', function () { setMode('rect'); });
  $('btnPoly').addEventListener('click', function () { setMode('poly'); });
  $('btnDelete').addEventListener('click', deleteSel);
  $('btnRotL').addEventListener('click', function () { var b = current(); if (b) { pushUndo(); rotate(b, -15); afterChange(); syncFields(); } });
  $('btnRotR').addEventListener('click', function () { var b = current(); if (b) { pushUndo(); rotate(b, 15); afterChange(); syncFields(); } });
  $('btnBigger').addEventListener('click', function () { var b = current(); if (b) { pushUndo(); scaleBy(b, 1.1); afterChange(); syncFields(); } });
  $('btnSmaller').addEventListener('click', function () { var b = current(); if (b) { pushUndo(); scaleBy(b, 0.9); afterChange(); syncFields(); } });
  $('btnUndo').addEventListener('click', undo);

  document.addEventListener('keydown', function (e) {
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      if (e.shiftKey) redo(); else undo();
      return;
    }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteSel(); }
    if (e.key === 'Enter' && mode === 'poly') { finishPoly(); }
    if (e.key === 'Escape') {
      if (mode === 'poly' && draft.length) { draft = []; dirty2d = true; }
      else { setMode('select'); selId = null; syncFields(); dirty2d = true; updatePreview(); }
    }
  });

  /* ------------------------------------------------------------ 启动 */
  resize();
  window.addEventListener('resize', function () { resize(); });
  if (window.ResizeObserver) {
    new ResizeObserver(function () { resize(); }).observe(canvas.parentNode);
  }
  if (!didFit) fitView();
  setMode('select');
  syncFields();
  updateUndoBtn();
  requestAnimationFrame(loop);

  preview = window.Campus3D.create($('preview3d'), model, { palette: 'day', labels: false });
  preview.setCamera({ yaw: 30 * Math.PI / 180, pitch: 40 * Math.PI / 180 }, 0);
  preview.fit(null, 0);
  updatePreview();
  if (window.ResizeObserver) {
    new ResizeObserver(function () { if (preview) { preview.resize(); preview.dirty = true; } })
      .observe(document.getElementById('preview3d'));
  }

  window.__editor = { model: function () { return model; }, setSel: function (id) { selId = id; } };
})();
