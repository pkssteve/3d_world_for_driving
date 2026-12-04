import { readFileSync } from "node:fs";
import { preferredDistrictTraffic, trafficView } from "./traffic-motion.js";

const path = process.argv[2];
if (!path) throw new Error("Usage: node viewer/startup-view.mjs PATH_TO_VIEWER_HTML");
const html = readFileSync(path, "utf8");
const data = JSON.parse(html.match(/id="scene-index">([^<]+)/)[1]);
const [x, , z] = data.start;
const site = preferredDistrictTraffic(data.traffic, "마포구", x, z);
if (!site) throw new Error("The Mapo starting intersection is missing.");
console.log(JSON.stringify({ site: site.id, district: site.district, road: site.road,
  crossing: site.center, ...trafficView(site) }, null, 2));
