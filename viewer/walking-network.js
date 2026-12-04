export const WALKING_RANGE = 175;
export const WALKING_STEP = .20;

function random(seed) {
  let n = Math.imul(seed ^ (seed >>> 16), 0x7feb352d);
  n = Math.imul(n ^ (n >>> 15), 0x846ca68b);
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

function pose(motion, walker) {
  const [a, b, , , length] = motion.edges[walker.edge];
  const [x, z] = motion.nodes[walker.forward ? a : b];
  const [endX, endZ] = motion.nodes[walker.forward ? b : a];
  const mix = walker.station / length;
  walker.x = x + mix * (endX - x);
  walker.z = z + mix * (endZ - z);
  walker.heading = Math.atan2(endX - x, endZ - z);
}

export function createWalkingNetwork(network) {
  const { nodes } = network;
  const edges = network.edges.map(([a, b, weight, route]) =>
    [a, b, weight, route, Math.hypot(nodes[b][0] - nodes[a][0], nodes[b][1] - nodes[a][1])]);
  const weightedMetres = edges.reduce((sum, [, , weight, , metres]) => sum + weight * metres, 0);
  const sampling = Math.min(.0045, 7200 / Math.max(1, weightedMetres));
  const motion = { nodes, edges, walkers: [], clock: 0, accumulator: 0 };
  for (const [edge, [, , weight, , length]] of edges.entries()) {
    const count = Math.min(Math.floor(length / 2), Math.floor(sampling * weight * length + random(edge + 561)));
    for (let n = 0; n < count; n++) {
      const id = motion.walkers.length + 1, forward = random(id + 74593) > .5;
      const walker = { id, edge, forward, station: (n + .5) / count * length,
        speed: .92 + .64 * random(id + 403), visits: 0 };
      pose(motion, walker);
      walker.oldX = walker.x;
      walker.oldZ = walker.z;
      motion.walkers.push(walker);
    }
  }
  return motion;
}

function chooseEdge(motion, walker, reached) {
  const current = motion.edges[walker.edge], links = motion.nodes[reached][2];
  if (links.length === 1) return links[0];
  let sum = 0;
  for (const id of links) {
    if (id !== walker.edge) sum += motion.edges[id][3] === current[3] ? 4 : 1.5;
  }
  let pick = random(walker.id + ++walker.visits * 22181) * sum;
  for (const id of links) {
    if (id === walker.edge) continue;
    pick -= motion.edges[id][3] === current[3] ? 4 : 1.5;
    if (pick < 0) return id;
  }
  return links[0];
}

export function advanceWalkingNetwork(motion, duration) {
  if (!motion) return;
  motion.accumulator += duration;
  while (motion.accumulator >= WALKING_STEP) {
    motion.accumulator -= WALKING_STEP;
    motion.clock += WALKING_STEP;
    for (const walker of motion.walkers) {
      walker.oldX = walker.x;
      walker.oldZ = walker.z;
      walker.station += WALKING_STEP * walker.speed;
      let edge = motion.edges[walker.edge];
      while (walker.station >= edge[4]) {
        const reached = edge[walker.forward ? 1 : 0];
        walker.station -= edge[4];
        walker.edge = chooseEdge(motion, walker, reached);
        edge = motion.edges[walker.edge];
        walker.forward = edge[0] === reached;
      }
      pose(motion, walker);
    }
  }
}
