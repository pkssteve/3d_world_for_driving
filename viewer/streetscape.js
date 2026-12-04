import * as THREE from "three";
import { advanceMotion, carPose, createMotion, pedestrianPose, pedestrianSignalFacing, roadPose, signalPostPose } from "./traffic-motion.js";
import { pedestrianProfile } from "./pedestrian-profile.js";

const cube = new THREE.BoxGeometry(1, 1, 1);
const cylinder = new THREE.CylinderGeometry(1, 1, 1, 10);
const sphere = new THREE.IcosahedronGeometry(1, 1);
const material = color => new THREE.MeshStandardMaterial({ color, roughness: .78 });
const dark = material("#222d31");
const pole = material("#7c8d89");
const glass = material("#526e80");
const shoes = material("#3c4347");
const skin = material("#a77052");
const hair = material("#403732");
const grayHair = material("#a1a2a3");
const bodies = ["#dce3e3", "#286381", "#b95643", "#4e555d", "#d8a64b"].map(material);
const clothes = ["#393c60", "#be8752", "#488b7b", "#d2d8d3"].map(material);
const lamps = { red: "#ff3b39", yellow: "#ffca39", green: "#55eb8f" };
const bright = Object.fromEntries(Object.entries(lamps).map(([name, color]) =>
  [name, new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.7 })]));
const unlit = material("#2f3e3d");
const tail = material("#a52226");
const lampWhite = material("#ffeecc");
const pavement = material("#99978b");
const trainingPaint = material("#7aa9e0");

function sidewalk(group, a, b) {
  const dx = b[0] - a[0], dz = b[1] - a[1];
  const patch = piece(group, cube, pavement, [.52, .028, Math.hypot(dx, dz) + .12],
    [(a[0] + b[0]) / 2, .041, (a[1] + b[1]) / 2]);
  patch.rotation.y = Math.atan2(dx, dz);
}

function uturnMarks(group, route, path) {
  for (const marker of route.uturnMarkers ?? []) {
    const gate = route.gates.filter(gate => gate.mode === "uturn")
      .map(gate => ({ gate, pose: roadPose(path, gate.stop + 3) }))
      .sort((a, b) => Math.hypot(a.pose.x - marker[0], a.pose.z - marker[1]) -
        Math.hypot(b.pose.x - marker[0], b.pose.z - marker[1]))[0].gate;
    const mark = new THREE.Group();
    const points = [];
    for (let station = gate.stop + 3; station < gate.clear - .6; station += .45) {
      const { x, z } = roadPose(path, station);
      points.push(new THREE.Vector3(x, .049, z));
    }
    const curve = new THREE.CatmullRomCurve3(points);
    mark.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 30, .065, 5, false), trainingPaint));
    const end = points.at(-1), before = points.at(-2);
    for (const side of [-1, 1]) {
      const arm = piece(mark, cube, trainingPaint, [.12, .018, .58], [end.x, .05, end.z]);
      arm.rotation.y = Math.atan2(end.x - before.x, end.z - before.z) + side * .55;
      arm.position.x -= Math.sin(arm.rotation.y) * .23;
      arm.position.z -= Math.cos(arm.rotation.y) * .23;
    }
    mark.userData.demoMark = true;
    group.add(mark);
  }
}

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

function person(finish, profile) {
  const group = new THREE.Group();
  group.scale.set(profile.width / .4, profile.height / 1.75, profile.width / .4);
  piece(group, cube, finish, [.4, .59, .23], [0, 1.08, 0]);
  piece(group, sphere, skin, [.14, .17, .13], [0, 1.57, .02]);
  piece(group, sphere, profile.senior ? grayHair : hair, [.145, profile.tallHair ? .16 : .093, .134],
    [0, profile.tallHair ? 1.61 : 1.67, profile.tallHair ? -.023 : .01]);
  if (profile.backpack) piece(group, cube, dark, [.28, .39, .19], [0, 1.13, -.18]);
  if (profile.glasses) piece(group, cube, dark, [.22, .029, .034], [0, 1.58, .148]);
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
  return { group, legs, stride: profile.stride };
}

function trafficPost(x, z, heading, crosswalkEnds) {
  const root = new THREE.Group();
  root.position.set(x, .03, z);
  root.rotation.y = heading;
  const arm = 3.8;
  piece(root, cylinder, pole, [.09, 4.89, .09], [0, 2.445, 0]);
  piece(root, cube, pole, [arm, .105, .105], [-arm / 2, 4.89, 0]);
  piece(root, cube, dark, [.70, 1.50, .30], [-arm, 4.89, 0]);
  const heads = Object.keys(lamps).map((color, i) =>
    piece(root, cylinder, bright[color], [.20, .065, .20], [-arm, 5.35 - i * .46, .181]));
  for (const head of heads) head.rotation.x = Math.PI / 2;
  const walkHead = new THREE.Group();
  const walkingDirection = pedestrianSignalFacing(x, z, crosswalkEnds);
  walkHead.rotation.y = (walkingDirection ?? heading) - heading;
  walkHead.position.y = 2.64;
  root.add(walkHead);
  piece(walkHead, cube, dark, [.44, .50, .25], [0, 0, .02]);
  const walk = piece(walkHead, cube, bright.red, [.27, .32, .06], [0, 0, .18]);
  const arrowBox = piece(root, cube, dark, [.7, .38, .30], [-arm, 3.94, 0]);
  const arrow = new THREE.Group();
  arrow.position.set(-arm, 3.94, .17);
  piece(arrow, cube, bright.green, [.28, .050, .026], [.05, 0, 0]);
  for (const side of [-1, 1]) {
    const wing = piece(arrow, cube, bright.green, [.14, .043, .026], [-.082, side * .04, 0]);
    wing.rotation.z = side * .7;
  }
  root.add(arrow);
  return { root, heads, walk, arrowBox, arrow };
}

