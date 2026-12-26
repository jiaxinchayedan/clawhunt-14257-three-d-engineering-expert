#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""两级齿轮减速箱装配体 · 验收判定脚本。

输出：每条断言一行 `PASS|FAIL  编号  判据名  实测值`，末尾一行汇总；
退出码：全部 PASS 为 0，有一条 FAIL 为 1，缺少 Playwright 为 2。

用法（在 task/ 目录下）：
    python 04-rubric/check.py

判定分两步：
1. 静态断言 T1–T7：合同点名的文件、R1–R10 与 rubric 的双向覆盖、判据分组、
   素材来源与授权、选题段与页面标题、零件表与 src/parts.js 的一致性、.blend 文件头。
2. 页面断言：用无头 Chromium（SwiftShader 软渲染）以 file:// 与本地服务各打开一次页面，
   真的操作页面（拖拽、滚轮、换姿态、拖两个滑块、点选、隐藏全部），再读读数栏与场景状态。
   期望值由本脚本从 02-inputs/零件表.json 独立算出，不读页面源码里的常量。

路径以脚本自身位置为基准；不读墙上时钟；不访问外网；本地服务端口自动挑空闲的。
"""
import json
import re
import socket
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = HERE.parent
REF = TASK / "03-reference"
INPUTS = TASK / "02-inputs"
BRIEF = TASK / "01-brief" / "需求原文.md"
RUBRIC = TASK / "04-rubric" / "rubric.md"
LICENSES = TASK / "05-licenses" / "来源与授权.md"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # 输出已被重定向到不支持 reconfigure 的对象时忽略
        pass

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 Playwright，无法执行页面断言。安装命令：")
    print("    pip install playwright")
    print("    playwright install chromium")
    print("装好后重新执行：python 04-rubric/check.py")
    sys.exit(2)

VIEWPORT = {"width": 1440, "height": 900}
CHROMIUM_ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]

# 合同写死的条目名（R1–R10）与文件清单
R_NAMES = [
    "零件表重建",
    "齿形与材质",
    "轨道控制",
    "点选与面板",
    "三姿态",
    "分解距离",
    "剖切面",
    "传动比与中心距",
    "包围盒与零件表一致",
    "启动办法",
]
EXPECT_FILES = [
    "01-brief/需求原文.md",
    "02-inputs/减速箱.blend",
    "02-inputs/零件表.json",
    "02-inputs/装配图.svg",
    "03-reference/README.md",
    "03-reference/index.html",
    "03-reference/src/gear-math.js",
    "03-reference/src/parts.js",
    "03-reference/src/scene.js",
    "03-reference/vendor/LICENSE-three.txt",
    "03-reference/vendor/three.min.js",
    "04-rubric/check.py",
    "04-rubric/rubric.md",
    "05-licenses/来源与授权.md",
    "tools/export_parts.py",
]
SCENE_TOKENS = ("三维工程复刻", "Visual Coding 参考设计复刻", "专家")
LICENSE_SENTENCE = (
    "本单样本许可：授权委托方用于 AI 模型训练与评测，允许改写加工；"
    "样本仅供委托方评测与训练，不转售，不向第三方再分发。"
)
VENDOR_LICENSE = "three.js 0.149.0 / MIT"
SAMPLE_LICENSE = "本单样本许可"
TOL_BOX = 0.5          # 包围盒逐轴容差 mm
TOL_CENTER = 0.005     # 中心距相对容差 0.5%
PICK_TARGET = "螺栓3"   # 点选断言点选的零件
ROOT_NAME = "减速箱"
# 零件表的几何体种类 -> 页面里应当出现的 three.js 几何体类型（比的是 mesh.geometry.type，不是拷来的字段）
GEOMETRY_TYPE = {
    "箱体壳": "BufferGeometry",
    "箱盖壳": "BufferGeometry",
    "圆柱": "CylinderGeometry",
    "齿轮": "ExtrudeGeometry",
    "端盖": "BufferGeometry",
    "螺栓": "BufferGeometry",
}

RESULTS = []


def record(cid, name, ok, measured):
    RESULTS.append((cid, name, bool(ok), measured))
    print(("PASS" if ok else "FAIL") + "  " + cid + "  " + name + "  " + str(measured), flush=True)


def num(value, digits=2):
    return ("%." + str(digits) + "f") % float(value)


def rel(path):
    return str(path.relative_to(TASK)).replace("\\", "/")


# ---------------------------------------------------------------- PNG 解码
def decode_png(data):
    """纯标准库解码 8 位 RGB / RGBA、非隔行 PNG，返回 (宽, 高, 通道数, 行列表)。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG")
    pos = 8
    idat = []
    width = height = color_type = None
    while pos < len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, depth, color_type, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if depth != 8 or color_type not in (2, 6) or interlace != 0:
                raise ValueError("不支持的 PNG 格式")
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
        pos += 12 + length
    raw = zlib.decompress(b"".join(idat))
    channels = 4 if color_type == 6 else 3
    stride = width * channels
    rows = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        ftype = raw[offset]
        line = bytearray(raw[offset + 1:offset + 1 + stride])
        offset += 1 + stride
        if ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        rows.append(line)
        prev = line
    return width, height, channels, rows


_PNG_CACHE = {}


def png_rows(data):
    key = id(data)
    if key not in _PNG_CACHE:
        _PNG_CACHE[key] = decode_png(data)
    return _PNG_CACHE[key]


def region_stats(data, rect, step=2):
    """画布区域按 step 像素间隔抽样：颜色数（5 位量化）与亮度方差。"""
    _w, _h, channels, rows = png_rows(data)
    x0, y0, x1, y1 = [int(round(v)) for v in rect]
    colors = set()
    total = 0
    sum_l = 0.0
    sum_l2 = 0.0
    for y in range(y0, y1, step):
        row = rows[y]
        for x in range(x0, x1, step):
            i = x * channels
            r, g, b = row[i], row[i + 1], row[i + 2]
            colors.add((r >> 3, g >> 3, b >> 3))
            lum = (r * 299 + g * 587 + b * 114) / 1000.0
            sum_l += lum
            sum_l2 += lum * lum
            total += 1
    mean = sum_l / total
    return len(colors), sum_l2 / total - mean * mean, total


def region_diff(data_a, data_b, rect, step=2, threshold=16):
    """两张截图在画布区域内的差异像素占比。"""
    _w, _h, channels, rows_a = png_rows(data_a)
    rows_b = png_rows(data_b)[3]
    x0, y0, x1, y1 = [int(round(v)) for v in rect]
    diff = 0
    total = 0
    for y in range(y0, y1, step):
        ra = rows_a[y]
        rb = rows_b[y]
        for x in range(x0, x1, step):
            i = x * channels
            if abs(ra[i] - rb[i]) > threshold or abs(ra[i + 1] - rb[i + 1]) > threshold or abs(ra[i + 2] - rb[i + 2]) > threshold:
                diff += 1
            total += 1
    return diff / total


