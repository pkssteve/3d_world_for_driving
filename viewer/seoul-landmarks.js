import * as THREE from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { apartmentPlaque, civicLandmark } from "./seoul-civic-landmarks.js";
import { munjeongFacade, munjeongWalls, munjeongView } from "./munjeong-geonyeong.js";

const cube = new THREE.BoxGeometry(1, 1, 1);
const stone = finish("#aba8a0"), lightStone = finish("#dbd2bf"), roof = finish("#34504f");
const glass = finish("#507e91", .39), blueGlass = finish("#6d9caa", .42);
const trim = finish("#d5dad7"), asphalt = finish("#62696b"), terra = finish("#b47751");
const lawn = finish("#719652"), sand = finish("#bc8e6c"), dark = finish("#424c4f");
const copper = finish("#986d4e");
const crowns = { terrace: .75, rim: 1.5, frame: 2.7, portal: 4.1, ribbon: 1.7 };

function finish(color, roughness = .82) {
  return new THREE.MeshStandardMaterial({ color, roughness, metalness: roughness < .5 ? .12 : 0 });
}

function block(parent, material, x, y, z, sx, sy, sz) {
  const mesh = new THREE.Mesh(cube, material);
  mesh.position.set(x, y, z);
  mesh.scale.set(sx, sy, sz);
  parent.add(mesh);
  return mesh;
}

function cylinder(parent, material, x, y, z, rx, sy, rz, top = 1) {
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(top, 1, 1, 32), material);
  mesh.position.set(x, y, z);
  mesh.scale.set(rx, sy, rz);
  parent.add(mesh);
  return mesh;
}

function repeatedBlocks(parent, material, rows) {
  if (!rows.length) return;
  const mesh = new THREE.InstancedMesh(cube, material, rows.length);
  const item = new THREE.Object3D();
  rows.forEach(([x, y, z, w, h, d, heading = 0], i) => {
    item.position.set(x, y, z);
    item.rotation.y = heading;
    item.scale.set(w, h, d);
    item.updateMatrix();
    mesh.setMatrixAt(i, item.matrix);
  });
  mesh.computeBoundingSphere();
  parent.add(mesh);
}

function profileMesh(group, outline, material, depth, z = 0) {
  const shape = new THREE.Shape();
  outline.forEach(([x, y], i) => i ? shape.lineTo(x, y) : shape.moveTo(x, y));
  shape.closePath();
  const geometry = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false });
  geometry.translate(0, 0, z - depth / 2);
  group.add(new THREE.Mesh(geometry, material));
}

function panels(group, x, z, width, depth, h, pattern = 4, material = glass) {
  const panes = [];
  const count = Math.max(2, Math.floor(width / pattern));
  const layers = Math.max(1, Math.round(h / 3.3));
  for (let level = 0; level < layers; level++) {
    const y = (level + .57) * h / layers;
    for (let i = 0; i < count; i++) {
      const offset = ((i + .5) / count - .5) * width;
      if (Math.abs(offset) < 2.1 && level === 0) continue;
      for (const side of [-1, 1]) panes.push([x + offset, y, z + side * (depth / 2 + .055),
        width / count * .66, h / layers * .49, .12]);
    }
  }
  repeatedBlocks(group, material, panes);
}

function school(group, model, size) {
  const [w, d, h] = size;
  // The source tile specifies the main classroom block's measured footprint and direction.
  const first = model === "elementary";
  const wall = first ? lightStone : finish("#c2bab1");
  block(group, wall, 0, h / 2, 0, w, h, d);
  block(group, first ? terra : roof, 0, h + .32, 0, w + .6, .64, d + .55);
  const rows = [];
  const floorCount = Math.round(h / 3.4);
  for (let floor = 1; floor < floorCount; floor++) rows.push([0, floor * h / floorCount, 0, w+.18, .16, d+.18]);
  repeatedBlocks(group, trim, rows);
  panels(group, 0, 0, w, d, h, 3.9);
  block(group, dark, 0, 1.8, d/2 + .05, 5.3, 3.6, .18);
  block(group, first ? terra : roof, 0, 4, d/2 + 2, 8.2, .28, 4);
  for (const side of [-1, 1]) block(group, lightStone, side * 3.5, 2, d/2 + 3.65, .35, 4, .35);
}

