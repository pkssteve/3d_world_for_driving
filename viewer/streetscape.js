import * as THREE from "three";
import { advanceMotion, createMotion, roadPose } from "./traffic-motion.js";

const cube = new THREE.BoxGeometry(1, 1, 1);
const cylinder = new THREE.CylinderGeometry(1, 1, 1, 10);
const sphere = new THREE.IcosahedronGeometry(1, 1);
const material = color => new THREE.MeshStandardMaterial({ color, roughness: .78 });
const dark = material("#222d31");
const pole = material("#7c8d89");
const glass = material("#526e80");
const shoes = material("#3c4347");
const skin = material("#a77052");
const bodies = ["#dce3e3", "#286381", "#b95643", "#4e555d", "#d8a64b"].map(material);
const clothes = ["#393c60", "#be8752", "#488b7b", "#d2d8d3"].map(material);
const lamps = { red: "#ff3b39", yellow: "#ffca39", green: "#55eb8f" };
const bright = Object.fromEntries(Object.entries(lamps).map(([name, color]) =>
  [name, new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.7 })]));
const unlit = material("#2f3e3d");
const tail = material("#a52226");
const lampWhite = material("#ffeecc");

function piece(parent, geometry, finish, scale, position) {
  const mesh = new THREE.Mesh(geometry, finish);
  mesh.scale.set(...scale);
  mesh.position.set(...position);
  parent.add(mesh);
  return mesh;
}

function sedan(finish) {
  const group = new THREE.Group();
  piece(group, cube, finish, [1.78, .62, 4.25], [0, .66, 0]);
  piece(group, cube, glass, [1.52, .48, 2.03], [0, 1.12, -.19]);
  piece(group, cube, finish, [1.48, .12, 1.93], [0, 1.41, -.25]);
  for (const x of [-.89, .89]) {
    for (const z of [-1.36, 1.36]) {
      const wheel = piece(group, cylinder, dark, [.35, .23, .35], [x, .34, z]);
      wheel.rotation.z = Math.PI / 2;
    }
    piece(group, cube, lampWhite, [.34, .14, .052], [x * .71, .68, 2.14]);
    piece(group, cube, tail, [.34, .15, .052], [x * .71, .70, -2.14]);
  }
  return group;
}

function person(finish) {
  const group = new THREE.Group();
  piece(group, cube, finish, [.4, .59, .23], [0, 1.08, 0]);
  piece(group, sphere, skin, [.14, .17, .13], [0, 1.57, .02]);
  const legs = [-.102, .102].map(x => {
    const joint = new THREE.Group();
    joint.position.set(x, .80, 0);
    group.add(joint);
    piece(joint, cube, shoes, [.14, .74, .15], [0, -.37, .03]);
    return joint;
  });
  for (const x of [-.25, .25]) {
    piece(group, cube, finish, [.12, .52, .15], [x, 1.05, 0]);
  }
  return { group, legs };
}

function trafficPost(x, z, heading) {
  const root = new THREE.Group();
  root.position.set(x, .03, z);
  root.rotation.y = heading;
  piece(root, cylinder, pole, [.09, 4.48, .09], [0, 2.24, 0]);
  piece(root, cube, dark, [.52, 1.15, .30], [0, 4.77, 0]);
  const heads = Object.keys(lamps).map((color, i) =>
    piece(root, cylinder, bright[color], [.138, .053, .138], [0, 5.11 - i * .34, .175]));
  for (const head of heads) head.rotation.x = Math.PI / 2;
  piece(root, cube, dark, [.44, .50, .25], [0, 2.64, .02]);
  const walk = piece(root, cube, bright.red, [.27, .32, .06], [0, 2.64, .18]);
  return { root, heads, walk };
}

function decorateIntersection(site, index) {
  const root = new THREE.Group();
  const motion = createMotion(site);
  const cars = motion.cars.map((_, i) => {
    const car = sedan(bodies[(index + i * 2) % bodies.length]);
    root.add(car);
    return car;
  });
  const people = motion.walkers.map((_, i) => {
    const actor = person(clothes[(index + i) % clothes.length]);
    root.add(actor.group);
    return actor;
  });
  const tr = roadPose(motion.path, site.crossStation);
  const posts = [1, -1].map((direction, i) => {
    const firstOnRight = (-tr.dz * (site.walk[0][0] - tr.x) + tr.dx * (site.walk[0][1] - tr.z)) * direction > 0;
    const end = site.walk[firstOnRight ? 0 : 1];
    const x = end[0] - tr.dx * direction * 1.1;
    const z = end[1] - tr.dz * direction * 1.1;
    const post = trafficPost(x, z, Math.atan2(-tr.dx * direction, -tr.dz * direction));
    if (i === 0 && Math.hypot(site.mount[0] - x, site.mount[1] - z) < 3) {
      post.root.position.x = site.mount[0];
      post.root.position.z = site.mount[1];
    }
    root.add(post.root);
    return post;
  });
  return { root, site, motion, cars, people, posts };
}

