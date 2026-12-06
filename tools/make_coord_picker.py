# @author: 助手
# @since: 2026-11-08
"""生成 `web/coord-picker.html` —— 对着卫星图给"未核实"的 POI 点坐标。

为什么要生成而不是手写一个静态页
--------------------------------
1. 点选工具要显示**当前的待办清单**，清单来自 `pois*.csv`。把数据嵌进页面，
   打开 `http://localhost:8000/coord-picker.html` 就能用，不需要额外起服务、
   也不受浏览器 CORS 限制（`file://` 打开会被拦）。
2. 高德 JS Key 由 `.env` 的 `AMAP_JS_KEY` 注入；没配也能用——页面上留了粘贴框，
   或者直接手填坐标（`121.53,38.88` 或 `38.88,121.53` 都认）。

用法
----
    .venv\\Scripts\\python.exe tools\\make_coord_picker.py            # 大连，默认
    .venv\\Scripts\\python.exe tools\\make_coord_picker.py --city dalian

点完导出 `picked_coords.csv`，再：

    .venv\\Scripts\\python.exe tools\\apply_picked_coords.py --file 下载\\picked_coords.csv --apply
    .venv\\Scripts\\python.exe tools\\amap_matrix.py --city dalian --mode walk --max-km 2.0

**为什么是 GCJ-02**：高德底图和高德点击回调都返回 GCJ-02，正好是 `pois*.csv` 的口径，
点完直接写回、不需要转换（要 WGS-84 才需要 `engine/coord.py`）。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from service.bootstrap import load_dotenv        # noqa: E402

TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>坐标点选 · __CITY__</title>
<style>
  :root{--line:#e3e6ea;--ink:#1f2328;--muted:#6b7280;--accent:#2563eb;--ok:#059669;--warn:#b45309}
  *{box-sizing:border-box}
  body{margin:0;font:14px/1.6 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:var(--ink)}
  header{display:flex;gap:10px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line);flex-wrap:wrap}
  h1{font-size:15px;margin:0 8px 0 0;font-weight:600}
  .muted{color:var(--muted);font-size:12px}
  input,button{font:inherit}
  input[type=text]{padding:5px 8px;border:1px solid var(--line);border-radius:6px;min-width:220px}
  button{padding:6px 12px;border:1px solid var(--line);background:#fff;border-radius:6px;cursor:pointer}
  button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
  button:disabled{opacity:.45;cursor:not-allowed}
  #wrap{display:grid;grid-template-columns:320px 1fr;height:calc(100vh - 54px)}
  #list{overflow:auto;border-right:1px solid var(--line)}
  .item{padding:8px 12px;border-bottom:1px solid var(--line);cursor:pointer;display:flex;gap:8px;align-items:flex-start}
  .item:hover{background:#f7f9fc}
  .item.on{background:#eef4ff;box-shadow:inset 3px 0 0 var(--accent)}
  .item.done .nm{text-decoration:line-through;color:var(--muted)}
  .nm{font-weight:500}
  .sub{font-size:11px;color:var(--muted)}
  .tick{color:var(--ok);font-weight:700}
  #map{position:relative}
  #mapBox{width:100%;height:100%}
  #fallback{position:absolute;inset:0;display:none;place-content:center;text-align:center;padding:40px;gap:10px}
  #fallback.show{display:grid}
  #hint{position:absolute;left:12px;top:12px;z-index:5;background:rgba(255,255,255,.94);
        border:1px solid var(--line);border-radius:8px;padding:8px 12px;max-width:420px}
  #hint b{color:var(--accent)}
  .bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:6px 14px;border-top:1px solid var(--line)}
</style>
</head>
<body>
<header>
  <h1>坐标点选 · __CITY_LABEL__</h1>
  <select id="filter" title="只看某一类"><option value="">全部类别</option></select>
  <span class="muted" id="prog"></span>
  <span style="flex:1"></span>
  <input type="text" id="key" placeholder="高德 JS API Key（粘贴后点载入）">
  <button id="loadKey">载入底图</button>
  <button class="primary" id="export">导出 picked_coords.csv</button>
</header>

<div id="wrap">
  <div id="list"></div>
  <div id="map">
    <div id="mapBox"></div>
    <div id="hint">
      <b id="who">选一个点</b><br>
      <span class="muted">在地图上点屋顶确认位置；认不准就按「跳过」，别硬点。
      当前坐标：<span id="cur">—</span></span>
    </div>
    <div id="fallback">
      <div>
        <p><b>底图没加载</b></p>
        <p class="muted">高德 JS Key 没配或不在白名单。三条退路：<br>
        ① 在右上角粘贴 Key 后点「载入底图」；<br>
        ② 打开 <a href="https://lbs.amap.com/tools/picker" target="_blank">高德坐标拾取器</a>，
           把「经度,纬度」粘到下面；<br>
        ③ 本校人凭记忆填也是可以的 —— 比自动匹配强（见 docs/16）。</p>
        <p><input type="text" id="manual" placeholder="121.52880,38.88310 或 38.88310,121.52880" style="min-width:320px">
           <button id="applyManual">记为当前点</button></p>
      </div>
    </div>
  </div>
</div>

<div class="bar">
  <button id="skip">跳过这个</button>
  <button id="prev">上一个</button>
  <span class="muted">点「导出」前不用保存，进度自动存在浏览器里（同一台机器同一浏览器）。</span>
</div>

<script>
const CITY = "__CITY__";
const SEED_KEY = "__JS_KEY__";
const SEED_SEC = "__SEC_CODE__";
const POINTS = __POINTS__;

const LS = 'coordpick:' + CITY;
let picked = JSON.parse(localStorage.getItem(LS) || '{}');   // poi_id -> [lon,lat]
let cur = null, map = null, marker = null, Map0 = null;

const $ = id => document.getElementById(id);

function save(){ localStorage.setItem(LS, JSON.stringify(picked)); render(); }

/* 按类别筛：西安路那一整块（商圈/购物/电影/餐饮）可以一次过完，不用在 56 条里翻 */
function pool(){
  const f = ($('filter') && $('filter').value) || '';
  return f ? POINTS.filter(p => p.category === f) : POINTS;
}

function nextTodo(from){
  const arr = pool().filter(p => !picked[p.pid]);
  if (!arr.length) return null;
  const i = from ? arr.findIndex(p => p.pid === from) : -1;
  return arr[(i + 1) % arr.length] || null;
}

function render(){
  const arr = pool();
  const doneAll = Object.keys(picked).length;
  const f = $('filter') ? ($('filter').value || '') : '';
  $('prog').textContent = '已点 ' + doneAll + ' / ' + POINTS.length
    + (f ? '（当前筛选 ' + arr.length + ' 条）' : '');
  $('list').innerHTML = arr.map(p => {
    const done = !!picked[p.pid];
    const xy = done ? picked[p.pid] : [p.lon, p.lat];
    return '<div class="item' + (done ? ' done' : '') + (cur && cur.pid === p.pid ? ' on' : '') +
      '" data-pid="' + p.pid + '">' +
      '<span class="tick">' + (done ? '✓' : '·') + '</span>' +
      '<span style="flex:1"><span class="nm">' + p.name + '</span>' +
      '<div class="sub">' + p.pid + ' · ' + p.category + ' · ' + p.address +
      '<br>' + xy[1].toFixed(5) + ',' + xy[0].toFixed(5) + '</div></span></div>';
  }).join('');
  [...document.querySelectorAll('.item')].forEach(el => {
    el.onclick = () => focus(el.dataset.pid);
  });
  if (cur) {
    $('who').textContent = cur.name + '（' + cur.pid + '）';
    const xy = picked[cur.pid] || [cur.lon, cur.lat];
    $('cur').textContent = xy[1].toFixed(5) + ',' + xy[0].toFixed(5) +
      (picked[cur.pid] ? '（已改）' : '（建库原值）');
  }
}

function focus(pid){
  cur = pool().find(p => p.pid === pid) || null;
  if (cur && map && Map0) {
    const xy = picked[cur.pid] || [cur.lon, cur.lat];
    map.setZoomAndCenter(18, xy);
    if (marker) map.remove(marker);
    marker = new Map0.Marker({
      position: xy,
      content: '<div style="padding:2px 6px;border-radius:4px;background:#2563eb;color:#fff;'
        + 'font:600 12px/1.4 system-ui">' + cur.name + '</div>'
    });
    map.add(marker);
  }
  render();
}

function loadSdk(key, sec){
  return new Promise((res, rej) => {
    if (window.AMap) return res(window.AMap);
    if (!key) return rej(new Error('没有 Key'));
    if (sec) window._AMapSecurityConfig = { securityJsCode: sec };
    const s = document.createElement('script');
    s.src = 'https://webapi.amap.com/maps?v=2.0&key=' + encodeURIComponent(key);
    s.onload = () => window.AMap ? res(window.AMap) : rej(new Error('SDK 未就绪'));
    s.onerror = () => rej(new Error('SDK 加载失败（Key 或网络）'));
    document.head.appendChild(s);
    setTimeout(() => rej(new Error('SDK 超时')), 12000);
  });
}

async function boot(key, sec){
  try {
    const AMap = await loadSdk(key, sec);
    Map0 = AMap;
    $('fallback').classList.remove('show');
    map = new AMap.Map('mapBox', { zoom: 17, center: [121.529, 38.883], viewMode: '2D' });
    try { map.add([new AMap.TileLayer.Satellite(), new AMap.TileLayer.RoadNet()]); } catch (e) {}
    map.on('click', e => {
      if (!cur) return;
      picked[cur.pid] = [ +e.lnglat.getLng().toFixed(6), +e.lnglat.getLat().toFixed(6) ];
      save();
      const nx = nextTodo(cur.pid);
      if (nx) focus(nx.pid); else render();
    });
    if (cur) focus(cur.pid);
  } catch (err) {
    $('fallback').classList.add('show');
    $('hint').style.display = 'none';
    console.warn(err);
  }
}

$('loadKey').onclick = () => {
  const k = ($('key').value || '').trim();
  if (!k) return;
  localStorage.setItem('coordpick:key', k);
  $('hint').style.display = '';
  boot(k, '');
};

$('applyManual').onclick = () => {
  if (!cur) return alert('先在左边选一个点');
  const parts = ($('manual').value || '').split(/[，,\s]+/).filter(Boolean).map(Number);
  if (parts.length !== 2 || parts.some(isNaN)) return alert('要两个数字：经度,纬度');
  // 经度一定大于 100；纬度 30~46。谁在前无所谓，按这个判据摆正。
  const lon = parts.find(v => v > 100), lat = parts.find(v => v <= 100);
  if (lon == null || lat == null) return alert('看不出哪个是经度');
  picked[cur.pid] = [ +lon.toFixed(6), +lat.toFixed(6) ];
  $('manual').value = '';
  save();
  const nx = nextTodo(cur.pid);
  if (nx) focus(nx.pid); else render();
};

$('skip').onclick = () => {
  if (!cur) return;
  const nx = nextTodo(cur.pid);
  if (nx) focus(nx.pid);
};

$('prev').onclick = () => {
  const arr = pool();
  if (!cur) return focus(arr[arr.length - 1].pid);
  const i = arr.findIndex(p => p.pid === cur.pid);
  focus(arr[(i - 1 + arr.length) % arr.length].pid);
};

$('export').onclick = () => {
  const ids = Object.keys(picked);
  if (!ids.length) return alert('还没有点任何一个');
  const rows = [['poi_id', 'name', 'lat', 'lon']];
  ids.forEach(pid => {
    const p = pool().find(x => x.pid === pid);
    rows.push([pid, p ? p.name : '', picked[pid][1], picked[pid][0]]);
  });
  const csv = '\ufeff' + rows.map(r => r.map(v => /[",\n]/.test(String(v))
    ? '"' + String(v).replace(/"/g, '""') + '"' : v).join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
  a.download = 'picked_coords.csv';
  a.click();
  URL.revokeObjectURL(a.href);
};

/* 起手：优先浏览器里存过的 Key，其次后端注入的 Key */
(function start(){
  // 类别下拉：按数据里真实出现的类别生成，别写死
  const sel = $('filter');
  const cats = Array.from(new Set(POINTS.map(p => p.category).filter(Boolean))).sort();
  cats.forEach(c => {
    const o = document.createElement('option');
    o.value = c; o.textContent = c;
    sel.appendChild(o);
  });
  sel.onchange = () => { const nx = pool()[0]; if (nx) focus(nx.pid); else render(); };

  const savedKey = localStorage.getItem('coordpick:key') || '';
  $('key').value = savedKey || '';
  cur = nextTodo(null);
  render();
  if (SEED_KEY) { $('hint').style.display = ''; boot(SEED_KEY, SEED_SEC); }
  else if (savedKey) { boot(savedKey, ''); }
  else { $('fallback').classList.add('show'); $('hint').style.display = 'none'; }
})();
</script>
</body>
</html>
"""


