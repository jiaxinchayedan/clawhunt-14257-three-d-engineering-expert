# 两级齿轮减速箱装配体 · 三维工程复刻 · Visual Coding 参考设计复刻 · 专家

一道完整的题：原始需求、输入素材、参考成品、验收 rubric 四部分，都在 `task/` 下。

> 本仓库是一份自拟样本：委托方、零件、尺寸、齿数与文案都是为本单编的，不是真实委托脱敏。

## 这道题是什么

给一道「两级齿轮减速箱装配体」的网页复刻题：需求原文按真实委托的写法自拟（含两轮补充），输入素材是 Blender 5.3 自建的装配体、导出的零件表和一张自绘装配图，参考成品是双击就能打开的 three.js 页面，rubric 用 17 条判据（视觉 4、功能 8、定量 5）逐条判是或否。

难度压在三处：零件表驱动的程序化重建、由齿数推导传动比与中心距、两个滑块对零件位置与读数的同时改动。

## 目录

| 路径 | 内容 |
| --- | --- |
| `task/01-brief/需求原文.md` | 原始需求：选题、零件清单、姿态与剖切说明、R1–R10、两轮补充 |
| `task/02-inputs/` | 输入素材：`减速箱.blend`、`零件表.json`、`装配图.svg` |
| `task/03-reference/` | 参考成品：`index.html`、`src/`、`vendor/`、启动与判定说明 |
| `task/04-rubric/` | 验收：`rubric.md` 与 `check.py` |
| `task/05-licenses/来源与授权.md` | 素材来源与授权 |
| `task/tools/export_parts.py` | 在 Blender 5.3 里搭出装配体并导出零件表与 `src/parts.js` |

## 运行与判定

- 启动：双击 `task/03-reference/index.html`，或在 `task/` 目录下执行 `python -m http.server 4173 --directory 03-reference`。
- 判定：在 `task/` 目录下执行 `python 04-rubric/check.py`。全部通过时退出码为 0。
- 重新生成素材：用 Blender 5.3 执行 `blender --background --python tools/export_parts.py`（在 `task/` 目录下）。重复运行产出的 `零件表.json` 与 `src/parts.js` 逐字节一致。

## 环境

参考成品本身不需要任何安装。判定脚本需要 Python 3 与 Playwright（`pip install playwright`，再 `playwright install chromium`）。重新生成素材需要 Blender 5.3。
