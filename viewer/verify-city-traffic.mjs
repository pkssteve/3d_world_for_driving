import fs from "node:fs";
import assert from "node:assert/strict";
import { gzipSync } from "node:zlib";
import { createCityTraffic, advanceCityTraffic, approachSignal, renderableTraffic, VEHICLE_RANGE,
  setCityTrafficPeriod, seoulTrafficPeriod, PERIODS, FLEET_SAMPLE } from "./city-traffic.js";
const [networkPath, scenarioPath, startupPath, reportPath] = process.argv.slice(2);
if (!reportPath) throw new Error("Pass network.json scenarios.json startup-view.json report.json");
const input=fs.readFileSync(networkPath);
const data=JSON.parse(input);
const view=JSON.parse(fs.readFileSync(startupPath));
const [x,y,z]=view.position;
const start={x,y,z};
const scenarios=JSON.parse(fs.readFileSync(scenarioPath));
const first = scenarios.findIndex(site => site.id === view.site);
const firstGate = data.signals.findIndex(signal => signal[6] === first);
const report={districts:data.profiles.length,trafficSample:FLEET_SAMPLE,periods:{},
  startupGates:data.edges.filter(edge => data.nodes[edge[1]][2]===firstGate && edge[2]>=0).length,
  signalSitesWithin100m:data.signals.filter(([x,z])=>renderableTraffic(x,z,start,100)).length,
  meterVehicleCull:VEHICLE_RANGE, assetsCompressedMb:Math.round(gzipSync(input,{level:5}).length/1000)/1000};
assert.equal(report.districts,25);
assert(first>=0 && firstGate>=0 && report.startupGates>=2);
assert.equal(seoulTrafficPeriod(new Date('2026-12-04T21:00:00Z')),'morning');
assert.equal(seoulTrafficPeriod(new Date('2026-12-04T15:00:00Z')),'dawn');
for (const [i,signal] of data.signals.entries()) {
  assert(signal[2]>=1 && signal[3].length>=1);
  const headings=signal[3].map(row=>row[4]);
  assert(headings.every(phase=>phase>=0 && phase<signal[2]));
  for(const a of signal[3]) for(const b of signal[3]) {
    if(a!==b && a[4]===b[4] && signal[6] < 0) assert(Math.cos(a[2]-b[2])<-.90, `Conflicting phases at ${i}`);
  }
}
for(const [id,edge] of data.edges.entries()) {
  const [from,to,phase,speed,district,weight,path,way,next]=edge;
  assert(path.length>=2 && speed>=3 && weight>0 && way>0 && district>=0 && district<25);
  assert(next.length && next.every(j=>data.edges[j][0]===to && data.edges[j][1]!==from));
  if(phase>=0) assert(data.signals[data.nodes[to][2]][3].some(head=>head[4]===phase));
}
for (const period of PERIODS) {
  const motion=createCityTraffic(data,period);
  const active=motion.fleet.filter(c=>c.active);
  const near=()=>motion.fleet.filter(c=>c.active&&renderableTraffic(c.x,c.z,start,320)).length;
  const initial=near();
  const link=motion.data.nodes.findIndex(node=>node[2]===firstGate);
  const edgeId=motion.edges.findIndex(edge=>edge.to===link && edge.phase>=0);
  const edge=motion.edges[edgeId];
  // One dedicated observer immediately before the first crosswalk's stop line.
  const observer=motion.fleet.find(car=>car.active);
  observer.edge=edgeId;
  observer.station=edge.path.length-.1;
  observer.speed=1;
  observer.next=-1;
  motion.legacySignals=[];
  motion.legacySignals[first]={signal:'red'};
  advanceCityTraffic(motion,.2,start);
  assert.equal(observer.edge,edgeId);
  assert(observer.station<=edge.path.length && observer.connector===null);
  assert.equal(approachSignal(data.signals[firstGate],0,0,motion.legacySignals),'red');
  motion.legacySignals[first].signal='green';
  const beyond=active.find(c=>Math.hypot(c.x-start.x,c.z-start.z)>2000 && c.speed>0);
  const old=[beyond.x,beyond.z];
  const time=performance.now();
  for(let i=0;i<65;i++) advanceCityTraffic(motion,.2,start);
  assert(Math.hypot(beyond.x-old[0],beyond.z-old[1])>1 && !renderableTraffic(beyond.x,beyond.z,start,320));
  assert(motion.fleet.every(c=>Number.isFinite(c.x)&&Number.isFinite(c.z)));
  const moving=active.filter(c=>c.speed>1).length;
  report.periods[period]={fleet:active.length,initialWithin320m:initial,after13sWithin320m:near(),
    meanCpuMsPer200msTick:Math.round((performance.now()-time)/65*10)/10,movingAfter13s:moving};
  if(period==='morning') {
    const close=active.find(c=>renderableTraffic(c.x,c.z,start,120) && c.threshold>data.profiles[motion.edges[c.home].district].vehicles_per_hour[3]);
    assert(close);
    setCityTrafficPeriod(motion,'dawn');
    advanceCityTraffic(motion,.2,start);
    assert(close.active,'A nearby actor must not disappear when a period changes');
  }
}
assert(report.periods.dawn.fleet < report.periods.day.fleet && report.periods.night.fleet < report.periods.morning.fleet);
fs.writeFileSync(reportPath,JSON.stringify(report,null,2)+'\n');
console.log(report);