function underwood(group, size) {
  const [w, d, h] = size;
  block(group, stone, 0, h / 2, 0, w, h, d);
  const mainRoof = new THREE.Group();
  profileMesh(mainRoof, [[-d/2-.5,h],[0,h+3],[d/2+.5,h]], roof, w+1);
  mainRoof.rotation.y = Math.PI / 2;
  group.add(mainRoof);
  for (const side of [-1, 1]) {
    const x = side*w*.37, dw = w*.19;
    block(group, stone, x, h/2, d*.07, dw, h, d*1.17);
    profileMesh(group, [[x-dw*.55,h],[x,h+5],[x+dw*.55,h]], roof, d*1.24, d*.07);
  }
  const towerH = h * 1.93;
  block(group, stone, 0, towerH/2, d*.04, w*.18, towerH, d*.69);
  block(group, dark, 0, 3, d*.398, w*.078, 5.7, .16);
  for (const x of [-1,1]) for (const z of [-1,1]) {
    block(group, lightStone, x*w*.078, towerH+.41, z*d*.31+d*.04, 1.4, 1.4, 1.4);
  }
  panels(group, 0, 0, w, d, h, 4, finish("#485b57"));
  repeatedBlocks(group, glass, [[-.9,towerH-4,d*.387,.8,3.1,.13],[.9,towerH-4,d*.387,.8,3.1,.13]]);
}

function coex(group, size) {
  const [w, d, h] = size;
  block(group, stone, 0, h*.46, 0, w, h*.92, d);
  block(group, trim, 0, h*.97, 0, w, h*.09, d);
  block(group, dark, 0, h*.52, d*.48, w*.94, h*.72, d*.12);
  block(group, glass, 0, h*.46, d*.556, w*.47, h*.68, d*.18);
  block(group, trim, 0, h*.80, d*.56, w*.52, .9, d*.2);
  for (const side of [-1,1]) {
    block(group, blueGlass, side*w*.31, h*.47, d*.548, w*.15, h*.68, d*.13);
    block(group, trim, side*w*.31, h*.76, d*.565, w*.17, .8, d*.17);
  }
  const mullions = [];
  for (let x = -w*.22; x <= w*.23; x += 3.2) mullions.push([x, h*.46, d*.646, .23, h*.68, .2]);
  repeatedBlocks(group, trim, mullions);
  block(group, lightStone, 0, 1.65, d*.65, w*.38, .23, 7);
}

function gtTower(group, size) {
  const [w, d, h] = size;
  const positions = [], indices = [], colors = [];
  const levels = 28, edges = 28;
  for (let j = 0; j <= levels; j++) {
    const y = j / levels * h;
    const sway = Math.sin(j * .29) * w * .085, tighten = 1 + Math.sin(j*.57)*.075;
    for (let k = 0; k < edges; k++) {
      const a = k / edges * Math.PI * 2;
      const sn = Math.sin(a), cs = Math.cos(a);
      positions.push(sway + Math.sign(sn) * Math.abs(sn) ** .36 * w * .5 * tighten,
        y, Math.sign(cs) * Math.abs(cs) ** .36 * d*.5);
      const band = k % 4 === 0 ? .75 : 1;
      colors.push(.30*band, .58*band, .65*band);
      if (j) {
        const n = j*edges+k, m = j*edges + (k+1)%edges;
        indices.push(n-edges, m-edges, m, n-edges, m, n);
      }
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  group.add(new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ vertexColors:true, roughness:.37, side:THREE.DoubleSide })));
  block(group, roof, 0, h - .025, 0, w*.90, .20, d*.91);
  block(group, lightStone, 0, 1, 0, w*1.12, 2, d*1.09);
}

