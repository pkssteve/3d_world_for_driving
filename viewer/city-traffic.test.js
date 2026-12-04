import { test } from "node:test";
import assert from "node:assert/strict";
import { advanceCityTraffic, approachLeftArrow, approachSignal, continuationLane, createCityTraffic } from "./city-traffic.js";
import { roadPath, roadPose } from "./traffic-motion.js";
import { footprintIndex, trafficFootprint, VEHICLE_TYPES } from "./traffic-footprints.js";

function stoppedConnector() {
  const points = [[0, -45], [0, 0], [0, 29], [0, 86]];
  const data = {
    nodes: points.map(([x,z]) => [x,z,-1]), signals: [],
    profiles: [{ vehicles_per_hour:[0,0,0,0] }],
    edges: [
      [0,1,-1,13.9,0,1,[points[0],points[1]],10,[1]],
      [1,3,-1,13.9,0,1,[points[2],points[3]],10,[2]],
      [3,0,-1,13.9,0,1,[points[3],points[0]],11,[0]],
    ],
  };
  const motion = createCityTraffic(data,"day");
  const car = { seed:1, type:0, edge:0, home:0, lane:0, homeLane:0, station:0, threshold:0,
    active:true, speed:0, next:1, nextLane:0, turn:0, turns:0, x:0, z:0, heading:0,
    connector:roadPath([points[1], points[2]]) };
  motion.nodes[1] = new Set([car]);
  motion.fleet.push(car);
  motion.space.place(car,trafficFootprint(0,0,0,1,VEHICLE_TYPES[0]));
  return { motion, car };
}

test("A cleared green junction restores a stopped vehicle to road speed", () => {
  const { motion, car } = stoppedConnector();
  advanceCityTraffic(motion,5.01);
  assert.equal(car.edge,1);
  assert.equal(car.connector,null);
  assert.ok(car.z>35);
  assert.equal(car.speed,13.9);
  assert.equal(motion.nodes[1],null);
});

test("Acceleration through a green junction still respects vehicle clearance", () => {
  const { motion, car } = stoppedConnector();
  motion.space.place({}, trafficFootprint(0,10,0,1,VEHICLE_TYPES[0]));
  advanceCityTraffic(motion,5.01);
  assert.ok(car.z<5.54);
  assert.ok(car.z>4);
  assert.equal(car.speed,0);
});

function approachingSignal(state, committed = false) {
  const { motion, car } = stoppedConnector();
  motion.data.nodes[1][2] = 0;
  motion.data.signals.push([0,0,2,[],0,0,0]);
  motion.edges[0].phase = 0;
  motion.legacySignals = [{signal:state}];
  motion.nodes[1] = null;
  car.connector = null;
  car.committed = committed;
  car.station = committed ? 43.5 : 26;
  car.z = car.station-45;
  car.speed = 11;
  motion.space.place(car,trafficFootprint(0,car.z,0,1,VEHICLE_TYPES[0]));
  return {motion,car};
}

test("A clear green approach through a narrowing never stops at the line", () => {
  const {motion,car} = approachingSignal("green");
  motion.edges[0].laneCount = 2;
  let lowestSpeed = Infinity;
  for (let tick = 0; tick < 40 && car.edge === 0; tick++) {
    advanceCityTraffic(motion,.20);
    lowestSpeed = Math.min(lowestSpeed,car.speed);
  }
  assert.equal(car.edge,1);
  assert.ok(lowestSpeed > 10);
});

for (const signal of ["yellow","red"]) {
  test(`The bumper stays behind the stop line on ${signal}`, () => {
    const {motion,car} = approachingSignal(signal);
    advanceCityTraffic(motion,5.01);
    assert.equal(car.edge,0);
    assert.ok(car.z+VEHICLE_TYPES[0].length/2 <= -4.6);
    assert.equal(car.speed,0);
  });
}

test("Turns land in the correct directional lane for each road convention", () => {
  const twoWay = { laneCount:3, laneSpacing:3.2 };
  const oneWay = { laneCount:3, laneSpacing:-3.2 };
  assert.equal(continuationLane(twoWay, twoWay, 2, -Math.PI/2),0);
  assert.equal(continuationLane(twoWay, twoWay, 0, Math.PI/2),2);
  assert.equal(continuationLane(twoWay, oneWay, 2, -Math.PI/2),2);
  assert.equal(continuationLane(twoWay, oneWay, 0, Math.PI/2),0);
  assert.equal(continuationLane(oneWay, twoWay, 0, .02),2);
});

