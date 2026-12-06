/* 前端渲染自检（不开浏览器）：用 DOM 桩执行 web/index.html 的 <script>，
 * 再把**真实接口**返回的 JSON 喂进去，断言下拉默认值 / 时间轴等待段 / 待核实清单 /
 * 地图分色与站名避让都画对了，最后落一份静态预览页供人眼核对。
 *
 * 跑法（项目根目录，一条命令即可，夹具会自己生成到 _preview/）：
 *     node _render_check.js
 * 人眼核对（可选）：
 *     msedge --headless=new --screenshot=out.png --window-size=1280,2600 _preview/preview.html
 *
 * 它**不进 unittest、也不进前端运行路径** —— 只是"不开浏览器也能判断画对没画对"。
 */
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const { execFileSync } = require('child_process');

const ROOT = __dirname;
const PREVIEW_DIR = path.join(ROOT, '_preview');
/* 优先 .venv；没有则允许 PYTHON_BIN 指定解释器（隔离运行时的托管 Python 等）。 */
const PY = process.env.PYTHON_BIN || path.join(ROOT, '.venv', 'Scripts', 'python.exe');

/* ---------------- 夹具：三份真实行程 JSON ---------------- */
const GEN_PY = String.raw`
import json, os
from api.routes import dispatch

out = os.path.join("_preview")
os.makedirs(out, exist_ok=True)

def save(name, body):
    st, p = dispatch("POST", "/api/plan", {}, body)
    assert p.get("ok"), (st, p)
    with open(os.path.join(out, name), "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False)

base = {"query": "上午去图书馆自习，中午食堂吃饭，顺便取快递", "scenario": "daily",
        "strategy": "stub", "realtime": False, "narrate": True}
save("plan_default.json", base)
save("plan_early.json", dict(base, overrides={"start_time": "06:20", "top_n": 3}))
save("plan_2day.json", dict(base, query="两天：第一天自习加吃饭，第二天取快递和超市",
                            overrides={"days": 2, "top_n": 3}))

# v1.5 约会模式：电影锚点 14:30 必须钉死，简报必须随行程一起回来
st2, p2 = dispatch("POST", "/api/date/brief", {}, {
    "query": "看电影，吃晚饭", "start_time": "13:00", "zone": "西安路",
    "origin": "黑石礁公园", "movie": {"poi": "DL205", "time": "14:30"},
    "no_llm": True})
assert p2.get("ok"), (st2, p2)
with open(os.path.join(out, "plan_date.json"), "w", encoding="utf-8") as f:
    json.dump(p2, f, ensure_ascii=False)
print("fixtures ok")
`;

function ensureFixtures() {
  fs.mkdirSync(PREVIEW_DIR, { recursive: true });
  const need = ['plan_default.json', 'plan_early.json', 'plan_2day.json', 'plan_date.json'];
  if (need.every(n => fs.existsSync(path.join(PREVIEW_DIR, n)))) return;
  if (!fs.existsSync(PY)) {
    console.log('找不到 .venv 里的 python：' + PY);
    process.exit(2);
  }
  execFileSync(PY, ['-c', GEN_PY], {
    cwd: ROOT,
    env: { ...process.env, PYTHONPATH: ROOT, LLM_API_KEY: '' },
    stdio: 'inherit',
  });
}

ensureFixtures();
const read = n => JSON.parse(fs.readFileSync(path.join(PREVIEW_DIR, n), 'utf8'));
const PLAN_RESP = read('plan_default.json');
const EARLY_RESP = read('plan_early.json');
const TWO_DAY_RESP = read('plan_2day.json');
const DATE_RESP = read('plan_date.json');

const html = fs.readFileSync(path.join(ROOT, 'web', 'index.html'), 'utf8');
const code = html.match(/<script>([\s\S]*?)<\/script>/)[1];