# ------------------------------------------------------------ 页面小工具
READY_JS = "() => !!(window.__SCENE__ && (window.__SCENE__.ready === true || !!window.__SCENE__.error))"
STATE_JS = "() => window.__SCENE__.getState()"

READOUTS_JS = """() => {
  const out = {};
  document.querySelectorAll('[data-readout]').forEach((el) => {
    out[el.getAttribute('data-readout')] = el.textContent.trim();
  });
  return out;
}"""

SELECTION_JS = """() => {
  const out = {};
  document.querySelectorAll('#selected-body [data-field]').forEach((el) => {
    out[el.getAttribute('data-field')] = el.textContent.trim();
  });
  return out;
}"""

LAYOUT_JS = """() => {
  const doc = document.documentElement;
  const rect = (el) => {
    const b = el.getBoundingClientRect();
    return [b.left, b.top, b.right, b.bottom];
  };
  const panel = document.getElementById('panel');
  const hint = document.getElementById('empty-hint');
  const texts = [];
  panel.querySelectorAll('h1, h2, .sub, .ro-k, .ro-v, .part-item span, .sel-label, .sel-value, .sel-empty, .tip, button')
    .forEach((el) => {
      const b = el.getBoundingClientRect();
      texts.push({
        tag: el.tagName.toLowerCase(),
        cls: el.className || '',
        text: el.textContent.trim().slice(0, 20),
        left: b.left,
        right: b.right,
        top: b.top,
        bottom: b.bottom,
        scrollWidth: el.scrollWidth,
        clientWidth: el.clientWidth,
        display: getComputedStyle(el).display
      });
    });
  return {
    title: document.title,
    scrollWidth: doc.scrollWidth,
    clientWidth: doc.clientWidth,
    innerWidth: window.innerWidth,
    innerHeight: window.innerHeight,
    view: rect(document.getElementById('view')),
    canvas: rect(document.getElementById('view-canvas')),
    panel: rect(panel),
    hint: rect(hint),
    hintDisplay: getComputedStyle(hint).display,
    panelScrollWidth: panel.scrollWidth,
    panelClientWidth: panel.clientWidth,
    panelPaddingRight: parseFloat(getComputedStyle(panel).paddingRight),
    texts: texts,
    partItems: document.querySelectorAll('#part-list input[data-part]').length,
    sliderValues: {
      explode: document.getElementById('explode').value,
      section: document.getElementById('section').value
    },
    explodeBox: rect(document.getElementById('explode')),
    sectionBox: rect(document.getElementById('section'))
  };
}"""


def wait_frames(page, count=2):
    page.evaluate(
        "() => new Promise((resolve) => { let i = 0;"
        " const step = () => { i += 1; if (i >= %d) { resolve(); } else { requestAnimationFrame(step); } };"
        " requestAnimationFrame(step); })" % count
    )


def drag(page, x0, y0, x1, y1, steps=6):
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x1, y1, steps=steps)
    page.mouse.up()


def drag_slider(page, box, value_from, value_to, vmin, vmax, thumb=16.0):
    left, top, right, bottom = box
    width = right - left
    y = (top + bottom) / 2.0

    def x_of(value):
        return left + thumb / 2.0 + (value - vmin) / (vmax - vmin) * (width - thumb)

    page.mouse.move(x_of(value_from), y)
    page.mouse.down()
    page.mouse.move(x_of(value_to), y, steps=8)
    page.mouse.up()


def boxes_overlap(a, b, tol=0.5):
    return not (a[2] <= b[0] + tol or b[2] <= a[0] + tol or a[3] <= b[1] + tol or b[3] <= a[1] + tol)


def box_in_viewport(box, width, height, tol=0.5):
    return box[0] >= -tol and box[1] >= -tol and box[2] <= width + tol and box[3] <= height + tol


def rect_contains(outer, inner, tol=0.5):
    return (
        inner["minX"] >= outer[0] - tol
        and inner["minY"] >= outer[1] - tol
        and inner["maxX"] <= outer[2] + tol
        and inner["maxY"] <= outer[3] + tol
    )


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def fetch_bytes(port, path, timeout=5.0):
    """用裸 socket 取一个本地 URL 的响应体（不经过代理，不访问外网）。"""
    request = ("GET %s HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n" % path).encode("ascii")
    chunks = []
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request)
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
    _head, _sep, body = b"".join(chunks).partition(b"\r\n\r\n")
    return body


def start_server(ref_dir, preferred=4173):
    """起本地服务，并确认这个端口上服务的是本目录。

    端口先试 4173，被占用就取空闲端口；起好后把页面会加载的四个文件（index.html 与 src 下三个 JS）
    逐个取回，与本地文件逐字节比对，不一致（端口被别的进程抢到）就换端口重来。
    提示只写 stderr，stdout 不变。
    """
    probe_paths = ["index.html", "src/parts.js", "src/gear-math.js", "src/scene.js"]
    local_files = [(ref_dir / rel).read_bytes() for rel in probe_paths]
    tried = set()
    for attempt in range(12):
        if attempt == 0 and not listening(preferred):
            port = preferred
        else:
            port = free_port()
            if attempt == 0:
                print("提示：端口 %d 已被占用，改用空闲端口 %d" % (preferred, port), file=sys.stderr)
        if port in tried:
            continue
        tried.add(port)
        proc = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(port), "--directory", str(ref_dir)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        ready = False
        for _ in range(150):
            if proc.poll() is not None:
                break
            if listening(port):
                ready = True
                break
            time.sleep(0.2)
        if ready:
            matches = True
            for rel, local in zip(probe_paths, local_files):
                try:
                    served = fetch_bytes(port, "/" + rel)
                except OSError:
                    served = b""
                if served != local:
                    matches = False
                    break
            if matches:
                return proc, port
            print("提示：端口 %d 上不是本目录的服务，换端口重试" % port, file=sys.stderr)
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    raise RuntimeError("http.server 端口未就绪")