function poseIntersection(entry) {
  const { site, motion, cars, people, posts } = entry;
  motion.cars.forEach((car, i) => {
    const pose = roadPose(motion.path, car.distance, car.direction, site.laneOffset);
    cars[i].position.set(pose.x, .07, pose.z);
    cars[i].rotation.y = Math.atan2(pose.dx, pose.dz);
  });
  const [a, b] = site.walk;
  const dx = b[0] - a[0], dz = b[1] - a[1];
  motion.walkers.forEach((walker, i) => {
    const distance = walker.direction > 0 ? walker.progress : 1 - walker.progress;
    const side = (i ? -.52 : .52) / motion.walkLength;
    const actor = people[i];
    actor.group.position.set(a[0] + dx * distance - dz * side, .05, a[1] + dz * distance + dx * side);
    actor.group.rotation.y = Math.atan2(dx * walker.direction, dz * walker.direction);
    const stride = walker.active ? Math.sin(motion.clock * 11) * .37 : 0;
    actor.legs[0].rotation.x = stride;
    actor.legs[1].rotation.x = -stride;
  });
  for (const post of posts) {
    post.heads.forEach((head, index) => {
      const color = Object.keys(lamps)[index];
      head.material = motion.signal === color ? bright[color] : unlit;
    });
    post.walk.material = motion.walkSignal ? bright.green : bright.red;
  }
}

export function trafficLayer(scene, sites) {
  const active = new Map();
  const root = new THREE.Group();
  scene.add(root);
  let elapsed = 0, refresh = Infinity, closest;
  return {
    set visible(enabled) { root.visible = enabled; },
    get closest() { return closest; },
    update(dt, position) {
      if (!root.visible || !sites.length) return false;
      elapsed += dt;
      refresh += dt;
      if (refresh > .25) {
        refresh = 0;
        const nearby = sites.map((site, i) => ({ site, i, distance: Math.hypot(site.center[0] - position.x, site.center[1] - position.z) }))
          .filter(item => item.distance < 540).sort((a, b) => a.distance - b.distance).slice(0, 4);
        const wanted = new Set(nearby.map(item => item.site.id));
        for (const [id, entry] of active) {
          if (!wanted.has(id)) { root.remove(entry.root); active.delete(id); }
        }
        for (const { site, i } of nearby) {
          if (!active.has(site.id)) {
            const entry = decorateIntersection(site, i);
            active.set(site.id, entry);
            root.add(entry.root);
          }
        }
        closest = nearby.length ? active.get(nearby[0].site.id) : undefined;
      }
      if (elapsed < 1 / 26) return false;
      for (const entry of active.values()) {
        advanceMotion(entry.motion, Math.min(elapsed, .1));
        poseIntersection(entry);
      }
      elapsed = 0;
      return active.size > 0;
    },
  };
}

export function treeLayer(rows) {
  const group = new THREE.Group();
  const trunkMaterial = material("#665343");
  const leafMaterial = new THREE.MeshStandardMaterial({ color: "#ffffff", roughness: .94, flatShading: true });
  const trunks = new THREE.InstancedMesh(new THREE.CylinderGeometry(.11, .19, 1, 6), trunkMaterial, rows.length);
  const deciduous = rows.filter(row => row[2] !== 2).length;
  const crowns = new THREE.InstancedMesh(new THREE.IcosahedronGeometry(1), leafMaterial, deciduous);
  const pines = new THREE.InstancedMesh(new THREE.ConeGeometry(1, 2.5, 8), leafMaterial, rows.length - deciduous);
  const item = new THREE.Object3D(), color = new THREE.Color();
  let broad = 0, narrow = 0;
  rows.forEach(([x, z, species], i) => {
    const variation = Math.abs(Math.sin(x * .123 + z * .079));
    const height = 5.1 + variation * 2.7;
    const radius = species === 2 ? 1.45 + variation * .6 : 1.65 + variation * .85;
    item.position.set(x, height * .26, z);
    item.scale.set(1.15, height * .52, 1.15);
    item.updateMatrix();
    trunks.setMatrixAt(i, item.matrix);
    item.position.y = height * .67;
    item.scale.set(radius, height * .35, radius * .88);
    item.rotation.y = variation * 6.28;
    item.updateMatrix();
    const tint = species === 2 ? .27 : species === 1 ? .22 : .30;
    color.setHSL(tint + variation * .035, .32 + variation * .19, .25 + variation * .11);
    const crown = species === 2 ? pines : crowns;
    const index = species === 2 ? narrow++ : broad++;
    crown.setMatrixAt(index, item.matrix);
    crown.setColorAt(index, color);
  });
  group.add(trunks, crowns, pines);
  return group;
}