def collect(city: str) -> list[dict]:
    """待点选的 POI：来自 pois*.csv 里 source=seed（未核实）的行。"""
    out: list[dict] = []
    base = ROOT / "data" / "cities" / city
    for fname in ("pois.csv", "pois_date.csv"):
        p = base / fname
        if not p.exists():
            continue
        with p.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("source") or "") != "seed":
                    continue
                out.append({
                    "pid": r["poi_id"],
                    "name": r["name"],
                    "category": r.get("category") or "",
                    "address": (r.get("address") or "")[:28],
                    "lat": round(float(r["lat"]), 6),
                    "lon": round(float(r["lon"]), 6),
                    "file": fname,
                })
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 web/coord-picker.html")
    ap.add_argument("--city", default="dalian")
    ap.add_argument("--label", default="", help="页面上显示的城市名，默认取注册表")
    ap.add_argument("--out", default="", help="输出路径，默认 web/coord-picker.html")
    args = ap.parse_args(argv)

    load_dotenv()
    import os

    points = collect(args.city)
    if not points:
        print("%s 已经没有待核实的点，不用生成。" % args.city)
        return 0

    label = args.label
    if not label:
        try:
            from data.cities import city_info

            info = city_info(args.city)
            label = (info.label or info.name) if info else args.city
        except Exception:                       # noqa: BLE001
            label = args.city

    html = (TEMPLATE
            .replace("__POINTS__", json.dumps(points, ensure_ascii=False))
            .replace("__CITY_LABEL__", label)
            .replace("__CITY__", args.city)
            .replace("__JS_KEY__", os.environ.get("AMAP_JS_KEY", ""))
            .replace("__SEC_CODE__", os.environ.get("AMAP_SECURITY_CODE", ""))
            .replace("__SEC_PLACEHOLDER__", ""))

    out = Path(args.out) if args.out else ROOT / "web" / "coord-picker.html"
    out.write_text(html, encoding="utf-8")
    print("已写出 %s（%d 个待点选点）" % (out.relative_to(ROOT), len(points)))
    print("打开：python -m api.server 后访问 http://localhost:8000/coord-picker.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