# ------------------------------------------------------------- 操作序列
def run_mode(browser, url, allowed_prefixes):
    context = browser.new_context(viewport=VIEWPORT, device_scale_factor=1)
    page = context.new_page()
    logs = {"errors": [], "pageerrors": [], "requests": [], "failed": []}
    page.on("console", lambda message: logs["errors"].append(message.text) if message.type == "error" else None)
    page.on("pageerror", lambda exc: logs["pageerrors"].append(str(exc)))
    page.on("request", lambda request: logs["requests"].append(request.url))
    page.on("requestfailed", lambda request: logs["failed"].append(request.url))

    out = {"logs": logs, "ready": False, "error": None}
    try:
        page.goto(url, wait_until="load", timeout=60000)
        page.wait_for_function(READY_JS, timeout=60000)
        out["ready"] = page.evaluate("() => !!(window.__SCENE__ && window.__SCENE__.ready === true)")
        out["error"] = page.evaluate("() => (window.__SCENE__ && window.__SCENE__.error) || null")
        if not out["ready"]:
            return out
        wait_frames(page, 3)

        # 装配态：布局、读数、截图
        out["layout"] = page.evaluate(LAYOUT_JS)
        out["state0"] = page.evaluate(STATE_JS)
        out["readouts0"] = page.evaluate(READOUTS_JS)
        out["shot_assembled"] = page.screenshot()

        box = out["layout"]["canvas"]
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0

        # 轨道控制：拖拽旋转、滚轮缩放、限位
        drag(page, cx, cy, cx + 120, cy)
        wait_frames(page, 2)
        out["state_drag"] = page.evaluate(STATE_JS)
        page.mouse.move(cx, cy)
        page.mouse.wheel(0, 240)
        wait_frames(page, 2)
        out["state_wheel"] = page.evaluate(STATE_JS)
        for _ in range(10):
            drag(page, cx, cy, cx, cy - 220)
        wait_frames(page, 2)
        out["state_polar_max"] = page.evaluate(STATE_JS)
        for _ in range(20):
            drag(page, cx, cy, cx, cy + 220)
        wait_frames(page, 2)
        out["state_polar_min"] = page.evaluate(STATE_JS)
        page.mouse.move(cx, cy)
        for _ in range(20):
            page.mouse.wheel(0, 1000)
        wait_frames(page, 2)
        out["state_dist_max"] = page.evaluate(STATE_JS)
        for _ in range(20):
            page.mouse.wheel(0, -1000)
        wait_frames(page, 2)
        out["state_dist_min"] = page.evaluate(STATE_JS)

        # 分解姿态 + 拖分解距离滑块
        page.click("button[data-pose='分解']")
        wait_frames(page, 3)
        out["state_explode"] = page.evaluate(STATE_JS)
        out["readouts_explode"] = page.evaluate(READOUTS_JS)
        out["shot_explode"] = page.screenshot()
        drag_slider(page, out["layout"]["explodeBox"], 120, 40, 0, 150)
        wait_frames(page, 3)
        out["state_explode_drag"] = page.evaluate(STATE_JS)
        out["readouts_explode_drag"] = page.evaluate(READOUTS_JS)
        out["slider_explode"] = page.evaluate("() => document.getElementById('explode').value")

        # 剖视姿态 + 拖剖切面滑块
        page.click("button[data-pose='剖视']")
        wait_frames(page, 3)
        out["state_section"] = page.evaluate(STATE_JS)
        out["readouts_section"] = page.evaluate(READOUTS_JS)
        out["shot_section"] = page.screenshot()
        drag_slider(page, out["layout"]["sectionBox"], 0.5, 0.8, 0, 1)
        wait_frames(page, 3)
        out["state_section_drag"] = page.evaluate(STATE_JS)
        out["readouts_section_drag"] = page.evaluate(READOUTS_JS)
        out["slider_section"] = page.evaluate("() => document.getElementById('section').value")

        # 回到装配
        page.click("button[data-pose='装配']")
        wait_frames(page, 3)
        out["state_back"] = page.evaluate(STATE_JS)
        out["readouts_back"] = page.evaluate(READOUTS_JS)

        # 点选零件，再点空白取消
        point = page.evaluate("name => window.__SCENE__.screenPointOf(name)", PICK_TARGET)
        out["pick_point"] = point
        if point:
            page.mouse.click(point["x"], point["y"])
            wait_frames(page, 2)
        out["state_selected"] = page.evaluate(STATE_JS)
        out["selection"] = page.evaluate(SELECTION_JS)
        out["layout_selected"] = page.evaluate(LAYOUT_JS)
        out["shot_selected"] = page.screenshot()
        page.mouse.click(box[0] + 20, box[1] + 20)
        wait_frames(page, 2)
        out["state_deselected"] = page.evaluate(STATE_JS)
        out["selection_after"] = page.evaluate(SELECTION_JS)

        # 逐个隐藏、全部隐藏（空场景提示）、全部显示
        page.click("#part-list input[data-part='螺栓4']")
        wait_frames(page, 2)
        out["state_hide_one"] = page.evaluate(STATE_JS)
        out["readouts_hide_one"] = page.evaluate(READOUTS_JS)
        page.click("#part-list input[data-part='螺栓4']")
        wait_frames(page, 2)
        out["state_show_one"] = page.evaluate(STATE_JS)
        page.click("#hide-all")
        wait_frames(page, 3)
        out["state_hidden"] = page.evaluate(STATE_JS)
        out["readouts_hidden"] = page.evaluate(READOUTS_JS)
        out["layout_hidden"] = page.evaluate(LAYOUT_JS)
        out["shot_hidden"] = page.screenshot()
        page.click("#show-all")
        wait_frames(page, 3)
        out["state_shown"] = page.evaluate(STATE_JS)
        out["readouts_shown"] = page.evaluate(READOUTS_JS)

        out["external"] = [
            url_item
            for url_item in logs["requests"]
            if not url_item.startswith(allowed_prefixes) and not url_item.startswith(("data:", "blob:"))
        ]
    except Exception as exc:  # 超时或页面异常：记下原因，本启动方式的判据按未就绪处理，脚本继续
        out["ready"] = False
        out["error"] = "%s：%s" % (type(exc).__name__, (str(exc).splitlines() or [""])[0][:120])
    finally:
        context.close()
    return out


