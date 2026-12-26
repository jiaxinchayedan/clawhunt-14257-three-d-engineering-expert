/* 两级齿轮减速箱装配体：按零件表程序化重建。
 * 依赖：vendor/three.min.js（three@0.149.0 UMD）、src/parts.js（window.__PARTS__）、
 *       src/gear-math.js（window.GearMath）。全部用普通 <script src> 引入，file:// 下可直接运行。
 */
(function () {
  'use strict';

  var hook = (window.__SCENE__ = { ready: false, error: null, version: '1' });

  if (typeof THREE === 'undefined' || !window.__PARTS__ || !window.GearMath) {
    hook.error = '缺少 three.min.js、parts.js 或 gear-math.js';
    var fail = document.getElementById('empty-hint');
    if (fail) {
      fail.style.display = 'flex';
      fail.textContent = hook.error;
    }
    return;
  }

  var DATA = window.__PARTS__;
  var GM = window.GearMath;
  var parts = DATA.parts;
  var MODULE = DATA['模数'];
  var byName = {};
  parts.forEach(function (part) {
    byName[part['零件名']] = part;
  });

  var GEAR_ORDER = ['齿轮1', '齿轮2', '齿轮3', '齿轮4'];
  var Z = GEAR_ORDER.map(function (name) {
    return byName[name]['齿数'];
  });

  /* ------------------------------------------------------------------ DOM */
  var viewEl = document.getElementById('view');
  var canvas = document.getElementById('view-canvas');
  var hintEl = document.getElementById('empty-hint');
  var explodeInput = document.getElementById('explode');
  var sectionInput = document.getElementById('section');
  var explodeOut = document.getElementById('explode-out');
  var sectionOut = document.getElementById('section-out');
  var listEl = document.getElementById('part-list');
  var selectedBody = document.getElementById('selected-body');
  var showAllBtn = document.getElementById('show-all');
  var hideAllBtn = document.getElementById('hide-all');
  var poseButtons = Array.prototype.slice.call(document.querySelectorAll('button[data-pose]'));
  var readoutEls = {};
  Array.prototype.forEach.call(document.querySelectorAll('[data-readout]'), function (el) {
    readoutEls[el.getAttribute('data-readout')] = el;
  });

  /* --------------------------------------------------------------- 状态 */
  var state = {
    pose: '装配',
    explodeMm: 0,
    sectionS: 0,
    selected: null,
    visible: {}
  };
  var POSES = {
    '装配': { explode: 0, section: 0, azimuth: 0.62, polar: 1.12 },
    '分解': { explode: 120, section: 0, azimuth: 0.95, polar: 1.14 },
    '剖视': { explode: 0, section: 0.5, azimuth: 1.22, polar: 1.18 }
  };
  var LIMITS = { minPolar: 0.12, maxPolar: 1.5, minDistance: 250, maxDistance: 3200 };

  function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
  }

  /* ------------------------------------------------- 装配包围盒（零件表） */
  var ASSEMBLY = (function () {
    var min = [Infinity, Infinity, Infinity];
    var max = [-Infinity, -Infinity, -Infinity];
    parts.forEach(function (part) {
      var pos = part['位姿']['位置'];
      var size = part['尺寸']['包围盒'];
      for (var i = 0; i < 3; i += 1) {
        min[i] = Math.min(min[i], pos[i] - size[i] / 2);
        max[i] = Math.max(max[i], pos[i] + size[i] / 2);
      }
    });
    return { min: min, max: max };
  })();

  /* ------------------------------------------------------------- 渲染器 */
  var renderer = new THREE.WebGLRenderer({ canvas: canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.localClippingEnabled = true;

  var scene = new THREE.Scene();
  scene.background = new THREE.Color(0xeef2f6);

  var camera = new THREE.PerspectiveCamera(35, 1, 10, 20000);
  var cam = { azimuth: POSES['装配'].azimuth, polar: POSES['装配'].polar, distance: 1200, target: new THREE.Vector3(120, 100, 0) };

  scene.add(new THREE.HemisphereLight(0xffffff, 0xc8d0da, 0.55));
  var keyLight = new THREE.DirectionalLight(0xffffff, 0.6);
  keyLight.position.set(400, 700, 600);
  scene.add(keyLight);
  var fillLight = new THREE.DirectionalLight(0xffffff, 0.28);
  fillLight.position.set(-500, 300, -400);
  scene.add(fillLight);

  var grid = new THREE.GridHelper(1600, 32, 0xb9c4d0, 0xd5dde6);
  grid.position.set(120, -1, 0);
  scene.add(grid);

  var clipPlane = new THREE.Plane(new THREE.Vector3(-1, 0, 0), ASSEMBLY.max[0] + 30);

  /* ------------------------------------------------------------ 几何体 */
  function mergeGeometries(list) {
    var prepared = list.map(function (geometry) {
      return geometry.index ? geometry.toNonIndexed() : geometry;
    });
    var total = 0;
    prepared.forEach(function (geometry) {
      total += geometry.attributes.position.count;
    });
    var positions = new Float32Array(total * 3);
    var normals = new Float32Array(total * 3);
    var offset = 0;
    prepared.forEach(function (geometry) {
      positions.set(geometry.attributes.position.array, offset * 3);
      normals.set(geometry.attributes.normal.array, offset * 3);
      offset += geometry.attributes.position.count;
    });
    var merged = new THREE.BufferGeometry();
    merged.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    merged.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
    return merged;
  }

  function box(sx, sy, sz, cx, cy, cz) {
    var geometry = new THREE.BoxGeometry(sx, sy, sz);
    geometry.translate(cx, cy, cz);
    return geometry;
  }

  function cylinderZ(radius, length, cz, segments) {
    var geometry = new THREE.CylinderGeometry(radius, radius, length, segments || 48);
    geometry.rotateX(Math.PI / 2);
    geometry.translate(0, 0, cz);
    return geometry;
  }

  function shellGeometry(size, plateKey, plateAtTop) {
    var boxY = size['包围盒'][1];
    var ox = size['外形'][0] / 2;
    var oz = size['外形'][2] / 2;
    var wall = size['壁厚'];
    var plate = size[plateKey];
    var fx = size['法兰'][0] / 2;
    var fz = size['法兰'][2] / 2;
    var ft = size['法兰'][1];
    var top = boxY / 2;
    var bottom = -boxY / 2;
    var plateY = plateAtTop ? top - plate / 2 : bottom + plate / 2;
    var flangeY = plateAtTop ? bottom + ft / 2 : top - ft / 2;
    /* 封板按外形尺寸做满（不是只做内腔那一块）：封板顶面与四壁顶面共面时，两条边顶点不重合会漏出 1 px 的缝。 */
    return mergeGeometries([
      box(2 * ox, boxY, wall, 0, 0, oz - wall / 2),
      box(2 * ox, boxY, wall, 0, 0, -(oz - wall / 2)),
      box(wall, boxY, 2 * (oz - wall), -(ox - wall / 2), 0, 0),
      box(wall, boxY, 2 * (oz - wall), ox - wall / 2, 0, 0),
      box(2 * ox, plate, 2 * oz, 0, plateY, 0),
      box(2 * fx, ft, fz - oz, 0, flangeY, oz + (fz - oz) / 2),
      box(2 * fx, ft, fz - oz, 0, flangeY, -(oz + (fz - oz) / 2)),
      box(fx - ox, ft, 2 * oz, -(ox + (fx - ox) / 2), flangeY, 0),
      box(fx - ox, ft, 2 * oz, ox + (fx - ox) / 2, flangeY, 0)
    ]);
  }

  function gearGeometry(size) {
    var points = GM.toothProfile(size['模数'], size['齿数'], size['齿顶圆半径'], size['齿根圆半径']);
    var shape = new THREE.Shape();
    shape.moveTo(points[0][0], points[0][1]);
    for (var i = 1; i < points.length; i += 1) {
      shape.lineTo(points[i][0], points[i][1]);
    }
    shape.closePath();
    var geometry = new THREE.ExtrudeGeometry(shape, {
      depth: size['齿宽'],
      bevelEnabled: false,
      curveSegments: 1
    });
    geometry.translate(0, 0, -size['齿宽'] / 2);
    return geometry;
  }

  function endCapGeometry(size) {
    var total = size['盘厚'] + size['凸台厚'];
    var direction = size['朝向'];
    var discCenter = -direction * (total / 2 - size['盘厚'] / 2);
    var bossCenter = direction * (total / 2 - size['凸台厚'] / 2);
    return mergeGeometries([
      cylinderZ(size['盘半径'], size['盘厚'], discCenter, 48),
      cylinderZ(size['凸台半径'], size['凸台厚'], bossCenter, 48)
    ]);
  }

  function boltGeometry(size) {
    var total = size['头高'] + size['杆长'];
    var head = new THREE.CylinderGeometry(size['头半径'], size['头半径'], size['头高'], 32);
    head.translate(0, total / 2 - size['头高'] / 2, 0);
    var shank = new THREE.CylinderGeometry(size['杆半径'], size['杆半径'], size['杆长'], 24);
    shank.translate(0, -total / 2 + size['杆长'] / 2, 0);
    return mergeGeometries([head, shank]);
  }

  function buildGeometry(part) {
    var size = part['尺寸'];
    switch (part['几何体']) {
      case '箱体壳':
        return shellGeometry(size, '底厚', false);
      case '箱盖壳':
        return shellGeometry(size, '顶厚', true);
      case '圆柱':
        return cylinderZ(size['半径'], size['长度'], 0, 48);
      case '齿轮':
        return gearGeometry(size);
      case '端盖':
        return endCapGeometry(size);
      case '螺栓':
        return boltGeometry(size);
      default:
        throw new Error('未知几何体：' + part['几何体']);
    }
  }

  /* --------------------------------------------------------------- 零件 */
  var root = new THREE.Group();
  root.name = '减速箱';
  scene.add(root);

  var meshes = {};
  var cutMeshes = {};
  var leaders = {};

  function makeMaterial(part) {
    return new THREE.MeshStandardMaterial({
      color: new THREE.Color(part['材质色']),
      metalness: 0.25,
      roughness: 0.62,
      clippingPlanes: [clipPlane]
    });
  }

  function makeCutMaterial(part) {
    return new THREE.MeshBasicMaterial({
      color: new THREE.Color(part['材质色']).multiplyScalar(0.5),
      side: THREE.BackSide,
      clippingPlanes: [clipPlane]
    });
  }

  parts.forEach(function (part) {
    var name = part['零件名'];
    var geometry = buildGeometry(part);
    var mesh = new THREE.Mesh(geometry, makeMaterial(part));
    mesh.name = name;
    mesh.userData = { role: 'part', partName: name, kind: part['几何体'], parentName: part['父级'] };
    var cut = new THREE.Mesh(geometry, makeCutMaterial(part));
    cut.userData = { role: 'cut', partName: name };
    cut.visible = false;
    mesh.add(cut);
    meshes[name] = mesh;
    cutMeshes[name] = cut;
    state.visible[name] = true;
  });

  parts.forEach(function (part) {
    var parent = part['父级'] ? meshes[part['父级']] : root;
    parent.add(meshes[part['零件名']]);
  });

  var leaderMaterial = new THREE.LineBasicMaterial({ color: 0x334155 });
  parts.forEach(function (part) {
    var name = part['零件名'];
    var vector = part['分解向量'];
    if (!vector[0] && !vector[1] && !vector[2]) {
      return;
    }
    var geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(new Float32Array(6), 3));
    var line = new THREE.Line(geometry, leaderMaterial);
    line.frustumCulled = false;
    line.visible = false;
    line.userData = { role: 'leader', partName: name };
    scene.add(line);
    leaders[name] = line;
  });

  /* 剖切面指示：半透明面片 + 描边，位于 x = 剖切面位置的 YZ 平面内。 */
  var planeGroup = new THREE.Group();
  planeGroup.visible = false;
  scene.add(planeGroup);
  (function () {
    var corners = [0, 0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1];
    var quad = new THREE.BufferGeometry();
    quad.setAttribute('position', new THREE.BufferAttribute(new Float32Array(corners), 3));
    quad.setIndex([0, 1, 2, 0, 2, 3]);
    var fill = new THREE.Mesh(
      quad,
      new THREE.MeshBasicMaterial({ color: 0xff8a3d, transparent: true, opacity: 0.1, side: THREE.DoubleSide, depthWrite: false })
    );
    fill.userData = { role: 'plane' };
    /* 描边单独用一份无索引的 4 顶点几何体：LineLoop 按顶点顺序连线，复用带索引的面片会多画一条对角线。 */
    var outlineGeometry = new THREE.BufferGeometry();
    outlineGeometry.setAttribute('position', new THREE.BufferAttribute(new Float32Array(corners), 3));
    var outline = new THREE.LineLoop(
      outlineGeometry,
      new THREE.LineBasicMaterial({ color: 0xff8a3d })
    );
    outline.userData = { role: 'plane' };
    planeGroup.add(fill);
    planeGroup.add(outline);
    var ySize = ASSEMBLY.max[1] - ASSEMBLY.min[1] + 40;
    var zSize = ASSEMBLY.max[2] - ASSEMBLY.min[2] + 40;
    planeGroup.scale.set(1, ySize, zSize);
    planeGroup.userData = { role: 'plane', ySize: ySize, zSize: zSize };
  })();
  planeGroup.position.set(ASSEMBLY.max[0] + 30, ASSEMBLY.min[1] - 20, ASSEMBLY.min[2] - 20);

  /* --------------------------------------------------------------- 相机 */
  function applyCamera() {
    var sinPolar = Math.sin(cam.polar);
    camera.position.set(
      cam.target.x + cam.distance * sinPolar * Math.sin(cam.azimuth),
      cam.target.y + cam.distance * Math.cos(cam.polar),
      cam.target.z + cam.distance * sinPolar * Math.cos(cam.azimuth)
    );
    camera.lookAt(cam.target);
    camera.updateMatrixWorld(true);
  }

  /* 零件自身的包围盒：只量这个网格自己的顶点（不含子零件），逐顶点变换到世界坐标。 */
  function worldBox(mesh) {
    mesh.updateWorldMatrix(true, false);
    var attribute = mesh.geometry.attributes.position;
    var point = new THREE.Vector3();
    var box = new THREE.Box3();
    for (var i = 0; i < attribute.count; i += 1) {
      point.fromBufferAttribute(attribute, i).applyMatrix4(mesh.matrixWorld);
      box.expandByPoint(point);
    }
    return box;
  }

  function visibleBounds() {
    var bounds = new THREE.Box3();
    parts.forEach(function (part) {
      var name = part['零件名'];
      if (!state.visible[name]) {
        return;
      }
      var box = worldBox(meshes[name]);
      if (state.pose === '剖视') {
        if (box.min.x > clipPlane.constant) {
          return;
        }
        box.max.x = Math.min(box.max.x, clipPlane.constant);
      }
      bounds.union(box);
    });
    return bounds;
  }

  function boxCorners(box) {
    var corners = [];
    for (var i = 0; i < 8; i += 1) {
      corners.push(
        new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z)
      );
    }
    return corners;
  }

  function fitCamera() {
    var bounds = visibleBounds();
    if (bounds.isEmpty()) {
      cam.target.set(120, 100, 0);
      cam.distance = 1200;
      applyCamera();
      return;
    }
    cam.target.copy(bounds.getCenter(new THREE.Vector3()));
    var corners = boxCorners(bounds);
    var distance = LIMITS.minDistance;
    for (var step = 0; step < 80; step += 1) {
      cam.distance = distance;
      applyCamera();
      var fits = true;
      for (var i = 0; i < corners.length; i += 1) {
        var projected = corners[i].clone().project(camera);
        if (Math.abs(projected.x) > 0.9 || Math.abs(projected.y) > 0.9 || projected.z > 1) {
          fits = false;
          break;
        }
      }
      if (fits) {
        break;
      }
      distance *= 1.05;
    }
    cam.distance = clamp(distance, LIMITS.minDistance, LIMITS.maxDistance);
    applyCamera();
  }

  function screenBounds() {
    var bounds = visibleBounds();
    var rect = canvas.getBoundingClientRect();
    if (bounds.isEmpty()) {
      return null;
    }
    var result = { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity };
    boxCorners(bounds).forEach(function (corner) {
      var projected = corner.clone().project(camera);
      var x = rect.left + ((projected.x + 1) / 2) * rect.width;
      var y = rect.top + ((1 - projected.y) / 2) * rect.height;
      result.minX = Math.min(result.minX, x);
      result.maxX = Math.max(result.maxX, x);
      result.minY = Math.min(result.minY, y);
      result.maxY = Math.max(result.maxY, y);
    });
    return result;
  }

  /* --------------------------------------------------------- 位置与偏移 */
  function baseLocal(part) {
    var pos = part['位姿']['位置'];
    if (!part['父级']) {
      return [pos[0], pos[1], pos[2]];
    }
    var parentPos = byName[part['父级']]['位姿']['位置'];
    return [pos[0] - parentPos[0], pos[1] - parentPos[1], pos[2] - parentPos[2]];
  }

  function worldOffset(part) {
    return GM.explodeOffset(part['分解向量'], state.explodeMm);
  }

  function applyExplode() {
    parts.forEach(function (part) {
      var name = part['零件名'];
      var local = baseLocal(part);
      var offset = worldOffset(part);
      var parentOffset = part['父级'] ? worldOffset(byName[part['父级']]) : [0, 0, 0];
      meshes[name].position.set(
        local[0] + offset[0] - parentOffset[0],
        local[1] + offset[1] - parentOffset[1],
        local[2] + offset[2] - parentOffset[2]
      );
      meshes[name].rotation.set(part['位姿']['旋转'][0], part['位姿']['旋转'][1], part['位姿']['旋转'][2]);
    });
    root.updateMatrixWorld(true);
  }

  function updateLeaders() {
    parts.forEach(function (part) {
      var name = part['零件名'];
      var line = leaders[name];
      if (!line) {
        return;
      }
      var base = part['位姿']['位置'];
      var offset = worldOffset(part);
      var array = line.geometry.attributes.position.array;
      array[0] = base[0];
      array[1] = base[1];
      array[2] = base[2];
      array[3] = base[0] + offset[0];
      array[4] = base[1] + offset[1];
      array[5] = base[2] + offset[2];
      line.geometry.attributes.position.needsUpdate = true;
      line.visible = state.explodeMm > 0 && state.visible[name];
    });
  }

  function leaderMaxLength() {
    var max = 0;
    Object.keys(leaders).forEach(function (name) {
      var line = leaders[name];
      if (!line.visible) {
        return;
      }
      var attribute = line.geometry.attributes.position;
      var start = new THREE.Vector3(attribute.getX(0), attribute.getY(0), attribute.getZ(0)).applyMatrix4(line.matrixWorld);
      var end = new THREE.Vector3(attribute.getX(1), attribute.getY(1), attribute.getZ(1)).applyMatrix4(line.matrixWorld);
      max = Math.max(max, start.distanceTo(end));
    });
    return max;
  }

  /* ------------------------------------------------------------- 剖切 */
  function updateClip() {
    var x = GM.sectionX(state.sectionS, ASSEMBLY.min[0], ASSEMBLY.max[0]);
    clipPlane.constant = x;
    var active = state.pose === '剖视';
    Object.keys(cutMeshes).forEach(function (name) {
      cutMeshes[name].visible = active && state.visible[name];
    });
    planeGroup.visible = active;
    planeGroup.position.x = x;
  }

  /* --------------------------------------------------------------- 读数 */
  var cutNames = [];
  var visibleCount = parts.length;

  function updateCounts() {
    var x = clipPlane.constant;
    cutNames = [];
    var checked = 0;
    parts.forEach(function (part) {
      if (!state.visible[part['零件名']]) {
        return;
      }
      checked += 1;
      var range = GM.partXRange(part);
      if (range[0] < x && x < range[1]) {
        cutNames.push(part['零件名']);
      }
    });
    /* 可见零件数按实际能看到的算：勾选着、且保留侧（x ≤ 剖切面）还剩有几何体的零件。 */
    visibleCount = parts.filter(function (part) {
      return state.visible[part['零件名']] && GM.partXRange(part)[0] < x;
    }).length;
    if (visibleCount > 0) {
      hintEl.style.display = 'none';
    } else {
      hintEl.style.display = 'flex';
      hintEl.textContent = checked === 0
        ? '当前没有可见零件 · 在右侧零件列表里勾选零件即可显示'
        : '剖切面已把全部零件剖掉 · 把剖切面滑块往回拖即可看到零件';
    }
  }

  function setReadout(key, text) {
    if (readoutEls[key]) {
      readoutEls[key].textContent = text;
    }
  }

  function updateReadouts() {
    setReadout('ratio', GM.ratio(Z[0], Z[1], Z[2], Z[3]).toFixed(3));
    setReadout('a1', GM.centerDistance(MODULE, Z[0], Z[1]).toFixed(1) + ' mm');
    setReadout('a2', GM.centerDistance(MODULE, Z[2], Z[3]).toFixed(1) + ' mm');
    setReadout('pose', state.pose);
    setReadout('explode', state.explodeMm.toFixed(0) + ' mm');
    setReadout('leader', leaderMaxLength().toFixed(1) + ' mm');
    setReadout('sectionX', clipPlane.constant.toFixed(1) + ' mm');
    setReadout('cut', cutNames.length + ' / ' + parts.length);
    setReadout('visible', visibleCount + ' / ' + parts.length);
    explodeOut.textContent = state.explodeMm.toFixed(0) + ' mm';
    sectionOut.textContent = state.sectionS.toFixed(2);
    poseButtons.forEach(function (button) {
      button.classList.toggle('active', button.getAttribute('data-pose') === state.pose);
    });
  }

  function syncSliders() {
    explodeInput.value = String(state.explodeMm);
    sectionInput.value = String(state.sectionS);
  }

  function update(refit) {
    applyExplode();
    updateLeaders();
    updateClip();
    updateCounts();
    updateReadouts();
    if (refit) {
      fitCamera();
    } else {
      applyCamera();
    }
  }

  /* --------------------------------------------------------------- 点选 */
  var raycaster = new THREE.Raycaster();

  function pickAt(clientX, clientY) {
    var rect = canvas.getBoundingClientRect();
    var ndc = new THREE.Vector2(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1
    );
    raycaster.setFromCamera(ndc, camera);
    var targets = parts
      .map(function (part) {
        return meshes[part['零件名']];
      })
      .filter(function (mesh) {
        return mesh.material.visible;
      });
    var hits = raycaster.intersectObjects(targets, true);
    for (var i = 0; i < hits.length; i += 1) {
      var hit = hits[i];
      if (hit.object.userData.role !== 'part') {
        continue;
      }
      if (state.pose === '剖视' && hit.point.x > clipPlane.constant + 1e-6) {
        continue;
      }
      return hit.object.userData.partName;
    }
    return null;
  }

  function formatSize(part) {
    var size = part['尺寸'];
    var bbox = size['包围盒'];
    var text = '包围盒 ' + bbox[0] + '×' + bbox[1] + '×' + bbox[2];
    if (part['几何体'] === '齿轮') {
      text += ' · 齿顶圆 Ø' + size['齿顶圆半径'] * 2 + ' · 齿根圆 Ø' + size['齿根圆半径'] * 2 + ' · 齿宽 ' + size['齿宽'] + ' · 模数 ' + size['模数'];
    } else if (part['几何体'] === '圆柱') {
      text += ' · Ø' + size['半径'] * 2 + ' × ' + size['长度'];
    } else if (part['几何体'] === '端盖') {
      text += ' · 盘 Ø' + size['盘半径'] * 2 + ' × ' + size['盘厚'] + ' · 凸台 Ø' + size['凸台半径'] * 2 + ' × ' + size['凸台厚'];
    } else if (part['几何体'] === '螺栓') {
      text += ' · 头 Ø' + size['头半径'] * 2 + ' × ' + size['头高'] + ' · 杆 Ø' + size['杆半径'] * 2 + ' × ' + size['杆长'];
    } else {
      text += ' · 外形 ' + size['外形'].join('×') + ' · 内腔 ' + size['内腔'].join('×') + ' · 壁厚 ' + size['壁厚'] + ' · 法兰 ' + size['法兰'].join('×');
    }
    return text;
  }

  function renderSelection() {
    selectedBody.textContent = '';
    if (!state.selected) {
      var empty = document.createElement('p');
      empty.className = 'sel-empty';
      empty.setAttribute('data-field', 'empty');
      empty.textContent = '未选中零件：点一下画布里的零件';
      selectedBody.appendChild(empty);
      return;
    }
    var part = byName[state.selected];
    var pose = part['位姿'];
    var degrees = pose['旋转'].map(function (value) {
      return (value * 180 / Math.PI).toFixed(2) + '°';
    });
    var rows = [
      ['name', '零件名', part['零件名']],
      ['parent', '父级', part['父级'] || '（装配体根）'],
      ['kind', '几何体', part['几何体']],
      ['bbox', '尺寸', formatSize(part)],
      ['pose', '位姿', '位置 (' + pose['位置'].join(', ') + ') mm · 旋转 (' + degrees.join(', ') + ')'],
      ['color', '材质色', part['材质色']],
      ['teeth', '齿数', part['齿数'] === null ? '—' : String(part['齿数'])]
    ];
    rows.forEach(function (row) {
      var line = document.createElement('p');
      var label = document.createElement('span');
      label.className = 'sel-label';
      label.textContent = row[1];
      var value = document.createElement('span');
      value.className = 'sel-value';
      value.setAttribute('data-field', row[0]);
      value.textContent = row[2];
      line.appendChild(label);
      line.appendChild(value);
      selectedBody.appendChild(line);
    });
  }

  function select(name) {
    state.selected = name || null;
    parts.forEach(function (part) {
      var material = meshes[part['零件名']].material;
      if (part['零件名'] === state.selected) {
        material.emissive.set(0xff8a3d);
        material.emissiveIntensity = 0.45;
      } else {
        material.emissive.set(0x000000);
        material.emissiveIntensity = 1;
      }
    });
    renderSelection();
  }

  /* ------------------------------------------------------------- 交互 */
  var drag = null;

  canvas.addEventListener('pointerdown', function (event) {
    if (event.button !== 0) {
      return;
    }
    drag = { x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY, moved: false };
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch (error) {
      /* 指针捕获失败不影响拖拽 */
    }
  });

  canvas.addEventListener('pointermove', function (event) {
    if (!drag) {
      return;
    }
    var dx = event.clientX - drag.x;
    var dy = event.clientY - drag.y;
    drag.x = event.clientX;
    drag.y = event.clientY;
    if (Math.abs(event.clientX - drag.startX) + Math.abs(event.clientY - drag.startY) > 4) {
      drag.moved = true;
    }
    cam.azimuth -= dx * 0.008;
    cam.polar = clamp(cam.polar - dy * 0.008, LIMITS.minPolar, LIMITS.maxPolar);
    applyCamera();
  });

  function endDrag(event) {
    if (!drag) {
      return;
    }
    var wasClick = !drag.moved;
    drag = null;
    try {
      canvas.releasePointerCapture(event.pointerId);
    } catch (error) {
      /* 同上 */
    }
    if (wasClick) {
      select(pickAt(event.clientX, event.clientY));
    }
  }

  canvas.addEventListener('pointerup', endDrag);
  canvas.addEventListener('pointercancel', function () {
    drag = null;
  });

  canvas.addEventListener(
    'wheel',
    function (event) {
      event.preventDefault();
      cam.distance = clamp(cam.distance * Math.exp(event.deltaY * 0.0012), LIMITS.minDistance, LIMITS.maxDistance);
      applyCamera();
    },
    { passive: false }
  );

  function setPose(name) {
    var preset = POSES[name];
    state.pose = name;
    state.explodeMm = preset.explode;
    state.sectionS = preset.section;
    cam.azimuth = preset.azimuth;
    cam.polar = preset.polar;
    syncSliders();
    update(true);
  }

  poseButtons.forEach(function (button) {
    button.addEventListener('click', function () {
      setPose(button.getAttribute('data-pose'));
    });
  });

  explodeInput.addEventListener('input', function () {
    state.explodeMm = parseFloat(explodeInput.value);
    if (state.pose !== '分解') {
      state.pose = '分解';
      state.sectionS = 0;
    }
    syncSliders();
    update(true);
  });

  sectionInput.addEventListener('input', function () {
    state.sectionS = parseFloat(sectionInput.value);
    if (state.pose !== '剖视') {
      state.pose = '剖视';
      state.explodeMm = 0;
    }
    syncSliders();
    update(true);
  });

  /* 显隐只关掉这个零件自己的材质：父零件隐藏时子零件照常显示（隐藏箱体即可看见内部）。 */
  function setVisibility(name, on) {
    state.visible[name] = !!on;
    meshes[name].material.visible = !!on;
  }

  function syncCheckboxes() {
    Array.prototype.forEach.call(listEl.querySelectorAll('input[data-part]'), function (input) {
      input.checked = !!state.visible[input.getAttribute('data-part')];
    });
  }

  parts.forEach(function (part) {
    var name = part['零件名'];
    var label = document.createElement('label');
    label.className = 'part-item';
    var input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = true;
    input.setAttribute('data-part', name);
    input.addEventListener('change', function () {
      setVisibility(name, input.checked);
      update(false);
    });
    var text = document.createElement('span');
    text.textContent = name;
    label.appendChild(input);
    label.appendChild(text);
    listEl.appendChild(label);
  });

  showAllBtn.addEventListener('click', function () {
    parts.forEach(function (part) {
      setVisibility(part['零件名'], true);
    });
    syncCheckboxes();
    update(false);
  });

  hideAllBtn.addEventListener('click', function () {
    parts.forEach(function (part) {
      setVisibility(part['零件名'], false);
    });
    syncCheckboxes();
    update(false);
  });

  /* --------------------------------------------------------------- 尺寸 */
  function resize() {
    var width = viewEl.clientWidth;
    var height = viewEl.clientHeight;
    if (!width || !height) {
      return;
    }
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    fitCamera();
  }

  window.addEventListener('resize', resize);

  /* --------------------------------------------------------- 状态导出 */
  function webglInfo() {
    var gl = renderer.getContext();
    var debug = gl.getExtension('WEBGL_debug_renderer_info');
    return {
      version: gl.getParameter(gl.VERSION),
      isWebGL2: typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext,
      renderer: debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
      contextLost: gl.isContextLost()
    };
  }

  function measureTeeth(mesh, part) {
    if (part['几何体'] !== '齿轮') {
      return null;
    }
    var attribute = mesh.geometry.attributes.position;
    var tip = part['尺寸']['齿顶圆半径'];
    var seen = {};
    var count = 0;
    for (var i = 0; i < attribute.count; i += 1) {
      var x = attribute.getX(i);
      var y = attribute.getY(i);
      if (Math.abs(Math.sqrt(x * x + y * y) - tip) > 1e-4) {
        continue;
      }
      var key = x.toFixed(4) + ',' + y.toFixed(4);
      if (!seen[key]) {
        seen[key] = true;
        count += 1;
      }
    }
    return count / 2;
  }

  function partInfo(part) {
    var name = part['零件名'];
    var mesh = meshes[name];
    var box = worldBox(mesh);
    var position = new THREE.Vector3();
    mesh.getWorldPosition(position);
    var base = part['位姿']['位置'];
    return {
      name: name,
      kind: mesh.userData.kind,
      parentName: mesh.parent ? mesh.parent.name : null,
      geometryType: mesh.geometry.type,
      materialType: mesh.material.type,
      color: mesh.material.color.getHexString(),
      emissive: mesh.material.emissive.getHexString(),
      teethFromGeometry: measureTeeth(mesh, part),
      visible: mesh.material.visible,
      box: [box.min.x, box.min.y, box.min.z, box.max.x, box.max.y, box.max.z],
      worldPosition: [position.x, position.y, position.z],
      offset: [position.x - base[0], position.y - base[1], position.z - base[2]]
    };
  }

  function getState() {
    var geometryTypes = {};
    var materialTypes = {};
    var lightTypes = {};
    var partMeshCount = 0;
    scene.traverse(function (object) {
      if (object.isMesh && object.userData.role === 'part') {
        partMeshCount += 1;
        geometryTypes[object.geometry.type] = (geometryTypes[object.geometry.type] || 0) + 1;
        materialTypes[object.material.type] = (materialTypes[object.material.type] || 0) + 1;
      }
      if (object.isLight) {
        lightTypes[object.type] = (lightTypes[object.type] || 0) + 1;
      }
    });
    var bounds = visibleBounds();
    return {
      ready: true,
      three: THREE.REVISION,
      pose: state.pose,
      explodeMm: state.explodeMm,
      sectionS: state.sectionS,
      sectionX: clipPlane.constant,
      cutNames: cutNames.slice(),
      cutCount: cutNames.length,
      visibleCount: visibleCount,
      selected: state.selected,
      emptyHintVisible: hintEl.style.display !== 'none',
      camera: {
        azimuth: cam.azimuth,
        polar: cam.polar,
        distance: cam.distance,
        target: [cam.target.x, cam.target.y, cam.target.z],
        limits: LIMITS
      },
      webgl: webglInfo(),
      parts: parts.length,
      meshes: partMeshCount,
      geometryTypes: geometryTypes,
      materialTypes: materialTypes,
      lightTypes: lightTypes,
      partInfo: parts.map(partInfo),
      leaderMax: leaderMaxLength(),
      leaderCount: Object.keys(leaders).filter(function (name) {
        return leaders[name].visible;
      }).length,
      bounds: bounds.isEmpty() ? null : [bounds.min.x, bounds.min.y, bounds.min.z, bounds.max.x, bounds.max.y, bounds.max.z],
      screenBounds: screenBounds(),
      drawCalls: renderer.info.render.calls
    };
  }

  function screenPointOf(name) {
    var mesh = meshes[name];
    if (!mesh) {
      return null;
    }
    var box = worldBox(mesh);
    var center = box.getCenter(new THREE.Vector3());
    var size = box.getSize(new THREE.Vector3());
    var rect = canvas.getBoundingClientRect();
    var candidates = [center];
    [-0.3, 0.3].forEach(function (factor) {
      candidates.push(new THREE.Vector3(center.x + factor * size.x, center.y, center.z));
      candidates.push(new THREE.Vector3(center.x, center.y + factor * size.y, center.z));
      candidates.push(new THREE.Vector3(center.x, center.y, center.z + factor * size.z));
    });
    var fallback = null;
    for (var i = 0; i < candidates.length; i += 1) {
      var projected = candidates[i].clone().project(camera);
      var x = rect.left + ((projected.x + 1) / 2) * rect.width;
      var y = rect.top + ((1 - projected.y) / 2) * rect.height;
      if (x < rect.left + 2 || x > rect.right - 2 || y < rect.top + 2 || y > rect.bottom - 2) {
        continue;
      }
      if (!fallback) {
        fallback = { x: x, y: y, hit: false };
      }
      if (pickAt(x, y) === name) {
        return { x: x, y: y, hit: true };
      }
    }
    return fallback;
  }

  hook.getState = getState;
  hook.screenPointOf = screenPointOf;

  /* --------------------------------------------------------------- 启动 */
  resize();
  syncSliders();
  select(null);
  update(true);
  hook.ready = true;

  function frame() {
    renderer.render(scene, camera);
    window.requestAnimationFrame(frame);
  }
  window.requestAnimationFrame(frame);
})();
