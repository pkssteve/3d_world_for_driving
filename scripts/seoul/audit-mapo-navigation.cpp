#include "DetourAlloc.h"
#include "DetourNavMesh.h"
#include "DetourNavMeshQuery.h"

#include <array>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <memory>
#include <set>
#include <utility>
#include <vector>

namespace {
constexpr unsigned char Sidewalk = 1;
constexpr unsigned char Crosswalk = 2;
constexpr unsigned char Road = 3;
constexpr unsigned short PedestrianFlags = 0x0002 | 0x0004;
struct SetHeader { int magic, version, tiles; dtNavMeshParams params; };
struct TileHeader { dtTileRef ref; int size; };
struct Sample { dtPolyRef ref; std::array<float, 3> position; };
using Navigation = std::unique_ptr<dtNavMesh, decltype(&dtFreeNavMesh)>;

Navigation load(const char* filename) {
  std::ifstream input(filename, std::ios::binary);
  Navigation mesh(nullptr, dtFreeNavMesh);
  if (!input) return mesh;
  input.seekg(0, std::ios::end);
  const auto size = input.tellg();
  input.seekg(0);
  SetHeader header{};
  if (!input.read(reinterpret_cast<char*>(&header), sizeof header) ||
      header.magic != 0x4d534554 || header.version != 1 || header.tiles < 1 ||
      header.tiles > header.params.maxTiles || header.params.maxTiles > (1 << 14)) return mesh;
  mesh.reset(dtAllocNavMesh());
  if (!mesh || dtStatusFailed(mesh->init(&header.params))) return Navigation(nullptr, dtFreeNavMesh);
  for (int i = 0; i < header.tiles; ++i) {
    TileHeader tile{};
    if (!input.read(reinterpret_cast<char*>(&tile), sizeof tile) || !tile.ref || tile.size <= 0 ||
        tile.size > size - input.tellg())
      return Navigation(nullptr, dtFreeNavMesh);
    auto* data = static_cast<unsigned char*>(dtAlloc(tile.size, DT_ALLOC_PERM));
    if (!data || !input.read(reinterpret_cast<char*>(data), tile.size) ||
        dtStatusFailed(mesh->addTile(data, tile.size, DT_TILE_FREE_DATA, tile.ref, nullptr))) {
      dtFree(data);
      return Navigation(nullptr, dtFreeNavMesh);
    }
  }
  return mesh;
}

std::array<float, 3> center(const dtMeshTile& tile, const dtPoly& polygon) {
  std::array<float, 3> position{};
  for (int i = 0; i < polygon.vertCount; ++i)
    for (int axis = 0; axis < 3; ++axis)
      position[axis] += tile.verts[3 * polygon.verts[i] + axis] / polygon.vertCount;
  return position;
}

bool check_crossing(dtNavMesh& mesh, const std::vector<Sample>& curbs, Sample& start, Sample& finish,
                    float& gap, int& crossings, int& path_count) {
  std::unique_ptr<dtNavMeshQuery, decltype(&dtFreeNavMeshQuery)> query(dtAllocNavMeshQuery(), dtFreeNavMeshQuery);
  if (!query || dtStatusFailed(query->init(&mesh, 2048))) return false;
  dtQueryFilter filter;
  filter.setIncludeFlags(PedestrianFlags);
  for (std::size_t i = 0; i < curbs.size(); ++i) {
    const auto& a = curbs[i];
    for (std::size_t j = i + 1; j < curbs.size(); ++j) {
      const auto& b = curbs[j];
      const auto dx = a.position[0] - b.position[0];
      const auto dz = a.position[2] - b.position[2];
      const auto squared = dx * dx + dz * dz;
      if (squared < 16.f || squared > 1600.f) continue;
      dtPolyRef path[96]{};
      int length = 0;
      if (dtStatusFailed(query->findPath(a.ref, b.ref, a.position.data(), b.position.data(),
                                         &filter, path, &length, 96)) || !length || path[length - 1] != b.ref) continue;
      int crosswalks = 0;
      for (int step = 0; step < length; ++step) {
        unsigned char area = 0;
        if (dtStatusSucceed(mesh.getPolyArea(path[step], &area)) && area == Crosswalk) ++crosswalks;
      }
      if (crosswalks) {
        start = a;
        finish = b;
        gap = std::sqrt(squared);
        crossings = crosswalks;
        path_count = length;
        return true;
      }
    }
  }
  return false;
}
}  // namespace

int main(int argc, char** argv) {
  if (argc != 2) {
    std::fprintf(stderr, "Usage: audit-mapo-navigation MapoGu.bin\n");
    return 1;
  }
  auto mesh = load(argv[1]);
  if (!mesh) {
    std::fprintf(stderr, "Could not read the CARLA Detour mesh.\n");
    return 2;
  }
  const dtNavMesh& network = *mesh;
  std::array<int, 64> areas{};
  std::set<std::pair<int, int>> sidewalk_glb_tiles;
  std::set<dtPolyRef> crossing_refs;
  int tiles = 0;
  for (int slot = 0; slot < network.getMaxTiles(); ++slot) {
    const auto* tile = network.getTile(slot);
    if (!tile || !tile->header) continue;
    ++tiles;
    for (int i = 0; i < tile->header->polyCount; ++i) {
      const auto& polygon = tile->polys[i];
      const auto area = polygon.getArea();
      ++areas[area];
      if (area == Sidewalk) {
        const auto p = center(*tile, polygon);
        sidewalk_glb_tiles.emplace(static_cast<int>(std::floor(p[0] / 600.f)),
                                  static_cast<int>(std::floor(-p[2] / 600.f)));
      }
      if (area != Crosswalk) continue;
      for (auto edge = polygon.firstLink; edge != DT_NULL_LINK; edge = tile->links[edge].next) {
        const auto ref = tile->links[edge].ref;
        unsigned char label = 0;
        if (dtStatusSucceed(network.getPolyArea(ref, &label)) && label == Sidewalk) crossing_refs.insert(ref);
      }
    }
  }
  std::vector<Sample> curbs;
  for (auto ref : crossing_refs) {
    const dtMeshTile* tile = nullptr;
    const dtPoly* polygon = nullptr;
    if (dtStatusSucceed(network.getTileAndPolyByRef(ref, &tile, &polygon)))
      curbs.push_back({ref, center(*tile, *polygon)});
  }
  Sample start{}, finish{};
  float distance = 0.f;
  int crossings = 0, path_count = 0;
  const bool passed = check_crossing(*mesh, curbs, start, finish, distance, crossings, path_count);
  std::printf(R"({"nav_tiles":%d,"sidewalk_polygons":%d,"crosswalk_polygons":%d,
"road_polygons":%d,"sidewalk_glb_tile_indices":%zu,"sidewalks_linked_to_crosswalk":%zu,
"crosswalk_route":{"passed":%s,"gap_m":%.3f,"crosswalk_polygons":%d,"path_polygons":%d,
"start_carla_m":[%.4f,%.4f,%.4f],"finish_carla_m":[%.4f,%.4f,%.4f]}})" "\n",
              tiles, areas[Sidewalk], areas[Crosswalk], areas[Road], sidewalk_glb_tiles.size(), curbs.size(),
              passed ? "true" : "false", distance, crossings, path_count, start.position[0], start.position[2],
              start.position[1], finish.position[0], finish.position[2], finish.position[1]);
  return passed ? 0 : 3;
}