# ------------------------------------------------------------- 页面判据
def evaluate_mode(prefix, data, table, static_title):
    by_name = {part["零件名"]: part for part in table["parts"]}
    parts = table["parts"]
    module = table["模数"]
    xmin = min(p["位姿"]["位置"][0] - p["尺寸"]["包围盒"][0] / 2.0 for p in parts)
    xmax = max(p["位姿"]["位置"][0] + p["尺寸"]["包围盒"][0] / 2.0 for p in parts)
    parked_x = xmax + 30.0

    if not data.get("ready"):
        reason = "页面未就绪（%s）" % (data.get("error") or "WebGL 或脚本未启动")
        for cid, name in MODE_CRITERIA:
            record("%s %s" % (prefix, cid), name, False, reason)
        return

    layout = data["layout"]
    s0 = data["state0"]
    r0 = data["readouts0"]
    canvas = layout["canvas"]
    panel = layout["panel"]

    # ---- V1 布局 ----
    overflow = layout["scrollWidth"] - layout["clientWidth"]
    v1_ok = (
        overflow <= 0
        and not boxes_overlap(canvas, panel)
        and box_in_viewport(canvas, layout["innerWidth"], layout["innerHeight"])
        and box_in_viewport(panel, layout["innerWidth"], layout["innerHeight"])
        and layout["view"][2] <= panel[0] + 0.5
    )
    record(
        "%s V1" % prefix,
        "1440×900 下无横向滚动条，侧栏与画布包围盒不相交且都在视口内",
        v1_ok,
        "横向溢出 %dpx；画布 [%s]；侧栏 [%s]；两者间距 %spx；视口 %dx%d"
        % (
            overflow,
            ",".join(num(v, 0) for v in canvas),
            ",".join(num(v, 0) for v in panel),
            num(panel[0] - canvas[2], 1),
            layout["innerWidth"],
            layout["innerHeight"],
        ),
    )

    # ---- V2 画布真的渲染出模型 ----
    colors_a, var_a, samples = region_stats(data["shot_assembled"], canvas)
    colors_h, var_h, _ = region_stats(data["shot_hidden"], canvas)
    v2_ok = (
        colors_a >= 60
        and var_a >= 100.0
        and colors_h <= colors_a * 0.6
        and var_h <= var_a * 0.6
    )
    record(
        "%s V2" % prefix,
        "画布渲染出模型：装配态颜色数与亮度方差达标，全隐藏态明显更低",
        v2_ok,
        "抽样 %d 像素；装配 颜色数 %d、方差 %s；全隐藏 颜色数 %d、方差 %s"
        % (samples, colors_a, num(var_a, 1), colors_h, num(var_h, 1)),
    )

    # ---- V3 三姿态下零件投影都落在画布内 ----
    states = [
        ("装配", s0),
        ("分解", data["state_explode"]),
        ("分解拖动", data["state_explode_drag"]),
        ("剖视", data["state_section"]),
        ("剖视拖动", data["state_section_drag"]),
    ]
    v3_ok = True
    bits = []
    for label, state in states:
        sb = state["screenBounds"]
        if not sb:
            v3_ok = False
            bits.append("%s=无可见零件" % label)
            continue
        inside = rect_contains(canvas, sb)
        area = max(0.0, sb["maxX"] - sb["minX"]) * max(0.0, sb["maxY"] - sb["minY"])
        ratio = area / ((canvas[2] - canvas[0]) * (canvas[3] - canvas[1]))
        v3_ok = v3_ok and inside and ratio >= 0.1
        bits.append("%s %s 占画布 %s%%" % (label, "在画布内" if inside else "出画布", num(ratio * 100, 1)))
    record(
        "%s V3" % prefix,
        "装配、分解、剖视三姿态下零件投影都落在画布内",
        v3_ok,
        "；".join(bits),
    )

    # ---- V4 侧栏文字不溢出 ----
    def overflow_texts(lay):
        inner_right = lay["panel"][2] - lay["panelPaddingRight"]
        bad = []
        for item in lay["texts"]:
            if item["display"] == "none":
                continue
            if item["scrollWidth"] > item["clientWidth"] + 1:
                bad.append("截断:" + item["text"])
            elif item["right"] > inner_right + 0.5 or item["left"] < lay["panel"][0] - 0.5:
                bad.append("越界:" + item["text"])
        return bad

    bad_texts = overflow_texts(layout) + overflow_texts(data["layout_selected"])
    v4_ok = (
        not bad_texts
        and layout["panelScrollWidth"] <= layout["panelClientWidth"] + 1
        and data["layout_selected"]["panelScrollWidth"] <= data["layout_selected"]["panelClientWidth"] + 1
    )
    record(
        "%s V4" % prefix,
        "侧栏读数、零件列表与选中零件文字不溢出、不被截断",
        v4_ok,
        "文字块 %d 个（选中后 %d 个）；溢出/截断 %d 个%s；侧栏横向 %d/%d"
        % (
            len(layout["texts"]),
            len(data["layout_selected"]["texts"]),
            len(bad_texts),
            ("（" + "、".join(bad_texts[:3]) + "）") if bad_texts else "",
            layout["panelScrollWidth"],
            layout["panelClientWidth"],
        ),
    )

    # ---- F1 零件表驱动重建 ----
    info = s0["partInfo"]
    matched = 0
    type_ok = 0
    type_counts = {}
    for item in info:
        part = by_name.get(item["name"])
        if part is None:
            continue
        if item["parentName"] == (part["父级"] or ROOT_NAME):
            matched += 1
        if item["geometryType"] == GEOMETRY_TYPE.get(part["几何体"]):
            type_ok += 1
        type_counts[item["geometryType"]] = type_counts.get(item["geometryType"], 0) + 1
    f1_ok = (
        len(info) == len(parts) == s0["meshes"] == 15
        and matched == len(parts)
        and type_ok == len(parts)
        and layout["partItems"] == len(parts)
    )
    record(
        "%s F1" % prefix,
        "零件表驱动重建：网格数、名称、父级、几何体类型与零件表逐一对应",
        f1_ok,
        "零件表 %d 个、场景网格 %d 个、零件列表 %d 项；名称/父级一致 %d/%d；几何体类型与零件表几何体对应 %d/%d（%s）"
        % (
            len(parts),
            s0["meshes"],
            layout["partItems"],
            matched,
            len(parts),
            type_ok,
            len(parts),
            " ".join("%s×%d" % (k, v) for k, v in sorted(type_counts.items())),
        ),
    )

    # ---- F2 齿形与材质 ----
    gear_names = [part["零件名"] for part in parts if part["几何体"] == "齿轮"]
    gears = [item for item in info if item["name"] in gear_names]
    teeth_shown = [item["teethFromGeometry"] for item in gears]
    teeth_table = [by_name[item["name"]]["齿数"] for item in gears]
    color_ok = sum(
        1 for item in info if item["color"].lower() == by_name[item["name"]]["材质色"].lstrip("#").lower()
    )
    f2_ok = (
        len(gears) == 4
        and all(item["geometryType"] == "ExtrudeGeometry" for item in gears)
        and teeth_shown == teeth_table
        and color_ok == len(parts)
        and s0["materialTypes"] == {"MeshStandardMaterial": len(parts)}
    )
    record(
        "%s F2" % prefix,
        "四个齿轮用 ExtrudeGeometry 按齿数出齿形，材质色与零件表一致",
        f2_ok,
        "齿轮 %d/4 为 ExtrudeGeometry；几何体量得齿数 %s（零件表 %s）；材质色一致 %d/%d；材质类型 %s"
        % (
            sum(1 for item in gears if item["geometryType"] == "ExtrudeGeometry"),
            "/".join(str(v) for v in teeth_shown),
            "/".join(str(v) for v in teeth_table),
            color_ok,
            len(parts),
            " ".join("%s×%d" % (k, v) for k, v in sorted(s0["materialTypes"].items())),
        ),
    )

    # ---- F3 轨道控制 ----
    limits = s0["camera"]["limits"]
    d_az = data["state_drag"]["camera"]["azimuth"] - s0["camera"]["azimuth"]
    d_dist = data["state_wheel"]["camera"]["distance"] - s0["camera"]["distance"]
    f3_ok = (
        abs(d_az) > 0.05
        and abs(d_dist) > 0.05
        and abs(data["state_polar_max"]["camera"]["polar"] - limits["maxPolar"]) < 1e-9
        and abs(data["state_polar_min"]["camera"]["polar"] - limits["minPolar"]) < 1e-9
        and abs(data["state_dist_max"]["camera"]["distance"] - limits["maxDistance"]) < 1e-9
        and abs(data["state_dist_min"]["camera"]["distance"] - limits["minDistance"]) < 1e-9
    )
    record(
        "%s F3" % prefix,
        "自写轨道控制：拖拽改方位角、滚轮改距离、极角与距离夹在限位",
        f3_ok,
        "拖拽 Δ方位角 %s；滚轮 Δ距离 %s；极角夹紧 %s/%s（限位 %s–%s）；距离夹紧 %s/%s（限位 %s–%s）"
        % (
            num(d_az, 4),
            num(d_dist, 2),
            num(data["state_polar_max"]["camera"]["polar"], 2),
            num(data["state_polar_min"]["camera"]["polar"], 2),
            num(limits["minPolar"], 2),
            num(limits["maxPolar"], 2),
            num(data["state_dist_max"]["camera"]["distance"], 1),
            num(data["state_dist_min"]["camera"]["distance"], 1),
            num(limits["minDistance"], 0),
            num(limits["maxDistance"], 0),
        ),
    )

    # ---- F4 点选高亮与面板 ----
    selected = data["state_selected"]["selected"]
    selection = data["selection"]
    bbox_numbers = [float(v) for v in re.findall(r"[-+]?\d+\.?\d*", selection.get("bbox", ""))]
    expect_bbox = by_name[PICK_TARGET]["尺寸"]["包围盒"]
    selected_item = next((item for item in data["state_selected"]["partInfo"] if item["name"] == PICK_TARGET), None)
    point = data["pick_point"]
    f4_ok = (
        point is not None
        and point.get("hit") is True
        and selected == PICK_TARGET
        and selection.get("name") == PICK_TARGET
        and selection.get("parent") == by_name[PICK_TARGET]["父级"]
        and bbox_numbers[:3] == [float(v) for v in expect_bbox]
        and selected_item is not None
        and selected_item["emissive"] != "000000"
        and data["state_deselected"]["selected"] is None
        and data["selection_after"].get("empty") is not None
    )
    record(
        "%s F4" % prefix,
        "点选零件高亮并在侧栏给出尺寸，点空白取消",
        f4_ok,
        "点选 %s（命中点 %s）；侧栏 零件名=%s、父级=%s、尺寸前三个数=%s（零件表 %s）；高亮自发光 #%s；点空白后 selected=%s"
        % (
            PICK_TARGET,
            "有效" if point and point.get("hit") else "无效",
            selection.get("name", "-"),
            selection.get("parent", "-"),
            "/".join(num(v, 1) for v in bbox_numbers[:3]),
            "/".join(num(v, 1) for v in expect_bbox),
            selected_item["emissive"] if selected_item else "-",
            data["state_deselected"]["selected"],
        ),
    )

    # ---- F5 隐藏全部与空场景提示 ----
    f5_ok = (
        data["state_hide_one"]["visibleCount"] == 14
        and data["readouts_hide_one"]["visible"].startswith("14")
        and data["state_hidden"]["visibleCount"] == 0
        and data["state_hidden"]["emptyHintVisible"] is True
        and data["layout_hidden"]["hintDisplay"] != "none"
        and data["state_hidden"]["bounds"] is None
        and data["readouts_hidden"]["visible"].startswith("0")
        and data["state_shown"]["visibleCount"] == 15
        and data["state_shown"]["emptyHintVisible"] is False
    )
    record(
        "%s F5" % prefix,
        "逐个隐藏、全部隐藏出空场景提示、全部显示恢复",
        f5_ok,
        "隐藏 1 个→可见 %d（读数 %s）；全部隐藏→可见 %d、提示 %s、包围盒 %s；全部显示→可见 %d、提示 %s"
        % (
            data["state_hide_one"]["visibleCount"],
            data["readouts_hide_one"]["visible"],
            data["state_hidden"]["visibleCount"],
            "显示" if data["layout_hidden"]["hintDisplay"] != "none" else "未显示",
            "空" if data["state_hidden"]["bounds"] is None else "非空",
            data["state_shown"]["visibleCount"],
            "隐藏" if data["state_shown"]["emptyHintVisible"] is False else "仍显示",
        ),
    )

    # ---- F6 三姿态换档 ----
    s_e = data["state_explode"]
    s_s = data["state_section"]
    s_b = data["state_back"]
    poses = [s0["pose"], s_e["pose"], s_s["pose"], s_b["pose"]]
    pose_readouts = [r0["pose"], data["readouts_explode"]["pose"], data["readouts_section"]["pose"], data["readouts_back"]["pose"]]
    max_offset_back = max(
        abs(v) for item in s_b["partInfo"] for v in item["offset"]
    )
    f6_ok = (
        poses == ["装配", "分解", "剖视", "装配"]
        and pose_readouts == ["装配", "分解", "剖视", "装配"]
        and s_e["explodeMm"] == 120
        and abs(s_e["sectionX"] - parked_x) < 1e-6
        and s_s["explodeMm"] == 0
        and abs(s_s["sectionS"] - 0.5) < 1e-9
        and s_b["explodeMm"] == 0
        and s_b["sectionS"] == 0
        and max_offset_back < 1e-6
        and s_b["leaderCount"] == 0
        and abs(s_e["camera"]["distance"] - s0["camera"]["distance"]) > 1.0
    )
    record(
        "%s F6" % prefix,
        "姿态按键在装配、分解、剖视间换档，读数与取景随之改变",
        f6_ok,
        "按键后姿态 %s（读数 %s）；分解 %d mm、剖切 %.2f；回装配后偏移 %s、标注线 %d 条；相机距离 %s→%s→%s→%s"
        % (
            "/".join(poses),
            "/".join(pose_readouts),
            s_e["explodeMm"],
            s_s["sectionS"],
            num(max_offset_back, 3),
            s_b["leaderCount"],
            num(s0["camera"]["distance"], 0),
            num(s_e["camera"]["distance"], 0),
            num(s_s["camera"]["distance"], 0),
            num(s_b["camera"]["distance"], 0),
        ),
    )

    # ---- F7 分解距离滑块 ----
    before = data["state_explode"]
    after = data["state_explode_drag"]
    d_after = after["explodeMm"]
    offset_err = 0.0
    for item in after["partInfo"]:
        vector = by_name[item["name"]]["分解向量"]
        for k in range(3):
            offset_err = max(offset_err, abs(item["offset"][k] - vector[k] * d_after))
    expect_leader = max(
        (by_name[item["name"]]["分解向量"][0] ** 2
         + by_name[item["name"]]["分解向量"][1] ** 2
         + by_name[item["name"]]["分解向量"][2] ** 2) ** 0.5 * d_after
        for item in after["partInfo"]
        if item["visible"]
    )
    shown_leader = float(re.findall(r"[-+]?\d+\.?\d*", data["readouts_explode_drag"]["leader"])[0])
    f7_ok = (
        d_after != before["explodeMm"]
        and abs(d_after - float(data["slider_explode"])) < 1e-9
        and offset_err <= TOL_BOX
        and after["leaderMax"] > 0
        and abs(after["leaderMax"] - expect_leader) <= TOL_BOX
        and abs(shown_leader - after["leaderMax"]) <= 0.05
        and abs(after["leaderMax"] - before["leaderMax"]) > 1.0
        and data["readouts_explode_drag"]["explode"] != data["readouts_explode"]["explode"]
        and data["readouts_explode_drag"]["leader"] != data["readouts_explode"]["leader"]
    )
    record(
        "%s F7" % prefix,
        "分解距离滑块同时改零件偏移、标注线长度与读数",
        f7_ok,
        "分解距离 %s→%s（读数 %s→%s）；零件偏移与「分解向量×距离」最大偏差 %s mm；标注线最长 %s→%s mm（读数 %s，期望 %s）"
        % (
            num(before["explodeMm"], 0),
            num(d_after, 0),
            data["readouts_explode"]["explode"],
            data["readouts_explode_drag"]["explode"],
            num(offset_err, 3),
            num(before["leaderMax"], 1),
            num(after["leaderMax"], 1),
            data["readouts_explode_drag"]["leader"],
            num(expect_leader, 1),
        ),
    )

    # ---- F8 剖切面滑块 ----
    sec_before = data["state_section"]
    sec_after = data["state_section_drag"]
    x_after = sec_after["sectionX"]
    expect_cut = sum(
        1
        for part in parts
        if part["位姿"]["位置"][0] - part["尺寸"]["包围盒"][0] / 2.0 < x_after < part["位姿"]["位置"][0] + part["尺寸"]["包围盒"][0] / 2.0
    )
    diff_ratio = region_diff(data["shot_assembled"], data["shot_section"], canvas)
    f8_ok = (
        abs(x_after - sec_before["sectionX"]) > 1.0
        and sec_after["cutCount"] != sec_before["cutCount"]
        and sec_after["cutCount"] == expect_cut
        and data["readouts_section_drag"]["cut"] != data["readouts_section"]["cut"]
        and data["readouts_section_drag"]["sectionX"] != data["readouts_section"]["sectionX"]
        and diff_ratio > 0.01
    )
    record(
        "%s F8" % prefix,
        "剖切面滑块用 clippingPlanes 同时改被剖零件数与读数，画面真的被剖开",
        f8_ok,
        "剖切面 x %s→%s mm；被剖零件数 %d→%d（读数 %s→%s，零件表期望 %d）；剖视与装配画布差异像素 %s%%"
        % (
            num(sec_before["sectionX"], 1),
            num(x_after, 1),
            sec_before["cutCount"],
            sec_after["cutCount"],
            data["readouts_section"]["cut"],
            data["readouts_section_drag"]["cut"],
            expect_cut,
            num(diff_ratio * 100, 1),
        ),
    )

    # ---- Q1 传动比 ----
    z = [by_name["齿轮%d" % i]["齿数"] for i in (1, 2, 3, 4)]
    expect_ratio = (z[1] / z[0]) * (z[3] / z[2])
    shown_ratio = float(re.findall(r"[-+]?\d+\.?\d*", r0["ratio"])[0])
    q1_ok = abs(shown_ratio - expect_ratio) <= 0.0005
    record(
        "%s Q1" % prefix,
        "读数栏传动比 = (z2/z1)×(z4/z3)",
        q1_ok,
        "读数 %s；齿数 %s；(z2/z1)×(z4/z3) = %s；偏差 %s"
        % (
            r0["ratio"],
            "/".join(str(v) for v in z),
            num(expect_ratio, 4),
            num(abs(shown_ratio - expect_ratio), 4),
        ),
    )

    # ---- Q2 中心距 ----
    a1 = module * (z[0] + z[1]) / 2.0
    a2 = module * (z[2] + z[3]) / 2.0
    x1 = by_name["输入轴"]["位姿"]["位置"][0]
    x2 = by_name["中间轴"]["位姿"]["位置"][0]
    x3 = by_name["输出轴"]["位姿"]["位置"][0]
    shown_a1 = float(re.findall(r"[-+]?\d+\.?\d*", r0["a1"])[0])
    shown_a2 = float(re.findall(r"[-+]?\d+\.?\d*", r0["a2"])[0])
    dev1 = abs(shown_a1 - (x2 - x1)) / (x2 - x1)
    dev2 = abs(shown_a2 - (x3 - x2)) / (x3 - x2)
    q2_ok = (
        abs(shown_a1 - a1) <= TOL_CENTER * a1
        and abs(shown_a2 - a2) <= TOL_CENTER * a2
        and dev1 <= TOL_CENTER
        and dev2 <= TOL_CENTER
    )
    record(
        "%s Q2" % prefix,
        "一级、二级中心距 = m(z1+z2)/2、m(z3+z4)/2，与零件表两轴 x 间距相差不超过 0.5%",
        q2_ok,
        "一级读数 %s（m(z1+z2)/2 = %s，轴 x 间距 %s，偏差 %s%%）；二级读数 %s（m(z3+z4)/2 = %s，轴 x 间距 %s，偏差 %s%%）"
        % (
            r0["a1"],
            num(a1, 2),
            num(x2 - x1, 1),
            num(dev1 * 100, 3),
            r0["a2"],
            num(a2, 2),
            num(x3 - x2, 1),
            num(dev2 * 100, 3),
        ),
    )

    # ---- Q3 包围盒 ----
    max_dev = 0.0
    for item in s0["partInfo"]:
        part = by_name[item["name"]]
        pos = part["位姿"]["位置"]
        size = part["尺寸"]["包围盒"]
        for k in range(3):
            max_dev = max(max_dev, abs(item["box"][k] - (pos[k] - size[k] / 2.0)))
            max_dev = max(max_dev, abs(item["box"][k + 3] - (pos[k] + size[k] / 2.0)))
    d_e = s_e["explodeMm"]
    exp_min = [min(p["位姿"]["位置"][k] - p["尺寸"]["包围盒"][k] / 2.0 + p["分解向量"][k] * d_e for p in parts) for k in range(3)]
    exp_max = [max(p["位姿"]["位置"][k] + p["尺寸"]["包围盒"][k] / 2.0 + p["分解向量"][k] * d_e for p in parts) for k in range(3)]
    dev_explode = 0.0
    if s_e["bounds"]:
        for k in range(3):
            dev_explode = max(dev_explode, abs(s_e["bounds"][k] - exp_min[k]), abs(s_e["bounds"][k + 3] - exp_max[k]))
    else:
        dev_explode = 999.0
    q3_ok = max_dev <= TOL_BOX and dev_explode <= TOL_BOX
    record(
        "%s Q3" % prefix,
        "装配态每个零件包围盒与零件表一致，分解态整体包围盒按分解向量外扩",
        q3_ok,
        "装配态 %d 个零件逐轴最大偏差 %s mm；分解态（%s mm）整体包围盒最大偏差 %s mm（容差 %s mm）"
        % (len(s0["partInfo"]), num(max_dev, 3), num(d_e, 0), num(dev_explode, 3), num(TOL_BOX, 1)),
    )

    # ---- Q4 剖切面 0.5 ----
    s_value = s_s["sectionS"]
    x_value = s_s["sectionX"]
    expect_x = xmax + 30.0 - s_value * (xmax - xmin + 40.0)
    cut_parts = [
        p["零件名"]
        for p in parts
        if p["位姿"]["位置"][0] - p["尺寸"]["包围盒"][0] / 2.0 < x_value < p["位姿"]["位置"][0] + p["尺寸"]["包围盒"][0] / 2.0
    ]
    q4_ok = (
        abs(s_value - 0.5) < 1e-9
        and abs(x_value - expect_x) <= 0.05
        and s_s["cutCount"] == len(cut_parts)
        and data["readouts_section"]["cut"] == "%d / %d" % (len(cut_parts), len(parts))
    )
    record(
        "%s Q4" % prefix,
        "剖切面在 0.5 时被剖零件数等于零件表里 x 跨过该平面的零件数",
        q4_ok,
        "滑块 %.2f；剖切面 x = %s mm（映射期望 %s）；读数 %s；零件表里跨过该平面的零件 %d 个：%s"
        % (
            s_value,
            num(x_value, 1),
            num(expect_x, 1),
            data["readouts_section"]["cut"],
            len(cut_parts),
            "、".join(cut_parts),
        ),
    )

    # ---- Q5 两种启动方式 ----
    logs = data["logs"]
    webgl = s0["webgl"]
    q5_ok = (
        data["ready"]
        and not logs["errors"]
        and not logs["pageerrors"]
        and not data.get("external")
        and not logs["failed"]
        and bool(webgl["version"])
        and not webgl["contextLost"]
        and layout["title"] == static_title
    )
    record(
        "%s Q5" % prefix,
        "启动后页面就绪，控制台 error 0、外部请求 0，WebGL 上下文可用",
        q5_ok,
        "就绪=1 console_error=%d pageerror=%d 外部请求=%d 失败请求=%d 请求数=%d WebGL=%s；标题与静态一致=%d"
        % (
            len(logs["errors"]),
            len(logs["pageerrors"]),
            len(data.get("external", [])),
            len(logs["failed"]),
            len(logs["requests"]),
            "WebGL2" if webgl["isWebGL2"] else "WebGL1",
            1 if layout["title"] == static_title else 0,
        ),
    )


