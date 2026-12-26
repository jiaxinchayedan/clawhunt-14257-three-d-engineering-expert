# -*- coding: utf-8 -*-
"""两级齿轮减速箱：在 Blender 5.3 里自建装配体并导出零件表。

用法（在任意目录）：
    blender --background --python tools/export_parts.py
可选：
    blender --background --python tools/export_parts.py -- --task <task 目录>
缺省 task 目录取本脚本的上级目录（即 task/）。

产出：
    02-inputs/减速箱.blend     装配体：15 个网格 + 骨架 + 材质
    02-inputs/零件表.json      零件名、父级、几何体、尺寸、位姿、材质色、齿数、分解向量
    03-reference/src/parts.js  与零件表同一份数据（window.__PARTS__）

本脚本是零件数据的唯一来源：Blender 里的网格与网页里的几何体都按这里的取值生成。
重复运行产出的 零件表.json 与 src/parts.js 逐字节一致。
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

# --------------------------------------------------------------------------
# 1. 取值（单位 mm；网页帧：x 向右、y 向上、z 沿轴线指向观察者）
# --------------------------------------------------------------------------
MODULE = 2.5          # 模数
FACE_WIDTH = 30.0     # 齿宽
TEETH = {"齿轮1": 18, "齿轮2": 54, "齿轮3": 20, "齿轮4": 60}
SHAFT_X = {"输入轴": 0.0, "中间轴": 90.0, "输出轴": 190.0}
AXIS_Y = 100.0        # 轴心高度
STAGE_Z = {"一级": 40.0, "二级": -40.0}

COLOR_HOUSING = "#7f8c9a"
COLOR_COVER = "#a3adb8"
COLOR_SHAFT = "#cfd6dd"
COLOR_PINION = "#d9a441"
COLOR_WHEEL = "#c17f3a"
COLOR_CAP = "#5b6b7c"
COLOR_BOLT = "#3b4654"

MATERIAL_NAMES = {
    COLOR_HOUSING: "铸铁灰",
    COLOR_COVER: "箱盖灰",
    COLOR_SHAFT: "轴钢",
    COLOR_PINION: "小齿轮黄铜",
    COLOR_WHEEL: "大齿轮青铜",
    COLOR_CAP: "端盖深灰",
    COLOR_BOLT: "螺栓黑",
}


def r6(value):
    return round(float(value), 6)


def r10(value):
    return round(float(value), 10)


def tip_radius(module, teeth):
    return module * teeth / 2.0 + module


def root_radius(module, teeth):
    return module * teeth / 2.0 - 1.25 * module


def tooth_profile(module, teeth, r_tip, r_root):
    """直廓梯形齿形：每个齿 5 个点（齿槽中点、齿根左、齿顶左、齿顶右、齿根右）。"""
    pitch = math.pi * module
    half_pitch_angle = math.pi / teeth
    hw_tip = (0.24 * pitch / 2.0) / r_tip
    hw_root = (0.80 * pitch / 2.0) / r_root
    pts = []
    for i in range(teeth):
        phi = 2.0 * math.pi * i / teeth
        for radius, angle in (
            (r_root, phi - half_pitch_angle),
            (r_root, phi - hw_root),
            (r_tip, phi - hw_tip),
            (r_tip, phi + hw_tip),
            (r_root, phi + hw_root),
        ):
            pts.append((radius * math.cos(angle), radius * math.sin(angle)))
    return pts


def part_specs():
    parts = []

    def add(name, parent, kind, size, pos, rot, color, teeth, explode):
        parts.append(
            {
                "零件名": name,
                "父级": parent,
                "几何体": kind,
                "尺寸": size,
                "位姿": {"位置": [r6(v) for v in pos], "旋转": [r10(v) for v in rot]},
                "材质色": color,
                "齿数": teeth,
                "分解向量": [r6(v) for v in explode],
            }
        )

    # 箱体：四壁 + 底板 + 法兰，局部原点在包围盒中心
    add(
        "箱体", None, "箱体壳",
        {
            "包围盒": [376.0, 150.0, 196.0],
            "外形": [340.0, 150.0, 160.0],
            "内腔": [320.0, 138.0, 140.0],
            "壁厚": 10.0,
            "底厚": 12.0,
            "法兰": [376.0, 14.0, 196.0],
        },
        [120.0, 75.0, 0.0], [0.0, 0.0, 0.0], COLOR_HOUSING, None, [0.0, 0.0, 0.0],
    )
    # 箱盖：四壁 + 顶板 + 法兰
    add(
        "箱盖", "箱体", "箱盖壳",
        {
            "包围盒": [376.0, 47.0, 196.0],
            "外形": [340.0, 47.0, 160.0],
            "内腔": [320.0, 35.0, 140.0],
            "壁厚": 10.0,
            "顶厚": 12.0,
            "法兰": [376.0, 14.0, 196.0],
        },
        [120.0, 173.5, 0.0], [0.0, 0.0, 0.0], COLOR_COVER, None, [0.0, 1.0, 0.0],
    )
    # 三根轴（轴线沿 z）
    add(
        "输入轴", "箱体", "圆柱",
        {"包围盒": [24.0, 24.0, 200.0], "半径": 12.0, "长度": 200.0, "轴向": "z"},
        [SHAFT_X["输入轴"], AXIS_Y, 30.0], [0.0, 0.0, 0.0], COLOR_SHAFT, None, [0.0, 0.0, 1.6],
    )
    add(
        "中间轴", "箱体", "圆柱",
        {"包围盒": [28.0, 28.0, 140.0], "半径": 14.0, "长度": 140.0, "轴向": "z"},
        [SHAFT_X["中间轴"], AXIS_Y, 0.0], [0.0, 0.0, 0.0], COLOR_SHAFT, None, [0.0, 0.0, -1.6],
    )
    add(
        "输出轴", "箱体", "圆柱",
        {"包围盒": [32.0, 32.0, 200.0], "半径": 16.0, "长度": 200.0, "轴向": "z"},
        [SHAFT_X["输出轴"], AXIS_Y, -30.0], [0.0, 0.0, 0.0], COLOR_SHAFT, None, [0.0, 0.0, -1.6],
    )

    # 四个齿轮：齿轮1/齿轮2 在一级平面 z=+40，齿轮3/齿轮4 在二级平面 z=-40
    gear_defs = [
        ("齿轮1", "输入轴", SHAFT_X["输入轴"], STAGE_Z["一级"], 0.0, COLOR_PINION, [0.0, 0.0, 0.95]),
        ("齿轮2", "中间轴", SHAFT_X["中间轴"], STAGE_Z["一级"], math.pi / 54.0, COLOR_WHEEL, [0.0, 0.0, 0.6]),
        ("齿轮3", "中间轴", SHAFT_X["中间轴"], STAGE_Z["二级"], 0.0, COLOR_PINION, [0.0, 0.0, -0.95]),
        ("齿轮4", "输出轴", SHAFT_X["输出轴"], STAGE_Z["二级"], math.pi / 60.0, COLOR_WHEEL, [0.0, 0.0, -0.6]),
    ]
    for name, parent, x, z, rot, color, explode in gear_defs:
        teeth = TEETH[name]
        r_tip = r6(tip_radius(MODULE, teeth))
        r_root = r6(root_radius(MODULE, teeth))
        add(
            name, parent, "齿轮",
            {
                "包围盒": [r6(2.0 * r_tip), r6(2.0 * r_tip), FACE_WIDTH],
                "模数": MODULE,
                "齿数": teeth,
                "齿宽": FACE_WIDTH,
                "齿顶圆半径": r_tip,
                "齿根圆半径": r_root,
                "轴向": "z",
            },
            [x, AXIS_Y, z], [0.0, 0.0, rot], color, teeth, explode,
        )

    # 两个端盖
    add(
        "输入端盖", "箱体", "端盖",
        {
            "包围盒": [52.0, 52.0, 18.0],
            "盘半径": 26.0, "盘厚": 10.0,
            "凸台半径": 14.0, "凸台厚": 8.0,
            "轴向": "z", "朝向": 1,
        },
        [SHAFT_X["输入轴"], AXIS_Y, 89.0], [0.0, 0.0, 0.0], COLOR_CAP, None, [0.0, 0.0, 2.2],
    )
    add(
        "输出端盖", "箱体", "端盖",
        {
            "包围盒": [60.0, 60.0, 18.0],
            "盘半径": 30.0, "盘厚": 10.0,
            "凸台半径": 20.0, "凸台厚": 8.0,
            "轴向": "z", "朝向": -1,
        },
        [SHAFT_X["输出轴"], AXIS_Y, -89.0], [0.0, 0.0, 0.0], COLOR_CAP, None, [0.0, 0.0, -2.2],
    )

    # 四颗螺栓：头在箱盖法兰顶面 y=164，杆向下到 y=138
    bolt_positions = [(-59.0, -89.0), (299.0, -89.0), (-59.0, 89.0), (299.0, 89.0)]
    for index, (x, z) in enumerate(bolt_positions, start=1):
        add(
            "螺栓%d" % index, "箱盖", "螺栓",
            {
                "包围盒": [16.0, 34.0, 16.0],
                "头半径": 8.0, "头高": 8.0,
                "杆半径": 4.5, "杆长": 26.0,
                "轴向": "y",
            },
            [x, 155.0, z], [0.0, 0.0, 0.0], COLOR_BOLT, None, [0.0, 2.2, 0.0],
        )
    return parts


# --------------------------------------------------------------------------
# 2. Blender 侧：按零件表搭网格
# --------------------------------------------------------------------------
def web_to_blender(point):
    """网页帧 (x, y, z) -> Blender 帧 (x, -z, y)。"""
    return Vector((point[0], -point[2], point[1]))


def add_box(bm, size, center):
    sx, sy, sz = size
    matrix = Matrix.Translation(web_to_blender(center)) @ Matrix.Diagonal((sx, sz, sy, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)


def add_cylinder(bm, radius, length, center, axis, segments=48):
    if axis == "z":
        rotation = Matrix.Rotation(math.pi / 2.0, 4, "X")
    elif axis == "y":
        rotation = Matrix.Identity(4)
    else:
        raise ValueError("不支持的轴向：%s" % axis)
    matrix = Matrix.Translation(web_to_blender(center)) @ rotation
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segments,
        radius1=radius, radius2=radius, depth=length, matrix=matrix,
    )


def add_gear(bm, size):
    pts = tooth_profile(size["模数"], size["齿数"], size["齿顶圆半径"], size["齿根圆半径"])
    width = size["齿宽"]
    lower = [bm.verts.new((x, -width / 2.0, y)) for x, y in pts]
    upper = [bm.verts.new((x, width / 2.0, y)) for x, y in pts]
    count = len(pts)
    bm.faces.new(lower[::-1])
    bm.faces.new(upper)
    for i in range(count):
        j = (i + 1) % count
        bm.faces.new((lower[i], lower[j], upper[j], upper[i]))


def shell_boxes(size, plate_key, plate_at_top):
    """箱体 / 箱盖：四壁 + 封板 + 四条法兰，返回 (尺寸, 中心) 列表（局部网页帧）。

    封板按外形尺寸做满（不是只做内腔那一块）：封板顶面与四壁顶面共面时，两条边顶点不重合，
    渲染会漏出 1 px 的缝。
    """
    box_x, box_y, box_z = size["包围盒"]
    out_x, out_y, out_z = size["外形"]
    wall = size["壁厚"]
    plate = size[plate_key]
    flange_x, flange_y, flange_z = size["法兰"]
    ox, oz = out_x / 2.0, out_z / 2.0
    fx, fz = flange_x / 2.0, flange_z / 2.0
    top = box_y / 2.0
    bottom = -box_y / 2.0
    boxes = [
        ((2.0 * ox, box_y, wall), (0.0, 0.0, oz - wall / 2.0)),
        ((2.0 * ox, box_y, wall), (0.0, 0.0, -(oz - wall / 2.0))),
        ((wall, box_y, 2.0 * (oz - wall)), (-(ox - wall / 2.0), 0.0, 0.0)),
        ((wall, box_y, 2.0 * (oz - wall)), (ox - wall / 2.0, 0.0, 0.0)),
        ((2.0 * ox, plate, 2.0 * oz), (0.0, top - plate / 2.0 if plate_at_top else bottom + plate / 2.0, 0.0)),
    ]
    if plate_at_top:
        flange_center_y = bottom + flange_y / 2.0
    else:
        flange_center_y = top - flange_y / 2.0
    boxes.extend(
        [
            ((2.0 * fx, flange_y, fz - oz), (0.0, flange_center_y, oz + (fz - oz) / 2.0)),
            ((2.0 * fx, flange_y, fz - oz), (0.0, flange_center_y, -(oz + (fz - oz) / 2.0))),
            ((fx - ox, flange_y, 2.0 * oz), (-(ox + (fx - ox) / 2.0), flange_center_y, 0.0)),
            ((fx - ox, flange_y, 2.0 * oz), (ox + (fx - ox) / 2.0, flange_center_y, 0.0)),
        ]
    )
    return boxes


def build_mesh(bm, part):
    kind = part["几何体"]
    size = part["尺寸"]
    if kind == "箱体壳":
        for box_size, center in shell_boxes(size, "底厚", False):
            add_box(bm, box_size, center)
    elif kind == "箱盖壳":
        for box_size, center in shell_boxes(size, "顶厚", True):
            add_box(bm, box_size, center)
    elif kind == "圆柱":
        add_cylinder(bm, size["半径"], size["长度"], (0.0, 0.0, 0.0), size["轴向"])
    elif kind == "齿轮":
        add_gear(bm, size)
    elif kind == "端盖":
        total = size["盘厚"] + size["凸台厚"]
        direction = float(size["朝向"])
        disc_center = -direction * (total / 2.0 - size["盘厚"] / 2.0)
        boss_center = direction * (total / 2.0 - size["凸台厚"] / 2.0)
        add_cylinder(bm, size["盘半径"], size["盘厚"], (0.0, 0.0, disc_center), "z")
        add_cylinder(bm, size["凸台半径"], size["凸台厚"], (0.0, 0.0, boss_center), "z")
    elif kind == "螺栓":
        total = size["头高"] + size["杆长"]
        head_center = total / 2.0 - size["头高"] / 2.0
        shank_center = -total / 2.0 + size["杆长"] / 2.0
        add_cylinder(bm, size["头半径"], size["头高"], (0.0, head_center, 0.0), "y", segments=32)
        add_cylinder(bm, size["杆半径"], size["杆长"], (0.0, shank_center, 0.0), "y", segments=24)
    else:
        raise ValueError("未知几何体：%s" % kind)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])


def srgb_to_linear(value):
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def hex_to_rgba(hex_color):
    text = hex_color.lstrip("#")
    red, green, blue = (int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return (srgb_to_linear(red), srgb_to_linear(green), srgb_to_linear(blue), 1.0)


def get_material(cache, hex_color):
    if hex_color in cache:
        return cache[hex_color]
    material = bpy.data.materials.new(MATERIAL_NAMES.get(hex_color, hex_color))
    if material.node_tree is None:
        material.use_nodes = True
    rgba = hex_to_rgba(hex_color)
    material.diffuse_color = rgba
    node = material.node_tree.nodes.get("Principled BSDF")
    if node is not None:
        node.inputs["Base Color"].default_value = rgba
        node.inputs["Metallic"].default_value = 0.25
        node.inputs["Roughness"].default_value = 0.6
    cache[hex_color] = material
    return material


def world_matrix(part):
    pose = part["位姿"]
    return Matrix.Translation(web_to_blender(pose["位置"])) @ Euler(
        (0.0, -pose["旋转"][2], 0.0), "XYZ"
    ).to_matrix().to_4x4()


def build_blender(parts, blend_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001

    materials = {}
    objects = {}
    for part in parts:
        bm = bmesh.new()
        build_mesh(bm, part)
        mesh = bpy.data.meshes.new(part["零件名"] + "网格")
        bm.to_mesh(mesh)
        bm.free()
        mesh.materials.append(get_material(materials, part["材质色"]))
        obj = bpy.data.objects.new(part["零件名"], mesh)
        scene.collection.objects.link(obj)
        obj.matrix_world = world_matrix(part)
        objects[part["零件名"]] = obj

    for part in parts:
        parent_name = part["父级"]
        if parent_name:
            child = objects[part["零件名"]]
            parent = objects[parent_name]
            child.parent = parent
            child.matrix_parent_inverse = world_matrix(next(p for p in parts if p["零件名"] == parent_name)).inverted()

    armature_data = bpy.data.armatures.new("减速箱骨架")
    armature = bpy.data.objects.new("减速箱骨架", armature_data)
    scene.collection.objects.link(armature)
    bpy.context.view_layer.objects.active = armature
    armature.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    for part in parts:
        bone = armature_data.edit_bones.new(part["零件名"])
        head = web_to_blender(part["位姿"]["位置"])
        bone.head = head
        bone.tail = head + Vector((0.0, 0.0, 20.0))
    for part in parts:
        if part["父级"]:
            armature_data.edit_bones[part["零件名"]].parent = armature_data.edit_bones[part["父级"]]
    bpy.ops.object.mode_set(mode="OBJECT")

    bpy.context.preferences.filepaths.save_version = 0
    blend_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(
        filepath=str(blend_path), compress=False, relative_remap=False, check_existing=False
    )

    mesh_objects = [o for o in bpy.data.objects if o.type == "MESH"]
    print("对象数 %d（网格 %d，骨架 %d）" % (len(bpy.data.objects), len(mesh_objects), 1 if armature else 0))
    print("网格顶点数合计 %d" % sum(len(o.data.vertices) for o in mesh_objects))
    print("骨架骨数 %d" % len(armature_data.bones))
    print("材质数 %d" % len(bpy.data.materials))
    print("已保存 %s（%d 字节）" % (blend_path.name, blend_path.stat().st_size))


# --------------------------------------------------------------------------
# 3. 导出零件表与 src/parts.js
# --------------------------------------------------------------------------
def export_table(parts, json_path, js_path):
    table = {
        "schema": "clawhunt.b1.reducer/1",
        "说明": "两级齿轮减速箱零件表：由 tools/export_parts.py 在 Blender 5.3 里搭出装配体后导出，网页按此表程序化重建。",
        "单位": "mm",
        "坐标系": "网页帧（three.js）：x 向右为三根轴的排列方向，y 向上，z 沿轴线指向观察者；Blender 帧按 (x, -z, y) 换算。",
        "模数": MODULE,
        "齿宽": FACE_WIDTH,
        "parts": parts,
    }
    text = json.dumps(table, ensure_ascii=False, indent=2) + "\n"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(text, encoding="utf-8", newline="\n")
    js_path.parent.mkdir(parents=True, exist_ok=True)
    header = "/* 由 tools/export_parts.py 生成，勿手改；与 02-inputs/零件表.json 是同一份数据。 */\n"
    js_path.write_text(header + "window.__PARTS__ = " + text + ";\n", encoding="utf-8", newline="\n")
    print("已导出 %s（%d 字节）、%s（%d 字节），零件 %d 个" % (
        json_path.name, json_path.stat().st_size, js_path.name, js_path.stat().st_size, len(parts)))


def resolve_task_dir():
    argv = sys.argv
    if "--" in argv:
        extra = argv[argv.index("--") + 1:]
        if "--task" in extra:
            index = extra.index("--task")
            if index + 1 < len(extra):
                return Path(extra[index + 1]).resolve()
    try:
        return Path(__file__).resolve().parent.parent
    except NameError:
        return Path.cwd().resolve()


def main():
    task_dir = resolve_task_dir()
    parts = part_specs()
    build_blender(parts, task_dir / "02-inputs" / "减速箱.blend")
    export_table(parts, task_dir / "02-inputs" / "零件表.json", task_dir / "03-reference" / "src" / "parts.js")


if __name__ == "__main__":
    main()