function ring(group, material, centerX, centerZ, a, b, inner, outer, y, depthScale = 1) {
  const positions = [], indices = [];
  const pieces = Math.max(3, Math.ceil((b-a)*10));
  for (let j = 0; j <= pieces; j++) {
    const q = a + (b-a)*j/pieces;
    for (const r of [inner,outer]) positions.push(centerX + Math.sin(q)*r,y,centerZ + Math.cos(q)*r*depthScale);
    if (j) {
      const i = j*2;
      indices.push(i-2, i, i+1, i-2, i+1, i-1);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions,3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  const face = material.clone();
  face.side = THREE.DoubleSide;
  group.add(new THREE.Mesh(geometry, face));
}

function baseball(group) {
  cylinder(group, lawn, 0, .52, 0, 100, .70, 91);
  const bowl = [-Math.PI*.92, Math.PI*.92];
  const seatColors = [finish("#6b879d"),finish("#778b70"),finish("#abc4d1")];
  for (let j = 0; j < 12; j++) {
    ring(group, j % 3 === 1 ? seatColors[j%3] : seatColors[0], 0, 0, ...bowl, 97+j*1.35, 99+j*1.35, 2+j*1.16,.92);
  }
  for (let j = 0; j < 5; j++) ring(group, stone, 0, 0, ...bowl, 110+j*.8, 114+j*.7, 12+j*1.28,.92);
  // Home plate is to the south, facing the outfield.
  const diamond = block(group, sand, 0, .92, 18.6, 28, .09, 28);
  diamond.rotation.y = Math.PI/4;
  cylinder(group, sand, 0, .95, 19.6, 4.8, .1, 4.8);
  for (const [x,z] of [[0,38],[19.4,18.6],[0,-.8],[-19.4,18.6]]) {
    block(group, lightStone, x, 1.02, z, 1.2, .1, 1.2).rotation.y = Math.PI/4;
  }
  for (const side of [-1,1]) {
    block(group, trim, side * 35.355, .925, 2.645, .18, .045, 100).rotation.y = -side * Math.PI/4;
  }
  for (const angle of [-2.47,-1.25,1.25,2.47]) {
    const x=Math.sin(angle)*116,z=Math.cos(angle)*109;
    cylinder(group, dark, x, 16.5, z, .51, 33, .51, .7);
    block(group, trim, x, 33.1, z, 8.3, 3.2, 1).rotation.y = angle;
  }
  block(group, roof, 0, 12.5, -106, 29, 10, 3);
}

function peaceGate(group) {
  block(group, lightStone, 0, .32, 0, 76, .64, 62);
  for (const side of [-1,1]) {
    const x = side*13.2;
    profileMesh(group, [[x-5.3,.6],[x+5.3,.6],[x+4.0,17.5],[x-3.4,17.5]], lightStone, 10.2);
  }
  profileMesh(group, [[-31,24],[-24,21],[-13,17.9],[0,16.6],[13,17.9],[24,21],[31,24],
    [31,22.0],[24,19.1],[13,16.1],[0,14.7],[-13,16.1],[-24,19.1],[-31,22]], trim, 37);
  profileMesh(group, [[-30,22.1],[-13,16.1],[0,14.7],[13,16.1],[30,22.1],
    [30,21.8],[13,15.85],[0,14.45],[-13,15.85],[-30,21.8]], copper, 11.4);
  const pillars = [];
  for (let j=0;j<15;j++) for (const side of [-1,1]) pillars.push([side*35,2.2,-27+j*3.8,.62,4.3,.66]);
  repeatedBlocks(group, copper, pillars);
}

function childrenPavilion(group, size) {
  const [w, d, h] = size;
  const octagon = (paint, x, y, z, width, height, depth, top = 1) => {
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(top, 1, 1, 8, 1, false, Math.PI/8), paint);
    mesh.position.set(x,y,z);
    mesh.scale.set(width/2,height,depth/2);
    group.add(mesh);
  };
  octagon(stone, 0, .55, 0, w, 1.1, d);
  for (const [y, scale] of [[2.6,.95],[h*.55,.68]]) {
    octagon(blueGlass, 0, y, 0, w*scale, 3.2, d*scale);
    octagon(terra, 0, y+1.8, 0, w*scale*1.16, 1.0, d*scale*1.16, .94);
    for (let i=0; i<8; i++) {
      const a=(i+.5)*Math.PI/4;
      block(group, copper, Math.sin(a)*w*scale*.51, y-.1, Math.cos(a)*d*scale*.51, .58, 3.3, .58);
    }
  }
  octagon(roof, 0, h*.79, 0, w*.81, h*.2, d*.81, .47);
  octagon(roof, 0, h*.91, 0, w*.39, h*.13, d*.39, .10);
}

function floatingIslands(group, size) {
  const [w, d, h] = size;
  cylinder(group, lightStone, 0, .65, 0, w*.52, 1.30, d*.54);
  cylinder(group, glass, 0, h*.41, 0, w*.47, h*.70, d*.48, .83);
  const canopy = new THREE.Mesh(new THREE.SphereGeometry(1, 32, 12), trim);
  canopy.scale.set(w*.51,h*.26,d*.49);
  canopy.position.y=h*.77;
  group.add(canopy);
  cylinder(group, blueGlass, 0, h*.80, 0, w*.48, .56, d*.45);
}

const BUILDERS = {
  elementary:school, middle:school, underwood, coex, gt:gtTower, baseball,
  "peace-gate":peaceGate, "children-pavilion":childrenPavilion, "floating-island":floatingIslands,
};

function residence(group, item, heightAt) {
  const munjeong = item.id === "munjeong-geonyeong";
  const [walls, windows, accent] = item.palette.map(color => finish(color));
  const balconies = [], panes = [], dividers = [], shells = [];
  const flora = new THREE.Group();
  const [originX,,originZ] = item.position;
  for (const tower of item.towers) {
    const [x,z] = tower.offset;
    const shape = new THREE.Shape();
    tower.ring.forEach(([px,pz], i) => i ? shape.lineTo(px,-pz) : shape.moveTo(px,-pz));
    shape.closePath();
    const { height:h, levels } = tower;
    const ground = heightAt(originX+x,originZ+z)-heightAt(originX,originZ);
    if (!munjeong) apartmentPlaque(group,item,tower,x,ground,z);
    const geometry = new THREE.ExtrudeGeometry(shape, { depth:h+1, bevelEnabled:false });
    geometry.rotateX(-Math.PI/2);
    geometry.translate(x,ground-1,z);
    shells.push(geometry);
    if (munjeong) continue;
    const crownHeight = crowns[item.crown] ?? 1.5;
    const [w,d] = tower.size;
    const top = block(group, accent, x, ground+h+crownHeight/2, z, w*.54,crownHeight,d*.53);
    top.rotation.y = tower.yaw;
    if (item.crown === "frame" || item.crown === "ribbon") {
      const box = block(group, windows, x, ground+h+crownHeight-.3, z, w*.46,1.6,d*.46);
      box.rotation.y = tower.yaw;
    }
    if (item.crown === "portal") {
      const portal = new THREE.Group();
      portal.position.set(x,ground+h,z);
      portal.rotation.y=tower.yaw;
      for (const side of [-1,1]) {
        block(portal, accent, side*w*.27, 2.9, d*.18, 1.25, 5.8, 1.25);
      }
      block(portal, accent, 0, 5.65, d*.18, w*.58, .72, 1.24);
      group.add(portal);
    }
    for (let vertex=0; vertex<tower.ring.length; vertex++) {
      const [x0,z0] = tower.ring[vertex], [x1,z1] = tower.ring[(vertex+1)%tower.ring.length];
      const dx=x1-x0, dz=z1-z0, length=Math.hypot(dx,dz);
      if (length<3.4) continue;
      const angle=Math.atan2(-dz,dx), nx=dz/length, nz=-dx/length;
      const columns=Math.max(1,Math.round(length/item.bay));
      const pitch=length/columns, levelHeight=h/levels;
      for (let floor=0; floor<levels; floor++) {
        const y=ground+(floor+.6)*levelHeight;
        if (floor%item.bands===0) balconies.push([x+(x0+x1)/2+nx*.13,y-levelHeight*.29,
          z+(z0+z1)/2+nz*.13,length-.12,.16,.28,angle]);
        for (let col=0; col<columns; col++) {
          const t=(col+.5)/columns;
          panes.push([x+x0+dx*t+nx*.034,y,z+z0+dz*t+nz*.034,
            pitch*item.glaze,levelHeight*(item.glaze>.8?.82:.59),.10,angle]);
        }
      }
      if (item.crown !== "terrace") for (const t of item.crown==="portal"?[.18,.38,.62,.82]:[.17]) {
        const width = item.crown==="portal"?.68:.30;
        dividers.push([x+x0+dx*t+nx*.12,ground+h*.52,z+z0+dz*t+nz*.12,width,h*.94,.34,angle]);
      }
    }
  }
  group.add(new THREE.Mesh(mergeGeometries(shells), munjeong ? munjeongWalls : walls));
  for (const geometry of shells) geometry.dispose();
  if (munjeong) {
    munjeongFacade(group, item.towers, (x,z) => heightAt(originX+x,originZ+z)-heightAt(originX,originZ), repeatedBlocks);
    return;
  }
  repeatedBlocks(flora, windows, panes);
  repeatedBlocks(flora, accent, balconies);
  repeatedBlocks(flora, accent, dividers);
  flora.name = "Detail";
  group.add(flora);
}

export function createSeoulLandmark(item, heightAt = () => 0) {
  const builder = BUILDERS[item.model];
  const custom = builder || item.model === "residential" ? null : civicLandmark(item);
  if (!builder && !custom && item.model !== "residential") throw new Error(`Unknown landmark model ${item.model}`);
  const group = custom ?? new THREE.Group();
  group.name = item.name;
  group.position.set(...item.position);
  // Residential outlines and tower offsets already use projected city axes.
  group.rotation.y = item.model === "residential" ? 0 : item.yaw;
  if (item.model === "residential") residence(group, item, heightAt);
  else if (builder === school) builder(group, item.model, item.size);
  else if (builder) builder(group, item.size);
  group.userData.radius = item.range ?? 2850;
  return group;
}

export function seoulLandmarkView(item) {
  if (item.id === "munjeong-geonyeong") return munjeongView(item);
  const [x, , z] = item.position;
  const radius = item.viewDistance ?? Math.max(105, item.size[0] * 1.95);
  const angle = item.yaw + (item.viewAngle ?? .20);
  const dx = Math.sin(angle)*radius, dz = Math.cos(angle)*radius;
  const altitude = Math.max(19, (item.size[2] ?? 15) * .85 + radius * .11);
  return { position: [x+dx, altitude, z+dz], yaw: Math.atan2(-dx, dz),
    pitch: Math.atan2(.42 * (item.size[2] ?? 15)-altitude, radius) };
}

export function retainSkylineDetail(group) {
  const finishes = new Map();
  group.traverse(mesh => {
    if (!mesh.isMesh) return;
    const original = mesh.material;
    if (!finishes.has(original)) {
      const material = original.clone();
      material.onBeforeCompile = (shader, renderer) => {
        original.onBeforeCompile(shader, renderer);
        shader.fragmentShader = shader.fragmentShader.replace("#include <fog_fragment>", `
          #ifdef USE_FOG
            float skylineHaze = smoothstep(fogNear, fogFar, vFogDepth) * 0.63;
            gl_FragColor.rgb = mix(gl_FragColor.rgb, fogColor, skylineHaze);
          #endif
        `);
      };
      material.customProgramCacheKey = () => original.customProgramCacheKey() + ":skyline";
      finishes.set(original, material);
    }
    mesh.material = finishes.get(original);
  });
}