MODE_CRITERIA = [
    ("V1", "1440×900 下无横向滚动条，侧栏与画布包围盒不相交且都在视口内"),
    ("V2", "画布渲染出模型：装配态颜色数与亮度方差达标，全隐藏态明显更低"),
    ("V3", "装配、分解、剖视三姿态下零件投影都落在画布内"),
    ("V4", "侧栏读数、零件列表与选中零件文字不溢出、不被截断"),
    ("F1", "零件表驱动重建：网格数、名称、父级、几何体类型与零件表逐一对应"),
    ("F2", "四个齿轮用 ExtrudeGeometry 按齿数出齿形，材质色与零件表一致"),
    ("F3", "自写轨道控制：拖拽改方位角、滚轮改距离、极角与距离夹在限位"),
    ("F4", "点选零件高亮并在侧栏给出尺寸，点空白取消"),
    ("F5", "逐个隐藏、全部隐藏出空场景提示、全部显示恢复"),
    ("F6", "姿态按键在装配、分解、剖视间换档，读数与取景随之改变"),
    ("F7", "分解距离滑块同时改零件偏移、标注线长度与读数"),
    ("F8", "剖切面滑块用 clippingPlanes 同时改被剖零件数与读数，画面真的被剖开"),
    ("Q1", "读数栏传动比 = (z2/z1)×(z4/z3)"),
    ("Q2", "一级、二级中心距 = m(z1+z2)/2、m(z3+z4)/2，与零件表两轴 x 间距相差不超过 0.5%"),
    ("Q3", "装配态每个零件包围盒与零件表一致，分解态整体包围盒按分解向量外扩"),
    ("Q4", "剖切面在 0.5 时被剖零件数等于零件表里 x 跨过该平面的零件数"),
    ("Q5", "启动后页面就绪，控制台 error 0、外部请求 0，WebGL 上下文可用"),
]


