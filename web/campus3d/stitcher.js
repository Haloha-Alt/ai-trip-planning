/* ============================================================================
   拼图台：把 18 张校方 3D 截图拖成一张整图。
   - 图层：拖动 / 滚轮缩放 / Alt+滚轮旋转 / 方向键微调
   - 导出整图 PNG + 摆位 JSON（JSON 可以再导回来继续调）
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var canvas = $('map3');
  var ctx = canvas.getContext('2d');
  var W = 0, H = 0, dpr = 1;

  var layers = [];          // {img, x, y, s, rot, alpha, name}
  var sel = -1;
  var view = { x: 0, y: 0, s: 1 };   // 画布视图：屏幕 = (世界 - view) * s
  var showGrid = true;
  var dirty = true;

  var REFS = window.C3D_REFS || [];

  function resize() {
    var r = canvas.parentNode.getBoundingClientRect();
    dpr = Math.min(2, window.devicePixelRatio || 1);
    W = Math.max(320, Math.round(r.width));
    H = Math.max(240, Math.round(r.height));
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    dirty = true;
  }

  function worldToScreen(x, y) { return [(x - view.x) * view.s + W / 2, (y - view.y) * view.s + H / 2]; }
  function screenToWorld(x, y) { return [(x - W / 2) / view.s + view.x, (y - H / 2) / view.s + view.y]; }

  /* ---------------------------------------------------------------- 渲染 */
  function draw() {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#f6f3ec';
    ctx.fillRect(0, 0, W, H);

    if (showGrid) {
      var step = 200 * view.s;
      if (step > 12) {
        ctx.strokeStyle = 'rgba(120,100,70,.10)';
        ctx.lineWidth = 1;
        var ox = worldToScreen(0, 0)[0] % step;
        var oy = worldToScreen(0, 0)[1] % step;
        ctx.beginPath();
        for (var x = ox; x < W; x += step) { ctx.moveTo(x, 0); ctx.lineTo(x, H); }
        for (var y = oy; y < H; y += step) { ctx.moveTo(0, y); ctx.lineTo(W, y); }
        ctx.stroke();
      }
    }

    for (var i = 0; i < layers.length; i++) {
      var L = layers[i];
      var c = worldToScreen(L.x, L.y);
      ctx.save();
      ctx.globalAlpha = L.alpha;
      ctx.translate(c[0], c[1]);
      ctx.rotate(L.rot * Math.PI / 180);
      ctx.scale(view.s * L.s, view.s * L.s);
      ctx.drawImage(L.img, -L.img.width / 2, -L.img.height / 2);
      ctx.restore();
      if (i === sel) {
        ctx.save();
        ctx.translate(c[0], c[1]);
        ctx.rotate(L.rot * Math.PI / 180);
        var w = L.img.width * view.s * L.s, h = L.img.height * view.s * L.s;
        ctx.strokeStyle = '#A8431D';
        ctx.lineWidth = 2;
        ctx.strokeRect(-w / 2, -h / 2, w, h);
        ctx.restore();
      }
    }

    // 中心十字
    ctx.strokeStyle = 'rgba(168,67,29,.35)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(W / 2 - 8, H / 2); ctx.lineTo(W / 2 + 8, H / 2);
    ctx.moveTo(W / 2, H / 2 - 8); ctx.lineTo(W / 2, H / 2 + 8);
    ctx.stroke();

    var L2 = layers[sel];
    $('hud').innerHTML = '图层 <b>' + layers.length + '</b> · 视图 <b>' + view.s.toFixed(2) + '×</b>'
      + (L2 ? ' · 选中 <b>' + L2.name + '</b>  s=' + L2.s.toFixed(2) + '  rot=' + L2.rot.toFixed(0) + '°' : '');
  }

  function loop() {
    if (dirty) { dirty = false; draw(); }
    requestAnimationFrame(loop);
  }

  /* ---------------------------------------------------------------- 交互 */
  var drag = null;

  canvas.addEventListener('mousedown', function (e) {
    var r = canvas.getBoundingClientRect();
    var sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (e.button === 1 || e.shiftKey) {
      drag = { kind: 'pan', sx: sx, sy: sy, vx: view.x, vy: view.y };
      return;
    }
    // 从最上层往下命中
    for (var i = layers.length - 1; i >= 0; i--) {
      var L = layers[i];
      var c = worldToScreen(L.x, L.y);
      var dx = sx - c[0], dy = sy - c[1];
      var a = -L.rot * Math.PI / 180;
      var rx = dx * Math.cos(a) - dy * Math.sin(a);
      var ry = dx * Math.sin(a) + dy * Math.cos(a);
      var w = L.img.width * view.s * L.s / 2, h = L.img.height * view.s * L.s / 2;
      if (Math.abs(rx) <= w && Math.abs(ry) <= h) {
        sel = i;
        drag = { kind: 'move', sx: sx, sy: sy, lx: L.x, ly: L.y };
        refreshLayers();
        dirty = true;
        return;
      }
    }
    sel = -1;
    drag = { kind: 'pan', sx: sx, sy: sy, vx: view.x, vy: view.y };
    refreshLayers();
    dirty = true;
  });

  window.addEventListener('mousemove', function (e) {
    if (!drag) return;
    var r = canvas.getBoundingClientRect();
    var sx = e.clientX - r.left, sy = e.clientY - r.top;
    if (drag.kind === 'pan') {
      view.x = drag.vx - (sx - drag.sx) / view.s;
      view.y = drag.vy - (sy - drag.sy) / view.s;
    } else if (drag.kind === 'move' && layers[sel]) {
      layers[sel].x = drag.lx + (sx - drag.sx) / view.s;
      layers[sel].y = drag.ly + (sy - drag.sy) / view.s;
    }
    dirty = true;
  });

  window.addEventListener('mouseup', function () { drag = null; });

  canvas.addEventListener('wheel', function (e) {
    e.preventDefault();
    var L = layers[sel];
    if (L && e.altKey) {
      L.rot += (e.deltaY > 0 ? 1 : -1);
    } else if (L && e.ctrlKey) {
      L.s *= Math.exp(-e.deltaY * 0.0015);
    } else {
      var r = canvas.getBoundingClientRect();
      var sx = e.clientX - r.left, sy = e.clientY - r.top;
      var before = screenToWorld(sx, sy);
      view.s = Math.max(0.05, Math.min(6, view.s * Math.exp(-e.deltaY * 0.0012)));
      var after = screenToWorld(sx, sy);
      view.x += before[0] - after[0];
      view.y += before[1] - after[1];
    }
    dirty = true;
  }, { passive: false });

  document.addEventListener('keydown', function (e) {
    var L = layers[sel];
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea') return;
    if (!L) return;
    var step = e.shiftKey ? 10 / view.s : 1 / view.s;
    if (e.key === 'ArrowLeft') { L.x -= step; dirty = true; e.preventDefault(); }
    if (e.key === 'ArrowRight') { L.x += step; dirty = true; e.preventDefault(); }
    if (e.key === 'ArrowUp') { L.y -= step; dirty = true; e.preventDefault(); }
    if (e.key === 'ArrowDown') { L.y += step; dirty = true; e.preventDefault(); }
    if (e.key === 'Delete' || e.key === 'Backspace') { removeLayer(sel); e.preventDefault(); }
    if (e.key === '[') { L.rot -= 1; dirty = true; }
    if (e.key === ']') { L.rot += 1; dirty = true; }
  });

  /* ---------------------------------------------------------------- 面板 */
  function refreshThumbs() {
    $('thumbs').innerHTML = REFS.map(function (r, i) {
      return '<button type="button" data-i="' + i + '" title="' + (r.label || '') + '">'
        + '<img src="' + r.src + '" alt="" loading="lazy"></button>';
    }).join('');
  }

  function refreshLayers() {
    $('layers').innerHTML = layers.map(function (L, i) {
      return '<li data-i="' + i + '" class="' + (i === sel ? 'on' : '') + '">'
        + '<span class="nm">' + L.name + '</span>'
        + '<button data-act="up" title="上移">↑</button>'
        + '<button data-act="del" title="删除">✕</button></li>';
    }).join('') || '<li style="color:var(--sub);cursor:default">还没有图层</li>';
  }

  function addLayer(i) {
    var r = REFS[i];
    var img = new Image();
    img.onload = function () {
      var w = screenToWorld(0, 0), w2 = screenToWorld(W, H);
      layers.push({
        img: img, x: (w[0] + w2[0]) / 2, y: (w[1] + w2[1]) / 2,
        s: Math.min(1, (w2[0] - w[0]) / img.width * 0.8),
        rot: 0, alpha: 1, name: (i + 1) + ' ' + String(r.label || '').replace(/^\d+\s*/, ''),
      });
      sel = layers.length - 1;
      refreshLayers();
      dirty = true;
    };
    img.src = r.src;
  }

  function removeLayer(i) {
    if (i < 0) return;
    layers.splice(i, 1);
    sel = Math.min(sel, layers.length - 1);
    refreshLayers();
    dirty = true;
  }

  function exportPng() {
    // 按当前视图导出（2×）
    var scale = 2;
    var c2 = document.createElement('canvas');
    c2.width = W * scale;
    c2.height = H * scale;
    var g = c2.getContext('2d');
    g.fillStyle = '#f6f3ec';
    g.fillRect(0, 0, c2.width, c2.height);
    layers.forEach(function (L) {
      var c = worldToScreen(L.x, L.y);
      g.save();
      g.globalAlpha = L.alpha;
      g.translate(c[0] * scale, c[1] * scale);
      g.rotate(L.rot * Math.PI / 180);
      g.scale(view.s * L.s * scale, view.s * L.s * scale);
      g.drawImage(L.img, -L.img.width / 2, -L.img.height / 2);
      g.restore();
    });
    var a = document.createElement('a');
    a.download = 'stitched.png';
    a.href = c2.toDataURL('image/png');
    a.click();
  }

  $('thumbs').addEventListener('click', function (e) {
    var b = e.target.closest('button[data-i]');
    if (!b) return;
    addLayer(parseInt(b.getAttribute('data-i'), 10));
  });

  $('layers').addEventListener('click', function (e) {
    var li = e.target.closest('li[data-i]');
    if (!li) return;
    var i = parseInt(li.getAttribute('data-i'), 10);
    var act = e.target.getAttribute('data-act');
    if (act === 'del') { removeLayer(i); return; }
    if (act === 'up') {
      if (i > 0) {
        var t = layers[i - 1]; layers[i - 1] = layers[i]; layers[i] = t;
        sel = i - 1;
      }
      refreshLayers(); dirty = true; return;
    }
    sel = i;
    refreshLayers();
    dirty = true;
  });

  $('btnFit').addEventListener('click', function () {
    if (!layers.length) return;
    var minx = 1e9, maxx = -1e9, miny = 1e9, maxy = -1e9;
    layers.forEach(function (L) {
      var w = L.img.width * L.s / 2, h = L.img.height * L.s / 2;
      minx = Math.min(minx, L.x - w); maxx = Math.max(maxx, L.x + w);
      miny = Math.min(miny, L.y - h); maxy = Math.max(maxy, L.y + h);
    });
    view.s = Math.min(W / (maxx - minx), H / (maxy - miny)) * 0.9;
    view.x = (minx + maxx) / 2;
    view.y = (miny + maxy) / 2;
    dirty = true;
  });

  $('btnGrid').addEventListener('click', function () {
    showGrid = !showGrid;
    this.setAttribute('aria-pressed', String(showGrid));
    dirty = true;
  });

  $('btnAlign').addEventListener('click', function () {
    // 把选中图吸附到视图中心，方便以它为基准
    var L = layers[sel];
    if (!L) return;
    var w = screenToWorld(0, 0), w2 = screenToWorld(W, H);
    L.x = (w[0] + w2[0]) / 2;
    L.y = (w[1] + w2[1]) / 2;
    dirty = true;
  });

  $('btnExportPng').addEventListener('click', exportPng);

  $('btnExportJson').addEventListener('click', function () {
    var data = {
      note: '拼图台摆位：世界坐标 = 图像中心位置；s = 相对原始像素的缩放；rot = 角度',
      items: layers.map(function (L) {
        return { name: L.name, src: L.img.src.split('/').pop(), x: L.x, y: L.y, s: L.s, rot: L.rot };
      }),
    };
    var a = document.createElement('a');
    a.download = 'stitch.json';
    a.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(data, null, 1));
    a.click();
  });

  $('btnClear').addEventListener('click', function () {
    if (!confirm('清空所有图层？')) return;
    layers = []; sel = -1; refreshLayers(); dirty = true;
  });

  /* ---------------------------------------------------------------- 启动 */
  resize();
  window.addEventListener('resize', resize);
  refreshThumbs();
  refreshLayers();
  requestAnimationFrame(loop);
})();