/* ---------------- DOM 桩 ---------------- */
const nodes = {};
function node(id) {
  if (!nodes[id]) {
    nodes[id] = {
      id, innerHTML: '', textContent: '', value: '', checked: true,
      hidden: false, disabled: false, style: {},
      classList: { toggle(){}, add(){}, remove(){} },
      children: [], options: [],
      setAttribute(){}, getAttribute(){ return null; },
      removeAttribute(){}, hasAttribute(){ return false; },
      remove(){},
      insertBefore(){}, contains(){ return false; },
      addEventListener(){}, appendChild(c){ this.children.push(c); }, removeChild(){},
      querySelectorAll: () => [], querySelector: () => null,
      closest: () => null, matches: () => false,
    };
  }
  return nodes[id];
}
global.document = {
  documentElement: { dataset: {} },   // 主题切换会写 html[data-theme]，桩必须给上
  head: { appendChild(){}, removeChild(){} },   // 动态样式（如路线校准）会往 head 里塞 <style>
  body: { style: {}, classList: { add(){}, remove(){}, toggle(){} } },
  getElementById: node,
  querySelector: () => null,
  querySelectorAll: () => [],
  createElement: () => ({
    value: '', textContent: '', selected: false, className: '', id: '', innerHTML: '',
    style: {}, dataset: {}, classList: { add(){}, remove(){}, toggle(){} },
    appendChild(){}, insertBefore(){}, remove(){}, setAttribute(){},
    addEventListener(){},
    querySelector: () => ({ addEventListener(){}, style: {} }),
    querySelectorAll: () => [],
  }),
  // v10/v11 的移动端菜单在脚本顶层就绑了全局监听（Escape 关菜单、resize 收面板）。
  // 桩不提供 addEventListener 会直接 TypeError，看起来像"前端写错了"，其实是检查工具没跟上。
  addEventListener(){}, removeEventListener(){},
};
global.window = { addEventListener(){}, removeEventListener(){}, innerWidth: 1280,
  matchMedia: () => ({ matches: false, addEventListener(){}, removeEventListener(){} }) };
global.localStorage = { getItem: () => null, setItem(){}, removeItem(){} };
global.navigator = { userAgent: 'node', clipboard: { writeText: async () => {} } };

let CURRENT = PLAN_RESP;
global.fetch = async (p) => {
  let body;
  if (p === '/api/health') body = { ok: true, cities: 2, amap: { configured: true, cached_points: 145 } };
  else if (p === '/api/options') body = {
    ok: true, cities: [{ key: 'dalian', name: '大连' }],
    scenarios: ['daily', 'visit', 'date', 'journey', 'food', 'gift'],
    strategies: ['greedy', 'random', 'stub', 'two_opt'],
    default_city: 'dalian', default_scenario: 'daily', default_strategy: 'stub',
    scenario_strategies: { daily: 'stub', date: 'date', journey: 'date', food: 'date', gift: 'date' },
    scenario_meta: { business: ['daily', 'visit', 'date', 'journey', 'food', 'gift'],
      modes: { journey: { name: '全程模式', icon: '🧳', group: 'life', desc: '从订票到返程' },
               food: { name: '美食模式', icon: '🍜', group: 'life', desc: '吃哪几顿' },
               gift: { name: '伴手礼模式', icon: '🎁', group: 'life', desc: '带什么回去' } } },
  };
  else if (String(p).indexOf('/api/mode/journey/info') === 0) body = {
    ok: true, mode: 'journey', name: '全程模式', icon: '🧳', available: true,
    intro: '从订机票/高铁票开始', reason: '', data_hint: 'data/cities/dalian/',
    cities: [{ key: 'dalian', name: '大连' }],
    defaults: { origin: '北京', start_date: '2026-12-01', days: 3, travelers: 2,
                daily_budget: 3000, transport: 'any', interests: ['经典景点'],
                gift_for: '通用', carry: 'any' },
    fields: [
      { key: 'origin', label: '从哪出发', type: 'select', options: [{ value: '北京', label: '北京' }] },
      { key: 'start_date', label: '出发日期', type: 'date' },
      { key: 'days', label: '玩几天', type: 'number', min: 2, max: 6 },
      { key: 'travelers', label: '几个人', type: 'number', min: 1, max: 10 },
      { key: 'daily_budget', label: '总预算（元/人）', type: 'number', min: 0 },
      { key: 'transport', label: '交通偏好', type: 'select', options: [{ value: 'any', label: '不限' }] },
      { key: 'interests', label: '想玩什么', type: 'multi', options: [{ value: '经典景点', label: '经典景点' }] },
      { key: 'gift_for', label: '伴手礼送谁', type: 'select', options: [{ value: '通用', label: '通用' }] },
      { key: 'carry', label: '怎么带回去', type: 'select', options: [{ value: 'any', label: '都行' }] },
    ],
  };
  else body = CURRENT;
  return { ok: true, status: 200, json: async () => body };
};