# ------------------------------------------------------------- 静态断言
def parse_rubric_rows(text):
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and re.match(r"^[VFQ]\d+$", cells[0]):
            rows.append(cells)
    return rows


def parse_license_rows(text):
    rows = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0] not in ("路径", "---"):
            rows[cells[0].replace("\\", "/")] = cells
    return rows


def static_checks():
    brief_text = BRIEF.read_text(encoding="utf-8")
    rubric_text = RUBRIC.read_text(encoding="utf-8")
    license_text = LICENSES.read_text(encoding="utf-8")
    table = json.loads((INPUTS / "零件表.json").read_text(encoding="utf-8"))
    parts = table["parts"]
    by_name = {part["零件名"]: part for part in parts}

    # ---- T1 合同点名的目录与文件齐全 ----
    actual = sorted(rel(path) for path in TASK.rglob("*") if path.is_file())
    expected = sorted(EXPECT_FILES)
    missing = [name for name in expected if name not in actual]
    extra = [name for name in actual if name not in expected]
    dirs = ["01-brief", "02-inputs", "03-reference", "04-rubric", "05-licenses", "tools"]
    dirs_ok = all((TASK / name).is_dir() for name in dirs)
    t1_ok = not missing and not extra and dirs_ok
    record(
        "T1",
        "合同点名的目录与文件齐全，task/ 下没有多余文件",
        t1_ok,
        "文件 %d/%d 与合同清单一致；六个目录齐全=%d；缺 %d 个%s；多 %d 个%s"
        % (
            len(actual) - len(extra),
            len(expected),
            1 if dirs_ok else 0,
            len(missing),
            ("（" + "、".join(missing[:3]) + "）") if missing else "",
            len(extra),
            ("（" + "、".join(extra[:3]) + "）") if extra else "",
        ),
    )

    # ---- T2 R1–R10 与判据双向覆盖 ----
    names = re.findall(r"^\|\s*R(\d+)\s*\|\s*([^|]+?)\s*\|", brief_text, re.M)
    name_list = [name for _index, name in names]
    rows = parse_rubric_rows(rubric_text)
    covered = set()
    unknown = set()
    for cells in rows:
        for token in re.findall(r"R(\d+)", cells[2] if len(cells) > 2 else ""):
            if 1 <= int(token) <= 10:
                covered.add(int(token))
            else:
                unknown.add(token)
    t2_ok = (
        [index for index, _name in names] == [str(i) for i in range(1, 11)]
        and name_list == R_NAMES
        and covered == set(range(1, 11))
        and not unknown
    )
    record(
        "T2",
        "R1–R10 条目名与合同一致，且与 rubric 判据双向覆盖",
        t2_ok,
        "需求条目 %d/10 名称与合同一致=%d；判据覆盖 R1–R10 中 %d/10 条；判据引用了不存在的需求 %d 条"
        % (len(name_list), 1 if name_list == R_NAMES else 0, len(covered), len(unknown)),
    )

    # ---- T3 判据分组与四要素 ----
    groups = {"V": 0, "F": 0, "Q": 0}
    complete = 0
    for cells in rows:
        groups[cells[0][0]] += 1
        if len(cells) >= 6 and all(cell for cell in cells[:6]):
            complete += 1
    no_fps = not re.search(r"帧率|fps", rubric_text, re.I)
    t3_ok = groups == {"V": 4, "F": 8, "Q": 5} and complete == len(rows) == 17 and no_fps
    record(
        "T3",
        "rubric 视觉 4 条、功能 8 条、定量 5 条，每条写齐对应需求、判定方法、达标条件与断言",
        t3_ok,
        "视觉 %d / 功能 %d / 定量 %d；四要素齐全 %d/%d；rubric 不设性能指标=%d"
        % (groups["V"], groups["F"], groups["Q"], complete, len(rows), 1 if no_fps else 0),
    )

    # ---- T4 素材逐文件有来源与许可 ----
    material_files = sorted(
        rel(path)
        for folder in ("02-inputs", "03-reference")
        for path in (TASK / folder).rglob("*")
        if path.is_file()
    )
    license_rows = parse_license_rows(license_text)
    missing_rows = [name for name in material_files if name not in license_rows]
    own_files = [name for name in material_files if "/vendor/" not in name]
    vendor_files = [name for name in material_files if "/vendor/" in name]
    own_ok = [name for name in own_files if license_rows.get(name, ["", "", ""])[2] == SAMPLE_LICENSE]
    vendor_ok = [name for name in vendor_files if license_rows.get(name, ["", "", ""])[2] == VENDOR_LICENSE]
    vendor_license_text = (REF / "vendor" / "LICENSE-three.txt").read_text(encoding="utf-8", errors="ignore")
    t4_ok = (
        not missing_rows
        and len(own_ok) == len(own_files)
        and len(vendor_ok) == len(vendor_files) == 2
        and LICENSE_SENTENCE in license_text
        and "CC BY" not in license_text
        and "MIT" in vendor_license_text
    )
    record(
        "T4",
        "02-inputs 与 03-reference 每个文件在来源与授权.md 有条目与许可",
        t4_ok,
        "素材文件 %d/%d 有条目；自造文件许可列「%s」%d/%d；vendor 文件写「%s」%d/%d；授权声明原句齐全=%d；全文未出现 CC BY=%d"
        % (
            len(material_files) - len(missing_rows),
            len(material_files),
            SAMPLE_LICENSE,
            len(own_ok),
            len(own_files),
            VENDOR_LICENSE,
            len(vendor_ok),
            len(vendor_files),
            1 if LICENSE_SENTENCE in license_text else 0,
            1 if "CC BY" not in license_text else 0,
        ),
    )

    # ---- T5 选题段与页面标题一致 ----
    topic_match = re.search(r"^选题：(.+)$", brief_text, re.M)
    topic = topic_match.group(1).strip() if topic_match else ""
    html = (REF / "index.html").read_text(encoding="utf-8")
    title_match = re.search(r"<title>(.*?)</title>", html, re.S)
    title = title_match.group(1).strip() if title_match else ""
    topic_ok = all(token in topic for token in SCENE_TOKENS)
    title_ok = all(token in title for token in SCENE_TOKENS)
    record(
        "T5",
        "需求原文选题段与页面标题的场景、题型、难度三处一致",
        topic_ok and title_ok,
        "选题段「%s」三处齐全=%d；页面标题「%s」三处齐全=%d"
        % (topic, 1 if topic_ok else 0, title, 1 if title_ok else 0),
    )

    # ---- T6 零件表与 src/parts.js 同一份数据 ----
    js_text = (REF / "src" / "parts.js").read_text(encoding="utf-8")
    js_match = re.search(r"window\.__PARTS__\s*=\s*(\{.*\})\s*;\s*\Z", js_text, re.S)
    js_table = json.loads(js_match.group(1)) if js_match else None
    fields = ["零件名", "父级", "几何体", "尺寸", "位姿", "材质色", "齿数"]
    fields_ok = sum(1 for part in parts if all(field in part for field in fields))
    kinds = {}
    for part in parts:
        kinds[part["几何体"]] = kinds.get(part["几何体"], 0) + 1
    composition = (
        kinds.get("箱体壳") == 1
        and kinds.get("箱盖壳") == 1
        and kinds.get("圆柱") == 3
        and kinds.get("齿轮") == 4
        and kinds.get("端盖") == 2
        and kinds.get("螺栓") == 4
    )
    t6_ok = (
        js_table == table
        and len(parts) == 15
        and fields_ok == 15
        and composition
        and all("位置" in part["位姿"] and "旋转" in part["位姿"] for part in parts)
    )
    record(
        "T6",
        "零件表 15 个零件字段齐全、组成符合选题，src/parts.js 与零件表是同一份数据",
        t6_ok,
        "零件 %d 个（箱体 %d、箱盖 %d、轴 %d、齿轮 %d、端盖 %d、螺栓 %d）；字段齐全 %d/15；parts.js 与零件表逐字段一致=%d"
        % (
            len(parts),
            kinds.get("箱体壳", 0),
            kinds.get("箱盖壳", 0),
            kinds.get("圆柱", 0),
            kinds.get("齿轮", 0),
            kinds.get("端盖", 0),
            kinds.get("螺栓", 0),
            fields_ok,
            1 if js_table == table else 0,
        ),
    )

    # ---- T7 .blend 文件级核对 ----
    blend = (INPUTS / "减速箱.blend").read_bytes()
    head = re.match(rb"BLENDER(.{5})([vV])(\d{4})", blend[:32])
    version = head.group(3).decode("ascii") if head else ""
    t7_ok = blend[:7] == b"BLENDER" and head is not None and version == "0503" and len(blend) > 100000
    record(
        "T7",
        ".blend 文件级核对：魔数、Blender 5.3 版本号、非空",
        t7_ok,
        "魔数 %s；版本 %s（Blender 5.3 写 0503）；大小 %d 字节"
        % (blend[:7].decode("ascii", "replace"), version or "-", len(blend)),
    )

    return table, title, by_name