test("All four approach lanes clear the surveyed three-lane merge without overlapping", () => {
  // Relative coordinates from the reported Songpa merge. Both inner lanes share
  // the same exit lane and the inside connector crosses the adjacent lane end.
  const data = {
    nodes: [[0,0,-1],[9.57,12.89,-1],[54.8,77.43,-1]], signals:[],
    profiles:[{vehicles_per_hour:[0,0,0,0]}],
    edges:[
      [0,1,-1,10,0,1,[[0,0],[5,14.14]],218842035,[1],4,-3.15],
      [1,2,-1,10,0,1,[[7.19,14.98],[47.92,73.10]],1196780725,[2],3,-3.15],
      [2,0,-1,10,0,1,[[62,80],[10,120],[-10,0]],1,[0]],
    ],
  };
  const motion = createCityTraffic(data,"day");
  for (let lane=0;lane<4;lane++){
    const path=roadPath(data.edges[0][6]);
    const pose=roadPose(path,4);
    const x=pose.x+pose.dz*lane*3.15, z=pose.z-pose.dx*lane*3.15;
    const car={seed:lane+1,type:lane===1?3:0,edge:0,home:0,lane,homeLane:lane,
      station:4,threshold:0,active:true,speed:6,next:-1,turns:0,connector:null,x,z,heading:Math.atan2(pose.dx,pose.dz)};
    motion.fleet.push(car);
    motion.space.place(car,trafficFootprint(x,z,pose.dx,pose.dz,VEHICLE_TYPES[car.type]));
  }
  for(let tick=0;tick<80;tick++){
    advanceCityTraffic(motion,.20);
    const index=footprintIndex();
    for (const car of motion.fleet) {
      assert.equal(index.occupied(car.footprint,car),false);
      index.place(car,car.footprint);
    }
  }
  assert.ok(motion.fleet.every(car=>car.edge!==0));
  assert.equal(motion.nodes[1],null);
});

test("Korean signal sequence separates through green from the protected arrow", () => {
  const signal = [0,0,2,[],0,0,-1,[0]];
  assert.equal(approachLeftArrow(signal,0,2),true);
  assert.equal(approachSignal(signal,0,2,undefined,true),"green");
  assert.equal(approachSignal(signal,0,2),"red");
  assert.equal(approachLeftArrow(signal,0,10),false);
  assert.equal(approachSignal(signal,0,10),"green");
  assert.equal(approachSignal(signal,0,10,undefined,true),"red");
});

test("Right turns stop before the outgoing crosswalk and yield until it clears", () => {
  const {motion,car} = stoppedConnector();
  motion.edges[1].crosswalk = [12,1,0,41];
  motion.data.nodes[1][2] = 0;
  motion.data.signals.push([0,0,2,[],0,0,0,[0]]);
  motion.legacySignals = [{signal:"green",walkSignal:true,crosswalkEnds:[[-3,41],[3,41]]}];
  car.turn = Math.PI/2;
  car.rightYield = {edge:1,stop:12-VEHICLE_TYPES[0].length/2-.28,wait:0};
  advanceCityTraffic(motion,10.01);
  assert.equal(car.speed,0);
  assert.ok(Math.abs(car.z-38.58)<.015);
  assert.ok(car.rightYield.wait>=.40);
  motion.legacySignals[0].walkSignal = false;
  motion.legacySignals[0].occupied = true;
  advanceCityTraffic(motion,1.01);
  assert.equal(car.speed,0);
  motion.legacySignals[0].occupied = false;
  advanceCityTraffic(motion,1.01);
  assert.equal(car.rightYield,null);
  assert.ok(car.z>39.6);
});

test("A right turn on red waits at the incoming stop line until the crosswalk clears", () => {
  const {motion,car} = approachingSignal("red");
  car.turn = Math.PI/2;
  motion.edges[1].crosswalk = [12,1,0,41];
  motion.legacySignals = [{signal:"red",walkSignal:true,crosswalkEnds:[[-3,41],[3,41]]}];
  advanceCityTraffic(motion,5.01);
  assert.equal(car.speed,0);
  assert.ok(Math.abs(car.z+7.02)<.04);
  assert.ok(car.approachWait>=.40);
  motion.legacySignals[0].walkSignal = false;
  advanceCityTraffic(motion,11.01);
  assert.equal(car.edge,1);
  assert.ok(car.z>41);
});
for (const signal of ["yellow","red"]) {
  test(`A vehicle that entered on green clears the junction on ${signal}`, () => {
    const {motion,car} = approachingSignal(signal,true);
    advanceCityTraffic(motion,5.01);
    assert.equal(car.edge,1);
    assert.ok(car.z>38);
  });
}