vm.runInThisContext(code, { filename: 'index.html<script>' });

/* ---------------- 断言 ---------------- */
let failed = 0;
function check(name, cond, extra) {
  console.log((cond ? '  ok   ' : '  FAIL ') + name + (cond || !extra ? '' : '  → ' + extra));
  if (!cond) failed++;
}

(async () => {
  /* v3.0 / D1+D2：静态检查 PWA 与手机视口（这些不经过 DOM 桩，只能读源码） */
  console.log('[PWA] 离线能力与手机视口');
  const webDir = path.join(ROOT, 'web');
  check('声明了 manifest 且文件存在',
        html.includes('rel="manifest"') && fs.existsSync(path.join(webDir, 'manifest.webmanifest')));
  const swPath = path.join(webDir, 'sw.js');
  check('注册了 service worker 且文件存在',
        html.includes("register('/sw.js')") && fs.existsSync(swPath));
  check('离线横幅存在', html.includes('id="offlineBar"'));
  check('有 <480px 手机媒体查询', /@media \(max-width:480px\)/.test(html));
  check('触控区 ≥44px', /min-height:44px/.test(html));
  const swSrc = fs.existsSync(swPath) ? fs.readFileSync(swPath, 'utf8') : '';
  check('SW 离线时接口明确报错，不拿旧数据冒充实时结果', swSrc.includes('offline: true'));
  check('SW 缓存应用壳', swSrc.includes("'/index.html'"));

  console.log('[v3.0] 分享卡片 / 口吻 / 数据口径');
  check('导出条有分享卡片按钮', html.includes('onclick="shareCard()"'));
  check('分享卡片用 canvas 本地生成 PNG', html.includes("toDataURL('image/png')"));
  check('分享卡片有预览容器', html.includes('id="shareBar"'));
  check('解说口吻/长度下拉存在',
        html.includes('id="tone"') && html.includes('id="toneLength"'));
  check('collect() 把 tone/length 发给后端', /tone:\s*\(\$\('tone'\)/.test(html));
  check('实测路网来源如实上屏', html.includes("src === 'amap'"));

  console.log('[v1.6.7] 坐标可信度上屏');
  // 未核实的点必须"长得不一样"，否则用户会把数据侧偏差当成引擎画错
  check('离线图把未核实点画成虚线圈',
        html.includes('stroke-dasharray="3 2"') && html.includes('坐标待核实'));
  check('高德图同样区分未核实点',
        html.includes('border:2px dashed') && html.includes('p.verified === false'));
  check('图上给出"虚线圈"图例说明', html.includes('虚线圈 = 坐标待核实'));

  console.log('[v1.6.8] 锚点晚到要标出来');
  check('行程表用 late_min 渲染「晚 N 分」',
        html.includes('late_min') && html.includes('late-badge'));
  check('晚到标记有样式', /\.late-badge\{/.test(html));

  console.log('[v4.5] 可点链接（B站 / 抖音 / 小红书 + 校外预约）');
  check('行程表渲染服务端给的 it.links', html.includes('linksHtml(it.links)'));
  check('详细行程按 poi_id 复用同一份链接', html.includes('linksForStep(s)'));
  check('校外预约入口只给访客场景', html.includes("plan.scenario !== 'visit'"));
  check('链接新窗口打开并带 noopener', html.includes('rel="noopener noreferrer"'));
  check('入口块有独立样式', /\.entry-box\{/.test(html));

  console.log('[v4.6] 「其他功能」页');
  const featPath = path.join(webDir, 'features.html');
  const featSrc = fs.existsSync(featPath) ? fs.readFileSync(featPath, 'utf8') : '';
  check('主站导航有「其他功能」入口', html.includes('href="/features.html"'));
  check('其他功能页存在', !!featSrc);
  check('两个数据源都在（/api/guide + /api/links）',
        featSrc.includes('/api/guide?city=') && featSrc.includes('/api/links?city='));
  check('两个功能区都在',
        featSrc.includes('① 校外预约 / 入校入口') && featSrc.includes('② 旅游推荐 · 三平台直达'));
  check('SW 缓存包含其他功能页', swSrc.includes("'/features.html'"));
  try {
    new Function(featSrc.match(/<script>([\s\S]*?)<\/script>/)[1]);
    check('features 页脚本无语法错误', true);
  } catch (e) {
    check('features 页脚本无语法错误', false, e.message);
  }

  console.log('[v4.8] 行前一页纸 / 真实耗时');
  check('导出条有「行前一页纸」', html.includes('openBrief()'));
  check('有一页纸抽屉', html.includes('id="briefModal"'));
  check('有打印样式', /@media print/.test(html));
  check('调用了 /api/brief', html.includes("'/api/brief'"));
  check('日历下载用 text/calendar', html.includes("'text/calendar'"));
  check('导出条有「校准真实耗时」', html.includes('calibrateRoute()'));
  check('调用了 /api/route', html.includes("'/api/route'"));
  check('有校准对照表渲染', html.includes('routeCalibrationHtml'));

  console.log('[v4.9] 按实测重排 / 独立清单');
  check('有「按实测重排」按钮', html.includes('replanWithCalibration()'));
  check('调用了 /api/route/replan', html.includes("'/api/route/replan'"));
  check('其他功能页有独立预约清单', featSrc.includes('/api/checklist'));
  check('清单支持 ICS 下载', featSrc.includes('text/calendar'));

  console.log('[v4.10] 校时与放票倒计时');
  check('其他功能页调 /api/time', featSrc.includes('/api/time'));
  check('有倒计时容器', featSrc.includes('id="countdown"'));
  check('有校时偏差显示', featSrc.includes('clockLine'));
  check('倒计时用校准后的时间', featSrc.includes('CLOCK_SKEW'));

  console.log('[v4.11] 状态机 / 信息卡 / 到点提醒');
  check('预约状态可标记（未开放→已预约）', featSrc.includes('ck-st'));
  check('有预约信息卡', featSrc.includes('id="infoCard"'));
  check('信息卡只复制不代填', featSrc.includes('navigator.clipboard'));
  check('支持浏览器到点提醒', featSrc.includes('Notification.requestPermission'));

  console.log('[v4.12] 日历提醒 / 状态时间戳');
  check('状态显示更新时间', featSrc.includes('st-at'));
  check('状态存值带时间', featSrc.includes('JSON.stringify({v: sel.value'));
  check('放票时刻传给清单接口', featSrc.includes("'&open='"));

  console.log('[v4.13] 放票时刻数据化 / 日历订阅');
  check('放票输入是完整时刻', featSrc.includes('type="datetime-local"'));
  check('官方放票时刻自动带出', featSrc.includes('open_auto'));
  check('有复制订阅链接按钮', featSrc.includes('id="subBtn"'));
  check('订阅走原始 ICS 接口', featSrc.includes('/api/checklist.ics'));

  await new Promise(r => setTimeout(r, 20));      // 等 boot() 把 /api/options 填进下拉框
  const selS = node('strategy').children.filter(o => o.selected).map(o => o.value);
  const selC = node('scenario').children.filter(o => o.selected).map(o => o.value);
  console.log('[0] 下拉框默认值（AC-44）');
  check('算法默认 = 场景配置的 stub（不是字母序第一个 greedy）',
        selS.length === 1 && selS[0] === 'stub',
        JSON.stringify(node('strategy').children.map(o => o.value)) + ' 选中=' + JSON.stringify(selS));
  check('场景默认 = daily', selC[0] === 'daily', JSON.stringify(selC));

  await plan();
  const sum = node('summary').innerHTML;
  const tl = node('pane-timeline').innerHTML;
  const list = node('pane-list').innerHTML;
  const map = node('pane-map').innerHTML;

  console.log('[1] 默认行程（daily + stub）');
  check('行程表有站点', list.includes('<table>'), list.slice(0, 80));
  // 夹具是预览目录里的旧 JSON 时不会有 links（脚本只在文件缺失时重建），
  // 这时跳过硬断言，避免把"夹具过旧"误报成"渲染坏了"。
  const fixtureHasLinks = !!((((PLAN_RESP.plan || {}).days || [])[0] || {}).items || [])
    .some(it => it && it.links);
  if (fixtureHasLinks) {
    check('每站都有链接按钮（B站/抖音/小红书）',
          (list.match(/class="lnk /g) || []).length >= 3, 'links 没渲染出来');
  } else {
    console.log('  skip 夹具是旧版（无 links），跳过运行时链接断言；删掉 _preview/*.json 重跑即可');
  }
  check('渲染出待核实清单', sum.includes('待核实'), 'meta.pending 没被渲染');
  check('待核实条数 > 0', /待核实（\d+ 项）/.test(sum));
  check('时间轴图例含「等开门」', tl.includes('等开门'));
  check('地图有多天图例', map.includes('第 1 天'));

  /* 换成"06:20 出发"的行程：第一站会等开门，这里必须画出等待段 */
  CURRENT = EARLY_RESP;
  await plan();
  const tl2 = node('pane-timeline').innerHTML;
  const waitRects = (tl2.match(/fill="#f59e0b"/g) || []).length;
  console.log('[2] 早出发（06:20）');
  check('画出等待段（橙色块 ≥ 1）', waitRects >= 1, '未画出等待段：' + waitRects);
  check('等待段带分钟数', /等开门 \d+ 分钟/.test(tl2));
  check('没有 NaN / undefined 泄漏', !/NaN|undefined/.test(tl2 + node('summary').innerHTML));

  /* 两日行程：地图要分色 + 每天一条虚线，时间轴要两条 */
  CURRENT = TWO_DAY_RESP;
  await plan();
  const map2 = node('pane-map').innerHTML;
  const tl3 = node('pane-timeline').innerHTML;
  console.log('[3] 两日行程');
  check('地图图例有第 1 / 第 2 天', map2.includes('第 1 天') && map2.includes('第 2 天'));
  check('地图两天不同色', (map2.match(/stroke="#(2563eb|0d9488)"/g) || []).length >= 2);
  check('时间轴两天两块', (tl3.match(/class="tl-day"/g) || []).length === 2);

  /* 站名避让：把 SVG 里实际写出的标签位置取回来，两两比一遍框
   * （校园里食堂/教学楼只隔几十米，只试"上/下"两个位置会叠成一团） */
  const labs = [...map2.matchAll(/<text x="([-\d.]+)" y="([-\d.]+)" fill="#1f2328" font-size="11"[^>]*>([^<]*)<\/text>/g)]
    .map(m => ({ x: +m[1], y: +m[2], half: Math.max(24, m[3].length * 6), name: m[3] }));
  let dup = 0;
  for (let i = 0; i < labs.length; i++) {
    for (let j = i + 1; j < labs.length; j++) {
      const a = labs[i], b = labs[j];
      if (Math.abs(a.x - b.x) < a.half + b.half && Math.abs(a.y - b.y) < 14) dup++;
    }
  }
  check('站名标签不重叠', labs.length > 0 && dup === 0,
        labs.length + ' 个标签，' + dup + ' 对重叠：' + labs.map(l => l.name).join('/'));

  /* v1.5 约会模式：走真实的 planDate() 路径（锚点来自 date 面板控件）。
   * 桩环境下 dateCinema/dateShow 的 value 为空 → body 不带 movie，
   * 所以这里直接把锚点写进面板控件，模拟用户在页面上选好了场次。 */
  CURRENT = DATE_RESP;
  node('dateCinema').value = 'DL205';
  node('dateShow').value = '14:30';
  node('dateZone').value = '西安路';
  await planDate(collect());
  const sumD = node('summary').innerHTML;
  const listD = node('pane-list').innerHTML;
  console.log('[4] 约会模式（date + 电影锚点 14:30）');
  check('渲染出约会简报卡片', sumD.includes('约会简报'), 'briefCard 没进 summary');
  check('简报带 headline', sumD.includes('headline') || /brief-line/.test(sumD), sumD.slice(0, 120));
  check('电影锚点钉死在 14:30', listD.includes('14:30'), '锚点时刻没出现在行程表');
  check('普通模式不清掉简报标记位', LAST_BRIEF !== null);
  /* v1.6 详细行程：预算明细块 + 每站玩法 tips 都要上屏 */
  check('渲染出预算明细块', sumD.includes('预算明细'), 'budgetHtml 没进 summary');
  check('每站玩法 tips 上屏', listD.includes('class="tip"'), 'item.tips 没渲染出行程表');

  /* v3.7 生活模式：卡片结构（五个模式共用一种形状）与 /api/mode/<mode>/plan 的上屏路径 */
  console.log('[5] 生活模式（美食卡片）');
  const lifeCard = {
    icon: '🍜', title: '今天吃这几顿', sub: '人均约 ¥120 · 2 顿 · 口味 不限',
    lines: ['12:00 午餐 · 大连老菜馆（人均 ¥68）'],
    sections: [{ title: '大连老菜馆 · 午餐',
                 rows: [{ k: '招牌', v: '海鲜焖子、咸鱼饼子' }, { k: '人均', v: '¥68' }] }],
    notes: ['价格为参考价，未逐家核实'],
  };
  const lifeHtml = modeCardsHtml([lifeCard]);
  check('生活模式卡片渲染标题', lifeHtml.includes('今天吃这几顿'));
  check('卡片渲染表格行', lifeHtml.includes('海鲜焖子'));
  check('卡片渲染备注', lifeHtml.includes('参考价'));
  check('空卡片不渲染', modeCardsHtml(null) === '' && modeCardsHtml([]) === '');

  CURRENT = { ok: true, map: [], cards: [lifeCard], plan: PLAN_RESP.plan };
  await planLife(collect(), 'food');
  const sumLife = node('summary').innerHTML;
  check('生活模式规划结果把卡片放上屏', sumLife.includes('今天吃这几顿'),
        'LAST_CARDS 没进 summary');
  check('生活模式不清掉卡片标记位', Array.isArray(LAST_CARDS) && LAST_CARDS.length === 1);

  /* v3.9 验收补：任务书第 1 条的输入项、预算口径展示、提示分级 */
  console.log('[6] 验收补：输入项 / 预算口径 / 提示分级');
  check('表单有日期/人数/出发地/预算口径',
        ['tripDate', 'travelers', 'origin', 'budgetBasis']
          .every(k => html.includes('id="' + k + '"')),
        '缺一个输入项，任务书第 1 条就不算满足');
  node('travelers').value = '3';
  node('origin').value = '西门';
  node('budgetBasis').value = 'group';
  TOUCHED.travelers = true; TOUCHED.origin = true; TOUCHED.budgetBasis = true;
  const ov39 = collect().overrides;
  check('collect() 带上人数/出发地/预算口径',
        ov39.travelers === 3 && ov39.origin === '西门' && ov39.budget_basis === 'group',
        JSON.stringify(ov39));
  const budgetHtml39 = budgetHtml({
    days: [{ total_cost: 100 }],
    request: { travelers: 2, budget_basis: 'group' },
    meta: { budget: { input: 200, basis: 'group', travelers: 2, per_person: 100 } },
  });
  check('预算明细给出「N 人合计」而不是再除一次人数',
        budgetHtml39.includes('2 人合计') && budgetHtml39.includes('200.00'));
  check('预算明细写明口径（总额 → 人均）', budgetHtml39.includes('预算口径'));
  check('提示分级有硬约束/提示标签',
        html.includes('[硬约束]') && html.includes('[提示]'));

  /* v3.10 全程模式：顶部导航、页签、面板字段、结果卡片 */
  console.log('[7] 全程模式');
  check('顶部导航有「全程旅行」', html.includes('data-nav-mode="journey"'));
  let _switched = '';
  const _origApply = applyScenario;
  applyScenario = (sc) => { _switched = sc; };
  switchHomeMode('journey');
  applyScenario = _origApply;
  check('点导航会切到 journey 场景', _switched === 'journey', _switched || '（没切）');
  check('页签有「全程」', html.includes('data-life="journey"'));
  check('LIFE_MODES 注册了 journey', LIFE_MODES.includes('journey'));

  await renderLifePanel('journey', true);
  const panelHtml = String(node('lifeFields').innerHTML || '');
  check('全程面板渲染出发城市下拉', panelHtml.includes('从哪出发') && panelHtml.includes('<select'));
  check('全程面板渲染出发日期（date）', panelHtml.includes('出发日期')
        && panelHtml.includes('type="date"'));
  check('全程面板渲染天数/人数/预算', panelHtml.includes('玩几天')
        && panelHtml.includes('几个人') && panelHtml.includes('总预算'));
  const dateField = lifeFieldHtml(
    { key: 'start_date', label: '出发日期', type: 'date' }, '2026-12-01');
  check('日期字段渲染成 date 输入框', dateField.includes('type="date"')
        && dateField.includes('2026-12-01'), dateField);
  CURRENT = { ok: true, map: [], plan: PLAN_RESP.plan, cards: [
    { icon: '🧳', title: '全程总览', sub: '北京 → 大连 · 3 天 2 晚',
      lines: ['去程：高铁 G701 07:00–11:32', '返程：高铁 G702 16:20–20:52'],
      sections: [{ title: '住哪', rows: [{ k: '区域', v: '西安路' }] }],
      notes: ['班次为示例数据'] }] };
  await planLife(collect(), 'journey');
  const sumJourney = node('summary').innerHTML;
  check('全程模式卡片上屏', sumJourney.includes('全程总览'));
  check('全程卡片含去程/返程', sumJourney.includes('去程') && sumJourney.includes('返程'));

  console.log(failed ? ('\n' + failed + ' 项未通过') : '\n全部通过');

  /* 顺手落一份静态预览：把人眼要看的四块拼到一张页面上，用无头浏览器截图核对
   * （纯文本断言抓不到"画得丑"这类问题）。 */
  const style = html.match(/<style>([\s\S]*?)<\/style>/)[1];
  const preview = '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    + '<title>预览</title><style>' + style + '</style></head><body>'
    + '<div class="wrap"><div></div><div>' + node('summary').innerHTML
    + node('pane-list').innerHTML + node('pane-timeline').innerHTML
    + node('pane-map').innerHTML + '</div></div></body></html>';
  const previewPath = path.join(PREVIEW_DIR, 'preview.html');
  fs.writeFileSync(previewPath, preview, 'utf8');
  console.log('预览已写出：' + path.relative(ROOT, previewPath));

  process.exit(failed ? 1 : 0);
})();
