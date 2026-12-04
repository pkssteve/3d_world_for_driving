import * as THREE from "three";

// Height, half-width along the plaza, and half-depth in meters.
const profile = [
  [0, 37.5, 34.5], [45, 36.7, 33.8], [105, 34.8, 32.5],
  [171, 32.1, 30.1], [240, 28.6, 27.4], [312, 24.1, 23.3],
  [380, 19.3, 19.3], [444, 14.2, 15.5], [494, 10.4, 12],
  [520, 8.4, 10.1],
];

function shellGeometry(positions, indices, coordinates) {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("uv", new THREE.Float32BufferAttribute(coordinates, 2));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function glassMaterial() {
  const glass = new THREE.MeshStandardMaterial({
    color: 0x7698aa, metalness: .22, roughness: .32, vertexColors: false, side: THREE.DoubleSide,
  });
  glass.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader.replace("#include <common>",
      "#include <common>\nvarying vec2 towerFacade;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\ntowerFacade = uv;");
    shader.fragmentShader = shader.fragmentShader.replace("#include <common>", `#include <common>
      varying vec2 towerFacade;
      float mullion(float line) {
        float aa = fwidth(line);
        float edge = abs(fract(line + .5) - .5);
        return (1. - smoothstep(.055, .055 + aa, edge)) * (1. - smoothstep(.2, .58, aa));
      }`).replace("#include <color_fragment>", `#include <color_fragment>
      float floorLine = mullion(towerFacade.y / 4.50);
      float upright = mullion(towerFacade.x * 76.);
      float groove = 1. - smoothstep(.004, .013, abs(fract(towerFacade.x * 2. + .5) - .5));
      diffuseColor.rgb *= 1. - .15 * floorLine - .17 * upright - .26 * groove;
      diffuseColor.rgb *= mix(.82, 1.15, smoothstep(0., 528., towerFacade.y));`);
  };
  glass.customProgramCacheKey = () => "lotte-world-tower-facade";
  return glass;
}

function section(y, rx, rz, a) {
  const exponent = .72 + .22 * y / 555;
  const s = Math.sin(a), c = Math.cos(a);
  const x = rx * Math.sign(s) * Math.abs(s) ** exponent;
  const seam = .85 * Math.exp(-(s * s) * 750);
  const z = Math.sign(c) * (rz * Math.abs(c) ** exponent - seam);
  return [x, y, z];
}

function body() {
  const count = 72, stride = count + 1;
  const offsets = [...profile, [526, 8.0, 9.8]];
  const positions = [], indices = [], coordinates = [];
  offsets.forEach(([y, rx, rz], i) => {
    for (let j = 0; j <= count; j++) {
      positions.push(...section(y, rx, rz, j * Math.PI * 2 / count));
      coordinates.push(j / count, y);
      if (!i || j === count) continue;
      const a = (i - 1) * stride + j, b = i * stride + j;
      indices.push(a, a + 1, b + 1, a, b + 1, b);
    }
  });
  return shellGeometry(positions, indices, coordinates);
}

function crown(side) {
  const count = 20, stride = count + 1;
  const rows = [[526, 8.0, 9.8, .10], [535, 7.6, 9.15, 1.75],
    [546, 7.05, 8.40, 3.15], [side > 0 ? 555 : 554.4, 6.6, 7.9, 3.85]];
  const positions = [], indices = [], coordinates = [];
  rows.forEach(([y, rx, rz, gap], i) => {
    for (let j = 0; j <= count; j++) {
      const a = j * Math.PI / count;
      const [x, , z] = section(y, rx, rz, a);
      positions.push(side * (gap * .5 + (1 - gap * .5 / rx) * x), y, z);
      coordinates.push(side > 0 ? a / (2 * Math.PI) : 1 - a / (2 * Math.PI), y);
      if (!i || j === count) continue;
      const lo = (i - 1) * stride + j, hi = i * stride + j;
      indices.push(lo, lo + 1, hi + 1, lo, hi + 1, hi);
    }
    if (i) {
      const lo = (i - 1) * stride, hi = i * stride;
      indices.push(lo, hi, hi + count, lo, hi + count, lo + count);
    }
  });
  const top = (rows.length - 1) * stride;
  for (let j = 1; j < count; j++) indices.push(top, top + j + 1, top + j);
  if (side < 0) {
    for (let i = 0; i < indices.length; i += 3) [indices[i + 1], indices[i + 2]] = [indices[i + 2], indices[i + 1]];
  }
  return shellGeometry(positions, indices, coordinates);
}

export function lotteWorldTower(landmark) {
  const group = new THREE.Group();
  group.name = "Lotte World Tower";
  group.position.set(...landmark.position);
  group.rotation.y = -2.47; // Align the seam towards the historic city center.
  const material = glassMaterial();
  const shaft = new THREE.Mesh(body(), material);
  shaft.name = "Tapered glass shaft";
  group.add(shaft);
  for (const side of [-1, 1]) {
    const fin = new THREE.Mesh(crown(side), material);
    fin.name = side > 0 ? "Crown east fin" : "Crown west fin";
    group.add(fin);
  }
  return group;
}

export function lotteTowerView(landmark) {
  const [x, y, z] = landmark.position;
  const dx = -498, dz = -624, dy = landmark.height * .45;
  return { position: [x + dx, y + dy, z + dz], yaw: Math.atan2(-dx, dz), pitch: 0 };
}
