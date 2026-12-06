# @author: 甲
# @reviewer: 乙
# @since: 2026-12-05
"""生成两份「结题答辩」个人 PPT（每人 10 页，独立可讲）。

为什么要单独生成：结题要求「每位组员依次单独汇报、单独评分，PPT 只呈现个人相关部分」，
原来那份 12 页小组总览不能直接当个人材料用。

跑法：
    .venv\\Scripts\\python.exe docs\\submission\\make_personal_decks.py

产物（同目录）：
    结题汇报-沈志文-引擎数据接口.pptx
    结题汇报-敬奕钦-界面交互模式.pptx
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "submission"

NAVY = RGBColor(0x14, 0x38, 0x5C)
INK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x5B, 0x6B, 0x7C)
LINE = RGBColor(0xD7, 0xDE, 0xE8)
SOFT = RGBColor(0xF2, 0xF5, 0xF9)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ACCENT = RGBColor(0xC2, 0x41, 0x0C)
ACCENT_SOFT = RGBColor(0xFB, 0xEE, 0xE7)
PALE = RGBColor(0xD6, 0xE3, 0xF0)

FONT = "微软雅黑"
W, H = Inches(13.333), Inches(7.5)
ML, MR = Inches(0.9), Inches(0.9)
CW = W - ML - MR


def _frame(box):
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    return tf


def tx(s, x, y, w, h, paras, line=1.35, gap=6):
    """paras: [(text, size, color, bold)] 或 [(head, body, size)]。"""
    tf = _frame(s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)))
    for i, item in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = line
        p.space_after = Pt(gap)
        if len(item) == 3 and isinstance(item[1], str):
            head, body, size = item
            r = p.add_run()
            r.text = head
            r.font.size = Pt(size)
            r.font.bold = True
            r.font.color.rgb = NAVY
            r.font.name = FONT
            r2 = p.add_run()
            r2.text = body
            r2.font.size = Pt(size)
            r2.font.color.rgb = INK
            r2.font.name = FONT
        else:
            text, size, color, bold = item
            r = p.add_run()
            r.text = text
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.color.rgb = color
            r.font.name = FONT


def block(s, x, y, w, h, fill=SOFT, line_color=None, radius=False):
    shp = s.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h))
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line_color is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line_color
        shp.line.width = Pt(0.75)
    shp.shadow.inherit = False
    return shp


def page(prs, title, kicker, sub=""):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    tx(s, 0.9, 0.42, 11.5, 0.3, [(kicker, 11, ACCENT, True)])
    tx(s, 0.9, 0.72, 11.5, 0.75, [(title, 26, NAVY, True)], line=1.15)
    block(s, 0.9, 1.58, 0.86, 0.035, fill=ACCENT)
    if sub:
        tx(s, 0.9, 1.72, 11.5, 0.4, [(sub, 12.5, MUTED, False)])
        return s, 2.2
    return s, 1.95


def metric_row(s, y, items, w=2.55, gap=0.25):
    for i, (num, label, note) in enumerate(items):
        x = 0.9 + i * (w + gap)
        block(s, x, y, w, 1.22, fill=SOFT, line_color=LINE)
        tx(s, x + 0.16, y + 0.12, w - 0.3, 0.5, [(num, 24, NAVY, True)], line=1.0)
        tx(s, x + 0.16, y + 0.66, w - 0.3, 0.3, [(label, 11.5, INK, True)], line=1.0)
        if note:
            tx(s, x + 0.16, y + 0.94, w - 0.3, 0.24, [(note, 9.5, MUTED, False)], line=1.0)


def footer(s, n, total, org):
    block(s, ML, 6.98, CW, 0.02, fill=LINE)
    tx(s, 0.9, 7.06, 8.0, 0.25, [(org, 9.5, MUTED, False)])
    tx(s, 11.2, 7.06, 1.25, 0.25, [("%02d / %02d" % (n, total), 9.5, MUTED, False)],
       line=1.0)


def cover(prs, meta):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    block(s, 0, 0, 13.333, 7.5, fill=NAVY)
    tx(s, 0.95, 0.9, 11.5, 0.3,
       [("结题答辩 · 个人汇报　|　《AI 大模型及其运用》第七组", 12, PALE, False)])
    tx(s, 0.95, 1.55, 11.6, 1.5,
       [("AI 日常出行规划", 40, WHITE, True)], line=1.1)
    tx(s, 0.95, 2.45, 11.6, 0.5,
       [("一句话，排好一天", 20, PALE, False)])
    tx(s, 0.95, 3.55, 11.6, 0.55, [(meta["name"] + "　·　" + meta["role"], 24, WHITE, True)])
    tx(s, 0.95, 4.25, 11.6, 0.4, [(meta["line"], 13, PALE, False)])
    tx(s, 0.95, 5.55, 11.6, 0.9,
       [("组别：第七组　|　指导教师：王宇新　|　答辩日期：2026 年 12 月", 11.5, PALE, False),
        ("学号：" + meta["sid"], 11.5, PALE, False)])
    return s


def closing(prs, org):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    block(s, 0, 0, 13.333, 7.5, fill=NAVY)
    tx(s, 0.95, 2.3, 11.6, 0.5, [("谢谢，欢迎提问", 34, WHITE, True)])
    tx(s, 0.95, 3.2, 11.6, 0.5, [("一句话进来，一个能解释的决定出去。", 16, PALE, False)])
    tx(s, 0.95, 5.4, 11.6, 0.4, [(org, 11, PALE, False)])
    return s


def build_jia(path: Path):
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    org = "AI 日常出行规划 · 第七组 · 沈志文"
    total = 10

    cover(prs, {
        "name": "沈志文", "role": "引擎 · 数据 · 接口",
        "line": "已交付：规划引擎 / 6 种算法 / 693 条实测边 / 12 模式底座　|　未实现：真订票、公交实测",
        "sid": "________",
    })

    s, y = page(prs, "我负责哪一层，交界的那个东西是什么", "01 边界")
    block(s, 0.9, y, 5.2, 3.9, fill=SOFT, line_color=LINE)
    tx(s, 1.15, y + 0.25, 4.7, 0.4, [("我负责", 15, NAVY, True)])
    tx(s, 1.15, y + 0.75, 4.7, 2.9, [
        ("engine/　选点、铺轴、校验、评分", 13, INK, False),
        ("data/　　113 个点、693 条实测边", 13, INK, False),
        ("api/　　 39 条路由（含 12 模式）", 13, INK, False),
        ("eval/　　33×6 对照、回归门槛", 13, INK, False),
    ], line=1.5, gap=8)
    block(s, 6.45, y, 5.2, 3.9, fill=WHITE, line_color=LINE)
    tx(s, 6.7, y + 0.25, 4.7, 0.4, [("交界：一份 plan JSON", 15, ACCENT, True)])
    tx(s, 6.7, y + 0.75, 4.7, 2.9, [
        ("前端不读 CSV，我不碰页面", 13, INK, False),
        ("字段只许末尾追加（契约冻结）", 13, INK, False),
        ("例子：我加 travel 权重，", 13, INK, False),
        ("　　　前端一行不用改", 13, INK, False),
    ], line=1.5, gap=8)
    footer(s, 2, total, org)

    s, y = page(prs, "工作量：可重跑的数字，不是「我参与了」", "02 工作量",
                "命令：python -m tools.workload_report（只数源码，跳过生成物）")
    metric_row(s, y, [
        ("77", "代码文件（本人）", "另有 AI 生成 57 个"),
        ("17,885", "代码行（本人）", "另有 AI 生成 13,432 行"),
        ("28", "测试文件（本人）", "全量 737 项"),
        ("30,506", "数据行", "113 点 / 693 条实测边"),
    ], w=2.7, gap=0.22)
    tx(s, 0.9, y + 1.55, 11.6, 1.9, [
        ("· 数字口径写在脚本里：文件头 @author 为「甲/乙」算本人；「助手」是 AI 生成、本人验收。", 13, INK, False),
        ("· 数据行只数 data/ 下的 csv/toml/json，不把文档混进「代码量」。", 13, INK, False),
        ("· 9 个阶段的投入与交接记录见 docs/分工与所有权.md 与 git log。", 13, INK, False),
    ], line=1.55, gap=10)
    footer(s, 3, total, org)

    s, y = page(prs, "一条链：一句话进来，一份 JSON 出去", "03 架构")
    layers = [
        ("入口", "main.py　|　api.server + web　|　Streamlit（对照）", 0.9),
        ("用例", "解析 → PlanRequest → plan()；三个入口共用一份逻辑", 1.75),
        ("引擎", "选点（greedy / two_opt / dp）→ 铺轴 → 校验 → 评分", 2.6),
        ("数据", "CSV / TOML → 内存缓存；缺边用直线估算并报覆盖率", 3.45),
    ]
    for i, (name, desc, yy) in enumerate(layers):
        block(s, 0.9, y + yy, 2.0, 0.62, fill=NAVY if i == 2 else SOFT,
              line_color=None if i == 2 else LINE)
        tx(s, 1.05, y + yy + 0.14, 1.7, 0.35,
           [(name, 14, WHITE if i == 2 else NAVY, True)], line=1.0)
        tx(s, 3.2, y + yy + 0.12, 9.2, 0.45, [(desc, 12.5, INK, False)], line=1.25)
        if i < 3:
            tx(s, 1.6, y + yy + 0.6, 1.0, 0.3, [("↓", 14, MUTED, False)], line=1.0)
    tx(s, 0.9, y + 4.25, 11.6, 0.6,
       [("我这一层保证：数字都能算出来；任何一环坏了，都有降级路径。", 13, ACCENT, True)])
    footer(s, 4, total, org)

    s, y = page(prs, "算法：只在「装得下」的候选里挑最划算的一站", "04 关键技术 1")
    tx(s, 0.9, y, 11.6, 0.7, [
        ("净收益 = 满意度 + 停留 − 花费 − 在途 − 干等", 17, NAVY, True)])
    tx(s, 0.9, y + 0.9, 11.6, 3.2, [
        ("· 硬约束先筛：超预算、装不进时间窗、关门前走不完的，不进比较", 13.5, INK, False),
        ("· 干等也扣分：06:30 出门排 07:30 开门的点，等于白等一小时", 13.5, INK, False),
        ("· 目标函数与评分同源：优化的就是评的，避免两套口径", 13.5, INK, False),
        ("· 2-opt 只改顺序：起点 / 途经点 / 必去点的前缀不翻转", 13.5, INK, False),
        ("· 预算极紧：放开预算重排 + BUDGET_OVER 如实报，不给空行程", 13.5, INK, False),
    ], line=1.6, gap=10)
    block(s, 0.9, y + 3.55, 11.6, 1.05, fill=ACCENT_SOFT)
    tx(s, 1.1, y + 3.68, 11.2, 0.8,
       [("实测（33 用例 × 6 策略）：dp 0.5578 > two_opt 0.5574 > greedy 0.5533 > random 0.5318；",
         12, INK, False),
        ("two_opt 只比 greedy 高 0.4 个百分点，这点我们不吹。", 12, ACCENT, True)], line=1.4)
    footer(s, 5, total, org)

    s, y = page(prs, "数据与契约：能算的算，不能算的如实说", "05 关键技术 2")
    tx(s, 0.9, y, 5.4, 3.6, [
        ("契约冻结", 15, NAVY, True),
        ("只许末尾加字段，不许改名/删字段", 12.5, INK, False),
        ("v1.x → v1.7 全部只增不减", 12.5, INK, False),
        ("", 8, INK, False),
        ("三类数据分开标", 15, NAVY, True),
        ("实测 693 条 / 人工核对坐标 / 示例（班次房价排队）", 12.5, INK, False),
    ], line=1.5, gap=8)
    tx(s, 6.5, y, 5.8, 3.6, [
        ("缺边不造假", 15, NAVY, True),
        ("没有实测就直线估算，并把覆盖率写进页面", 12.5, INK, False),
        ("", 8, INK, False),
        ("待核实清单", 15, NAVY, True),
        ("用到的点进 meta.pending，界面写「待核实 N 项」", 12.5, INK, False),
        ("", 8, INK, False),
        ("数据体检", 15, NAVY, True),
        ("tools/audit_data.py 逐项查硬缺口", 12.5, INK, False),
    ], line=1.5, gap=8)
    footer(s, 6, total, org)

    s, y = page(prs, "三个真踩过的坑，和它们各自的测试", "06 技术调整与难点")
    items = [
        ("① 默认算法是 stub", "只保证「有结果」，不保证「排得好」；演示与评测一律切 greedy。"),
        ("② distance 只评分、不选点", "「省时」档加了权重却没效果；新增 travel 键（默认回退 time），默认行为逐字不变。"),
        ("③ TOML 表吞参数", "[meal] 插在文件开头，把后面的顶层键全吞掉，候选池变 0、只排 4 站；顶层参数必须写在第一张表之前。"),
    ]
    yy = y
    for i, (head, body) in enumerate(items):
        block(s, 0.9, yy, 11.6, 1.15, fill=SOFT if i % 2 == 0 else WHITE, line_color=LINE)
        tx(s, 1.1, yy + 0.12, 11.2, 0.35, [(head, 14, ACCENT, True)])
        tx(s, 1.1, yy + 0.5, 11.2, 0.55, [(body, 12, INK, False)], line=1.3)
        yy += 1.3
    tx(s, 0.9, y + 4.05, 11.6, 0.4,
       [("三条都补了回归测试；第三条的教训写进了 daily.toml 的注释。", 11.5, MUTED, False)])
    footer(s, 7, total, org)

    s, y = page(prs, "AI 使用：一个「AI 给错、我改对」的例子", "07 AI 工具使用")
    tx(s, 0.9, y, 11.6, 3.8, [
        ("任务：让三方案里的「省时」档真的少跑路", 14.5, NAVY, True),
        ("AI 先给：把 distance 权重调高 —— 看起来合理，但没用。", 12.5, INK, False),
        ("我核对：_utility 里只用了 satisfaction / time / cost，distance 根本没参与选点。", 12.5, INK, False),
        ("改法：新增 travel 键；不声明就回退 time，老场景行为逐字不变。", 12.5, INK, False),
        ("验证：golden 全过 + 5 条 query 对照 + 新增 6 项接口测试。", 12.5, INK, False),
        ("采纳：travel 键 + fast 档新权重；distance 仍只用于评分。", 12.5, INK, False),
    ], line=1.55, gap=9)
    block(s, 0.9, y + 3.55, 11.6, 0.9, fill=ACCENT_SOFT)
    tx(s, 1.1, y + 3.68, 11.2, 0.6,
       [("结论：AI 能提出「调权重」，但「权重有没有被用」必须自己读代码确认。", 12, ACCENT, True)])
    footer(s, 8, total, org)

    s, y = page(prs, "心得：把「排行程」拆成可验证的三层", "08 心得与改进")
    tx(s, 0.9, y, 11.6, 3.9, [
        ("最有收获：规则算数、事实层守门、模型说人话——三层分开，才谈得上「可解释、可降级」。", 14, INK, False),
        ("主要困难：默认算法与真实算法的差距，会让人误以为系统「排不出来」；后来把演示与评测口径钉死。", 13, INK, False),
        ("若重做：先补「同类别、不同价位/距离」的候选，再做三方案——否则三版容易重合，取舍看不出来。", 13, INK, False),
        ("下一步：公交/驾车实测、真订票只做入口不做代购。", 13, INK, False),
    ], line=1.6, gap=12)
    footer(s, 9, total, org)

    closing(prs, org)
    prs.save(str(path))


def build_yi(path: Path):
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    org = "AI 日常出行规划 · 第七组 · 敬奕钦"
    total = 10

    cover(prs, {
        "name": "敬奕钦", "role": "界面 · 交互 · 模式",
        "line": "已交付：三态流程 / 五页签 / 12 模式 / 其他功能页　|　未实现：多端同步",
        "sid": "________",
    })

    s, y = page(prs, "我负责的是「用户看到的那一层」", "01 边界")
    block(s, 0.9, y, 5.2, 3.9, fill=SOFT, line_color=LINE)
    tx(s, 1.15, y + 0.25, 4.7, 0.4, [("我负责", 15, NAVY, True)])
    tx(s, 1.15, y + 0.78, 4.7, 2.9, [
        ("web/　　页面、三态流程、五页签", 13, INK, False),
        ("ui/　　 Streamlit 对照入口", 13, INK, False),
        ("service/*_mode.py　12 模式的卡片", 13, INK, False),
        ("docs/　　使用手册、答辩材料", 13, INK, False),
    ], line=1.55, gap=8)
    block(s, 6.45, y, 5.2, 3.9, fill=WHITE, line_color=LINE)
    tx(s, 6.7, y + 0.25, 4.7, 0.4, [("交界：还是一份 plan JSON", 15, ACCENT, True)])
    tx(s, 6.7, y + 0.78, 4.7, 2.9, [
        ("我不读 CSV，坐标从行程项里拿", 13, INK, False),
        ("后端换实现，界面一行不用改", 13, INK, False),
        ("例子：引擎加 travel 权重，", 13, INK, False),
        ("　　　页面三张卡照常渲染", 13, INK, False),
    ], line=1.55, gap=8)
    footer(s, 2, total, org)

    s, y = page(prs, "工作量：页面、模式、文档，各自有多少", "02 工作量",
                "命令：python -m tools.workload_report（只数源码，跳过生成物）")
    metric_row(s, y, [
        ("32", "代码文件（本人）", "web/ui/模式"),
        ("27,522", "代码行（本人）", "含 index.html 6.7k"),
        ("71", "文档文件", "13,640 行"),
        ("13", "前端自检断言", "_render_check.js"),
    ], w=2.7, gap=0.22)
    tx(s, 0.9, y + 1.55, 11.6, 1.9, [
        ("· 12 个模式里，5 个生活模式 + 全程/约会/访客的卡片渲染都是这一层。", 13, INK, False),
        ("· 文档含使用手册、三条链路、答辩讲稿与报告；与代码同步改。", 13, INK, False),
        ("· AI 生成的页面与文档，逐页人工核对后才算「已交付」。", 13, INK, False),
    ], line=1.55, gap=10)
    footer(s, 3, total, org)

    s, y = page(prs, "三态流程：首页只放模式，别让人先看表单", "03 架构")
    steps = [("01 home", "3 大模式 + 9 小模式，只放选择"),
             ("02 compose", "每个模式自己的字段 + 3 个检查项"),
             ("03 result", "工具栏 + 五页签，输入区让位")]
    for i, (t, d) in enumerate(steps):
        x = 0.9 + i * 3.95
        block(s, x, y, 3.6, 1.5, fill=NAVY if i == 1 else SOFT,
              line_color=None if i == 1 else LINE)
        tx(s, x + 0.22, y + 0.2, 3.2, 0.4,
           [(t, 17, WHITE if i == 1 else NAVY, True)])
        tx(s, x + 0.22, y + 0.75, 3.2, 0.6,
           [(d, 11.5, PALE if i == 1 else INK, False)], line=1.4)
        if i < 2:
            tx(s, x + 3.66, y + 0.55, 0.3, 0.4, [("→", 18, ACCENT, True)])
    tx(s, 0.9, y + 1.95, 11.6, 2.4, [
        ("· 用 html[data-step] 控状态，不换路由：答辩现场不刷新、不丢状态。", 13, INK, False),
        ("· FLOW_SEQ 防串台：用户已经换模式，迟到的结果不会把页面拉回结果页。", 13, INK, False),
        ("· 每个模式页头写死「会检查的 3 件事」，用户填之前就知道系统在看什么。", 13, INK, False),
    ], line=1.6, gap=10)
    footer(s, 4, total, org)

    s, y = page(prs, "一份 plan，五个页签；先出结果，再补解说", "04 关键技术 1")
    tx(s, 0.9, y, 11.6, 0.5,
       [("详细行程 / 行程表 / 时间轴 / 地图 / 算法对比", 16, NAVY, True)])
    tx(s, 0.9, y + 0.75, 11.6, 2.9, [
        ("· 同一份 JSON 渲染五屏，不重复请求、不出现两套口径。", 13, INK, False),
        ("· 二段式：1.5 秒先出规则版；模型解说与逐站详解后台补。", 13, INK, False),
        ("· 补失败只提示，规则版原样保留——不白屏、不静默。", 13, INK, False),
        ("· 时间轴三种颜色：蓝停留 / 灰在途 / 橙等开门；空白是真空闲。", 13, INK, False),
        ("· 地图 12 秒兜底：真底图加载不到就退离线 SVG。", 13, INK, False),
    ], line=1.6, gap=10)
    footer(s, 5, total, org)

    s, y = page(prs, "12 个模式一套卡片；缺数据时先说「暂无」", "05 关键技术 2")
    tx(s, 0.9, y, 5.5, 3.4, [
        ("一套渲染", 15, NAVY, True),
        ("modeCardsHtml 同时渲染美食/伴手礼/夜游/亲子/一人食", 12.5, INK, False),
        ("", 8, INK, False),
        ("一张模式表", 15, NAVY, True),
        ("字标、检查项、按钮文案都来自 MODE_UI；加模式是加数据", 12.5, INK, False),
    ], line=1.5, gap=8)
    tx(s, 6.6, y, 5.6, 3.4, [
        ("缺包就说暂无", 15, NAVY, True),
        ("缺数据不借别的城市，不降级成假推荐", 12.5, INK, False),
        ("", 8, INK, False),
        ("其他功能页", 15, NAVY, True),
        ("校时 / 放票倒计时 / 预约状态机 / 信息卡：只提醒、只复制、只跳转", 12.5, INK, False),
    ], line=1.5, gap=8)
    footer(s, 6, total, org)

    s, y = page(prs, "三个视觉坑，都是「不白屏」逼出来的", "06 技术调整与难点")
    items = [
        ("① 地图加载失败", "12 秒超时退离线 SVG，站点仍可看；不能因为第三方慢就整页空白。"),
        ("② 两套坐标系", "GCJ-02 与 WGS-84 混用会偏 300 米；统一在数据层转，页面只拿结果。"),
        ("③ 390px 窄屏", "表格与页签横向溢出；用 scrollWidth 断言，按屏宽收成单列。"),
    ]
    yy = y
    for i, (head, body) in enumerate(items):
        block(s, 0.9, yy, 11.6, 1.15, fill=SOFT if i % 2 == 0 else WHITE, line_color=LINE)
        tx(s, 1.1, yy + 0.12, 11.2, 0.35, [(head, 14, ACCENT, True)])
        tx(s, 1.1, yy + 0.5, 11.2, 0.55, [(body, 12, INK, False)], line=1.3)
        yy += 1.3
    tx(s, 0.9, y + 4.05, 11.6, 0.4,
       [("每个坑都有截图或断言，不是「印象里改过」。", 11.5, MUTED, False)])
    footer(s, 7, total, org)

    s, y = page(prs, "AI 使用：三套方案里，我砍掉了两套", "07 AI 工具使用")
    tx(s, 0.9, y, 11.6, 3.7, [
        ("任务：v14 把「一屏全塞」改成三步流程", 14.5, NAVY, True),
        ("AI 给三套：换路由 / 单页三态 / 弹窗分步。", 12.5, INK, False),
        ("我选单页三态：答辩现场不刷新、不丢状态；换路由刷新会丢。", 12.5, INK, False),
        ("我砍掉：首页说明文字、模式卡下的一排小按钮——第一眼要干净。", 12.5, INK, False),
        ("验证：无头浏览器逐项点；390px 查 scrollWidth；13 条断言全过。", 12.5, INK, False),
        ("采纳：单页三态 + MODE_UI 文案表；弹窗与换路由弃用。", 12.5, INK, False),
    ], line=1.55, gap=9)
    block(s, 0.9, y + 3.5, 11.6, 0.9, fill=ACCENT_SOFT)
    tx(s, 1.1, y + 3.63, 11.2, 0.6,
       [("结论：AI 擅长给选项，取舍必须自己按「现场会不会翻车」来定。", 12, ACCENT, True)])
    footer(s, 8, total, org)

    s, y = page(prs, "心得：把「模式」当数据，而不是当代码", "08 心得与改进")
    tx(s, 0.9, y, 11.6, 3.9, [
        ("最有收获：12 个模式能共用一个引擎，是因为模式只决定「选什么、产出什么卡片」。", 14, INK, False),
        ("主要困难：模式一多，降级路径就不一致；后来把「缺数据/缺包/接口失败」收成一套提示。", 13, INK, False),
        ("若重做：先做 3 个模式跑通，再扩到 12 个——先扩后收，返工更少。", 13, INK, False),
        ("下一步：把功能清单做成可点 demo，答辩不用逐个找入口。", 13, INK, False),
    ], line=1.6, gap=12)
    footer(s, 9, total, org)

    closing(prs, org)
    prs.save(str(path))


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jia = OUT_DIR / "结题汇报-沈志文-引擎数据接口.pptx"
    yi = OUT_DIR / "结题汇报-敬奕钦-界面交互模式.pptx"
    build_jia(jia)
    build_yi(yi)
    for p in (jia, yi):
        print("saved:", p, p.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
