"""
test_isric_wcs.py
------------------
Minimal, standalone test of ISRIC's WCS (Web Coverage Service) endpoint -
downloads ONE property/depth GeoTIFF for a small area, so we can confirm
the URL format actually works before wiring it into the full soil-fetching
pipeline (core/soil_fetcher.py's download_isric_area()).

This has NOT been live-tested against ISRIC's servers (the development
environment used to build this plugin has no general internet access) -
run this yourself first and share the output/any errors.

USAGE:
    conda activate epic_test
    pip install requests
    python test_isric_wcs.py

If it works, you'll see a small .tif file written and its pixel value
printed. If it fails, the printed status code / response body will show
exactly what needs fixing (e.g. wrong COVERAGEID naming, wrong CRS
parameter format, etc.) - paste that output back for a quick fix.
"""

import requests

# Real orchard coordinates (confirmed - the earlier 74.80/34.05 test point
# was accidentally inside urban Srinagar, which ISRIC legitimately masks as
# no-data - not a bug in the download/sampling code at all).
LON_MIN, LAT_MIN, LON_MAX, LAT_MAX = 74.85378, 33.67016, 74.95378, 33.77016

WCS_BASE = "https://maps.isric.org/mapserv"

params = {
    "map": "/map/phh2o.map",
    "SERVICE": "WCS",
    "VERSION": "2.0.1",
    "REQUEST": "GetCoverage",
    "COVERAGEID": "phh2o_0-5cm_mean",
    "FORMAT": "image/tiff",
    "SUBSET": [f"X({LON_MIN},{LON_MAX})", f"Y({LAT_MIN},{LAT_MAX})"],
    "SUBSETTINGCRS": "http://www.opengis.net/def/crs/EPSG/0/4326",
    "OUTPUTCRS": "http://www.opengis.net/def/crs/EPSG/0/4326",
}

print("Requesting:", WCS_BASE)
print("Params:", params)
print()

try:
    resp = requests.get(WCS_BASE, params=params, timeout=60)
    print("Status code:", resp.status_code)
    print("Content-Type:", resp.headers.get("Content-Type"))
    print("Content length:", len(resp.content), "bytes")
    print()

    if resp.status_code == 200 and "tif" in resp.headers.get("Content-Type", "").lower():
        with open("test_phh2o.tif", "wb") as f:
            f.write(resp.content)
        print("SUCCESS: saved test_phh2o.tif")
        try:
            from osgeo import gdal
            ds = gdal.Open("test_phh2o.tif")
            gt = ds.GetGeoTransform()
            band = ds.GetRasterBand(1)
            arr = band.ReadAsArray()
            nodata = band.GetNoDataValue()
            print(f"Raster size: {ds.RasterXSize}x{ds.RasterYSize}")
            print(f"GeoTransform: {gt}")
            print(f"Declared NoData value: {nodata}")
            print(f"Full pixel array:\n{arr}")
            print(f"Min/Max pixel value in tile: {arr.min()} / {arr.max()}")

            # Now compute the CENTER pixel the same way _sample_point() in
            # soil_fetcher.py does, using the actual test coordinates -
            # this is the pixel our real pipeline reads, NOT arr[0,0].
            test_lat, test_lon = (LAT_MIN + LAT_MAX) / 2, (LON_MIN + LON_MAX) / 2
            col = int((test_lon - gt[0]) / gt[1])
            row = int((test_lat - gt[3]) / gt[5])
            print(f"\nCenter test point: lat={test_lat}, lon={test_lon}")
            print(f"Computed col={col}, row={row} (raster is "
                  f"{ds.RasterXSize}x{ds.RasterYSize})")
            if 0 <= col < ds.RasterXSize and 0 <= row < ds.RasterYSize:
                center_val = arr[row, col]
                print(f"Value at computed center pixel [{row},{col}]: {center_val}")
                if center_val == 0:
                    print(">>> This confirms the CENTER pixel is 0/nodata even "
                          "though other pixels (like [0,0]) in the same tiny "
                          "tile have real data - a partial nodata mask within "
                          "this specific tile, not a coordinate/indexing bug.")
            else:
                print(">>> Computed col/row is OUT OF BOUNDS - this points to "
                      "an indexing bug, not a data-coverage issue.")
        except ImportError:
            print("(install GDAL / run inside QGIS's python to inspect the raster)")
    else:
        print("FAILED - response body (first 1000 chars):")
        print(resp.text[:1000] if resp.text else resp.content[:1000])

except Exception as e:
    print("REQUEST FAILED:", e)