function decorateIntersection(site, index) {
  const root = new THREE.Group();
  const motion = createMotion(site);
  const cars = motion.cars.map((_, i) => {
    const car = sedan(bodies[(index + i * 2) % bodies.length]);
    root.add(car);
    uturnMarks(root, site.vehicleRoutes[i], motion.cars[i].path);
    return car;
  });
  const sidewalks = new THREE.Group();
  root.add(sidewalks);
  const people = motion.walkers.map((_, i) => {
    const actor = person(clothes[(index + i) % clothes.length], pedestrianProfile(index * 107 + i));
    root.add(actor.group);
    return actor;
  });
  for (const route of site.walkRoutes ?? []) {
    sidewalk(sidewalks, route[0], route[1]);
    sidewalk(sidewalks, route[2], route[3]);
  }
  const crossing = roadPose(motion.path, site.crossStation);
  const posts = [1, -1].map(direction => {
    const { x, z, heading } = signalPostPose(site, crossing, direction);
    const post = trafficPost(x, z, heading, site.walk);
    post.protectedTurn = motion.cars.some(car => car.direction === direction &&
      car.gates.some(gate => gate.mode === "left" || gate.mode === "uturn"));
    post.arrowBox.visible = post.protectedTurn;
    root.add(post.root);
    return post;
  });
  return { root, site, motion, cars, people, posts, sidewalks };
}

function poseIntersection(entry, heightAt) {
  const { motion, cars, people, posts } = entry;
  motion.cars.forEach((car, i) => {
    const pose = carPose(car);
    cars[i].position.set(pose.x, .07 + heightAt(pose.x, pose.z), pose.z);
    cars[i].rotation.y = pose.heading;
  });
  motion.walkers.forEach((walker, i) => {
    const pose = pedestrianPose(walker);
    const actor = people[i];
    actor.group.position.set(pose.x, .063 + heightAt(pose.x, pose.z), pose.z);
    actor.group.rotation.y = Math.atan2(pose.dx, pose.dz);
    const stride = walker.moving ? Math.sin(motion.clock * 11 * actor.stride + i) * .37 : 0;
    actor.legs[0].rotation.x = stride;
    actor.legs[1].rotation.x = -stride;
  });
  for (const post of posts) {
    post.heads.forEach((head, index) => {
      const color = Object.keys(lamps)[index];
      head.material = motion.signal === color ? bright[color] : unlit;
    });
    post.walk.material = motion.walkSignal ? bright.green : bright.red;
    post.arrow.visible = post.protectedTurn && motion.leftSignal;
  }
}

export function trafficLayer(scene, sites) {
  const root = new THREE.Group();
  scene.add(root);
  let heightAt = () => 0;
  // Keep actors resident so moving the camera cannot reset them.
  const entries = sites.map((site, i) => {
    const entry = decorateIntersection(site, i);
    poseIntersection(entry, heightAt);
    root.add(entry.root);
    return entry;
  });
  let elapsed = 0, refresh = Infinity, closest, detailed = true;
  let connected = new Set();
  const crossingMotions = entries.map(entry => entry.motion);
  return {
    set visible(enabled) { root.visible = enabled; },
    set details(enabled) { detailed = enabled; refresh = Infinity; },
    set connectedCrossings(indices) { connected = new Set(indices); refresh = Infinity; },
    set heightAt(sample) {
      heightAt = sample;
      for (const entry of entries) {
        for (const { root: post } of entry.posts) post.position.y = .03 + heightAt(post.position.x, post.position.z);
        for (const path of entry.sidewalks.children) {
          path.position.y = .041 + heightAt(path.position.x, path.position.z);
        }
      }
    },
    get crossingMotions() { return crossingMotions; },
    get closest() { return closest; },
    update(dt, position) {
      if (!sites.length) return false;
      elapsed += dt;
      refresh += dt;
      if (refresh > .25) {
        refresh = 0;
        let distance = 540;
        closest = undefined;
        for (const [index, entry] of entries.entries()) {
          const [x, z] = entry.site.center;
          const range = Math.hypot(x - position.x, position.y, z - position.z);
          entry.root.visible = range < (detailed ? 360 : 180)
            && (detailed || connected.has(index));
          for (const car of entry.cars) car.visible = detailed;
          for (const post of entry.posts) post.root.visible = detailed;
          for (const child of entry.root.children) {
            if (child.userData.demoMark) child.visible = detailed;
          }
          if (range >= distance) continue;
          closest = entry;
          distance = range;
        }
      }
      if (elapsed < 1 / 26) return false;
      for (const entry of entries) {
        advanceMotion(entry.motion, Math.min(elapsed, .1));
        if (root.visible && entry.root.visible) poseIntersection(entry, heightAt);
      }
      elapsed = 0;
      return root.visible && entries.some(entry => entry.root.visible);
    },
  };
}

export function treeLayer(rows, heightAt = () => 0) {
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
    const ground = heightAt(x, z);
    item.position.set(x, ground + height * .26, z);
    item.scale.set(1.15, height * .52, 1.15);
    item.updateMatrix();
    trunks.setMatrixAt(i, item.matrix);
    item.position.y = ground + height * .67;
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
