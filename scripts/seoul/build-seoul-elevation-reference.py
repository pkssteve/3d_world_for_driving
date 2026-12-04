"""Prepare a projected elevation reference for all Seoul districts."""

import argparse
import json
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

from _output import write_json


NODATA = -32768
PIXEL_METRES = 30


def spatial_reference(value):
    reference = osr.SpatialReference()
    reference.SetFromUserInput(value)
    reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return reference


def rasterize_districts(path, raster):
    raw = ogr.Open(str(path))
    layer = raw.GetLayer()
    target = spatial_reference(raster.GetProjection())
    source = spatial_reference("EPSG:4326")
    reproject = osr.CoordinateTransformation(source, target)
    vector = ogr.GetDriverByName("Memory").CreateDataSource("")
    projected = vector.CreateLayer("districts", srs=target)
    projected.CreateField(ogr.FieldDefn("district_id", ogr.OFTInteger))
    names = {}
    for index, original in enumerate(layer, start=1):
        shape = original.GetGeometryRef().Clone()
        shape.Transform(reproject)
        feature = ogr.Feature(projected.GetLayerDefn())
        feature.SetField("district_id", index)
        feature.SetGeometry(shape)
        projected.CreateFeature(feature)
        names[index] = original.GetField("name")
    memory = gdal.GetDriverByName("MEM")
    mask = memory.Create("", raster.RasterXSize, raster.RasterYSize, 1, gdal.GDT_Byte)
    mask.SetGeoTransform(raster.GetGeoTransform())
    mask.SetProjection(raster.GetProjection())
    gdal.RasterizeLayer(mask, [1], projected, options=["ATTRIBUTE=district_id"])
    return names, mask.ReadAsArray()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundaries", type=Path, required=True)
    parser.add_argument("--sources", type=Path, nargs=2, required=True)
    parser.add_argument("--provenance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset", choices=("glo30", "fabdem"), default="glo30")
    args = parser.parse_args()
    coverage = json.loads(args.boundaries.with_name("coverage.json").read_text(encoding="utf-8"))
    projection = coverage["projection"]
    gdal.UseExceptions()
    ogr.UseExceptions()
    args.output.mkdir(parents=True, exist_ok=False)
    if args.dataset == "fabdem":
        filename = args.output / "seoul-fabdem-ground-reference.tif"
        source_name = "FABDEM V1-2"
        description = "Elevation reference with building and forest height effects reduced."
        coverage_scope = description + " Road center elevations, bridges and tunnels require separate verification."
    else:
        filename = args.output / "seoul-glo30-surface-elevation.tif"
        source_name = "Copernicus DEM GLO-30"
        description = "Copernicus GLO-30 DSM. Not a bare-earth model or road grade."
        coverage_scope = ("DSM reference surface including vegetation and roofs. "
                          "This raster is a separate reference and has no grade or road physics verification.")
    mosaic = gdal.BuildVRT("", [str(path) for path in args.sources])
    options = gdal.WarpOptions(
        format="GTiff", dstSRS=projection, xRes=PIXEL_METRES, yRes=PIXEL_METRES,
        targetAlignedPixels=True, cutlineDSName=str(args.boundaries), cropToCutline=True,
        resampleAlg="bilinear", dstNodata=NODATA, outputType=gdal.GDT_Float32,
        creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"],
    )
    with gdal.Warp(str(filename), mosaic, options=options) as scene:
        scene.SetMetadataItem("DESCRIPTION", description)
        scene.SetMetadataItem("SOURCE", source_name)
        scene.FlushCache()
    with gdal.Open(str(filename)) as raster:
        names, mask = rasterize_districts(args.boundaries, raster)
        heights = raster.ReadAsArray()
        stats = {}
        for idx, name in names.items():
            sample = heights[mask == idx]
            valid = sample[np.isfinite(sample) & (sample != NODATA)]
            if not valid.size:
                raise ValueError(f"Missing elevation cells in {name}: {valid.size}/{sample.size}.")
            stats[name] = {"grid_cells": sample.size, "valid_cells": valid.size,
                           "missing_cells": sample.size - valid.size, "min_m": float(valid.min()),
                           "max_m": float(valid.max()), "median_m": float(np.median(valid))}
        if len(stats) != 25:
            raise ValueError(f"Expected 25 districts, read {len(stats)}.")
        report = {
            "projection": projection, "pixel_metres": PIXEL_METRES, "raster": filename.name,
            "raster_width": raster.RasterXSize, "raster_height": raster.RasterYSize,
            "district_count": len(stats), "districts": stats, "nodata": NODATA,
            "total_valid_cells": sum(row["valid_cells"] for row in stats.values()),
            "total_missing_cells": sum(row["missing_cells"] for row in stats.values()),
            "coverage_scope": coverage_scope,
            "source": json.loads(args.provenance.read_text()),
        }
    write_json(args.output / "elevation-coverage.json", report)
    print(f"Verified elevation cells in 25 districts: {report['total_valid_cells']:,}", flush=True)


if __name__ == "__main__":
    main()