def main():
    table, static_title, _by_name = static_checks()

    empty_logs = {"errors": [], "pageerrors": [], "requests": [], "failed": []}
    modes = {}
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True, args=CHROMIUM_ARGS)
        except Exception as exc:
            print("无法启动 Chromium：%s" % ((str(exc).splitlines() or [""])[0][:160]))
            print("请先执行：playwright install chromium")
            return 2
        try:
            modes["file"] = run_mode(browser, (REF / "index.html").as_uri(), ("file://",))
            server = None
            try:
                server, port = start_server(REF)
                allowed = ("http://127.0.0.1:%d/" % port, "http://localhost:%d/" % port)
                modes["http"] = run_mode(browser, "http://127.0.0.1:%d/index.html" % port, allowed)
            except Exception as exc:  # 本地服务没起来：按未就绪处理，脚本继续
                modes["http"] = {
                    "logs": empty_logs,
                    "ready": False,
                    "error": "本地服务或页面运行失败：%s" % type(exc).__name__,
                }
            finally:
                if server is not None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except Exception:
                        server.kill()
        finally:
            browser.close()

    evaluate_mode("[file://]", modes["file"], table, static_title)
    evaluate_mode("[http://]", modes["http"], table, static_title)

    passed = sum(1 for item in RESULTS if item[2])
    print("合计 %d 条断言：PASS %d，FAIL %d" % (len(RESULTS), passed, len(RESULTS) - passed))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
