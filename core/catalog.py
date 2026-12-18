"""Curated data catalog — the only place dataset names and links come from.

The Planner / Catalog agents choose from this list; they never invent sources.
"""

# Role of each layer in the pipeline
TARGET, PROXY, CALIB, FACTOR, REFERENCE = "target", "proxy", "calibration", "emission factor", "reference"

DATASETS = {
    "NTL": dict(role=PROXY, name="Night-time light (VIIRS VNL)", provider="Earth Observation Group, Colorado School of Mines",
                url="https://eogdata.mines.edu/products/vnl/", resolution="~500 m", access="manual download (free account)",
                stat="zonal MEAN per cell", why="Proxy for economic and building activity; saturates in very dense cores."),
    "POP": dict(role=PROXY, name="Population (WorldPop)", provider="WorldPop, University of Southampton",
                url="https://hub.worldpop.org/", resolution="100 m", access="free download",
                stat="zonal SUM per cell", why="Drives residential electricity demand."),
    "ROAD": dict(role=PROXY, name="Road network (OpenStreetMap)", provider="OSM via Geofabrik",
                 url="https://download.geofabrik.de/asia/indonesia/java.html", resolution="vector", access="free download",
                 stat="SUM of length per cell", why="Weak, indirect link to building electricity; mostly marks urban fabric."),
    "BLDG": dict(role=PROXY, name="Building footprint area", provider="OSM / Google Open Buildings",
                 url="https://sites.research.google/open-buildings/", resolution="vector", access="free download",
                 stat="SUM of footprint m² per cell", why="Core of floor area (GFA = footprint × floors)."),
    "HEIGHT": dict(role=PROXY, name="Building height (GHS-BUILT-H)", provider="JRC Global Human Settlement Layer",
                   url="https://human-settlement.emergency.copernicus.eu/downloadWizard.php", resolution="100 m",
                   access="free download", stat="zonal MEAN per cell",
                   why="Turns footprint into floor area — the single most valuable missing layer for Jakarta."),
    "GHSL": dict(role=PROXY, name="Built-up surface (GHS-BUILT-S)", provider="JRC Global Human Settlement Layer",
                 url="https://human-settlement.emergency.copernicus.eu/downloadWizard.php", resolution="100 m",
                 access="free download", stat="zonal MEAN per cell", why="Built-up density; partly redundant with footprint."),
    "ESA": dict(role=PROXY, name="Land cover built-up class (ESA WorldCover)", provider="European Space Agency",
                url="https://esa-worldcover.org/en", resolution="10 m", access="free download",
                stat="SUM of built-up pixels per cell", why="Coarse urban/non-urban signal."),
    "PLN": dict(role=CALIB, name="Building electricity sales, DKI Jakarta (excl. industry)", provider="PLN Statistik / PLN UID Jakarta Raya",
                url="https://web.pln.co.id/", resolution="city / distribution unit", access="manual (annual statistics report)",
                stat="one total in MWh/yr", why="Fixes the absolute level so the map sums to metered reality."),
    "EF_ID": dict(role=FACTOR, name="Grid emission factor Jawa-Madura-Bali", provider="Ministry of Energy and Mineral Resources (ESDM)",
                  url="https://gatrik.esdm.go.id/", resolution="grid", access="published decree",
                  stat="tCO2/MWh", why="Converts electricity to carbon (0.87 tCO2/MWh used)."),
    "CARBONMAP": dict(role=REFERENCE, name="Seoul building electricity 500 m grid (탄소공간지도)", provider="MOLIT, Korea",
                      url="https://carbonmap.kr/gis/openGis.do", resolution="500 m", access="download form on site",
                      stat="e_tot per cell (metered)", why="Metered benchmark to compare Jakarta against; also training data for learned weights."),
}

# Column aliases used to auto-map uploaded tables to layers
ALIASES = {
    "NTL": ["NTL_MEAN", "NTL_mean", "NTL", "MEAN"],
    "POP": ["POP_SUM", "POP", "SUM"],
    "ROAD": ["Road_Length_m", "SUM_road_len", "ROAD_LEN", "road_len"],
    "BLDG": ["BLDG_sqm", "Building_Sum", "BLDG_AREA", "bldg_area"],
    "HEIGHT": ["BLD_HEIGHT_MEAN", "HEIGHT_MEAN", "GHS_H_MEAN"],
    "GHSL": ["GHSL_MEAN", "GHS_MEAN", "MEAN_1"],
    "ESA": ["ESA_SUM", "SUM_1"],
    "TARGET": ["e_tot", "E_TOT", "elec_tco2", "carbon_elec"],
}
X_ALIASES = ["x", "X", "X_COORD", "x_utm48s", "POINT_X", "xcoord", "lon", "longitude"]
Y_ALIASES = ["y", "Y", "Y_COORD", "y_utm48s", "POINT_Y", "ycoord", "lat", "latitude"]

PROXY_KEYS = ["BLDG", "HEIGHT", "POP", "NTL", "GHSL", "ESA", "ROAD"]
# sum-type layers: empty means "nothing there" (0); mean-type: empty means unknown
SUM_TYPE = {"POP", "ROAD", "BLDG", "ESA"}
