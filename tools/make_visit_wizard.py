# @author: 助手
# @since: 2026-11-09
"""生成 `web/visit-wizard.html` —— 访客分步向导（单文件，进度可存，可打印）。

为什么是"生成"而不是"写死一份"
------------------------------
`docs/20` 描述的向导是"行程一变，向导自动跟着变"。写死一份八步清单，
换个校门、换一句话就过期了。所以这里的做法是：

    HTML 只带**壳与逻辑**，步骤在浏览器里由 `/api/plan`（scenario=visit, detailed=true）
    现算：入校动作 ← visitor_briefing，站点 ← days[0].items。

于是它永远和引擎一致，不用重新生成；`make_visit_wizard.py` 只负责把这一页写出来。

用法
----
    .venv\\Scripts\\python.exe tools\\make_visit_wizard.py
    .venv\\Scripts\\python.exe -m api.server
    # 打开 http://localhost:8000/visit-wizard.html
"""

from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>入校参观向导 · 大连理工</title>
<style>
  :root{--line:#e3e6ea;--ink:#1f2328;--muted:#6b7280;--accent:#2563eb;--ok:#059669;--warn:#b45309}
  *{box-sizing:border-box}
  body{margin:0;font:15px/1.65 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:var(--ink);background:#fbfcfe}
  .wrap{max-width:760px;margin:0 auto;padding:20px 18px 60px}
  header{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:14px}
  h1{font-size:19px;margin:0}
  .muted{color:var(--muted);font-size:12px}
  .bar{height:8px;border-radius:5px;background:#e8ecf2;overflow:hidden;margin:10px 0 4px}
  .bar > i{display:block;height:100%;background:var(--accent);width:0;transition:width .25s}
  .row{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}
  input,button{font:inherit}
  input[type=text]{flex:1;min-width:240px;padding:8px 10px;border:1px solid var(--line);border-radius:8px}
  button{padding:8px 14px;border:1px solid var(--line);background:#fff;border-radius:8px;cursor:pointer}
  button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
  button:disabled{opacity:.5;cursor:not-allowed}
  .step{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin-bottom:10px;
        display:flex;gap:12px;align-items:flex-start}
  .step.now{border-color:var(--accent);box-shadow:0 0 0 3px rgba(37,99,235,.08)}
  .step.done{opacity:.55}
  .step.done .t{text-decoration:line-through}
  .num{width:26px;height:26px;flex:0 0 26px;border-radius:50%;background:#eef2f7;color:var(--muted);
       display:flex;align-items:center;justify-content:center;font:600 13px/1 system-ui}
  .step.now .num{background:var(--accent);color:#fff}
  .step.done .num{background:var(--ok);color:#fff}
  .t{font-weight:600}
  .d{font-size:13px;color:var(--muted);margin-top:2px}
  .tag{display:inline-block;font-size:11px;padding:0 6px;border-radius:999px;background:#eef2f7;color:var(--muted);margin-left:6px}
  .late{background:#fee2e2;color:#b91c1c}
  .big{background:#fff;border:1px solid var(--accent);border-radius:12px;padding:14px 16px;margin:10px 0 14px}
  .big h2{font-size:15px;margin:0 0 6px}
  .note{background:#fffbeb;border:1px solid #fde68a;color:#92400e;border-radius:10px;padding:10px 12px;font-size:13px}
  @media print{.row,button{display:none}.step{break-inside:avoid}}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>入校参观向导</h1>
    <span class="muted" id="meta">按行程自动生成 · 关掉页面进度不丢</span>
  </header>

  <div class="row">
    <input type="text" id="q" value="我是外校学生，周六上午来大连理工参观，想看图书馆和校史馆，中午在食堂吃饭，下午在校园里逛逛，别太赶">
    <button class="primary" id="go">生成向导</button>
    <button id="print">打印</button>
  </div>

  <div class="bar"><i id="prog"></i></div>
  <div class="muted" id="progText">还没有行程</div>

  <div id="big"></div>
  <div id="steps"></div>
  <div id="foot"></div>
</div>

<script>
const $ = id => document.getElementById(id);
const LS = 'visitwizard';

function load(){ try { return JSON.parse(localStorage.getItem(LS) || '{}'); } catch(e){ return {}; } }
function save(o){ localStorage.setItem(LS, JSON.stringify(o)); }

let CTX = null;          // {steps, day}
let DONE = load().done || {};

function hhmm(s){ return /^\d{2}:\d{2}$/.test(s || '') ? s : ''; }
function toMin(s){ const m = hhmm(s); if(!m) return null; const [h,x] = m.split(':').map(Number); return h*60+x; }
function nowMin(){ const d = new Date(); return d.getHours()*60 + d.getMinutes(); }

async function api(path, body){
  const r = await fetch(path, {method:'POST', headers:{'content-type':'application/json'},
                               body: JSON.stringify(body)});
  return await r.json();
}

/* 把一次规划结果拆成"现在该干什么"的步骤清单 */
function buildSteps(res){
  const plan = res.plan || {};
  const day = (plan.days || [])[0] || {items: []};
  const bf = (plan.meta && plan.meta.visitor_briefing) || {};
  const origin = (plan.request && plan.request.origin) || (plan.meta && plan.meta.origin_leg && plan.meta.origin_leg.from) || '';
  const steps = [];

  (bf.before || []).slice(0, 2).forEach((t, i) => steps.push({
    t: i === 0 ? '出发前：提交入校申请' : '出发前：确认审批与线路',
    d: String(t), kind: 'prep',
  }));

  const first = (day.items || [])[0];
  steps.push({
    t: '到校门：刷身份证入校',
    d: (origin ? '起点：' + origin + '。' : '') +
       (first ? '步行约 ' + Math.round(first.transport.minutes) + ' 分钟到第一站（' + first.name + '）。' : ''),
    kind: 'gate',
  });

  (day.items || []).forEach((it, i) => steps.push({
    t: it.arrive + '–' + it.leave + '　' + it.name,
    d: (it.tips || it.reason || '') + (it.wait_min ? '（等开门 ' + it.wait_min + ' 分钟）' : '')
        + (it.late_min ? '（晚到 ' + it.late_min + ' 分钟）' : ''),
    kind: 'stop', at: it.arrive, leave: it.leave, late: it.late_min || 0,
  }));

  steps.push({
    t: '原路出校',
    d: '建议 ' + ((day.items || []).length ? day.items[day.items.length - 1].leave : '17:00') +
       ' 前离开；出校同样刷身份证。',
    kind: 'out',
  });
  return {steps, day, bf};
}

function render(){
  if(!CTX) return;
  const steps = CTX.steps;
  const doneCount = steps.filter((s,i) => DONE[i]).length;
  $('prog').style.width = Math.round(doneCount / steps.length * 100) + '%';
  $('progText').textContent = '已完成 ' + doneCount + ' / ' + steps.length + ' 步';

  // 当前该做哪一步：第一个未完成
  let nowIdx = steps.findIndex((s,i) => !DONE[i]);
  if(nowIdx < 0) nowIdx = steps.length - 1;

  // 落后提醒：按当前时间对比这一站的计划时刻
  const cur = steps[nowIdx];
  const late = cur && cur.at ? (nowMin() - toMin(cur.at)) : 0;
  $('big').innerHTML = '<div class="big"><h2>现在这一步</h2>'
    + '<div class="t">' + esc(cur.t) + '</div>'
    + '<div class="d">' + esc(cur.d || '') + '</div>'
    + (late > 10 ? '<p class="note">已经比计划晚 ' + late + ' 分钟，考虑跳过一站或打车。</p>' : '')
    + '<div class="row"><button class="primary" onclick="mark(' + nowIdx + ')">完成这一步</button>'
    + '<button onclick="unmark(' + nowIdx + ')">撤销</button></div></div>';

  $('steps').innerHTML = steps.map((s,i) =>
    '<div class="step' + (DONE[i] ? ' done' : (i === nowIdx ? ' now' : '')) + '">'
    + '<div class="num">' + (DONE[i] ? '✓' : (i+1)) + '</div>'
    + '<div style="flex:1"><div class="t">' + esc(s.t)
    + (s.late ? '<span class="tag late">晚 ' + s.late + ' 分</span>' : '')
    + '</div><div class="d">' + esc(s.d || '') + '</div></div>'
    + '<button onclick="mark(' + i + ')">' + (DONE[i] ? '再来' : '完成') + '</button></div>').join('');

  $('foot').innerHTML = '<p class="muted">入校政策会调整，以当日公告为准；'
    + '拿不准打校史馆 0411-84706482。数据来源见 docs/20。</p>';
}

function mark(i){ DONE[i] = true; save({done: DONE}); render(); }
function unmark(i){ delete DONE[i]; save({done: DONE}); render(); }
function esc(s){ return String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

async function run(){
  $('go').disabled = true;
  $('big').innerHTML = '<div class="big"><h2>正在排行程…</h2><div class="d">规则引擎先排站点，再套入校须知。</div></div>';
  try {
    const res = await api('/api/plan', {
      query: $('q').value, scenario: 'visit', strategy: 'greedy',
      detailed: true, narrate: false, realtime: false, no_llm: false,
    });
    if(!res.ok){ throw new Error(res.error || '规划失败'); }
    const built = buildSteps(res);
    CTX = built;
    DONE = {}; save({done: {}});
    $('meta').textContent = '按行程自动生成 · ' + built.steps.length + ' 步 · ' +
      (res.plan.meta && res.plan.meta.data ? '实测路网 ' + (res.plan.meta.data.matrix_edges||0) + ' 条' : '');
    render();
  } catch (e) {
    $('big').innerHTML = '<div class="big"><h2>没排出来</h2><div class="d">' + esc(e.message)
      + '　（确认 python -m api.server 已启动）</div></div>';
  } finally { $('go').disabled = false; }
}

$('go').onclick = run;
$('print').onclick = () => window.print();
run();
</script>
</body>
</html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成访客分步向导页")
    ap.add_argument("--out", default="", help="输出路径，默认 web/visit-wizard.html")
    args = ap.parse_args(argv)
    out = Path(args.out) if args.out else ROOT / "web" / "visit-wizard.html"
    out.write_text(TEMPLATE, encoding="utf-8")
    print("已写出 %s" % out.relative_to(ROOT))
    print("打开：python -m api.server 后访问 http://localhost:8000/visit-wizard.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
