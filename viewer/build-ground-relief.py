"""Pack the projected Seoul DEM and public park inventory for the viewer."""
import argparse
import json
from pathlib import Path
import struct

import numpy as np
from osgeo import gdal, ogr, osr


DEM_SOURCE = "https://doi.org/10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn"
PARK_SOURCE = "https://data.seoul.go.kr/dataList/OA-15529/F/1/datasetView.do"
DATUM_M = 16.
LOCATIONS = {
    "namsan": ("남산공원", "중구", 126.9883, 37.5512),
    "bukhansan": ("북한산", "강북구", 126.9781, 37.6587),
    "gwanaksan": ("관악산", "관악구", 126.9643, 37.4451),
    "haneul-park": ("하늘공원", "마포구", 126.8858, 37.5684),
    "seoul-forest": ("서울숲", "성동구", 127.0403, 37.5443),
    "olympic-park": ("올림픽공원", "송파구", 127.1213, 37.5200),
}


def project(crs):
    projection = osr.SpatialReference()
    projection.ImportFromWkt(crs)
    projection.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return projection


def park_mask(path, crs, origin_x, origin_z, step, width, height):
    outer = str(path.resolve())
    source = ogr.Open("/vsizip/" + outer)
    if source is None:
        raise ValueError("The Seoul park inventory ZIP must contain an ESRI shapefile.")
    source_layer = source.GetLayer()
    source_crs = source_layer.GetSpatialRef()
    source_crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(source_crs, project(crs))
    result = ogr.GetDriverByName("Memory").CreateDataSource("parks")
    layer = result.CreateLayer("parks", project(crs), geom_type=ogr.wkbUnknown)
    count = 0
    for row in source_layer:
        geometry = row.GetGeometryRef()
        if geometry is None or geometry.IsEmpty():
            continue
        geometry = geometry.Clone()
        geometry.Transform(transform)
        if geometry.GetDimension() != 2 or geometry.GetArea() < 1.:
            continue
        target = ogr.Feature(layer.GetLayerDefn())
        target.SetGeometry(geometry)
        if layer.CreateFeature(target) != ogr.OGRERR_NONE:
            raise RuntimeError("Unable to write reprojected park boundary.")
        count += 1
    grid = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    grid.SetProjection(crs)
    grid.SetGeoTransform([origin_x - step / 2, step, 0, -origin_z + step / 2, 0, -step])
    gdal.RasterizeLayer(grid, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    return grid.ReadAsArray(), count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dem", type=Path)
    parser.add_argument("parks", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    gdal.UseExceptions()
    source = gdal.Open(str(args.dem))
    bounds = source.GetGeoTransform()
    x_step, y_step = bounds[1], bounds[5]
    if x_step != -y_step or bounds[2] or bounds[4]:
        raise ValueError("Expected a square metric grid for Seoul.")
    crs = source.GetProjection()
    origin_x, origin_z = bounds[0] + x_step / 2, -bounds[3] - y_step / 2
    step = x_step * 2
    source_data = source.ReadAsArray()
    no_data = source.GetRasterBand(1).GetNoDataValue()
    filled = gdal.GetDriverByName("MEM").Create("", source.RasterXSize, source.RasterYSize, 1, gdal.GDT_Float32)
    band = filled.GetRasterBand(1)
    band.SetNoDataValue(no_data)
    band.WriteArray(source_data)
    # Fill small gaps and provide a short collar around the clipped original city surface.
    gdal.FillNodata(band, band.GetMaskBand(), 13, 1)
    data = band.ReadAsArray()[::2, ::2]
    mask = np.isfinite(data) & (data != no_data)
    h, w = data.shape
    parks, count = park_mask(args.parks, crs, origin_x, origin_z, step, w, h)
    heights = np.rint(np.where(mask, data - DATUM_M, 0).clip(0) * 10).astype("<u2")
    flags = (mask.astype("u1") | parks * 2).astype("u1")
    with args.output.open("wb") as stream:
        stream.write(struct.pack("<4sffffHH", b"SLR1", origin_x, origin_z, step, DATUM_M, w, h))
        stream.write(heights.tobytes())
        stream.write(flags.tobytes())
    wgs = osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(wgs, project(crs))
    views = {}
    for key, (name, district, lon, lat) in LOCATIONS.items():
        x, y, _ = transform.TransformPoint(lon, lat)
        j, i = round((x - origin_x) / step), round((-y - origin_z) / step)
        original = data[i, j]
        if mask[i, j]:
            views[key] = {"name": name, "district": district, "target": [round(x, 2), round(-y, 2)],
                          "grid_elevation_m": round(float(original), 1), "park_cell": bool(parks[i, j])}
    report = {"dem_source": DEM_SOURCE, "park_source": PARK_SOURCE, "step_m": step, "datum_m": DATUM_M,
              "districts": 25, "valid_grid_vertices": int(mask.sum()), "official_park_polygons": count,
              "park_vertices": int(np.count_nonzero(mask & (parks != 0))),
              "max_elevation_m": round(float(data[mask].max()), 1), "views": views}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    print(report)


if __name__ == "__main__":
    main()
