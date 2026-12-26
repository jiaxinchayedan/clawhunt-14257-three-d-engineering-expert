/* 两级齿轮减速箱的传动计算。
 * 读数栏里的传动比、中心距，齿轮的齿形轮廓，剖切面位置映射都从这里算出来，
 * 输入只有零件表里的模数与齿数，不含任何手填的结果。
 * 用法：普通 <script src> 引入后使用 window.GearMath。
 */
(function (global) {
  'use strict';

  function ratio(z1, z2, z3, z4) {
    return (z2 / z1) * (z4 / z3);
  }

  function stageRatio(zA, zB) {
    return zB / zA;
  }

  function centerDistance(module, zA, zB) {
    return module * (zA + zB) / 2;
  }

  function tipRadius(module, teeth) {
    return module * teeth / 2 + module;
  }

  function rootRadius(module, teeth) {
    return module * teeth / 2 - 1.25 * module;
  }

  function pitch(module) {
    return Math.PI * module;
  }

  /* 直廓梯形齿形：每个齿 5 个点（齿槽中点、齿根左、齿顶左、齿顶右、齿根右）。
   * 齿顶圆与齿根圆半径由调用方从零件表传入，保证几何体与零件表取值一致。 */
  function toothProfile(module, teeth, rTip, rRoot) {
    var halfPitchAngle = Math.PI / teeth;
    var hwTip = (0.24 * pitch(module) / 2) / rTip;
    var hwRoot = (0.80 * pitch(module) / 2) / rRoot;
    var points = [];
    var i;
    var phi;
    for (i = 0; i < teeth; i += 1) {
      phi = (2 * Math.PI * i) / teeth;
      push(rRoot, phi - halfPitchAngle);
      push(rRoot, phi - hwRoot);
      push(rTip, phi - hwTip);
      push(rTip, phi + hwTip);
      push(rRoot, phi + hwRoot);
    }
    return points;

    function push(radius, angle) {
      points.push([radius * Math.cos(angle), radius * Math.sin(angle)]);
    }
  }

  /* 剖切面位置：s 取 0–1。s = 0 时剖切面停在装配包围盒右侧外 30 mm（不剖任何零件），
   * 增大 s 时剖切面向 −x 方向推进，s = 1 时停在左侧外 10 mm（全部剖掉）。 */
  function sectionX(s, xmin, xmax) {
    return xmax + 30 - s * (xmax - xmin + 40);
  }

  function partXRange(part) {
    var half = part['尺寸']['包围盒'][0] / 2;
    var x = part['位姿']['位置'][0];
    return [x - half, x + half];
  }

  /* 被剖零件：零件表里 x 范围跨过剖切面的零件。 */
  function cutParts(parts, x) {
    var names = [];
    parts.forEach(function (part) {
      var range = partXRange(part);
      if (range[0] < x && x < range[1]) {
        names.push(part['零件名']);
      }
    });
    return names;
  }

  function explodeOffset(vector, distance) {
    return [vector[0] * distance, vector[1] * distance, vector[2] * distance];
  }

  global.GearMath = {
    ratio: ratio,
    stageRatio: stageRatio,
    centerDistance: centerDistance,
    tipRadius: tipRadius,
    rootRadius: rootRadius,
    pitch: pitch,
    toothProfile: toothProfile,
    sectionX: sectionX,
    partXRange: partXRange,
    cutParts: cutParts,
    explodeOffset: explodeOffset
  };
})(window);
