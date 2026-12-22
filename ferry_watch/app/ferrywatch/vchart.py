"""A seamless nautical chart drawn from Finland's open chart data.

Traficom's chart service is scanned paper chart sheets, so sheet edges and inset
boxes show where they meet. This draws the chart itself instead, the way apps
like Luotsi do, from:

- Traficom's depth data (depth areas, contours, soundings) and routeing (traffic
  separation schemes, precautionary areas, dredged and unsurveyed areas),
- Traficom's open data (shore structures, pontoons, pilot boarding places, VTS limits),
- Väylävirasto's fairway data (fairway lines and areas, leading lines, buoys,
  beacons, lights, restricted areas and water traffic signs),
- the National Land Survey's rocks, wrecks, place names and land detail (height
  contours, lakes, roads, railways, buildings, masts and chimneys; with an API key), and
- Museovirasto's register of wrecks, underwater heritage sites and coastal defences.

Data is fetched lazily in blocks (zoom-11 map tiles, about 10 km across) the
first time part of the map is viewed, kept on the NAS for a month, and cut into
small map tiles on request. Land is whatever isn't water: the panel paints the
Finnish area in the land colour and draws the depth areas over it, so islands
line up exactly with the depths around them. Zoomed out, zoom-9 tiles are cut from a
coarse copy at the head of each block file on disk, and further out tiles are made from
their four children; all are kept on disk too.

Which layers each service has is read from its capabilities once a day, so a layer
a service doesn't have (or names differently) is left out instead of failing.

RAM is the scarce resource on a small NAS, so blocks are stored and kept in memory
as flat int32 arrays (about 8 bytes a vertex, where parsed JSON takes about 150),
each block file holds levels of detail so zoomed-out tiles only read a simplified
copy, and downloads are parsed a page at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
import zlib
from array import array
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, partial
from itertools import chain
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp

from .charts import FINNISH_WATERS
from .config import USER_AGENT

_LOGGER = logging.getLogger(__name__)

TRAFICOM_WFS = "https://julkinen.traficom.fi/inspirepalvelu/rajoitettu/wfs"
TRAFICOM_OPEN_WFS = "https://julkinen.traficom.fi/inspirepalvelu/avoin/wfs"
VAYLA_WFS = "https://avoinapi.vaylapilvi.fi/vaylatiedot/vesivaylatiedot/wfs"
# National Land Survey topographic database (rocks, wrecks, names); needs a free API key.
MML_API = "https://avoin-paikkatieto.maanmittauslaitos.fi/maastotiedot/features/v1"
# Finnish Heritage Agency's registers (CC BY 4.0, no key).
MV_WFS = "https://geoserver.museovirasto.fi/geoserver/rajapinta/wfs"
# The chart's data providers by host, as Settings names them.
SERVICE_NAMES = {"julkinen.traficom.fi": "Traficom (depths, routeing)", "avoinapi.vaylapilvi.fi": "Väylä (fairways, marks)",
                 "avoin-paikkatieto.maanmittauslaitos.fi": "Land Survey (rocks, names, land)",
                 "geoserver.museovirasto.fi": "Museovirasto (wrecks, heritage)"}
ATTRIBUTION = ("Chart data: Traficom (depths, routeing, harbour structures), Väylävirasto (fairways, aids, signs), "
               "Maanmittauslaitos (rocks, names, land), Museovirasto (wrecks, heritage sites and defences, "
               "CC BY 4.0). Outside Finland: depths EMODnet Bathymetry (CC BY 4.0); coast, sea marks, routeing "
               "and names © OpenStreetMap contributors (ODbL), OpenSeaMap. Not for navigation.")
# Type names by prefix: anything without one is a Land Survey collection.
OSM_OVERPASS = "https://overpass-api.de/api/interpreter"  # foreign.OVERPASS
SERVICES = {"rajoitettu": TRAFICOM_WFS, "avoin": TRAFICOM_OPEN_WFS, "vesivaylatiedot": VAYLA_WFS, "osm": OSM_OVERPASS}
# OpenStreetMap stand-ins ("osm:" names, through Overpass), used only for a kind of feature
# none of the official services has (see _fetch_into).
OSM_QUERIES = {
    "osm:cable": ('way["seamark:type"="cable_submarine"]{b};'
                  'way["power"="cable"]["location"~"^(underwater|submarine)$"]{b};'
                  'way["communication"="line"]["location"~"^(underwater|submarine)$"]{b};'
                  'way["telecom"="line"]["location"~"^(underwater|submarine)$"]{b};'),
    "osm:pipe": ('way["seamark:type"="pipeline_submarine"]{b};'
                 'way["man_made"="pipeline"]["location"~"^(underwater|submarine)$"]{b};'),
    "osm:reserve": ('nwr["leisure"="nature_reserve"]{b};'
                    'nwr["boundary"="protected_area"]["protect_class"~"^[1-5]$"]{b};'),
}

BLOCK_Z = 11  # blocks are zoom-11 map tiles, about 10 km across
BLOCK_MIN_Z = 10  # tiles from this zoom are cut from blocks' levels, below it from their overview levels
MIN_Z = 5  # the lowest zoom the chart is drawn at
# Overview tiles from this zoom are cut from the blocks' overview levels; below it they're
# made from their children (see merge_tiles). Zoom 8 was cut straight from 64 blocks too, and
# showed whole blocks white or light blue in the Archipelago Sea where zoom 9, cut from the
# same blocks, was right (ben, Nov 2026); made from zoom 9's tiles it is, and as calm as zoom 7.
OVERVIEW_MIN_Z = 9
UNITS = 65536  # block coordinates: 0..UNITS across a block, y down
EXTENT = 512  # tile coordinates sent to the panel: 0..EXTENT
TILE_BUFFER = 24  # tile units drawn past each edge, so lines and areas meet seamlessly
WATER_MAX_Z = 12  # the sea layers' water (water_of) at most from this zoom's tiles: tens of metres
WATER_KEEP = 32  # water tiles kept made (each some kB gzipped)
POINT_BUFFER = 64  # wider for points: symbols and their text reach past the tile edge
POINT_BUFFERS = {"sector": 448, "aid": 128, "light": 128, "name": 256, "sounding": 128, "landmark": 128,
                 "sign": 96, "call": 128, "building": 16, "rock": 96, "rockctr": 96, "trock": 96}
BLOCK_POINT_MARGIN = UNITS // 4  # points are kept this far past each block edge...
POINT_MARGINS = {"building": UNITS // 32}  # ...but buildings are dense and small: no need to fetch that much more
MAX_AGE = 30 * 86400
FAILED_RETRY = 3600
SERVICE_DOWN_FOR = 900  # s a service that timed out is left alone...
SERVICE_DOWN_MAX = 6 * 3600  # ...doubling each time it times out again, up to this
GET_RETRIES = (3, 15)  # s to wait before asking again after a dropped connection
BUSY_STATUS = (403, 429, 502, 503, 504)  # answers from a busy server, asked again like a dropped connection
CAPS_MAX_AGE = 86400  # s between reads of which layers each service has
PAGE = 2000  # features per request; a page over MAX_RESPONSE is asked for again in halves
MML_PAGE = 1000
MML_PAGES = {"height": 250, "building": 500, "road": 500, "lake": 250}  # long or dense features: smaller pages
# Bytes; a bigger page is asked for again in halves. Parsing a page is the biggest use of RAM
# here, about seven times its size (a 4 MB page of depth areas takes some 30 MB for a moment).
MAX_RESPONSE = 4 * 1024 * 1024
# Bytes of a single feature over MAX_RESPONSE read with LeanGeoJSON, which keeps only the
# parts of it in the block (never the answer whole).
LEAN_MAX = 64 * 1024 * 1024
# Parsed blocks kept in RAM, by their array sizes (blocks with land detail take a few MB
# each at full detail, so the cache holds a handful of them)...
MEMORY_BYTES = 16 * 1024 * 1024
MEMORY_BLOCKS = 64  # ...and by count; the rest are read from disk when needed
FORGET_AFTER = 20  # s; a queued block nobody has asked for again since is skipped
# s a block being read waits for a part's freshness check or download before it is drawn
# from the copy on disk (or without that part) and the download carries on behind.
PART_WAIT = 2.0
# s without a tile request after which what's in RAM is let go: the chart is mostly not
# being looked at, and on a small NAS those MB are better left to the rest of the system.
IDLE_FORGET = 300
# s an overview tile is shown as cut although blocks in it changed since: while blocks are
# being fetched one after another, a zoom-9 tile isn't cut again from 16 blocks for each.
OVERVIEW_RECUT = 60
# s a zoomed-far-out tile (made from its children, see merge_tiles) is shown as made before
# it's made again, in the background.
PYRAMID_RECUT = 600
TILE_REV = 38  # bump when tiles change, so browsers don't keep drawing cached old ones
# Complete tiles from zoom BLOCK_MIN_Z are kept on disk (gzipped JSON, a few kB each) while
# the blocks they're cut from don't change: a view seen before then needs neither those
# blocks in RAM nor a cut. The oldest go once the cache passes this size.
TILE_CACHE_BYTES = 512 * 1024 * 1024  # disk is plenty on the NAS; RAM isn't
HALF = 20037508.342789244  # half the web-mercator world, in metres

# Levels of detail in each block file: (highest zoom it serves, simplification in block
# units, smallest feature kept in block units). Zoomed-out tiles read only the first.
LEVELS = ((11, 24, 64), (13, 8, 16), (99, 0, 0))
# A coarser copy of what overview charts show, ahead of LEVELS in each file, from which the
# zoom-9 tiles are cut (192 block units is about 60 m on the ground).
OVERVIEW_LEVEL = (9, 192, 512)
# Land Survey data is digitised to a metre or so; simplifying the full detail by about half a
# metre is invisible on the chart and halves the size of contours and roads.
FULL_TOL = {"height": 6, "road": 4, "rail": 4, "lake": 4, "buildarea": 3}

# What to fetch: layer key -> (service, type names, kind, properties to keep). A layer drawn
# from several types (the parts of a traffic separation scheme, kinds of landmark) maps a
# short tag for each to its type names, and the tag is kept as the "_src" property. Every
# name the service has is fetched, so a misspelt duplicate (Traficom has some) or a second
# guess at a Land Survey collection id costs nothing when it doesn't exist, and features
# found under two names are kept once.
SOURCES: dict[str, tuple[str, str | dict[str, tuple[str, ...]], str, tuple[str, ...]]] = {
    "depth": (TRAFICOM_WFS, "rajoitettu:DepthArea_A", "area", ("drval1", "drval2")),
    "contour": (TRAFICOM_WFS, "rajoitettu:DepthContour_L", "line", ("valdco",)),
    "sounding": (TRAFICOM_WFS, "rajoitettu:Sounding_P", "point", ("depth",)),
    "farea": (VAYLA_WFS, "vesivaylatiedot:vaylaalueet_uusi", "area", ("tyyppikoodi", "mitoitussyvays", "jnro")),
    "fline": (VAYLA_WFS, "vesivaylatiedot:navigointilinjat_uusi", "line", ("mitoitussyvays", "jnro")),
    "lead": (VAYLA_WFS, "vesivaylatiedot:taululinjat_uusi", "line", ("suunta",)),
    # kulkusyvyys1: the fairway's navigable depth, the number the paper chart prints along it
    # ("(1,8)"); fairway lines carry the design draught (mitoitussyvays), which can be more.
    "route": (VAYLA_WFS, "vesivaylatiedot:vaylat_uusi", "line", ("vaylaluokkakoodi", "jnro", "kulkusyvyys1")),
    "restrict": (VAYLA_WFS, "vesivaylatiedot:rajoitusalue_a_uusi", "area", ("rajoitustyypit", "suuruus")),
    "aid": (VAYLA_WFS, "vesivaylatiedot:turvalaitteet_uusi", "point",
            ("turvalaitetyyppifi", "navigointilajikoodi", "valaistu", "nimifi")),
    "sector": (VAYLA_WFS, "vesivaylatiedot:valosektorit_uusi", "point", ("alkukulma", "loppukulma", "vari")),
    "shore": (TRAFICOM_OPEN_WFS, "avoin:ShorelineConstruction_L", "line", ()),
    "light": (VAYLA_WFS, "vesivaylatiedot:loistot_uusi", "point", ("viralvalotunnuse",)),
    "rock": (MML_API, "vesikivi", "point", ("kohdeluokka",)),
    "rockarea": (MML_API, "vesikivikko", "area", ("kohdeluokka",)),
    "wreck": (MML_API, "hylky", "point", ("kohdeluokka",)),
    "name": (MML_API, "paikannimi", "point", ("teksti", "kieli", "kohdeluokka")),
    # Routeing (S-57 names; ORIENT is a lane's direction of traffic).
    "tss": (TRAFICOM_WFS, {
        "lane": ("rajoitettu:TrafficSeparationSchemeLanePart_A",),
        "zone": ("rajoitettu:TrafficSeparationZone_A", "rajoitettu:TrafficSeaparationZone_A"),
        "prec": ("rajoitettu:PrecautionaryArea_A",),
        "deep": ("rajoitettu:DeepWaterRoutePart_A",),
        "twoway": ("rajoitettu:TwoWayRoutePart_A",),
        "dredged": ("rajoitettu:DredgedArea_A",),
        "unsurveyed": ("rajoitettu:UnsurveyedArea_A",),
    }, "area", ("_src", "orient", "drval1")),
    # Lines; areas given here (VTS areas) are kept as their outlines.
    "tssline": (TRAFICOM_WFS, {
        "sep": ("rajoitettu:TrafficSeparationLine_L", "rajoitettu:TrafficSeaparationLine_L"),
        "bnd": ("rajoitettu:TrafficSeparationSchemeBoundary_L",),
        "vts": ("avoin:VTSArea_A",),
        "call": ("avoin:Rdocal_L",),
    }, "line", ("_src",)),
    "pilot": (TRAFICOM_OPEN_WFS, "avoin:PilotBoardingPlace_P", "point", ("objnam",)),
    # Submarine cables and pipelines (the paper chart's magenta wavy and dashed lines). On the
    # NAS (Oct 2026) neither service lists these: Traficom's open data entry for them
    # ("Merikartan johtotiedot", avoin WFS) says "not available for now". The names stay, so
    # they're picked up from the daily capabilities read once Traficom publishes them; until
    # then OpenStreetMap's underwater cables and pipelines stand in.
    "cable": (TRAFICOM_WFS, {
        "cable": ("rajoitettu:CableSubmarine_L", "avoin:CableSubmarine_L", "osm:cable"),
        "pipe": ("rajoitettu:PipelineSubmarineOnBelow_L", "avoin:PipelineSubmarineOnBelow_L", "osm:pipe"),
    }, "line", ("_src",)),
    # The chart's own rocks (S-57 UWTROC; WATLEV 2 always dry, 3 always under water, 4 and 5
    # awash). The Land Survey's rocks ("rock") miss some that the paper chart has, mostly
    # hydrographic finds out in open water; these add them (see add_chart_rocks). The name is
    # a guess in Traficom's pattern, used only if the service lists it.
    "trock": (TRAFICOM_WFS, {"rock": ("rajoitettu:UnderwaterAwashRock_P", "rajoitettu:UnderwaterRock_P")},
              "point", ("_src", "watlev", "valsou")),
    # Nature reserves' borders (the paper chart's green dashed line), from OpenStreetMap: the
    # official list (SYKE's) isn't among the services this reads.
    "reserve": (OSM_OVERPASS, "osm:reserve", "line", ()),
    "call": (TRAFICOM_OPEN_WFS, "avoin:Rdocal_P", "point", ("objnam", "comcha", "orient")),
    "pier": (TRAFICOM_OPEN_WFS, {
        "pontoon": ("avoin:Pontoon_L", "avoin:Pontoon_A"), "berth": ("avoin:Berths_L",),
        "dam": ("avoin:Dam_L", "avoin:Dam_A"), "gate": ("avoin:Gate_L",),
    }, "line", ("_src",)),
    "sign": (VAYLA_WFS, "vesivaylatiedot:vesiliikennemerkit_uusi", "point",
             ("vlmlajityyppi", "vlmtyyppi", "rajoitusarvo", "nimifi")),
    # Land Survey topographic database. Collection ids are guesses matched against the
    # service's own list; see _mml_match.
    "lake": (MML_API, {"lake": ("jarvi",), "river": ("virtavesialue",)}, "area", ("_src",)),
    "height": (MML_API, "korkeuskayra", "line", ("korkeusarvo",)),
    "road": (MML_API, "tieviiva", "line", ("kohdeluokka",)),
    "rail": (MML_API, "rautatie", "line", ("kohdeluokka",)),
    # Buildings as points with a size class and side (see build_into); their outlines also
    # as areas, in "buildarea".
    "building": (MML_API, "rakennus", "point", ("kohdeluokka", "_size", "_side")),
    "buildarea": (MML_API, {}, "area", ("kohdeluokka",)),
    "landmark": (MML_API, {
        "mast": ("masto",), "chimney": ("savupiippu",), "wind": ("tuulivoimala",),
        "tower": ("nakotorni", "torni", "vesitorni"), "church": ("kirkko",),
    }, "point", ("_src", "korkeus", "korkeusarvo", "teksti")),
    # Heights printed beside masts and chimneys, where the database keeps them apart; joined
    # to the landmark they belong to (join_heights) and not kept.
    "markh": (MML_API, {"mast": ("mastonkorkeus",), "chimney": ("savupiipunkorkeus",)}, "point",
              ("_src", "korkeusarvo", "teksti")),
}
DERIVED = {"buildarea": "building"}  # layers filled while fetching another one

# Each block is stored in parts, one file each, so a part added later (or one that
# needs an API key) is fetched on its own without downloading the rest again. A layer
# in a later part replaces the same layer in an earlier one (older base files still
# carry fairways without their class, used until the "fw" part arrives).
PARTS: dict[str, tuple[str, ...]] = {
    "": ("depth", "contour", "sounding", "aid", "sector"),
    "fw": ("farea", "fline", "lead", "route", "restrict"),
    "more": ("shore", "light"),
    "mml": ("rock", "rockarea", "wreck", "name"),
    "tss": ("tss", "tssline", "pilot", "call", "pier", "sign"),
    "cbl": ("cable",),
    "trk": ("trock",),
    "nr": ("reserve",),
    "lake": ("lake",),
    "land": ("height", "road", "rail"),
    "mark": ("building", "buildarea", "landmark", "markh"),
    # Outside Finnish waters (see foreign.py): the same layers from open European data, merged
    # into the Finnish ones when read rather than replacing them; "xland" is the land under
    # them and "xdepth" their depths, as nested areas (the water deeper than 0, 3, 6, 10 m).
    "fx": ("xdepth", "contour", "aid", "sector", "light", "rock", "wreck", "name", "tss", "tssline", "lead",
           "pilot", "xland"),
}
FOREIGN_PART = "fx"
# A part's file is fetched again when its revision here is newer than the one it was written
# with (tss 1: dredged areas' least depth, and dredged and unsurveyed areas in the overview;
# fx 1: smoothed, nested depths; mark 1: every building's outline and true size; fw 1: the
# routes' navigable depth; cbl 1: OpenStreetMap's cables).
PART_REV = {"tss": 1, "fx": 1, "mark": 1, "fw": 1, "cbl": 1}
# A part's newer revision only in some blocks: (part, revision, lon/lat box). fx 2: the Bay
# of Bothnia's foreign depths, made again where FINNISH_WATERS's border moved east to the
# real one (Dec 2026); built before that, they stopped at the old line, leaving a white strip.
PART_REV_AREAS = (("fx", 2, (19.0, 63.0, 25.0, 66.2)),)

MML_PARTS = ("mml", "lake", "land", "mark")  # only with a Land Survey key
# Parts only needed from some zoom: the dense land detail isn't downloaded for blocks only
# ever seen zoomed out.
PART_MIN_Z = {"land": 12, "mark": 12, "nr": 11}

# Navigation aid types, as one letter for the panel. Traficom's key draws a beacon tower
# (tunnusmajakka, "båk") and a radar mark (tutkamerkki) with their own symbols.
AID_TYPES = {
    "viitta": "v", "poiju": "p", "reunamerkki": "r", "linjamerkki": "l", "kummeli": "k",
    "sektoriloisto": "s", "merimajakka": "m", "tunnusmajakka": "b", "suuntaloisto": "d",
    "apuloisto": "a", "tutkamerkki": "u", "tutkamajakka": "t", "jääpoiju": "p",
}
MAJOR_AIDS = ("m", "s")  # all that is drawn zoomed out, as on overview charts
# From this zoom every lit mark is drawn too (a lone lit buoy out at sea is what you look for;
# ben, Nov 2026, comparing with the official chart), and the unlit ones from AID_ALL_Z.
LIT_AID_Z = 10
AID_ALL_Z = 13
# Block files whose zoom-10/11 level has the lit marks (LIT_AID_Z) carry "lit": 1; older ones
# get them from the next level when read (see VectorChart._read_parts).
LIT_LEVEL = 1
# Marks that stand on a leading line: the leading marks and lights (not buoys or edge marks).
LEAD_AIDS = ("l", "s", "d", "a", "m", "b")
LEAD_REACH = 170  # block units (about 25 m): a mark this close to a leading line stands on it
LEAD_ON_FAIRWAY = 100  # block units (about 15 m): a fairway's line this close runs along a leading line
# Light sector colours as chart letters, in the order charts print them.
LIGHT_COLOURS = {"v": "W", "p": "R", "vi": "G", "k": "Y"}

# MML feature classes. Rocks: 1 underwater, 2 awash, 3 above water.
ROCK_TYPES = {38511: 1, 38512: 2, 38513: 3}
# The panel's rock sign size by zoom (vchart.js SCALE, smaller still up to zoom 12).
ROCK_SCALE = {12: 0.62 * 0.8, 13: 0.78, 14: 1.0}
# Wrecks: 1 depth unknown (dangerous), 2 depth known, 3 hull showing.
WRECK_TYPES = {16721: 1, 16722: 2, 16712: 3}
# Depth contours as the paper chart shows them; Traficom's data has more, sent from
# EXTRA_CONTOUR_Z as "contourx" (faint lines, as the official chart has them).
CONTOURS = (3, 6, 10, 20, 50, 100, 200)
EXTRA_CONTOUR_Z = 14
OVERVIEW_CONTOURS = (20, 50, 100, 200)
OVERVIEW_TSS = ("lane", "zone", "prec", "deep", "twoway")  # routeing drawn on overview charts
# Dredged and unsurveyed areas aren't depth areas in S-57, so the depth areas have holes
# there. They are painted as water (see _format), from the overview zooms on.
WATER_TSS = ("dredged", "unsurveyed")
WATER_TSS_LIMITS_Z = 10  # their limits (dashed outline, hatching) only from this zoom
# Routeing areas filled with a see-through tint. Each block keeps its areas a margin past its
# edges, so where a tile is cut from several blocks (zooms 8-10) these are cut at their own
# block's edge: two copies overlapping in the margin would show as a darker strip.
TINTED_TSS = ("lane", "zone")
OVERVIEW_TSSLINE = ("sep", "bnd")
OVERVIEW_FAIRWAYS = (1, 2)  # merchant fairways (VL1-VL2)

# MML road classes: 1 major (classes I-II), 2 minor (III and driveways), 3 track or path. Ferry
# lines and winter roads (over the ice) are left out. Unknown classes count as minor.
ROAD_CLASSES = {12111: 1, 12112: 1, 12121: 1, 12122: 1, 12131: 2, 12132: 2, 12141: 2,
                12313: 3, 12314: 3, 12316: 3, 12151: 0, 12152: 0, 12153: 0, 12312: 0}
# MML building classes by their first four digits; 42270 is a church.
BUILDING_KINDS = {4221: "home", 4222: "public", 4223: "home", 4224: "industry", 4225: "public", 4226: "other"}
CHURCH = 42270
SMALL_BUILDING = 300  # m² of footprint: smaller is size 1, bigger size 2...
BUILDING_AREA = 3000  # ...and this big is drawn by its outline from zoom 13 (size 3)
OUTLINE_MIN = 40  # m²: from zoom 14 every building this big is drawn by its outline, the rest as squares
# The Land Survey gives contour heights in millimetres (5000 is 5 m); no contour in Finland
# is this many metres high, so a bigger value is millimetres.
HEIGHT_MM_FROM = 2000
# Land contours shown at each zoom, every so many metres (all of them from zoom 15).
HEIGHT_STEP = {12: 20, 13: 10, 14: 5}
# Block units² of a building's bounding box (about BUILDING_AREA m² on the Finnish coast):
# smaller ones are left out of the zoom-13 level, where they're squares.
BIG_BUILDING_BOX = 133_000
HEIGHT_REACH = UNITS // 64  # block units (about 150 m): a height label further than this from a mast isn't its own
# Water traffic signs (vlmlajityyppi). Only 11 = speed limit is known for sure; the rest are
# also told by the sign's type text and name. Types sent to the panel: speed (value km/h),
# nowake, noanchor, nomoor, nopass (no overtaking or meeting), height (headroom, value m), other.
SIGN_CODES = {11: "speed"}
SIGN_WORDS = (("nopeus", "speed"), ("aallo", "nowake"), ("ankkur", "noanchor"), ("kiinnit", "nomoor"),
              ("ohitta", "nopass"), ("kohtaa", "nopass"), ("alikulku", "height"), ("korkeus", "height"))

# Museovirasto's point layers with underwater sites and wrecks, and the register class
# each one is: 0 protected ancient monument, 1 other heritage site, 2 other site,
# 3 possible ancient monument, 4 find spot, 5 observation.
MV_TYPES = {
    "rajapinta:muinaisjaannos_piste": 0,
    "rajapinta:rajapinta_muu_kulttuuriperintokohde_piste": 1,
    "rajapinta:rajapinta_muu_kohde_piste": 2,
    "rajapinta:rajapinta_mahdollinen_muinaisjaannos_piste": 3,
    "rajapinta:rajapinta_loytopaikka_piste": 4,
    "rajapinta:rajapinta_havaintokohde_piste": 5,
}
MV_FIELDS = ("mjtunnus", "kohdenimi", "tyyppi", "alatyyppi", "ajoitus", "paikannustarkkuus", "vedenalainen")
# Register sub-types in English, matched by the start of each word; the first match wins.
MV_SUBTYPES = (
    ("hylyt (puu)", "wooden wreck"), ("hylyt (metalli)", "metal wreck"), ("hyly", "wreck"),
    ("löytöpaik", "find spot"), ("taisteluhau", "trenches"), ("juoksuhau", "trenches"),
    ("tykkiasem", "gun positions"), ("tykkipatter", "gun batteries"), ("patteri", "gun batteries"),
    ("ampumapes", "firing positions"), ("ampuma-asem", "firing positions"), ("konekivä", "machine-gun nests"),
    ("bunkk", "bunkers"), ("betonilinn", "concrete bunkers"), ("korsu", "dugouts"),
    ("linnoit", "fortifications"), ("varustu", "fortifications"), ("linna", "castle"), ("valli", "ramparts"),
    ("kivirakente", "stone structures"), ("kivilaite", "stone structures"), ("kasarm", "barracks"),
    ("luola", "caves and tunnels"), ("tunnel", "tunnels"), ("panssariest", "tank obstacles"),
    ("este", "obstacles"), ("tähysty", "observation posts"), ("kuop", "pits"), ("kaivann", "pits"),
    ("varikko", "depot"), ("ruutikellar", "powder magazine"), ("kellar", "cellars"),
)
HERITAGE_Z = 7  # heritage sites are few, so they're fetched for whole zoom-7 tiles at once
HERITAGE_REGIONS = 6  # regions kept in RAM

# Zoom from which each layer is drawn.
DEFENCE_MIN_Z = 13  # coastal defence sites on land, only drawn up close
COAST_REACH = UNITS // 12  # block units (about 800 m): land sites further from the sea are left out
LAYER_MIN_Z = {"depth": MIN_Z, "contour": MIN_Z, "sounding": 11, "farea": 11, "fline": MIN_Z,
               "lead": 11, "route": 11, "restrict": 12, "aid": MIN_Z, "sector": 11, "shore": 12, "light": 10,
               "rock": 12, "rockarea": 12, "rockctr": 12, "trock": 12, "reserve": 11, "wreck": 12, "name": MIN_Z, "heritage": 11,
               "tss": MIN_Z, "tssline": MIN_Z, "pilot": 10, "call": 11, "pier": 12, "sign": 13, "cable": 11,
               "lake": 10, "height": 12, "road": 12, "rail": 12, "building": 13, "buildarea": 13, "landmark": 12,
               "xland": MIN_Z, "xdepth": MIN_Z}
XDEPTH_MIN_RING = 2.0  # tile units: foreign depth rings smaller than this aren't drawn (islets and specks)
# Zoomed out (overview tiles), a contour smaller than this (tile units, a closed one round a
# single shoal, or a stray bit) is left out, and the rest are smoothed: the deep contours'
# shapes, not every shoal's ring (ben, Nov 2026: "no need to show exactly all of them"; in
# the Archipelago Sea a zoom-8 tile had over 3000, nearly all of them such rings).
CONTOUR_MIN = 16
# Zoomed further out, bigger (8: when made from zoom 9's tiles). Zooms 10-12 leave out the
# smallest rings too, unsmoothed (ben, Nov 2026: "make the zooms less messy"; the light blue
# still shows each shoal under 10 m), and from zoom 13 every contour is drawn.
# In the open Bay of Bothnia (10-30 m deep, flat) the 20 m line wanders round every rise of
# the seabed, and with the old sizes zooms 8-10 were a maze of blue scraps (ben, Dec 2026:
# "the north still looks like this"): there only the lines a few km across stay.
CONTOUR_MIN_AT = {12: 10, 11: 14, 10: 48, 9: 64, 8: 96}
HOLE_MIN = 1.5  # tile units: zoomed out, a hole in a depth area smaller than this (an islet) is filled
LINE_MARGIN = UNITS * TILE_BUFFER // EXTENT  # block units lines are kept past a block's edge (see build_into)
# A contour piece cut where a block's data (or a smaller tile's buffer) ends is judged by this
# share of the size: it goes on beyond, but most cut pieces are the ends of small rings.
CUT_CONTOUR_SHARE = 0.5


def _at_margin(x0: float, y0: float, x1: float, y1: float) -> bool:
    """Whether a line's box (block units) reaches where the block's data ends (build_into)."""
    return x0 <= -LINE_MARGIN + 1 or y0 <= -LINE_MARGIN + 1 or x1 >= UNITS + LINE_MARGIN - 1 or y1 >= UNITS + LINE_MARGIN - 1


CHART_THREADS = 2  # worker threads for the chart's parsing, building and cutting


_pool: ThreadPoolExecutor | None = None


async def in_thread(fn: Callable, /, *args: Any) -> Any:
    """``asyncio.to_thread`` on the chart's own few threads. Python runs one thread at a
    time anyway, so more of them only let more blocks be half built at once, each holding
    its parsed data (and, with glibc, each thread keeps a memory pool of its own)."""
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(CHART_THREADS, thread_name_prefix="chart")
    return await asyncio.get_running_loop().run_in_executor(_pool, partial(fn, *args))


_io_pool: ThreadPoolExecutor | None = None


async def in_io(fn: Callable, /, *args: Any) -> Any:
    """Quick file work (reading a tile kept on disk) on a thread of its own, so a tile that
    is ready is never queued behind the chart threads' parsing and cutting."""
    global _io_pool
    if _io_pool is None:
        _io_pool = ThreadPoolExecutor(1, thread_name_prefix="chart-io")
    return await asyncio.get_running_loop().run_in_executor(_io_pool, partial(fn, *args))


def source_names(key: str) -> list[tuple[str | None, str]]:
    """(tag, type name) of everything a layer is fetched from; the tag is None for a layer
    with a single source."""
    names = SOURCES[key][1]
    if isinstance(names, str):
        return [(None, names)]
    return [(tag, name) for tag, alts in names.items() for name in alts]


def service_of(name: str) -> str:
    prefix = name.split(":", 1)[0] if ":" in name else ""
    return SERVICES.get(prefix, MML_API)


# --- geometry ------------------------------------------------------------------------

def clip_ring(pts: list[tuple[float, float]], x0: float, y0: float, x1: float, y1: float) -> list:
    """Sutherland-Hodgman: the part of a polygon ring inside the box. Edges along the
    box are fine for filling, which is all rings are used for."""
    for edge in range(4):
        if not pts:
            return pts
        out = []
        px, py = pts[-1]
        for cx, cy in pts:
            if edge == 0:
                cin, pin = cx >= x0, px >= x0
            elif edge == 1:
                cin, pin = cx <= x1, px <= x1
            elif edge == 2:
                cin, pin = cy >= y0, py >= y0
            else:
                cin, pin = cy <= y1, py <= y1
            if cin != pin:
                if edge < 2:
                    xe = x0 if edge == 0 else x1
                    out.append((xe, py + (cy - py) * (xe - px) / (cx - px)))
                else:
                    ye = y0 if edge == 2 else y1
                    out.append((px + (cx - px) * (ye - py) / (cy - py), ye))
            if cin:
                out.append((cx, cy))
            px, py = cx, cy
        pts = out
    return pts


def clip_line(pts: list[tuple[float, float]], x0: float, y0: float, x1: float, y1: float) -> list[list]:
    """Liang-Barsky per segment: the pieces of a line inside the box."""
    parts: list[list] = []
    cur: list = []
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        t0, t1 = 0.0, 1.0
        ok = True
        for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
            if p == 0:
                if q < 0:
                    ok = False
                    break
            else:
                t = q / p
                if p < 0:
                    if t > t1:
                        ok = False
                        break
                    t0 = max(t0, t)
                else:
                    if t < t0:
                        ok = False
                        break
                    t1 = min(t1, t)
        if not ok:
            if len(cur) > 1:
                parts.append(cur)
            cur = []
            continue
        # The vertices themselves where the segment isn't cut: worked out (a + 1.0 * (b - a)),
        # a vertex may come out a hair off, and the line was then split there in two.
        start = (ax, ay) if t0 == 0.0 else (ax + t0 * dx, ay + t0 * dy)
        end = (bx, by) if t1 == 1.0 else (ax + t1 * dx, ay + t1 * dy)
        if not cur or cur[-1] != start:
            if len(cur) > 1:
                parts.append(cur)
            cur = [start]
        cur.append(end)
        if t1 < 1.0:
            parts.append(cur)
            cur = []
    if len(cur) > 1:
        parts.append(cur)
    return parts


def simplify(pts: list, tol: float) -> list:
    """Douglas-Peucker with a squared tolerance, keeping the end points."""
    n = len(pts)
    if n < 3:
        return pts
    keep = [False] * n
    keep[0] = keep[-1] = True
    tol2 = tol * tol
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if len2 == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len2))
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best:
                best, idx = d, i
        if best > tol2:
            keep[idx] = True
            stack.append((a, idx))
            stack.append((idx, b))
    return [p for p, k in zip(pts, keep) if k]


def chaikin(pts: list, tol: float, rounds: int = 2) -> list:
    """A line's corners cut (Chaikin's corner cutting, keeping the end points), then
    simplified again: smooth curves where a simplified line has sharp kinks."""
    if len(pts) < 3:
        return pts
    for _ in range(rounds):
        out = [pts[0]]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            out.append((0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by))
            out.append((0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by))
        out.append(pts[-1])
        pts = out
    return simplify(pts, tol)


def _bbox(pts) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _flat(pts) -> list[int]:
    """[(x, y), ...] -> [x0, y0, x1, y1, ...] as whole tile units, dropping repeats."""
    out: list[int] = []
    for x, y in pts:
        xi, yi = round(x), round(y)
        if len(out) >= 2 and out[-2] == xi and out[-1] == yi:
            continue
        out += (xi, yi)
    return out


def land_ring(flat: list) -> list:
    """A flat land ring turned the way all land rings go (clockwise on screen, y down), so
    the panel's nonzero fill joins overlapping pieces instead of cancelling them. Until
    0.75.0 the land outside Finland (FOREIGN) went the other way round from Natural Earth's
    base map under it, and where both were drawn (Sweden and Estonia) the two cancelled out
    and no land was painted: the Bay of Bothnia's Swedish side showed the map under the
    chart, its islands as holes (Nov 2026)."""
    n = len(flat) - len(flat) % 2
    s = sum(flat[i] * flat[(i + 3) % n] - flat[(i + 2) % n] * flat[i + 1] for i in range(0, n, 2))
    if s <= 0:
        return flat
    out: list = []
    for i in range(n - 2, -1, -2):
        out += (flat[i], flat[i + 1])
    return out


# --- coordinates ---------------------------------------------------------------------


# --- compact block layers -------------------------------------------------------------

class Layer:
    """One layer of a block as flat int32 arrays instead of nested lists.

    Every row has a property tuple (``props[pi[i]]``; repeated tuples are shared).
    Points: ``co[2i], co[2i+1]``. Lines: vertices ``vo[i]..vo[i+1]``. Areas: rings
    ``rs[i]..rs[i+1]``, ring r being vertices ``vo[r]..vo[r+1]``. Vertex v is
    ``co[2v], co[2v+1]``; lines and areas also have a bounding box, ``bb[4i:4i+4]``.
    """

    __slots__ = ("kind", "props", "pi", "bb", "rs", "vo", "co")
    ARRAYS = {"point": ("pi", "co"), "line": ("pi", "bb", "vo", "co"), "area": ("pi", "bb", "rs", "vo", "co")}

    def __init__(self, kind: str):
        self.kind = kind
        self.props: list = []
        self.pi = array("i")
        self.bb = array("i")
        self.rs = array("i", [0])
        self.vo = array("i", [0])
        self.co = array("i")

    @property
    def n(self) -> int:
        return len(self.pi)

    def nbytes(self) -> int:
        return sum(len(getattr(self, a)) * 4 for a in self.ARRAYS[self.kind]) + 120 * len(self.props) + 400

    def bbox(self, i: int) -> tuple[int, int, int, int]:
        b = 4 * i
        return self.bb[b], self.bb[b + 1], self.bb[b + 2], self.bb[b + 3]

    def rings(self, i: int) -> range:
        return range(self.rs[i], self.rs[i + 1])

    def pts(self, v0: int, v1: int) -> list[tuple[int, int]]:
        co = self.co
        return [(co[2 * v], co[2 * v + 1]) for v in range(v0, v1)]


class LayerBuilder:
    """Appends rows to a Layer, sharing repeated property tuples."""

    def __init__(self, kind: str):
        self.layer = Layer(kind)
        self._index: dict[tuple, int] = {}
        self.seen: set | None = None  # set when one feature may come twice (under two type names)

    def _row(self, props) -> None:
        key = tuple(props)
        i = self._index.get(key)
        if i is None:
            i = self._index[key] = len(self.layer.props)
            self.layer.props.append(key)
        self.layer.pi.append(i)

    def point(self, props, x: float, y: float) -> None:
        self._row(props)
        self.layer.co.extend((round(x), round(y)))

    def _vertices(self, pts) -> tuple[int, int, int, int] | None:
        """Adds a run of vertices (dropping repeats); its bbox, or None if under two."""
        co, vo = self.layer.co, self.layer.vo
        start = len(co)
        lx = ly = None
        for x, y in pts:
            x, y = round(x), round(y)
            if x == lx and y == ly:
                continue
            co.append(x)
            co.append(y)
            lx, ly = x, y
        if len(co) - start < 4:
            del co[start:]
            return None
        xs, ys = co[start::2], co[start + 1::2]
        vo.append(len(co) // 2)
        return min(xs), min(ys), max(xs), max(ys)

    def line(self, props, pts) -> None:
        bb = self._vertices(pts)
        if bb is not None:
            self._row(props)
            self.layer.bb.extend(bb)

    def area(self, props, rings) -> None:
        L = self.layer
        boxes = []
        for ring in rings:
            mark = len(L.vo)
            bb = self._vertices(ring)
            if bb is not None and L.vo[-1] - L.vo[-2] >= 3:
                boxes.append(bb)
            elif bb is not None:  # fewer than three corners: no area
                del L.co[2 * L.vo[-2]:]
                del L.vo[mark:]
        if not boxes:
            return
        self._row(props)
        L.rs.append(len(L.vo) - 1)
        L.bb.extend((min(b[0] for b in boxes), min(b[1] for b in boxes),
                     max(b[2] for b in boxes), max(b[3] for b in boxes)))


def _scalar(value: Any) -> Any:
    """A property value that can be stored and hashed: lists become comma lists."""
    if isinstance(value, (list, tuple)):
        return ",".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return value


def layers_from_rows(rows: dict[str, list]) -> dict[str, Layer]:
    """Layers from rows in the old list form: areas [props, bbox, rings], lines
    [props, bbox, line], points [props, x, y]. Used by tests and to convert old files."""
    out = {}
    for key, items in rows.items():
        kind = SOURCES[key][2] if key in SOURCES else "point"
        b = LayerBuilder(kind)
        for row in items:
            _add_row(b, row)
        out[key] = b.layer
    return out


def _add_row(b: LayerBuilder, row: list) -> None:
    if b.layer.kind == "point":
        b.point([_scalar(v) for v in row[0]], row[1], row[2])
    elif b.layer.kind == "line":
        b.line([_scalar(v) for v in row[0]], row[2])
    else:
        b.area([_scalar(v) for v in row[0]], row[2])


def _dp(co: array, v0: int, v1: int, tol: float) -> list[int]:
    """Douglas-Peucker on vertices v0..v1-1 of a flat coordinate array: the ones to keep."""
    n = v1 - v0
    if n < 3 or tol <= 0:
        return list(range(v0, v1))
    keep = bytearray(n)
    keep[0] = keep[-1] = 1
    tol2 = tol * tol
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = co[2 * (v0 + a)], co[2 * (v0 + a) + 1]
        bx, by = co[2 * (v0 + b)], co[2 * (v0 + b) + 1]
        dx, dy = bx - ax, by - ay
        len2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for i in range(a + 1, b):
            px, py = co[2 * (v0 + i)], co[2 * (v0 + i) + 1]
            if len2 == 0:
                d = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len2))
                d = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d > best:
                best, idx = d, i
        if best > tol2:
            keep[idx] = 1
            stack.append((a, idx))
            stack.append((idx, b))
    return [v0 + i for i in range(n) if keep[i]]


def _point_shown(key: str, props: tuple, max_z: int) -> bool:
    """Whether a point could be drawn at or below a zoom (zoomed-out levels skip the rest)."""
    if key == "aid":
        return max_z >= 12 or AID_TYPES.get(str(props[0] or "").lower()) in MAJOR_AIDS \
            or (max_z >= LIT_AID_Z and _pad(props, 3)[2] == "K")
    if key == "name":
        text = str(props[0] or "")
        code = _int(props[2]) if len(props) > 2 else None
        return _name_min_z(code, _name_kind(code, text), text) <= max_z
    return True


def _height_m(value: Any) -> float | int | None:
    """A land contour's height in metres (see HEIGHT_MM_FROM)."""
    v = _num(value)
    if v is not None and abs(v) >= HEIGHT_MM_FROM:
        v /= 1000
    return int(v) if v is not None and v == int(v) else v


def _multiple(value: Any, step: float) -> bool:
    v = _num(value)
    return v is not None and abs(v / step - round(v / step)) < 1e-6


def _shown(key: str, props: tuple, max_z: int, classes: dict[int, int]) -> bool:
    """Whether a line or area could be drawn at or below a zoom."""
    if key == "contour":
        d = _num(props[0])
        return d in CONTOURS and not (max_z < 12 and d < 10) and not (max_z <= 9 and d not in OVERVIEW_CONTOURS)
    if key == "height":
        return max_z > 13 or _multiple(_height_m(props[0]), 10)  # zoom 12 shows every 20 m, 13 every 10 m
    if max_z <= OVERVIEW_LEVEL[0]:
        if key == "tss":
            return props[0] in OVERVIEW_TSS or props[0] in WATER_TSS
        if key == "tssline":
            return props[0] in OVERVIEW_TSSLINE
        if key == "fline":
            return classes.get(_int(_pad(props, 2)[1])) in OVERVIEW_FAIRWAYS
    return True


def _reduce(key: str, layer: Layer, max_z: int, tol: float, smallest: int,
            classes: dict[int, int] | None = None) -> Layer:
    """A simplified copy of a layer for zoomed-out tiles."""
    b = LayerBuilder(layer.kind)
    co = layer.co
    classes = classes or {}
    for i in range(layer.n):
        props = layer.props[layer.pi[i]]
        if layer.kind == "point":
            if _point_shown(key, props, max_z):
                b.point(props, co[2 * i], co[2 * i + 1])
            continue
        x0, y0, x1, y1 = layer.bbox(i)
        if x1 - x0 < smallest and y1 - y0 < smallest:
            continue
        if not _shown(key, props, max_z, classes):
            continue
        if key == "buildarea" and max_z < 14 and (x1 - x0) * (y1 - y0) < BIG_BUILDING_BOX:
            continue
        if key == "fline" and max_z <= OVERVIEW_LEVEL[0]:
            # Overviews have no routes to look the fairway class up in: it goes with the line.
            props = (*_pad(props, 2)[:2], classes.get(_int(_pad(props, 2)[1])))
        if layer.kind == "line":
            b.line(props, [(co[2 * v], co[2 * v + 1]) for v in _dp(co, layer.vo[i], layer.vo[i + 1], tol)])
        else:
            rings = []
            for r in layer.rings(i):
                v0, v1 = layer.vo[r], layer.vo[r + 1]
                xs, ys = co[2 * v0:2 * v1:2], co[2 * v0 + 1:2 * v1:2]
                if max(xs) - min(xs) < smallest and max(ys) - min(ys) < smallest:
                    continue  # an islet or a pool too small to see, rather than a speck
                kept = _dp(co, v0, v1, tol)
                if len(kept) >= 3:
                    rings.append([(co[2 * v], co[2 * v + 1]) for v in kept])
            b.area(props, rings)
    return b.layer


def make_levels(full: dict[str, Layer]) -> list[dict[str, Layer]]:
    """The levels of detail stored in a block file, from the full data."""
    levels = []
    for max_z, tol, smallest in LEVELS:
        if not tol:
            levels.append(full)
            continue
        levels.append({key: _reduce(key, layer, max_z, tol, smallest) for key, layer in full.items()
                       if LAYER_MIN_Z.get(key, 99) <= max_z})
    return levels


def make_overview(layers: dict[str, Layer]) -> dict[str, Layer]:
    """What of a block's layers overview charts show, much simplified: depths, the deeper
    contours, routeing, merchant fairways, major lights, towns and seas. From the full data,
    or from LEVELS[0] for files written before overviews."""
    max_z, tol, smallest = OVERVIEW_LEVEL
    route = layers.get("route")
    classes = {_int(p[1]): _int(p[0]) for p in (route.props if route else ()) if _int(p[1]) is not None}
    return {key: _reduce(key, layer, max_z, tol, smallest, classes) for key, layer in layers.items()
            if LAYER_MIN_Z.get(key, 99) <= max_z}


# --- block files ----------------------------------------------------------------------
# A block part file is gzip: a magic line, then for each level of detail a JSON header
# line (layer kinds, property tuples, array lengths) followed by the raw int32 arrays.
# Reading a zoomed-out level stops early, so it never touches the detailed data. Files
# written since overviews start with one more such section, the overview level (its
# header says "ov"), which read_block skips: level numbers stay those of LEVELS.

MAGIC = b"FWCHART2\n"
SUFFIX = ".fwc"
OLD_SUFFIX = ".json.gz"  # the earlier JSON format, converted on first use
DISK_COUNT_S = 120  # how long the count of chart files on disk is kept (Settings shows it)


def write_block(path: Path, meta: dict, levels: list[dict[str, Layer]],
                overview: dict[str, Layer] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    sections = ([({**meta, "ov": 1}, overview)] if overview is not None else []) + [(meta, L) for L in levels]
    with gzip.open(tmp, "wb", compresslevel=5) as f:
        f.write(MAGIC)
        for head_meta, layers in sections:
            head = {**head_meta, "layers": {key: {"k": L.kind, "p": L.props,
                                                   "n": [len(getattr(L, a)) for a in Layer.ARRAYS[L.kind]]}
                                             for key, L in layers.items()}}
            f.write(json.dumps(head, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
            for L in layers.values():
                for a in Layer.ARRAYS[L.kind]:
                    arr = getattr(L, a)
                    if sys.byteorder != "little":
                        arr = array("i", arr)
                        arr.byteswap()
                    arr.tofile(f)
    os.replace(tmp, path)


def _read_section(f, keep: bool, only: Iterable[str] | None = None) -> tuple[dict, dict[str, Layer]]:
    head = json.loads(f.readline())
    layers: dict[str, Layer] = {}
    for key, spec in head.pop("layers").items():
        if not keep or (only is not None and key not in only):
            f.seek(4 * sum(spec["n"]), 1)
            continue
        L = Layer(spec["k"])
        L.props = [tuple(p) for p in spec["p"]]
        for name, n in zip(Layer.ARRAYS[spec["k"]], spec["n"]):
            arr = array("i")
            arr.fromfile(f, n)
            if sys.byteorder != "little":
                arr.byteswap()
            setattr(L, name, arr)
        layers[key] = L
    return head, layers


def read_block(path: Path, level: int, only: Iterable[str] | None = None) -> tuple[dict, dict[str, Layer]]:
    """(meta, layers) of one level of a block file; ``only``: just those layers."""
    with gzip.open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path.name} is not a chart block")
        lvl = 0
        while True:
            head, layers = _read_section(f, lvl == level, only)
            if head.get("ov"):
                continue  # the overview level
            if lvl == level:
                return head, layers
            lvl += 1


def read_overview(path: Path, only: Iterable[str] | None = None) -> dict[str, Layer]:
    """A block file's overview level; made from its first level for files older than overviews.
    ``only``: just those layers."""
    with gzip.open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path.name} is not a chart block")
        head, layers = _read_section(f, True, only)
    return layers if head.get("ov") else make_overview(layers)


def block_contours(paths: list[Path], level: int | None) -> Layer | None:
    """A block's contour layer as make_tile gets it (its foreign rows added to Traficom's) from
    its part files in PARTS order: ``level`` a stored level, or None for the overview level."""
    from .foreign import merge_into
    layers: dict[str, Layer] = {}
    for path in paths:
        try:
            got = read_overview(path, ("contour",)) if level is None else read_block(path, level, ("contour",))[1]
        except (OSError, ValueError, EOFError, KeyError):
            continue
        if _part_of(path) == FOREIGN_PART:
            merge_into(layers, got)
        else:
            layers.update(got)
    return layers.get("contour")


def _part_of(path: Path) -> str:
    """A block part file's part ("" for the base part)."""
    bits = path.name.split(".")
    return bits[1] if len(bits) == 3 else ""


def read_meta(path: Path) -> dict:
    """Just the header of a block file (whether layers were missing, and so on)."""
    with gzip.open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path.name} is not a chart block")
        head = json.loads(f.readline())
    head.pop("layers", None)
    return head


def _iter_old(path: Path) -> Iterator[tuple[str, Any]]:
    """Rows of an old JSON block file one at a time, so converting a big file never
    holds it all in memory: ("missing", [...]) first, then (layer, row) pairs."""
    dec = json.JSONDecoder()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        buf, pos = "", 0

        def fill() -> bool:
            nonlocal buf, pos
            chunk = f.read(1 << 16)
            if not chunk:
                return False
            buf, pos = buf[pos:] + chunk, 0
            return True

        def char() -> str:
            while pos >= len(buf):
                if not fill():
                    raise ValueError("chart block ends early")
            return buf[pos]

        def value() -> Any:
            nonlocal pos
            while True:
                try:
                    v, end = dec.raw_decode(buf, pos)
                except json.JSONDecodeError:
                    if not fill():
                        raise
                    continue
                pos = end
                return v

        while '"layers":{' not in buf:
            if not fill():
                raise ValueError("no layers in chart block")
        start = buf.index('"missing":') + len('"missing":') if '"missing":' in buf else -1
        if start >= 0:
            pos = start
            yield "missing", value()
        pos = buf.index('"layers":{') + len('"layers":{')
        while char() != "}":
            if char() == ",":
                pos += 1
            key = value()
            for expected in ":[":
                if char() != expected:
                    raise ValueError("unexpected chart block layout")
                pos += 1
            while char() != "]":
                if char() == ",":
                    pos += 1
                yield key, value()
            pos += 1


def convert_old(path: Path) -> tuple[dict, list[dict[str, Layer]]]:
    """An old JSON block file as (meta, levels)."""
    builders: dict[str, LayerBuilder] = {}
    missing: list = []
    for key, row in _iter_old(path):
        if key == "missing":
            missing = row
            continue
        if key not in SOURCES:
            continue
        b = builders.get(key)
        if b is None:
            b = builders[key] = LayerBuilder(SOURCES[key][2])
        _add_row(b, row)
    full = {key: b.layer for key, b in builders.items()}
    return {"v": 2, "missing": missing}, make_levels(full)


def block_bounds(bx: int, by: int) -> tuple[float, float, float, float]:
    """Web-mercator metres of a block: (minx, miny, maxx, maxy)."""
    size = 2 * HALF / 2**BLOCK_Z
    minx = -HALF + bx * size
    maxy = HALF - by * size
    return minx, maxy - size, minx + size, maxy


def to_block(bx: int, by: int) -> Callable[[float, float], tuple[float, float]]:
    minx, _, _, maxy = block_bounds(bx, by)
    scale = UNITS / (2 * HALF / 2**BLOCK_Z)
    return lambda x, y: ((x - minx) * scale, (maxy - y) * scale)


def lonlat_to_mercator(lon: float, lat: float) -> tuple[float, float]:
    x = lon * HALF / 180
    y = math.log(math.tan((90 + lat) * math.pi / 360)) * HALF / math.pi
    return x, y


FINNISH_WATERS_M = [lonlat_to_mercator(lon, lat) for lon, lat in FINNISH_WATERS]
NEAR_M = 30000  # Finnish chart data reaches a little past FINNISH_WATERS


def _in_poly(px: float, py: float, poly: list) -> bool:
    inside = False
    k = len(poly) - 1
    for n, (xi, yi) in enumerate(poly):
        xj, yj = poly[k]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        k = n
    return inside


def near_finland(bounds: tuple[float, float, float, float]) -> bool:
    """Whether a block could hold Finnish chart data (it touches FINNISH_WATERS, give or take)."""
    minx, miny, maxx, maxy = bounds[0] - NEAR_M, bounds[1] - NEAR_M, bounds[2] + NEAR_M, bounds[3] + NEAR_M
    poly = FINNISH_WATERS_M
    if any(minx <= x <= maxx and miny <= y <= maxy for x, y in poly):
        return True
    for i in range(5):
        for j in range(5):
            if _in_poly(minx + (maxx - minx) * i / 4, miny + (maxy - miny) * j / 4, poly):
                return True
    return False


# The Gulf of Finland, Hanko to the eastern border (lon/lat): what "Keep chart on NAS" kept
# before all of Finnish waters (it still comes first).
KEEP_AREA = (22.7, 59.45, 28.2, 60.75)
PANEL_QUIET = 1.5  # s without tile requests before background chart work goes on
PANEL_YIELD_MAX = 20.0  # s background work waits for the panel at most, per step
DISK_WAIT = 4.0  # s a tile request waits when its blocks are on disk (only reading and cutting)
KEEP_PAUSE = 1.0  # s between downloads, to be gentle on Traficom and Väylävirasto
KEEP_RECHECK = 6 * 3600  # s between passes that refresh blocks older than MAX_AGE
PRECUT_EVERY = 25  # blocks fetched (for the overview) between making the zoomed-out tiles again
# The blocks "Keep chart on NAS" keeps: every zoom-11 block with Finnish water in it, sea or
# lake (built by tools/build_ne_base.py from Natural Earth and FINNISH_WATERS), the Gulf of
# Finland first, then the Archipelago Sea and Åland, the Bothnian Sea, the Bay of Bothnia and
# the lakes.
KEEP_FILE = Path(__file__).parent / "keep_blocks.json"


# FINNISH_WATERS's sea border away from the mainland, from the Bothnian Bay round Åland and
# along the Gulf of Finland to off Kotka (not the top of the Bothnian Bay, where Tornio is on
# it, nor the last stretch to the land border at Virolahti), as (stretch, metres): a block
# this close to a stretch counts as on it. Closer by Kvarken's and Åland's islands, so that
# a big island is never far enough in to be outside the depth areas' holes.
SEA_BORDER = ((FINNISH_WATERS_M[3:7], 2000), (FINNISH_WATERS_M[6:10], 10000),
              (FINNISH_WATERS_M[9:13], 2000), (FINNISH_WATERS_M[12:21], 10000))


@lru_cache(maxsize=4096)
def near_sea_border(bx: int, by: int) -> bool:
    """Whether a block lies on (or near) the sea border, where there's no mainland."""
    x0, y0, x1, y1 = block_bounds(bx, by)
    return any(clip_line(line, x0 - m, y0 - m, x1 + m, y1 + m) for line, m in SEA_BORDER)


def _in_finnish_waters(bx: int, by: int, ux: float, uy: float) -> bool:
    """Whether a point in block units lies inside FINNISH_WATERS."""
    minx, _, maxx, maxy = block_bounds(bx, by)
    scale = (maxx - minx) / UNITS
    return _in_poly(minx + ux * scale, maxy - uy * scale, FINNISH_WATERS_M)


@lru_cache(maxsize=4096)
def block_in_finnish_waters(bx: int, by: int) -> bool:
    """Whether a whole block lies inside FINNISH_WATERS."""
    x0, y0, x1, y1 = block_bounds(bx, by)
    return all(_in_poly(x, y, FINNISH_WATERS_M) for x in (x0, x1) for y in (y0, y1)) \
        and not any(x0 < x < x1 and y0 < y < y1 for x, y in FINNISH_WATERS_M)


# --- where Traficom's depths stop short ------------------------------------------------
# Land is painted under the depth areas, so whatever no depth area covers shows as land. But
# out at sea Traficom's depth areas stop at chart limits (straight or stepped edges), in
# places well inside FINNISH_WATERS, and that made land of open sea (tan strips and patches
# south of Ekenäs, Oct 2026). Nor do they always fill their own holes there: by a chart limit
# and out at the sea border a deep area's hole (a shoal) may come without the shallower area
# that fills it, and no contours either (30-100 m all round off Bogskär and south of Åland,
# Oct 2026), which made made-up islands. So the places in a block that no depth area covers
# are looked at on a grid of the block and its margin, by the water along their edge: a shore
# always has a depth area from the surface (a least depth of 0, or drying) along it, so a
# place with mostly such water by it is land (an island, or the mainland), and so is one on
# Natural Earth's land. One with only deeper water by it is sea: open sea past a chart limit,
# or a shoal missing its own area. The sea is painted as deep water, a little past its edge
# (under the depth areas, so no seam shows) but never onto the land beside it.
GAP_CELLS = 256  # grid cells across a block (about 40 m each)
GAP_CELLS_OVERVIEW = 64  # for overview tiles, where a block is 32-64 px across
NE_SHARE = 0.25  # a place this much on Natural Earth's land is land
GAP_GROW = 2  # cells the sea is painted past its edge, under the depth areas
# A place no depth area covers, with water all round, is an island if this share of the water
# along its edge is a shore's (a quay can have deep water by it, so not all of it need be).
ISLAND_SHORE = 0.1
# Grid cell values: 0 no depth area; a depth area's least depth (DRVAL1) as 1 up to 0 m (drying
# or from the surface: the kind along a shore), 2 under 3 m, 3 under 6, 4 under 10, 5 deeper,
# the shallowest drawn last, so a shore's cells carry its own; WATER_CELL dredged and
# unsurveyed areas.
SHORE_CELLS = (1,)
DEEP_CELLS = (2, 3, 4, 5)
WATER_CELL = 7
_EMPTY_RUN = re.compile(rb"\x00+")
_SET_RUN = re.compile(rb"\x01+")
_ONE_RUN = re.compile(r"1+")
# Natural Earth's land, minor islands and lakes at 1:10m (public domain, naturalearthdata.com),
# 5-40°E 53-75°N, simplified to 0.002° (built by tools/build_ne_base.py): only good to a few
# hundred metres, which is plenty to tell the mainland from open sea, and for the base map
# drawn where no chart data is (see add_base). Each kind is a list of polygons [outer, hole,
# ...], rings flat [lon, lat, ...], outer rings anticlockwise and holes clockwise; "sea" is
# the box less the land, "fi_sea" FINNISH_WATERS less the land. Land and sea come cut on a 1°
# by 0.5° grid, so a tile clips only the pieces near it.
NE_BASE_FILE = Path(__file__).parent / "ne_base.json"
NE_KINDS = ("land", "lakes", "sea", "fi_sea")
_ne_base: dict | None = None


def ne_base() -> dict[str, list[tuple[tuple[float, float, float, float], list[array]]]]:
    """The base map as web-mercator polygons: per kind [(bbox, [ring, ...]), ...], rings as
    float32 [x0, y0, x1, y1, ...] (about 0.6 MB kept, read on first use)."""
    global _ne_base
    if _ne_base is None:
        data = json.loads(NE_BASE_FILE.read_text())
        out = {}
        for kind in NE_KINDS:
            polys = []
            for poly in data.get(kind, ()):
                rings = []
                for flat in poly:
                    ring = array("f")
                    for i in range(0, len(flat) - 1, 2):
                        ring.extend(lonlat_to_mercator(flat[i], flat[i + 1]))
                    rings.append(ring)
                xs, ys = rings[0][0::2], rings[0][1::2]
                polys.append(((min(xs), min(ys), max(xs), max(ys)), rings))
            out[kind] = polys
        del data
        _ne_base = out
    return _ne_base


def ne_land() -> list[tuple[tuple[float, float, float, float], list[array]]]:
    """Natural Earth's land (see ne_base)."""
    return ne_base()["land"]


# --- the base map ----------------------------------------------------------------------
# Where a tile has no Finnish chart data (blocks not fetched yet, or with no depth areas, as
# inland), it gets Natural Earth's land, lakes and sea instead of a hole, so the chart reads
# as one map at every zoom: no tan rectangles round the blocks that have data, no other map
# showing through. With the foreign side on, the sea is only Finland's there (the depth model
# draws the rest, and Natural Earth's coarse sea would cover its islands); land and lakes go
# under everything, so they're drawn everywhere.
BASE_ALL, BASE_FINNISH = "all", "fi"


def _rects_without(rect: tuple[float, float, float, float],
                   cut: tuple[float, float, float, float]) -> list[tuple[float, float, float, float]]:
    """A rect less another, as up to four rects."""
    x0, y0, x1, y1 = rect
    cx0, cy0, cx1, cy1 = max(x0, cut[0]), max(y0, cut[1]), min(x1, cut[2]), min(y1, cut[3])
    if cx0 >= cx1 or cy0 >= cy1:
        return [rect]
    out = [(x0, y0, x1, cy0), (x0, cy1, x1, y1), (x0, cy0, cx0, cy1), (cx1, cy0, x1, cy1)]
    return [r for r in out if r[0] < r[2] and r[1] < r[3]]


def _uncovered_rects(z: int, x: int, y: int, covered: set) -> list[tuple[float, float, float, float]]:
    """The parts of a tile (with its buffer) whose blocks aren't in ``covered``, as rects in
    tile units overlapping a unit where they meet (so no seam shows)."""
    lo, hi = -TILE_BUFFER, EXTENT + TILE_BUFFER
    keys = blocks_for(z, x, y)
    if z >= BLOCK_Z:
        return [] if keys[0] in covered else [(lo, lo, hi, hi)]
    n = 2 ** (BLOCK_Z - z)
    size = EXTENT / n
    bx0, by0 = keys[0]
    rects: list[tuple[float, float, float, float]] = []
    open_runs: dict[tuple[int, int], int] = {}
    for j in range(n + 1):
        spans = set()
        if j < n:
            i = 0
            while i < n:
                if (bx0 + i, by0 + j) in covered:
                    i += 1
                    continue
                i0 = i
                while i < n and (bx0 + i, by0 + j) not in covered:
                    i += 1
                spans.add((i0, i))
        for span in [sp for sp in open_runs if sp not in spans]:
            j0 = open_runs.pop(span)
            rects.append((lo if span[0] == 0 else span[0] * size - 1, lo if j0 == 0 else j0 * size - 1,
                          hi if span[1] == n else span[1] * size + 1, hi if j == n else j * size + 1))
        for span in spans:
            open_runs.setdefault(span, j)
    return rects


def ne_clipped(kind: str, z: int, x: int, y: int,
               rect: tuple[float, float, float, float]) -> Iterator[list[list[int]]]:
    """Each base-map polygon of a kind cut to a rect of a tile (tile units), as flat rings."""
    minx, _, maxx, maxy = _tile_mercator(z, x, y)
    k = EXTENT / (maxx - minx)
    tol = 0.5 if z < BLOCK_MIN_Z else 0.35
    r0, r1 = minx + rect[0] / k, minx + rect[2] / k
    r2, r3 = maxy - rect[3] / k, maxy - rect[1] / k
    for (px0, py0, px1, py1), poly in ne_base()[kind]:
        if px1 < r0 or px0 > r1 or py1 < r2 or py0 > r3:
            continue
        rings = []
        for co in poly:
            pts = [((co[i] - minx) * k, (maxy - co[i + 1]) * k) for i in range(0, len(co), 2)]
            part = simplify(clip_ring(pts, *rect), tol)
            if len(part) >= 3:
                flat = _flat(part)
                if len(flat) >= 6:
                    rings.append(flat)
        if rings:
            yield rings


def add_base(rows: dict[str, list], land: list, z: int, x: int, y: int, covered: set, mode: str,
             own_lakes: set = frozenset()) -> None:
    """The base map (see above) into a tile's rows ("lake" and "sea") and its land rings,
    in the parts whose blocks aren't ``covered``. ``own_lakes``: blocks with the Land Survey's
    lakes, which are better than Natural Earth's."""
    rects = _uncovered_rects(z, x, y, covered)
    if not rects:
        return
    minx, miny, maxx, maxy = _tile_mercator(z, x, y)
    k = EXTENT / (maxx - minx)
    finnish: tuple[float, float, float, float] | None = None
    if mode == BASE_FINNISH:
        from .foreign import FOREIGN_AREA
        (fx0, fy1), (fx1, fy0) = lonlat_to_mercator(*FOREIGN_AREA[:2]), lonlat_to_mercator(*FOREIGN_AREA[2:])
        finnish = ((fx0 - minx) * k, (maxy - fy0) * k, (fx1 - minx) * k, (maxy - fy1) * k)

    def clipped(kind: str, rect: tuple[float, float, float, float]) -> Iterator[list[list[int]]]:
        return ne_clipped(kind, z, x, y, rect)

    if own_lakes and z >= BLOCK_Z and blocks_for(z, x, y)[0] in own_lakes:
        lake_rects = []
    elif own_lakes:
        lake_rects = _uncovered_rects(z, x, y, covered | set(own_lakes))
    else:
        lake_rects = rects
    for rect in rects:
        land += [ring for rings in clipped("land", rect) for ring in rings]
        # The sea, or Finland's own where the foreign side draws the rest. Its own polygons,
        # not the rect with the land as holes: the land comes in pieces, and the edge where two
        # meet would be drawn across the land (the panel draws a hairline round water areas).
        outside = [rect] if finnish is None else _rects_without(rect, finnish)
        for part in outside:
            sea = [ring for rings in clipped("sea", part) for ring in rings]
            if sea:
                rows.setdefault("sea", []).append(sea)
        if finnish is not None:
            inside = (max(rect[0], finnish[0]), max(rect[1], finnish[1]), min(rect[2], finnish[2]), min(rect[3], finnish[3]))
            if inside[0] < inside[2] and inside[1] < inside[3]:
                sea = [ring for rings in clipped("fi_sea", inside) for ring in rings]
                if sea:
                    rows.setdefault("sea", []).append(sea)
    for rect in lake_rects:
        for rings in clipped("lakes", rect):
            rows.setdefault("lake", []).append([None, *rings])


def _grid_fill(grid: bytearray, n: int, rings: Iterable[list[tuple[float, float]]], value: int) -> None:
    """Fill rings (grid units: cell i, j spans i..i+1, j..j+1) into an n×n grid, even-odd,
    by each cell's middle."""
    rows: dict[int, list[float]] = {}
    ceil = math.ceil
    for ring in rings:
        px, py = ring[-1]
        for x, y in ring:
            if py != y:
                x0, y0, x1, y1 = (px, py, x, y) if py < y else (x, y, px, py)
                j0, j1 = ceil(y0 - 0.5), ceil(y1 - 0.5)  # the rows whose middle it crosses
                if j0 < j1:
                    dx = (x1 - x0) / (y1 - y0)
                    for j in range(max(0, j0), min(n, j1)):
                        rows.setdefault(j, []).append(x0 + (j + 0.5 - y0) * dx)
            px, py = x, y
    run = bytes([value]) * n
    for j, xs in rows.items():
        xs.sort()
        base = j * n
        for t in range(0, len(xs) - 1, 2):
            i0, i1 = max(0, ceil(xs[t] - 0.5)), min(n, ceil(xs[t + 1] - 0.5))
            if i0 < i1:
                grid[base + i0:base + i1] = run[:i1 - i0]


def _grid_edges(grid: bytearray, n: int, rings: list[list[tuple[float, float]]], value: int,
                holes: bytearray | None = None) -> None:
    """Set every cell the rings' edges pass through, so a band thinner than a cell still
    shows; in ``holes`` (if given) also the cells of every ring but the first."""
    for r, ring in enumerate(rings):
        also = holes if r else None
        px, py = ring[-1]
        for x, y in ring:
            dx, dy = x - px, y - py
            if -0.5 < dx < 0.5 and -0.5 < dy < 0.5:  # most edges are shorter than a cell
                if 0 <= x < n and 0 <= y < n:
                    c = int(y) * n + int(x)
                    grid[c] = value
                    if also is not None:
                        also[c] = 1
            else:
                steps = int(2 * max(abs(dx), abs(dy))) + 1
                for s in range(1, steps + 1):
                    cx, cy = px + dx * s / steps, py + dy * s / steps
                    if 0 <= cx < n and 0 <= cy < n:
                        c = int(cy) * n + int(cx)
                        grid[c] = value
                        if also is not None:
                            also[c] = 1
            px, py = x, y


def _least_depth_cell(drval1: Any, drval2: Any) -> int:
    """A depth area's value on sea_gaps's grid, from its least depth."""
    d1 = _num(drval1)
    if d1 is None:
        d1 = 0 if _depth_band(drval1, drval2) <= 1 else 10
    return 1 if d1 <= 0 else 2 if d1 < 3 else 3 if d1 < 6 else 4 if d1 < 10 else 5


def _grow(rows: list[int], full: int) -> list[int]:
    """Row bit masks grown by a cell every way (diagonals too)."""
    n = len(rows)
    out = []
    for j in range(n):
        v = rows[j] | (rows[j - 1] if j else 0) | (rows[j + 1] if j + 1 < n else 0)
        out.append((v | v << 1 | v >> 1) & full)
    return out


def sea_gaps(bx: int, by: int, depth: Layer | None, tss: Layer | None = None,
             cells: int = GAP_CELLS) -> list[tuple[int, int, int, int]]:
    """The sea in a block that Traficom's depth areas stop short of (see above), as rects
    (x0, y0, x1, y1) in block units."""
    c = UNITS / cells
    m = math.ceil(UNITS * TILE_BUFFER / EXTENT / c)  # the margin the depth areas reach past the block
    n = cells + 2 * m
    grid, shore = bytearray(n * n), bytearray(n * n)

    def rings_of(layer: Layer, i: int) -> list[list[tuple[float, float]]]:
        co = layer.co
        return [[(co[2 * v] / c + m, co[2 * v + 1] / c + m) for v in range(layer.vo[r], layer.vo[r + 1])]
                for r in layer.rings(i)]

    if depth is not None:
        values = [_least_depth_cell(*_pad(depth.props[depth.pi[i]], 2)[:2]) for i in range(depth.n)]
        for i in sorted(range(depth.n), key=lambda i: -values[i]):
            rings = rings_of(depth, i)
            _grid_fill(grid, n, rings, values[i])
            # A shore's holes' edges: islands', which the sea keeps off (a deeper area's holes
            # are shoals, and may be sea themselves: see is_land).
            _grid_edges(grid, n, rings, values[i], shore if values[i] in SHORE_CELLS else None)
    for i in range(tss.n if tss is not None else 0):
        if tss.props[tss.pi[i]][0] in WATER_TSS:
            rings = rings_of(tss, i)
            _grid_fill(grid, n, rings, WATER_CELL)
            _grid_edges(grid, n, rings, WATER_CELL)
    # Natural Earth's land on the grid.
    minx, miny, maxx, maxy = block_bounds(bx, by)
    s = UNITS / (maxx - minx) / c  # cells a metre
    pad = m / s
    land = bytearray(n * n)
    for (x0, y0, x1, y1), poly in ne_land():
        if x1 >= minx - pad and x0 <= maxx + pad and y1 >= miny - pad and y0 <= maxy + pad:
            _grid_fill(land, n, [[((co[i] - minx) * s + m, (maxy - co[i + 1]) * s + m)
                                  for i in range(0, len(co), 2)] for co in poly], 1)
    # The uncovered places: runs of empty cells in each row, joined to the runs they touch
    # in the row above.
    runs: list[tuple[int, int, int]] = []
    parent: list[int] = []

    def root(r: int) -> int:
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        return r

    above: list[int] = []
    for j in range(n):
        row = []
        for mt in _EMPTY_RUN.finditer(grid, j * n, (j + 1) * n):
            row.append(len(runs))
            parent.append(len(runs))
            runs.append((j, mt.start() - j * n, mt.end() - j * n))
        p = q = 0
        while p < len(above) and q < len(row):
            _, pa, pb = runs[above[p]]
            _, qa, qb = runs[row[q]]
            if pa < qb and qa < pb:
                ra, rb = root(above[p]), root(row[q])
                if ra != rb:
                    parent[rb] = ra
            if pb < qb:
                p += 1
            else:
                q += 1
        above = row
    if not runs:
        return []
    # Each place's size, how much of it is on Natural Earth's land, the water along its edge
    # (shore-side or deeper), and whether it reaches the grid's edge.
    stats: dict[int, list] = {}
    for r, (j, a, b) in enumerate(runs):
        st = stats.setdefault(root(r), [0, 0, 0, 0, False])
        base = j * n
        st[0] += b - a
        st[1] += land.count(1, base + a, base + b)
        edge = bytearray()
        if a > 0:
            edge.append(grid[base + a - 1])
        if b < n:
            edge.append(grid[base + b])
        if j > 0:
            edge += grid[base - n + a:base - n + b]
        if j + 1 < n:
            edge += grid[base + n + a:base + n + b]
        st[2] += sum(edge.count(v) for v in SHORE_CELLS)
        st[3] += sum(edge.count(v) for v in DEEP_CELLS)
        st[4] = st[4] or j == 0 or j == n - 1 or a == 0 or b == n

    def is_land(size: int, on_land: int, shore: int, deep: int, open_edge: bool) -> bool:
        if on_land >= NE_SHARE * size:  # Natural Earth's land
            return True
        if not shore and not deep:
            # No depths by it to tell from (dredged or unsurveyed areas): water all round is
            # an island; otherwise Natural Earth's land or not.
            return not open_edge or on_land > 0
        if not open_edge:
            # An island has a shore round it; a hole with only deeper water round it is a
            # shoal whose own depth area didn't come.
            return shore >= ISLAND_SHORE * (shore + deep)
        return shore > deep

    sea = {r for r, st in stats.items() if not is_land(*st)}
    if not sea:
        return []
    full = (1 << n) - 1
    empty, sea_rows, land_rows = [0] * n, [0] * n, [0] * n
    for r, (j, a, b) in enumerate(runs):
        bits = ((1 << (b - a)) - 1) << a
        empty[j] |= bits
        if root(r) in sea:
            sea_rows[j] |= bits
        else:
            land_rows[j] |= bits
    # Grown a little into the water round it, but not next to land or onto an island's shore.
    keep_off = _grow(land_rows, full)
    for j in range(n):
        for mt in _SET_RUN.finditer(shore, j * n, (j + 1) * n):
            keep_off[j] |= ((1 << (mt.end() - mt.start())) - 1) << (mt.start() - j * n)
    for _ in range(GAP_GROW):
        grown = _grow(sea_rows, full)
        sea_rows = [sea_rows[j] | (grown[j] & ~empty[j] & ~keep_off[j]) for j in range(n)]
    # Rects of the block's own cells: each row's runs, joined down while they stay the same.
    rects: list[tuple[int, int, int, int]] = []
    open_runs: dict[tuple[int, int], int] = {}
    inner = ((1 << cells) - 1) << m
    for j in range(m, m + cells + 1):
        spans = set()
        if j < m + cells and sea_rows[j] & inner:
            bits = bin((sea_rows[j] & inner) >> m)[2:][::-1]  # character i is cell i
            spans = {(mt.start(), mt.end()) for mt in _ONE_RUN.finditer(bits)}
        for span in [sp for sp in open_runs if sp not in spans]:
            j0 = open_runs.pop(span)
            rects.append((round(span[0] * c), round((j0 - m) * c), round(span[1] * c), round((j - m) * c)))
        for span in spans:
            open_runs.setdefault(span, j)
    return rects


def keep_blocks() -> list[tuple[int, int]]:
    """The blocks to keep on disk (see KEEP_FILE), in the order they're fetched."""
    return [(bx, by) for bx, by in json.loads(KEEP_FILE.read_text())]


def area_blocks(area: tuple[float, float, float, float] = KEEP_AREA) -> list[tuple[int, int]]:
    """The blocks of an area (lon0, lat0, lon1, lat1) that could hold Finnish chart data."""
    n = 2**BLOCK_Z
    (x0, y1), (x1, y0) = lonlat_to_mercator(area[0], area[1]), lonlat_to_mercator(area[2], area[3])
    size = 2 * HALF / n
    bx0, bx1 = int((x0 + HALF) // size), int((x1 + HALF) // size)
    by0, by1 = int((HALF - y0) // size), int((HALF - y1) // size)
    return [(bx, by) for by in range(by0, by1 + 1) for bx in range(bx0, bx1 + 1)
            if near_finland(block_bounds(bx, by))]


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --- turning WFS features into block data -------------------------------------------

def _rings(geom: dict) -> list[list]:
    """Polygon rings (outer and holes alike) of a Polygon or MultiPolygon."""
    if geom["type"] == "Polygon":
        return list(geom["coordinates"])
    if geom["type"] == "MultiPolygon":
        return [ring for poly in geom["coordinates"] for ring in poly]
    return []


def _lines(geom: dict) -> list[list]:
    if geom["type"] == "LineString":
        return [geom["coordinates"]]
    if geom["type"] == "MultiLineString":
        return list(geom["coordinates"])
    return []


def _points(geom: dict) -> list:
    if geom["type"] == "Point":
        return [geom["coordinates"]]
    if geom["type"] == "MultiPoint":
        return list(geom["coordinates"])
    return []



def _signature(tag: str | None, geom: dict) -> tuple:
    """Enough of a feature's geometry to tell the same feature fetched under two names."""
    coords = geom.get("coordinates")
    first = coords
    while isinstance(first, list) and first and isinstance(first[0], list):
        first = first[0]
    size = len(coords) if isinstance(coords, list) else 0
    inner = coords[0] if size and isinstance(coords[0], list) else None
    return (tag, geom.get("type"), tuple(round(v, 1) for v in (first or [])[:2]), size,
            len(inner) if isinstance(inner, list) else 0)


def _ring_area(pts: list) -> float:
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]))) / 2


def build_into(b: LayerBuilder, bx: int, by: int, key: str, features: Iterable[dict], tag: str | None = None,
               extra: LayerBuilder | None = None, lonlat: bool = False) -> None:
    """Clip a page of a layer's features to the block (with a margin) and add what the
    panel draws to the layer being built. ``tag`` is kept as the "_src" property, ``extra``
    gets a building's outline when it's big enough to draw, and ``lonlat`` says the
    coordinates are degrees (the Land Survey's) rather than web-mercator metres."""
    to_b = to_block(bx, by)
    if lonlat:
        def project(lon, lat):
            return to_b(*lonlat_to_mercator(lon, lat))
    else:
        project = to_b
    kind, wanted = SOURCES[key][2], SOURCES[key][3]
    margin = LINE_MARGIN  # a block-sized tile's buffer, the largest needed
    lo, hi = -margin, UNITS + margin
    pm = POINT_MARGINS.get(key, BLOCK_POINT_MARGIN)
    plo, phi = -pm, UNITS + pm
    tol = FULL_TOL.get(key, 0)
    minx, miny, maxx, maxy = block_bounds(bx, by)
    # Ground metres in a block unit, for building sizes.
    unit_m = (maxx - minx) / UNITS * math.cos(math.radians(mercator_to_lonlat(0, (miny + maxy) / 2)[1]))
    for f in features:
        geom = f.get("geometry")
        if not geom or not geom.get("coordinates"):
            continue
        if b.seen is not None:
            sig = _signature(tag, geom)
            if sig in b.seen:
                continue
            b.seen.add(sig)
        raw = {k.lower(): v for k, v in (f.get("properties") or {}).items()}
        if tag is not None:
            raw["_src"] = tag
        if kind == "area":
            rings = []
            for ring in _rings(geom):
                clipped = clip_ring([project(*c[:2]) for c in ring], lo, lo, hi, hi)
                if tol:
                    clipped = simplify(clipped, tol)
                if len(clipped) >= 3:
                    rings.append(clipped)
            b.area([_scalar(raw.get(p)) for p in wanted], rings)
        elif kind == "line":
            props = [_scalar(raw.get(p)) for p in wanted]
            # Areas given for a line layer (VTS areas, pontoons) are kept as their outlines.
            for line in _lines(geom) or [ring for ring in _rings(geom)]:
                for part in clip_line([project(*c[:2]) for c in line], lo, lo, hi, hi):
                    b.line(props, simplify(part, tol) if tol else part)
        else:
            rings = _rings(geom)
            if rings:
                # An area as a point (buildings): its middle, with its size.
                outer = [project(*c[:2]) for c in rings[0]]
                x0, y0, x1, y1 = _bbox(outer)
                pts = [((x0 + x1) / 2, (y0 + y1) / 2)]
                m2 = _ring_area(outer) * unit_m * unit_m
                raw["_size"] = 3 if m2 >= BUILDING_AREA else 2 if m2 >= SMALL_BUILDING else 1
                raw["_side"] = max(1, round(math.sqrt(m2)))  # metres, for its square when zoomed out
                if extra is not None and m2 >= OUTLINE_MIN:
                    clipped = clip_ring(simplify(outer, FULL_TOL.get("buildarea", 0)), lo, lo, hi, hi)
                    if len(clipped) >= 3:
                        extra.area([_scalar(raw.get(p)) for p in SOURCES[DERIVED_BY[key]][3]], [clipped])
            else:
                pts = [project(*c[:2]) for c in _points(geom)] or \
                      [project(*c[:2]) for line in _lines(geom) for c in line[:1]]
            props = [_scalar(raw.get(p)) for p in wanted]
            for x, y in pts:
                if plo <= x <= phi and plo <= y <= phi:
                    b.point(props, x, y)


DERIVED_BY = {source: derived for derived, source in DERIVED.items()}


def build_block(bx: int, by: int, layers: dict[str, list[dict]]) -> dict[str, Layer]:
    """All of a block's layers from WFS features at once (tests and the simulator)."""
    out = {}
    for key, features in layers.items():
        b = LayerBuilder(SOURCES[key][2])
        extra = LayerBuilder(SOURCES[DERIVED_BY[key]][2]) if key in DERIVED_BY else None
        build_into(b, bx, by, key, features, extra=extra)
        out[key] = b.layer
        if extra is not None:
            out[DERIVED_BY[key]] = extra.layer
    return out


def join_heights(marks: Layer, labels: Layer | None) -> Layer:
    """Landmarks as (kind, height, name), the height from the landmark itself or from the
    nearest height label of its kind (the Land Survey keeps a mast's height as a text beside it)."""
    found = []
    if labels is not None:
        for i in range(labels.n):
            tag, value, text = _pad(labels.props[labels.pi[i]], 3)[:3]
            h = _num(value) if _num(value) is not None else _num(re.sub(r"[^\d.]", "", str(text or "")) or None)
            if h is not None:
                found.append((tag, labels.co[2 * i], labels.co[2 * i + 1], h))
    b = LayerBuilder("point")
    for i in range(marks.n):
        tag, h1, h2, name = _pad(marks.props[marks.pi[i]], 4)[:4]
        x, y = marks.co[2 * i], marks.co[2 * i + 1]
        height = _num(h1) if _num(h1) is not None else _num(h2)
        if height is None:
            near = [(abs(lx - x) + abs(ly - y), h) for t, lx, ly, h in found
                    if t == tag and abs(lx - x) <= HEIGHT_REACH and abs(ly - y) <= HEIGHT_REACH]
            height = min(near)[1] if near else None
        if height is not None and height == int(height):
            height = int(height)
        b.point((tag, height, str(name).strip() if name else None), x, y)
    return b.layer


GROUND_REACH = 1000  # block units (about 150 m): the land contour nearest a landmark gives its ground


def landmark_top(data: dict, props: tuple, x: float, y: float) -> tuple:
    """A landmark's (kind, height, name) with the height as the paper chart gives it: its top
    above the sea. The Land Survey gives the structure's own height, in millimetres (61000 for
    a 61 m mast); the ground under it is taken from the nearest land contour, so the top is
    only as good as the contours (within a contour step, 5 m or less)."""
    kind, height, name = _pad(props, 3)[:3]
    h = _num(height)
    if h is None:
        return props
    if h >= HEIGHT_MM_FROM:
        h /= 1000
    ground, best = None, GROUND_REACH ** 2
    lines = data.get("height")
    for i in range(lines.n if lines is not None else 0):
        x0, y0, x1, y1 = lines.bbox(i)
        if x0 - GROUND_REACH > x or x1 + GROUND_REACH < x or y0 - GROUND_REACH > y or y1 + GROUND_REACH < y:
            continue
        v = _height_m(_pad(lines.props[lines.pi[i]], 1)[0])
        if v is None:
            continue
        for px, py in lines.pts(lines.vo[i], lines.vo[i + 1]):
            d = (px - x) ** 2 + (py - y) ** 2
            if d < best:
                ground, best = v, d
    top = h + (ground or 0)
    return (kind, int(round(top)), name)


def _fairway_on_lead(data: dict, pts: list) -> list[tuple[float, float]] | None:
    """The stretches of a leading line that a fairway's line runs along, as (from, to)
    distances along it in block units, merged. None when the block has no fairway lines
    at all (the foreign side, or Väylä's data missing)."""
    segs = []
    for key in ("fline", "route"):
        layer = data.get(key)
        if layer is None:
            continue
        for i in range(layer.n):
            line = layer.pts(layer.vo[i], layer.vo[i + 1])
            segs.extend(zip(line, line[1:]))
    if not segs:
        return None
    found = []
    start = 0.0
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length == 0:
            continue
        ux, uy = dx / length, dy / length
        for (cx, cy), (ex, ey) in segs:
            # Both ends of the fairway's stretch close to the leading line...
            dc = (cx - ax) * uy - (cy - ay) * ux
            de = (ex - ax) * uy - (ey - ay) * ux
            if abs(dc) > LEAD_ON_FAIRWAY or abs(de) > LEAD_ON_FAIRWAY:
                continue
            # ... and lying along it, not just crossing it there.
            tc = (cx - ax) * ux + (cy - ay) * uy
            te = (ex - ax) * ux + (ey - ay) * uy
            t0, t1 = max(0.0, min(tc, te)), min(length, max(tc, te))
            if t1 - t0 > LEAD_ON_FAIRWAY:
                found.append((start + t0, start + t1))
        start += length
    merged: list[tuple[float, float]] = []
    for t0, t1 in sorted(found):
        if merged and t0 <= merged[-1][1] + LEAD_ON_FAIRWAY:
            merged[-1] = (merged[-1][0], max(merged[-1][1], t1))
        else:
            merged.append((t0, t1))
    return merged


def _sub_line(pts: list, cum: list[float], t0: float, t1: float) -> list[tuple[float, float]]:
    """The part of a line from t0 to t1 along it."""
    def at(t: float) -> tuple[float, float]:
        for j in range(len(pts) - 1):
            if cum[j + 1] >= t:
                f = 0.0 if cum[j + 1] == cum[j] else (t - cum[j]) / (cum[j + 1] - cum[j])
                return pts[j][0] + f * (pts[j + 1][0] - pts[j][0]), pts[j][1] + f * (pts[j + 1][1] - pts[j][1])
        return float(pts[-1][0]), float(pts[-1][1])
    inner = [(float(px), float(py)) for (px, py), c in zip(pts, cum) if t0 < c < t1]
    return [at(t0), *inner, at(t1)]


# Spar buoys and buoys may lean off their usual way, as on the paper chart, to keep clear of
# each other and of the fairway; never past LEAN_LIMIT from upright. Worked out once, at
# zoom 14's scale, so a mark keeps its lean at every zoom.
LEANING_AIDS = {"v": 0, "p": 23}  # type: its usual lean, degrees clockwise from upright
LEAN_LIMIT = 50  # (not LEAN_MAX, the byte limit of a feature read in parts)
LEAN_STEPS = (0, 10, -10, 20, -20, 30, -30, 40, -40, 50, -50)  # tried in this order from the usual
LEAN_REACH = 1150  # block units: a symbol's reach from its foot at zoom 14 (about 36 px)
LEAN_CLEAR = 260  # block units: how close (about 8 px at zoom 14) another symbol or a fairway may come
STICK_AIDS = ("v", "p", "r", "u", "l", "b")  # marks standing up from their point


def spar_leans(data: dict) -> dict[tuple[int, int], int]:
    """The lean of each spar buoy and buoy in a block: {point: degrees clockwise from
    upright}, in block units. Each mark weighs only what's round it (the other marks as
    drawn upright, the fairway and leading lines), so every block holding it agrees."""
    cached = data.get("_leans")
    if cached is not None:
        return cached
    leans: dict[tuple[int, int], int] = {}
    aid = data.get("aid")
    if aid is None or not aid.n:
        data["_leans"] = leans
        return leans
    cell = 1024
    grid: dict[tuple[int, int], list] = {}

    def add(x: float, y: float, owner) -> None:
        grid.setdefault((int(x // cell), int(y // cell)), []).append((x, y, owner))

    marks = []
    for j in range(aid.n):
        x, y = aid.co[2 * j], aid.co[2 * j + 1]
        letter = AID_TYPES.get(str(aid.props[aid.pi[j]][0] or "").lower(), "o")
        marks.append((x, y, letter))
        add(x, y, j)
        if letter in STICK_AIDS:
            for f in (0.35, 0.7, 1.0):
                add(x, y - f * LEAN_REACH, j)
    for key in ("fline", "lead"):
        layer = data.get(key)
        if layer is None:
            continue
        for i in range(layer.n):
            line = layer.pts(layer.vo[i], layer.vo[i + 1])
            for (ax, ay), (bx, by) in zip(line, line[1:]):
                n = max(1, int(math.hypot(bx - ax, by - ay) // (LEAN_CLEAR / 2)))
                for t in range(n + 1):
                    add(ax + (bx - ax) * t / n, ay + (by - ay) * t / n, None)
    reach = LEAN_REACH + LEAN_CLEAR
    for j, (x, y, letter) in enumerate(marks):
        usual = LEANING_AIDS.get(letter)
        if usual is None:
            continue
        near = [(qx, qy) for gx in range(int((x - reach) // cell), int((x + reach) // cell) + 1)
                for gy in range(int((y - reach) // cell), int((y + reach) // cell) + 1)
                for qx, qy, owner in grid.get((gx, gy), ()) if owner != j]
        best = None
        for step in LEAN_STEPS:
            a = usual + step
            if abs(a) > LEAN_LIMIT:
                continue
            ux, uy = math.sin(math.radians(a)), -math.cos(math.radians(a))
            cost = abs(step) * 0.004  # the usual way when nothing is in it
            for qx, qy in near:
                t = max(0.15 * LEAN_REACH, min(LEAN_REACH, (qx - x) * ux + (qy - y) * uy))
                d = math.hypot(x + ux * t - qx, y + uy * t - qy)
                if d < LEAN_CLEAR:
                    cost += 1 - d / LEAN_CLEAR
            if best is None or cost < best[0] - 1e-9:
                best = (cost, a)
        leans[(x, y)] = best[1]
    data["_leans"] = leans
    return leans


def lead_marks(data: dict) -> tuple[dict[int, list], dict[tuple[int, int], float]]:
    """Which stretches of a block's leading lines are drawn solid, and which marks stand on
    one. The key draws a leading line dashed, through its marks and on out to sea, and solid
    only where it is the fairway: where a fairway's line runs along it. Without fairway lines
    in the block (the foreign side), it's solid from the front mark out to sea: the mark
    nearest the line's sea end, the end further from the marks on it (Väylä draws a line from
    its rear mark out to sea; a line with one mark on it starts at that mark). Returns {line:
    [solid stretch as points]} and {mark point: compass bearing of its line out to sea}, in
    block units."""
    lead, aid = data.get("lead"), data.get("aid")
    solids: dict[int, list] = {}
    bearings: dict[tuple[int, int], float] = {}
    if lead is None or not lead.n:
        return solids, bearings
    marks = []
    if aid is not None:
        for j in range(aid.n):
            if AID_TYPES.get(str(aid.props[aid.pi[j]][0] or "").lower()) in LEAD_AIDS:
                marks.append((aid.co[2 * j], aid.co[2 * j + 1]))
    for i in range(lead.n):
        pts = lead.pts(lead.vo[i], lead.vo[i + 1])
        solids[i] = []
        if len(pts) < 2:
            continue
        x0, y0, x1, y1 = lead.bbox(i)
        cum = [0.0]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(bx - ax, by - ay))
        total = cum[-1]
        if total <= 0:
            continue
        fairway = _fairway_on_lead(data, pts)
        on = []  # (distance along the line, mark)
        for mx, my in marks:
            if not (x0 - LEAD_REACH <= mx <= x1 + LEAD_REACH and y0 - LEAD_REACH <= my <= y1 + LEAD_REACH):
                continue
            best = None
            for j, ((ax, ay), (bx, by)) in enumerate(zip(pts, pts[1:])):
                dx, dy = bx - ax, by - ay
                ll = dx * dx + dy * dy
                t = 0.0 if ll == 0 else max(0.0, min(1.0, ((mx - ax) * dx + (my - ay) * dy) / ll))
                d = math.hypot(ax + t * dx - mx, ay + t * dy - my)
                if best is None or d < best[0]:
                    best = (d, cum[j] + t * (cum[j + 1] - cum[j]))
            if best and best[0] <= LEAD_REACH:
                on.append((best[1], (mx, my)))
        if not on:
            if fairway is None:
                solids[i] = [list(pts)]  # no marks or fairway to go by: all solid, as before
            else:
                solids[i] = [_sub_line(pts, cum, t0, t1) for t0, t1 in fairway]
            continue
        mean = sum(t for t, _ in on) / len(on)
        seaward_up = mean <= total / 2  # the sea end is the line's last point
        front_t = max(t for t, _ in on) if seaward_up else min(t for t, _ in on)
        if fairway is None:
            stretches = [(front_t, total)] if seaward_up else [(0.0, front_t)]
        else:
            stretches = fairway
        solids[i] = [_sub_line(pts, cum, t0, t1) for t0, t1 in stretches if t1 - t0 > 1]
        # The marks' bearing out to sea, along the line's stretch past the front mark.
        (fx, fy), = _sub_line(pts, cum, front_t, front_t)[:1]
        sx, sy = pts[-1] if seaward_up else pts[0]
        if math.hypot(sx - fx, sy - fy) < 1:  # the front mark at the sea end: the last stretch's way
            (ax, ay), (bx, by) = (pts[-2], pts[-1]) if seaward_up else (pts[1], pts[0])
            sx, sy = fx + bx - ax, fy + by - ay
        d = math.hypot(sx - fx, sy - fy) or 1.0
        bearing = round(math.degrees(math.atan2((sx - fx) / d, -(sy - fy) / d)) % 360, 1)
        for _, m in on:
            bearings.setdefault(m, bearing)
    return solids, bearings


# A sector light's narrow white sector is drawn as a yellow wedge out along the fairway it
# leads ships along. Like the paper chart's, they're all about one length, and shorter only
# where the fairway's leg turns out of the white sooner (the panel's NARROW and lightPlan say
# which sectors are wedges).
WEDGE_SPAN = 8  # degrees: a white sector this narrow is a wedge
WEDGE_MIN_Z = 13  # drawn from this zoom (the panel draws sector arcs from 14)
WEDGE_REACH = UNITS // 10  # block units (about 1 km): the usual length
WEDGE_MIN = UNITS // 25  # (about 400 m)
# Well within the points kept past each block's edge, so every block a wedge reaches has its light.
WEDGE_MAX = WEDGE_REACH
WEDGE_TAIL = 4 / 3  # its edges go on as dotted lines to this times its length
WEDGE_GAP = UNITS // 160  # (about 60 m) a wedge that would run into another stops this short of it
WEDGE_CUT_MIN = UNITS // 65  # (about 150 m) never cut shorter than this: the other one gives way
WEDGE_SLACK = 100  # block units (about 15 m): a fairway's line this far outside still runs in it
WEDGE_ALONG = math.cos(math.radians(20))  # a fairway's line within 20° of the wedge runs along it
_wedge_cache: OrderedDict = OrderedDict()


def sector_wedges(data: dict) -> dict[int, tuple[int, int]]:
    """How far each sector light's narrow white sector reaches, and its dotted edges:
    {sector row: (block units, block units)}
    (see WEDGE_SPAN above). A light that is all narrow sectors is a directional light's beam,
    drawn otherwise, and has none."""
    sector, fline = data.get("sector"), data.get("fline") or data.get("route")
    if sector is None or not sector.n:
        return {}
    key = (id(sector), id(fline))
    hit = _wedge_cache.get(key)
    if hit is not None and hit[0] is sector and hit[1] is fline:
        _wedge_cache.move_to_end(key)
        return hit[2]
    lights: dict[tuple[int, int], list] = {}
    for i in range(sector.n):
        a, b, colour = _pad(sector.props[sector.pi[i]], 3)
        a, b = _num(a), _num(b)
        span = None if a is None or b is None else (b - a) % 360
        if span:
            lights.setdefault((sector.co[2 * i], sector.co[2 * i + 1]), []).append((i, a, span, colour))
    directional = set()
    aid = data.get("aid")
    for j in range(aid.n if aid is not None else 0):
        if AID_TYPES.get(str(aid.props[aid.pi[j]][0] or "").lower()) == "d":
            directional.add((aid.co[2 * j], aid.co[2 * j + 1]))
    segs = []
    for i in range(fline.n if fline is not None else 0):
        line = fline.pts(fline.vo[i], fline.vo[i + 1])
        segs.extend((ax, ay, bx, by) for (ax, ay), (bx, by) in zip(line, line[1:]) if (ax, ay) != (bx, by))
    out: dict[int, int] = {}
    shapes: dict[int, tuple] = {}
    for (lx, ly), rows in lights.items():
        if sum(span for _, _, span, _ in rows) <= 30 or any(
                abs(lx - dx) <= LEAD_REACH and abs(ly - dy) <= LEAD_REACH for dx, dy in directional):
            continue
        if not any(str(c or "").lower() == "v" and span <= WEDGE_SPAN for _, _, span, c in rows):
            continue
        box = (lx - WEDGE_MAX, ly - WEDGE_MAX, lx + WEDGE_MAX, ly + WEDGE_MAX)
        near = [s for s in segs if min(s[0], s[2]) <= box[2] and max(s[0], s[2]) >= box[0]
                and min(s[1], s[3]) <= box[3] and max(s[1], s[3]) >= box[1]]
        for i, a, span, colour in rows:
            if str(colour or "").lower() == "v" and span <= WEDGE_SPAN:
                out[i] = _wedge_reach(lx, ly, a, span, near)
                shapes[i] = (lx, ly, a, span)
    tails = _untangle(out, shapes)
    out = {i: (r, tails[i]) for i, r in out.items()}
    _wedge_cache[key] = (sector, fline, out)
    while len(_wedge_cache) > 32:
        _wedge_cache.popitem(last=False)
    return out


def _wedge_poly(lx: float, ly: float, start: float, span: float, reach: float) -> list:
    """A wedge as a triangle: the light and its two far corners (see _wedge_reach)."""
    out = [(lx, ly)]
    for d in (start, start + span):
        r = math.radians(d + 180)
        out.append((lx + reach * math.sin(r), ly - reach * math.cos(r)))
    return out


def _clip_convex(poly: list, clip: list) -> list:
    """The part of a polygon inside a convex one (Sutherland-Hodgman)."""
    cx, cy = sum(p[0] for p in clip) / len(clip), sum(p[1] for p in clip) / len(clip)
    for (ax, ay), (bx, by) in zip(clip, clip[1:] + clip[:1]):
        side = lambda x, y: (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        inward = side(cx, cy) > 0
        keep = lambda p: (side(*p) > 0) == inward or side(*p) == 0
        out = []
        for p, q in zip(poly, poly[1:] + poly[:1]):
            if keep(p):
                out.append(p)
            if keep(p) != keep(q):
                sp, sq = side(*p), side(*q)
                t = sp / (sp - sq)
                out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
        poly = out
        if not poly:
            break
    return poly


def _untangle(reach: dict, shapes: dict) -> dict:
    """Shortens wedges so that none runs into another (as on the paper chart): of two that
    meet, the one meeting the other nearer its own end stops short of it. ``reach`` is
    {row: length}, changed in place; ``shapes`` {row: (light x, y, start, span)}. Returns
    {row: how far its dotted edges reach}."""
    rows = sorted(shapes)
    for _ in range(8):  # a cut can't make a new meeting, but settles others: a few rounds at most
        changed = False
        for n, i in enumerate(rows):
            for j in rows[n + 1:]:
                (xi, yi, ai, si), (xj, yj, aj, sj) = shapes[i], shapes[j]
                if (xi, yi) == (xj, yj) or math.hypot(xi - xj, yi - yj) > reach[i] + reach[j]:
                    continue
                pi_, pj = _wedge_poly(xi, yi, ai, si, reach[i]), _wedge_poly(xj, yj, aj, sj, reach[j])
                both = _clip_convex(pi_, pj)
                if len(both) < 3:
                    continue
                cuts = []
                for k, (x, y, a, sp) in ((i, shapes[i]), (j, shapes[j])):
                    mid = math.radians(a + sp / 2 + 180)
                    ux, uy = math.sin(mid), -math.cos(mid)
                    # How far out along it the other begins (its corners reach out a little past the axis).
                    t = min(((px - x) * ux + (py - y) * uy) for px, py in both)
                    cuts.append((t / reach[k], k, t - WEDGE_GAP))
                for _, k, length in sorted(cuts, reverse=True):
                    if length >= WEDGE_CUT_MIN:
                        reach[k] = round(length)
                        changed = True
                        break
        if not changed:
            break
    # Each one's dotted edges go on past it, but stop short of another's yellow too.
    tails = {}
    for i in rows:
        x, y, a, sp = shapes[i]
        tail = reach[i] * WEDGE_TAIL
        mid = math.radians(a + sp / 2 + 180)
        ux, uy = math.sin(mid), -math.cos(mid)
        mine = _wedge_poly(x, y, a, sp, tail)
        for j in rows:
            xj, yj, aj, sj = shapes[j]
            if (xj, yj) == (x, y) or math.hypot(xj - x, yj - y) > tail + reach[j]:
                continue
            both = _clip_convex(mine, _wedge_poly(xj, yj, aj, sj, reach[j]))
            if len(both) >= 3:
                t = min(((px - x) * ux + (py - y) * uy) for px, py in both)
                tail = max(reach[i], min(tail, t - WEDGE_GAP / 2))
        tails[i] = round(tail)
    return tails


def _wedge_reach(lx: float, ly: float, start: float, span: float, segs: list) -> int:
    """A narrow white sector's reach (see WEDGE_SPAN above). ``start`` and ``span`` are its
    bearings towards the light, as Väylä gives them; it lies on the opposite side. ``segs``
    are the fairways' lines round it."""
    mid = math.radians(start + span / 2 + 180)
    ux, uy = math.sin(mid), -math.cos(mid)  # out along the wedge, y down
    tan = math.tan(math.radians(span / 2))
    far = None
    for ax, ay, bx, by in segs:
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if abs(dx * ux + dy * uy) < WEDGE_ALONG * length:
            continue  # crossing the wedge, not running along it
        # Along (t) and across (s) the wedge at both ends; inside where 0 <= t <= WEDGE_MAX
        # and |s| <= t * tan + WEDGE_SLACK. The stretch inside is one run, clipped here.
        t0, s0 = (ax - lx) * ux + (ay - ly) * uy, (ax - lx) * -uy + (ay - ly) * ux
        t1, s1 = (bx - lx) * ux + (by - ly) * uy, (bx - lx) * -uy + (by - ly) * ux
        lo, hi = 0.0, 1.0
        for f0, f1 in ((-t0, -t1), (t0 - WEDGE_MAX, t1 - WEDGE_MAX),
                       (s0 - t0 * tan - WEDGE_SLACK, s1 - t1 * tan - WEDGE_SLACK),
                       (-s0 - t0 * tan - WEDGE_SLACK, -s1 - t1 * tan - WEDGE_SLACK)):
            # Each limit f(λ) = f0 + λ (f1 - f0) <= 0.
            if f0 > 0 and f1 > 0:
                lo, hi = 1.0, 0.0
                break
            if (f0 > 0) != (f1 > 0):
                cut = f0 / (f0 - f1)
                if f0 > 0:
                    lo = max(lo, cut)
                else:
                    hi = min(hi, cut)
        if lo <= hi:
            t = max(t0 + lo * (t1 - t0), t0 + hi * (t1 - t0))
            far = t if far is None else max(far, t)
    # The usual length, or out to where the fairway turns out of it if that's sooner.
    reach = WEDGE_REACH if far is None else far + 2 * WEDGE_SLACK
    return round(min(WEDGE_MAX, max(WEDGE_MIN, reach)))


def heritage_props(feature: dict) -> tuple | None:
    """A Museovirasto site as (register id, name, class, kind, dating, position accuracy,
    sub-type in English). Kind: 1 wooden wreck, 2 metal wreck, 3 other or unknown wreck,
    4 other underwater site, 5 defence site on land (bunkers, trenches, gun positions)."""
    p = {k.lower(): v for k, v in (feature.get("properties") or {}).items()}
    site = _int(p.get("mjtunnus"))
    if site is None:
        return None
    sub = str(p.get("alatyyppi") or "").lower()
    kinds = str(p.get("tyyppi") or "").lower()
    if "hylyt (puu)" in sub:
        kind = 1
    elif "hylyt (metalli)" in sub:
        kind = 2
    elif "hyly" in kinds or "hyly" in sub or "haaksirikko" in sub:
        kind = 3
    elif "puolustus" in kinds and str(p.get("vedenalainen") or "").lower() != "k":
        kind = 5
    else:
        kind = 4

    def text(key: str) -> str | None:
        v = str(p.get(key) or "").strip()
        return v or None

    return (site, text("kohdenimi"), int(p.get("_class", 2)), kind, text("ajoitus"), text("paikannustarkkuus"),
            _subtype(sub))


def _subtype(sub: str) -> str | None:
    """Museovirasto's sub-types ("tykkiasemat, taisteluhaudat") in English."""
    out: list[str] = []
    for part in sub.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        name = next((en for fi, en in MV_SUBTYPES if fi in part), part)
        if name not in out:
            out.append(name)
    return ", ".join(out) or None


def coastal_filter(sites: Layer, depth: Layer | None) -> Layer:
    """Drop land sites (kind 5) further than COAST_REACH from the sea, so only the coast and
    islands show defences. Depth area edges mark the shore; edges where a depth area was cut
    at the block margin are not shore."""
    if not any(sites.props[sites.pi[i]][3] == 5 for i in range(sites.n)):
        return sites
    cell = COAST_REACH // 2
    shore: set[tuple[int, int]] = set()
    if depth is not None:
        margin = UNITS * TILE_BUFFER / EXTENT
        lo, hi = round(-margin), round(UNITS + margin)
        co = depth.co
        for i in range(depth.n):
            for r in depth.rings(i):
                v0, v1 = depth.vo[r], depth.vo[r + 1]
                for v in range(v0, v1):
                    w = v + 1 if v + 1 < v1 else v0
                    ax, ay, bx, by = co[2 * v], co[2 * v + 1], co[2 * w], co[2 * w + 1]
                    if (ax == bx and (ax <= lo or ax >= hi)) or (ay == by and (ay <= lo or ay >= hi)):
                        continue
                    steps = max(abs(bx - ax), abs(by - ay)) // cell + 1
                    for k in range(steps + 1):
                        shore.add((int(ax + (bx - ax) * k / steps) // cell, int(ay + (by - ay) * k / steps) // cell))
    b = LayerBuilder("point")
    for i in range(sites.n):
        props = sites.props[sites.pi[i]]
        x, y = sites.co[2 * i], sites.co[2 * i + 1]
        if props[3] == 5:
            cx, cy = x // cell, y // cell
            if not any((cx + dx, cy + dy) in shore for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)):
                continue
        b.point(props, x, y)
    return b.layer



# --- cutting tiles --------------------------------------------------------------------

UNSURVEYED = 5  # the depth band of an unsurveyed area: white, hatched by its tss row


def _depth_band(drval1: Any, drval2: Any) -> int:
    """0: drying, 1: 0-3 m, 2: 3-6 m, 3: 6-10 m, 4: deeper (white)."""
    d1 = _num(drval1)
    d2 = _num(drval2)
    if d1 is not None and d1 < 0 and (d2 is None or d2 <= 0):
        return 0
    top = d2 if d2 is not None else d1
    if top is None:
        return 4
    if top <= 3:
        return 1
    if top <= 6:
        return 2
    if top <= 10:
        return 3
    return 4


def xdepth_band(level: Any) -> int:
    """The depth band (as _depth_band) of the foreign water deeper than a level."""
    return {0: 1, 3: 2, 6: 3}.get(_int(level), 4)


def level_for(z: int) -> int:
    """Which stored level of detail a zoom level's tiles are cut from."""
    return next(i for i, (max_z, _, _) in enumerate(LEVELS) if z <= max_z)


def _run_pts(layer: Layer, v0: int, v1: int, x0: float, y0: float, x1: float, y1: float) -> list:
    """Vertices v0..v1-1, with each run that lies wholly beyond one side of the box cut
    down to its two ends. Clipping to the box gives the same result, and a long coast
    that only touches the tile costs a few comparisons per vertex, not a tuple each."""
    co = layer.co
    out = []
    code = 0  # the outside sides every vertex of the current run shares
    last = None  # the run's latest vertex, not yet added
    for v in range(v0, v1):
        x, y = co[2 * v], co[2 * v + 1]
        c = (x < x0) | (x > x1) << 1 | (y < y0) << 2 | (y > y1) << 3
        if code and c & code:
            code &= c
            last = (x, y)
            continue
        if last is not None:
            out.append(last)
            last = None
        out.append((x, y))
        code = c
    if last is not None:
        out.append(last)
    return out


# --- zoomed-out contours judged across blocks -------------------------------------------
# Zoomed out, contours smaller than a size are left out (CONTOUR_MIN_AT): the rings round
# single shoals. A block holds only its own square of a contour and a thin margin past it, so
# a ring across a block's edge comes as two pieces, each smaller than the whole. Judged block
# by block, the cut pieces were kept (they "go on") and drew a dotted line along every block's
# edge, the grid ben kept seeing zoomed out (Dec 2026); judged by their own size, rings across
# an edge were drawn by halves. So a zoomed-out tile joins each piece to its continuation in
# the next block (where they cross the side they share), over its own blocks and a ring of
# blocks round them, and judges the whole line.
JUDGE_RING = {10: 1, 9: 2}  # blocks round a tile looked at; zoom 9's sizes serve zooms 5-8 too
JUDGE_TOL = 4  # crossings of a shared side this many simplifying tolerances apart are one line
JUDGE_KEEP = 256  # blocks' pieces kept in RAM (a few kB each)


def contour_pieces(layer: Layer | None) -> list:
    """Each contour of a block level, for judge_contours: None if none of it lies in the
    block's own square, else (depth, x0, y0, x1, y1, crossings, ends): its box within the
    square, where it crosses the square's sides as (side, at) (sides 0 left, 1 right, 2 top,
    3 bottom; ``at`` along the side), and its first and last vertex; all in block units."""
    out: list = []
    if layer is None:
        return out
    co, vo, bb = layer.co, layer.vo, layer.bb
    for i in range(layer.n):
        b = 4 * i
        x0, y0, x1, y1 = bb[b], bb[b + 1], bb[b + 2], bb[b + 3]
        p = layer.props[layer.pi[i]]
        depth = _num(p[0]) if p else None
        if depth is None or x1 < 0 or y1 < 0 or x0 > UNITS or y0 > UNITS:
            out.append(None)
            continue
        v0, v1 = vo[i], vo[i + 1]
        ends = ((co[2 * v0], co[2 * v0 + 1]), (co[2 * v1 - 2], co[2 * v1 - 1]))
        if x0 >= 0 and y0 >= 0 and x1 <= UNITS and y1 <= UNITS:
            out.append((depth, x0, y0, x1, y1, (), ends))  # wholly in its own square
            continue
        pts = [(co[2 * v], co[2 * v + 1]) for v in range(v0, v1)]
        parts = clip_line(pts, 0, 0, UNITS, UNITS)
        if not parts:
            out.append(None)
            continue
        xs = [q[0] for part in parts for q in part]
        ys = [q[1] for part in parts for q in part]
        cross = []
        for part in parts:
            for q in (part[0], part[-1]):
                if q in ends:
                    continue  # the line itself ends there
                qx, qy = q
                # where it was cut: on the nearest side (a cut point can come out a hair off)
                side = min(((abs(qx), 0), (abs(UNITS - qx), 1), (abs(qy), 2), (abs(UNITS - qy), 3)))[1]
                cross.append((side, qy if side < 2 else qx))
        out.append((depth, min(xs), min(ys), max(xs), max(ys), tuple(cross), ends))
    return out


def judge_contours(pieces: dict[tuple[int, int], list], tol: float) -> dict[tuple[int, int], list]:
    """How big each contour is as a whole, over some blocks (block -> contour_pieces): every
    piece joined to its continuation in the neighbouring block where both cross the side
    they share. Block -> per piece the larger side of the whole line's box (block units),
    None for a piece with nothing in its own square, or -1 where the line goes on past these
    blocks (or a crossing found no match: it is kept rather than cut)."""
    node: dict[tuple[int, int, int], int] = {}
    parent: list[int] = []
    box: list[list[float]] = []
    gone: list[bool] = []  # goes on past these blocks

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for (bx, by), rows in pieces.items():
        gx, gy = bx * UNITS, by * UNITS
        # Pieces of one block meeting end to end are one line: a ring's first vertex lies
        # inside, or (before 0.84.0) a line was split at a vertex by a rounding slip.
        at_end: dict[tuple, int] = {}
        for i, row in enumerate(rows):
            if row is None:
                continue
            a = node[(bx, by, i)] = len(parent)
            parent.append(a)
            box.append([gx + row[1], gy + row[2], gx + row[3], gy + row[4]])
            gone.append(False)
            for end in row[6]:
                other = at_end.setdefault((row[0], *end), a)
                if other != a:
                    union(other, a)

    def crossings(key: tuple[int, int], side: int) -> list[tuple[float, float, int]]:
        rows = pieces.get(key) or ()
        return [(row[0], at, node[(*key, i)]) for i, row in enumerate(rows) if row for s, at in row[5] if s == side]

    for (bx, by) in pieces:
        for side, other, facing in ((1, (bx + 1, by), 0), (3, (bx, by + 1), 2)):
            mine = crossings((bx, by), side)
            theirs = crossings(other, facing) if other in pieces else []
            taken = [False] * len(theirs)
            for depth, at, a in mine:
                best, best_d = -1, tol
                for j, (d2, at2, _) in enumerate(theirs):
                    if not taken[j] and d2 == depth and abs(at2 - at) <= best_d:
                        best, best_d = j, abs(at2 - at)
                if best < 0:
                    gone[a] = True
                    continue
                taken[best] = True
                union(a, theirs[best][2])
            for j, (_, _, b) in enumerate(theirs):
                if not taken[j]:
                    gone[b] = True
        # Sides with no neighbour among these blocks: crossings there go on beyond.
        for side, other in ((0, (bx - 1, by)), (2, (bx, by - 1))):
            if other not in pieces:
                for _, _, a in crossings((bx, by), side):
                    gone[a] = True

    whole: dict[int, list] = {}
    for a in range(len(parent)):
        r = find(a)
        w = whole.get(r)
        if w is None:
            whole[r] = [*box[a], gone[a]]
        else:
            b = box[a]
            w[0], w[1], w[2], w[3] = min(w[0], b[0]), min(w[1], b[1]), max(w[2], b[2]), max(w[3], b[3])
            w[4] = w[4] or gone[a]
    out: dict[tuple[int, int], list] = {}
    for key, rows in pieces.items():
        sizes: list = []
        for i, row in enumerate(rows):
            if row is None:
                sizes.append(None)
                continue
            w = whole[find(node[(*key, i)])]
            sizes.append(-1 if w[4] else max(w[2] - w[0], w[3] - w[1]))
        out[key] = sizes
    return out


def ring_of(z: int, x: int, y: int, ring: int) -> list[tuple[int, int]]:
    """The blocks round a zoomed-out tile's own, ``ring`` blocks deep."""
    n = 2 ** (BLOCK_Z - z)
    own = set(blocks_for(z, x, y))
    return [(x * n + i, y * n + j) for j in range(-ring, n + ring) for i in range(-ring, n + ring)
            if (x * n + i, y * n + j) not in own]


def make_tile(z: int, x: int, y: int, blocks: dict[tuple[int, int], dict | None] | Iterable[tuple],
              base: str | None = None, whole: dict[tuple[int, int], list] | None = None) -> dict[str, Any]:
    """The chart features for one map tile, in tile units (0..EXTENT, y down). ``blocks``
    may also be (key, data) pairs made as they're needed, so that overview tiles never
    hold more than one block's data at a time. ``base``: BASE_ALL or BASE_FINNISH for the
    base map where blocks have no depths (see add_base). ``whole``: zoomed out, the size of
    each block's contours as whole lines (judge_contours), to leave the small ones out."""
    tile: dict[str, Any] = {"e": EXTENT}
    covered: set[tuple[int, int]] = set()  # blocks with depth areas
    own_lakes: set[tuple[int, int]] = set()  # blocks with the Land Survey's lakes
    rows: dict[str, list] = {}  # layer -> [props, geometry...] or [x, y, props], before formatting
    lo, hi = -TILE_BUFFER, EXTENT + TILE_BUFFER
    tol = 0.35 if z >= 12 else 0.5
    land_rects: list[tuple[float, float, float, float]] = []
    # Blocks at the sea border: (their rect, the islands in it), painted as sea (see below).
    sea_blocks: list[tuple[tuple[float, float, float, float], list]] = []
    # The sea Traficom's depths stop short of elsewhere (see sea_gaps): per block, its rects
    # in tile units, and whether the block is all inside FINNISH_WATERS.
    gap_blocks: list[tuple[list[tuple[float, float, float, float]], bool]] = []
    seen_points: set = set()
    classes: dict[int, int] = {}  # fairway number -> class (1 main merchant fairway ... 6), from the routes
    depths: dict[int, float] = {}  # fairway number -> navigable depth, from the routes
    for (bx, by), data in blocks.items() if isinstance(blocks, dict) else blocks:
        if not data:
            continue
        sizes = whole.get((bx, by)) if whole is not None else None
        route = data.get("route")
        for props in route.props if route else ():
            jnro, vl = _int(props[1]), _int(props[0])
            if jnro is not None and vl is not None:
                classes[jnro] = vl
            depth = _num(_pad(props, 3)[2])
            if jnro is not None and depth:
                depths[jnro] = depth
        # Block units -> tile units, and the tile (with buffer) in block units for quick skips.
        if z >= BLOCK_Z:
            n = 2 ** (z - BLOCK_Z)
            size = UNITS / n
            ox, oy = (x - bx * n) * size, (y - by * n) * size
        else:
            n = 2 ** (BLOCK_Z - z)
            size = UNITS * n
            ox, oy = (x * n - bx) * UNITS, (y * n - by) * UNITS
        k = EXTENT / size
        bx0, by0 = ox + lo / k, oy + lo / k
        bx1, by1 = ox + hi / k, oy + hi / k

        def conv(pts):
            return [((px - ox) * k, (py - oy) * k) for px, py in pts]

        # The block's own part of the tile (with the buffer where its edge is the tile's).
        # The water's areas zoomed out: the same, but a unit past the block's edges inside the
        # tile, where the next block's take over (see below).
        if z < BLOCK_Z:
            ex0, ey0, ex1, ey1 = -ox * k, -oy * k, (UNITS - ox) * k, (UNITS - oy) * k
            own = (lo if ex0 <= 0 else ex0, lo if ey0 <= 0 else ey0,
                   hi if ex1 >= EXTENT else ex1, hi if ey1 >= EXTENT else ey1)
            wet = (lo if ex0 <= 0 else ex0 - 1, lo if ey0 <= 0 else ey0 - 1,
                   hi if ex1 >= EXTENT else ex1 + 1, hi if ey1 >= EXTENT else ey1 + 1)
        else:
            own = wet = (lo, lo, hi, hi)

        depth = data.get("depth")
        islands = None
        # The block's rect in the tile (1 unit of overlap hides the seam between blocks).
        rect = (max(lo, -ox * k - 1), max(lo, -oy * k - 1),
                min(hi, (UNITS - ox) * k + 1), min(hi, (UNITS - oy) * k + 1))
        gaps = None
        if data.get("lake") is not None and data["lake"].n:
            own_lakes.add((bx, by))
        if depth is not None and depth.n:
            covered.add((bx, by))
            # Land is painted only where this block's depths are, so a block that
            # couldn't be fetched never shows up as solid land.
            if near_sea_border(bx, by):
                # Out at the sea border there's no mainland, only islands: the holes in the
                # depth areas along a shore (from the surface, or drying; see sea_gaps). The
                # rest of Finnish waters there is sea, also where Traficom's depths stop short
                # of FINNISH_WATERS's rough border, and in a deeper area's hole that came
                # without the shallower area filling it.
                islands = []
                sea_blocks.append((rect, islands))
            else:
                land_rects.append(rect)
                gaps = data.get("_sea")
                if gaps is None:
                    gaps = sea_gaps(bx, by, depth, data.get("tss"),
                                    GAP_CELLS if z >= BLOCK_MIN_Z else GAP_CELLS_OVERVIEW)
        elif depth is not None and not base:
            # None of Traficom's depths here: open sea, unless it's on land (with the base
            # map, Natural Earth's land and sea instead).
            gaps = data.get("_sea")
            if gaps is None:
                gaps = sea_gaps(bx, by, None, data.get("tss"), GAP_CELLS_OVERVIEW)
        if gaps:
            pieces = []
            for gx0, gy0, gx1, gy1 in gaps:
                if gx1 < bx0 or gx0 > bx1 or gy1 < by0 or gy0 > by1:
                    continue
                # At the block's edge, out to its rect (as the land under it reaches).
                piece = (rect[0] if gx0 <= 0 else max(rect[0], (gx0 - ox) * k),
                         rect[1] if gy0 <= 0 else max(rect[1], (gy0 - oy) * k),
                         rect[2] if gx1 >= UNITS else min(rect[2], (gx1 - ox) * k),
                         rect[3] if gy1 >= UNITS else min(rect[3], (gy1 - oy) * k))
                if piece[0] < piece[2] and piece[1] < piece[3]:
                    pieces.append(piece)
            if pieces:
                gap_blocks.append((pieces, block_in_finnish_waters(bx, by)))

        solids, on_lead = lead_marks(data) if z >= LAYER_MIN_Z["lead"] else ({}, {})
        leans = spar_leans(data) if z >= 12 and "aid" in data else {}
        wedges = sector_wedges(data) if z >= WEDGE_MIN_Z else {}
        for key, layer in data.items():
            if key[0] == "_" or z < LAYER_MIN_Z.get(key, 99):
                continue
            out = rows.setdefault(key, [])
            props, pi = layer.props, layer.pi
            if layer.kind == "point":
                buf = POINT_BUFFERS.get(key, POINT_BUFFER)
                if key == "aid":
                    buf = POINT_BUFFERS["sector"]  # lights as far out as their sectors; the rest nearer
                    near = POINT_BUFFERS["aid"]
                    nx0, ny0 = ox - near / k, oy - near / k
                    nx1, ny1 = ox + (EXTENT + near) / k, oy + (EXTENT + near) / k
                px0, py0 = ox - buf / k, oy - buf / k
                px1, py1 = ox + (EXTENT + buf) / k, oy + (EXTENT + buf) / k
                co = layer.co
                for i in range(layer.n):
                    px, py = co[2 * i], co[2 * i + 1]
                    if not (px0 <= px <= px1 and py0 <= py <= py1):
                        if key == "sector" and i in wedges:
                            # A wedge reaching here from a light further off: just the wedge.
                            p = props[pi[i]]
                            reach, tail = wedges[i]
                            a, b = _num(p[0]), _num(p[1])
                            ends = [(px, py)] + [(px - tail * math.sin(math.radians(d)), py + tail * math.cos(math.radians(d)))
                                                 for d in (a, (a + b + (360 if b < a else 0)) / 2, b)]
                            if max(e[0] for e in ends) >= bx0 and min(e[0] for e in ends) <= bx1 \
                                    and max(e[1] for e in ends) >= by0 and min(e[1] for e in ends) <= by1:
                                tx, ty = round((px - ox) * k), round((py - oy) * k)
                                seen = ("wedge", tx, ty, p)
                                if seen not in seen_points:
                                    seen_points.add(seen)
                                    rows.setdefault("wedge", []).append([tx, ty, a, b, round(reach * k, 1), round(tail * k, 1)])
                        continue
                    p = props[pi[i]]
                    if key == "aid" and not (nx0 <= px <= nx1 and ny0 <= py <= ny1) and _pad(p, 3)[2] != "K":
                        continue
                    tx, ty = round((px - ox) * k), round((py - oy) * k)
                    seen = (key, tx, ty, p)
                    if seen in seen_points:
                        continue  # the same point from two blocks' margins
                    seen_points.add(seen)
                    if key == "aid":
                        out.append([tx, ty, p, on_lead.get((px, py)), leans.get((px, py))])
                    elif key == "sector" and i in wedges:
                        out.append([tx, ty, p, round(wedges[i][0] * k, 1), round(wedges[i][1] * k, 1)])
                    elif key == "landmark":
                        out.append([tx, ty, landmark_top(data, p, px, py)])
                    else:
                        out.append([tx, ty, p])
                continue
            for i in range(layer.n):
                fx0, fy0, fx1, fy1 = layer.bbox(i)
                if fx1 < bx0 or fx0 > bx1 or fy1 < by0 or fy0 > by1:
                    continue
                if (fx1 - fx0) * k < 0.6 and (fy1 - fy0) * k < 0.6:
                    continue  # too small to see at this zoom
                p = props[pi[i]]
                if key == "buildarea" and z < 14 and (fx1 - fx0) * (fy1 - fy0) < BIG_BUILDING_BOX:
                    continue  # small buildings are squares up to zoom 13
                if layer.kind == "area":
                    rings = []
                    # Zoomed out, the water's areas are cut where the block's own part of the
                    # tile ends (a unit past it): the panel then knows where they were cut, and
                    # draws its seam-hiding hairline round every other edge (see fillRings).
                    cut = own if key == "tss" and p[0] in TINTED_TSS \
                        else wet if key in ("depth", "xdepth") else (lo, lo, hi, hi)
                    shore_area = key == "depth" and islands is not None \
                        and _least_depth_cell(*_pad(p, 2)[:2]) in SHORE_CELLS
                    for j, r in enumerate(layer.rings(i)):
                        pts = _run_pts(layer, layer.vo[r], layer.vo[r + 1], bx0, by0, bx1, by1)
                        part = simplify(clip_ring(conv(pts), *cut), tol)
                        if key == "xdepth" and len(part) >= 3:
                            rx0, ry0, rx1, ry1 = _bbox(part)
                            if rx1 - rx0 < XDEPTH_MIN_RING and ry1 - ry0 < XDEPTH_MIN_RING:
                                continue  # a speck at this zoom: its black edge would make it a dot
                        if j and key == "depth" and z < BLOCK_MIN_Z and len(part) >= 3:
                            rx0, ry0, rx1, ry1 = _bbox(part)
                            if rx1 - rx0 < HOLE_MIN and ry1 - ry0 < HOLE_MIN:
                                continue  # an islet too small to see: water rather than a black dot
                        if len(part) >= 3:
                            rings.append(_flat(part))
                            if j and shore_area and _in_finnish_waters(bx, by, layer.co[2 * layer.vo[r]],
                                                                       layer.co[2 * layer.vo[r] + 1]):
                                island = clip_ring(part, *sea_blocks[-1][0])
                                if len(island) >= 3:
                                    islands.append(_flat(island))
                    if rings:
                        out.append([p, *rings])
                        if key == "rockarea":
                            # The cluster's sign goes at the middle of its whole outline, the
                            # same spot in every tile it reaches.
                            r0 = layer.rings(i)[0]
                            co = layer.co
                            v0, v1 = layer.vo[r0], layer.vo[r0 + 1]
                            cx = sum(co[2 * v] for v in range(v0, v1)) / (v1 - v0)
                            cy = sum(co[2 * v + 1] for v in range(v0, v1)) / (v1 - v0)
                            rows.setdefault("rockpt", []).append([round((cx - ox) * k), round((cy - oy) * k), p])
                    continue
                smooth = False
                target = out
                extra = None
                if key == "contour":
                    d = _num(p[0])
                    if d not in CONTOURS or (z < 12 and d < 10):
                        # Up close, the rest of Traficom's contours too, for faint lines as
                        # on the official chart (the panel can leave them out).
                        if z < EXTRA_CONTOUR_Z or d is None or d <= 0:
                            continue
                        target = rows.setdefault("contourx", [])
                    small = CONTOUR_MIN_AT.get(z, CONTOUR_MIN if z < BLOCK_Z else 0)
                    # Zoomed out, only contours that make a shape: no rings round single
                    # shoals. Judged as whole lines across blocks where that was worked out
                    # (see judge_contours); else a piece cut where the block's data ends goes on
                    # beyond, and is judged by a share of the size (zoomed out; keeping every
                    # such piece drew the cut ends of small rings as dotted lines along the
                    # blocks' edges).
                    size = sizes[i] if sizes is not None and i < len(sizes) else None
                    if size is not None:
                        if 0 <= size and size * k < small:
                            continue
                    elif small and max(fx1 - fx0, fy1 - fy0) * k < small * (
                            (CUT_CONTOUR_SHARE if z < BLOCK_Z else 0) if _at_margin(fx0, fy0, fx1, fy1) else 1):
                        continue
                    smooth = z < BLOCK_Z
                    if size is not None and key == "contour" and target is out:
                        # The whole line's size goes with it (tile units, -1: bigger than seen),
                        # for the tiles further out made from this one (merge_tiles).
                        extra = round(size * k, 1) if size >= 0 else -1
                if key == "fline" and z < 11 and p[0] is None:
                    continue  # boat routes only once zoomed in
                if key == "height" and z < 15 and not _multiple(_height_m(p[0]), HEIGHT_STEP.get(z, 20)):
                    continue  # fewer land contours zoomed out, so the land stays light
                if key == "road" and (ROAD_CLASSES.get(_int(p[0]), 2) == 0
                                      or (z < 13 and ROAD_CLASSES.get(_int(p[0]), 2) > 2)):
                    continue  # paths only from zoom 13; no ferry lines or ice roads
                pts = _run_pts(layer, layer.vo[i], layer.vo[i + 1], bx0, by0, bx1, by1)
                solid = None
                if key == "lead" and i in solids:
                    # Its solid stretches go with the line's first part in the tile.
                    solid = [_flat(simplify(piece, tol)) for stretch in solids[i]
                             for piece in clip_line(conv(stretch), lo, lo, hi, hi) if len(piece) >= 2]
                # Zoomed out, each block draws its lines only in its own part of the tile, as
                # its water areas: the margins blocks share would draw them twice, and two
                # smoothed copies of a contour there don't quite match.
                for part in clip_line(conv(pts), *(own if z < BLOCK_Z else (lo, lo, hi, hi))):
                    flat = _flat(chaikin(simplify(part, tol), tol) if smooth else simplify(part, tol))
                    if len(flat) >= 4:
                        if solid is None:
                            target.append([p, flat] if extra is None else [p, flat, extra])
                        else:
                            target.append([p, flat, solid])
                            solid = []
    base_land: list = []
    if base:
        add_base(rows, base_land, z, x, y, covered, base, own_lakes)
    if land_rects or sea_blocks or gap_blocks:
        # Land: the Finnish area, painted under the depth areas.
        minx, miny, maxx, maxy = _tile_mercator(z, x, y)
        k = EXTENT / (maxx - minx)
        ring = [((mx - minx) * k, (maxy - my) * k) for mx, my in FINNISH_WATERS_M]
        land = [_flat(part) for part in (clip_ring(ring, *rect) for rect in land_rects) if len(part) >= 3]
        # At the sea border, the Finnish area is deep water with the islands left out (one row
        # per block: the blocks' 1 unit of overlap would leave a gap in an even-odd fill).
        for rect, islands in sea_blocks:
            part = clip_ring(ring, *rect)
            if len(part) >= 3:
                rows.setdefault("sea", []).append([_flat(part), *islands])
            land += islands
        # Elsewhere the sea Traficom's depths stop short of (its rects don't overlap).
        for pieces, inside in gap_blocks:
            parts = ([(x0, y0), (x1, y0), (x1, y1), (x0, y1)] if inside else clip_ring(ring, x0, y0, x1, y1)
                     for x0, y0, x1, y1 in pieces)
            sea = [flat for flat in (_flat(part) for part in parts if len(part) >= 3) if len(flat) >= 6]
            if sea:
                rows.setdefault("sea", []).append(sea)
        if land:
            tile["land"] = land
    if base_land:
        tile["land"] = base_land + tile.get("land", [])
    if rows.get("xland"):
        # Land outside Finland, under the foreign depth areas (see foreign.py).
        tile["land"] = tile.get("land", []) + [ring for _, *rings in rows["xland"] for ring in rings]
    if tile.get("land"):
        tile["land"] = [land_ring(ring) for ring in tile["land"]]
    add_chart_rocks(rows, z)
    if z <= ROCK_MERGE_MAX_Z:
        merge_rocks(rows, z, x, y)
    rows.pop("rockctr", None)
    _format(tile, rows, z, classes, depths, (x, y))
    return {k: v for k, v in tile.items() if v != []}


# Zoomed out, rocks close together are one sign, so they don't pile up on each other. Every
# rock still has a sign within about a sign's width: a cluster's sign stands on one of its
# rocks, as the paper chart's overview editions do. From ROCK_MERGE_MAX_Z on, every rock.
ROCK_MERGE_MAX_Z = 14
ROCK_SIGN = 40  # tile units at scale 1 (20 chart px): the room a rock sign takes, and a bit
ROCK_TYPES_ORDER = (3, 2, 1)  # a cluster shows its rock above water first, then awash


CHART_ROCK_KINDS = {2: 38513, 3: 38511, 4: 38512, 5: 38512}  # S-57 WATLEV -> the Land Survey's rock class
SAME_ROCK = 100  # block units (about 15 m): a chart rock this near a Land Survey rock is that rock


def add_chart_rocks(rows: dict, z: int) -> None:
    """Traficom's rocks ("trock") into "rock", as Land Survey rock classes, leaving out the
    ones the Land Survey has too."""
    chart = rows.pop("trock", None)
    if not chart:
        return
    near = SAME_ROCK * EXTENT * 2 ** (z - BLOCK_Z) / UNITS  # in tile units
    have = rows.setdefault("rock", [])
    known = [(px, py) for px, py, _ in have]
    for px, py, p in chart:
        if any(abs(px - kx) <= near and abs(py - ky) <= near for kx, ky in known):
            continue
        have.append([px, py, (CHART_ROCK_KINDS.get(_int(_pad(p, 2)[1]), 38511),)])
        known.append((px, py))


def merge_rocks(rows: dict, z: int, x: int, y: int) -> None:
    """Rocks and rock clusters' signs in a tile (rows "rock", "rockpt", and "rockctr": the
    middles of clusters too small for zoomed-out levels), merged to one sign per cell of a
    grid fixed to the map, so every tile merges them alike. A sign right beside another's
    gives way to it. Singles go back in "rock", merged and cluster signs in "rockpt"."""
    scale = ROCK_SCALE.get(z, 1.0)
    cell = ROCK_SIGN * scale
    signs = [(px, py, p, False) for px, py, p in rows.get("rock", ())]
    groups = rows.get("rockctr") if "rockctr" in rows else rows.get("rockpt", ())
    signs += [(px, py, p, True) for px, py, p in groups or ()]
    if not signs:
        return
    gx0, gy0 = x * EXTENT, y * EXTENT  # the tile's corner on the map, in tile units
    cells: dict[tuple[int, int], list] = {}
    for sign in signs:
        cells.setdefault((math.floor((gx0 + sign[0]) / cell), math.floor((gy0 + sign[1]) / cell)), []).append(sign)
    picked = {}
    for key, members in cells.items():
        cx = sum(m[0] for m in members) / len(members)
        cy = sum(m[1] for m in members) / len(members)
        # On the rock nearest the middle (ties: the same one in every tile).
        px, py, p, group = min(members, key=lambda m: ((m[0] - cx) ** 2 + (m[1] - cy) ** 2, m[0], m[1]))
        if len(members) > 1:
            kinds = {ROCK_TYPES.get(_int(_pad(m[2], 1)[0]), 1) for m in members}
            first = next((k for k in ROCK_TYPES_ORDER if k in kinds), 1)
            code = next(c for c, k in ROCK_TYPES.items() if k == first)
            p, group = (code, *_pad(p, 1)[1:]), True
        picked[key] = (px, py, p, group)
    near = (0.8 * cell) ** 2
    rock, rockpt = [], []
    for key, (px, py, p, group) in picked.items():
        if any(other < key and (ox - px) ** 2 + (oy - py) ** 2 < near
               for other, (ox, oy, _, _) in picked.items()
               if abs(other[0] - key[0]) <= 1 and abs(other[1] - key[1]) <= 1 and other != key):
            continue
        (rockpt if group else rock).append([px, py, p])
    rows["rock"], rows["rockpt"] = rock, rockpt


def _pad(p: tuple, n: int) -> tuple:
    """Properties padded to n values (older files kept fewer for some layers)."""
    p = tuple(p)
    return p if len(p) >= n else p + (None,) * (n - len(p))


def _metres(value: Any) -> float | int | None:
    v = _num(value)
    return int(v) if v is not None and v == int(v) else v


def _building_kind(code: Any) -> str:
    code = _int(code)
    if code == CHURCH:
        return "church"
    return BUILDING_KINDS.get(code // 10 if code else 0, "other")


def _sign(props: tuple) -> tuple[str, float | int | None]:
    """A water traffic sign's (type, value): see SIGN_CODES."""
    code, kind, value, name = _pad(props, 4)[:4]
    sign = SIGN_CODES.get(_int(code))
    if sign is None:
        text = f"{kind or ''} {name or ''}".lower()
        sign = next((s for word, s in SIGN_WORDS if word in text), "other")
    v = _metres(value)
    return sign, v if v else None  # 0 is how the data says "no value"


def _format(tile: dict, rows: dict[str, list], z: int, classes: dict[int, int],
            depths: dict[int, float] | None = None, xy: tuple[int, int] | None = None) -> None:
    """Turn collected rows into what the panel reads (see static/vchart.js).

    Tile coordinates are 0..512 (``e``) with a buffer past each edge; rings and lines are
    flat [x0, y0, x1, y1, ...]. Keys and rows, by layer:

    - land: [ring, ...] the Finnish area where chart data is (painted under depths)
    - depth: [band, ...rings] band 0 drying, 1 0-3 m, 2 3-6 m, 3 6-10 m, 4 deeper, 5 unsurveyed;
      deep first. Dredged and unsurveyed areas are in here too (they also come as tss rows,
      for their limits), and the Finnish sea Traficom's depths stop short of (see sea_gaps).
    - xdepth: [band, ...rings] outside Finland, nested: the water deeper than 0 m (band 1),
      3 m (2), 6 m (3) and 10 m (4), shallow first, each painted over the one before and
      all of them before (under) the Finnish depth rows
    - contour: [metres, line]; farea: [type, draught, class, ...rings]; fline: [draught, class, line]
    - lead: [bearing, line, solid?] with solid a list of lines: the leading line is dashed, and
      solid along those stretches, where it's the fairway (no solid: all solid); band: [line]; restrict: [types, value, ...rings]; shore: [line]
      (shore structures, pontoons, berths, dams and gates)
    - rockarea: [kind, ...rings]; rockpt: [x, y, kind] where each rock cluster's sign goes
      (the middle of its whole outline, the same in every tile); sector: [x, y, from°, to°, colour, reach?, tail?]
      (reach: how far a narrow white sector's wedge goes, tail: its dotted edges); wedge: [x, y, from°, to°, reach, tail], a wedge
      from a light further off than the sectors are sent for; light: [x, y, text]
    - aid: [x, y, type, category, lit, name, colours, lead?, lean?] (lead: the compass bearing out
      to sea of the leading line it stands on, or null; lean: a spar buoy's or buoy's lean in
      degrees clockwise from upright); sounding: [x, y, depth]
    - rock / wreck: [x, y, kind]; heritage: see _heritage_rows; name: [x, y, text, kind]
    - tss: [kind, orient, ...rings] kind lane, zone, prec, deep, twoway, dredged or
      unsurveyed; orient a lane's direction of traffic in degrees, or null
    - tssline: [kind, line] kind sep (separation line), bnd (scheme boundary), vts (VTS area
      limit) or call (radio calling-in line)
    - cable: [kind, line] kind cable (submarine cable) or pipe (submarine pipeline)
    - reserve: [line] a nature reserve's border
    - pilot: [x, y] pilot boarding place; call: [x, y, name, channel, orient] calling-in point
    - sign: [x, y, type, value, name] water traffic sign, type speed (value km/h), nowake,
      noanchor, nomoor, nopass, height (value m) or other
    - height: [metres, line] land contours: every 20 m at zoom 12, 10 m at 13, 5 m at 14, all from 15
    - lake: [...rings] lakes and rivers (drawn on land, under the depth areas)
    - road: [class, line] 1 major, 2 minor, 3 track or path (from zoom 13); rail: [line]
    - building: [x, y, size, side] size 1 small, 2 large, side the square metres' side in
      metres (null in files from before 0.24); buildings drawn by their outline (from zoom 14
      all but the smallest, at 13 the biggest) are in buildarea: [kind, ...rings] kind home,
      public, industry, church or other
    - landmark: [x, y, kind, height, name] kind mast, chimney, wind, tower or church;
      height in metres or null
    - cover (overview tiles, zoom 9 and out): the share of the tile's blocks the overview has, 0..1;
      where it's under 1 the rest is not drawn yet
    """
    def vl(jnro: Any) -> int | None:
        return classes.get(_int(jnro)) if jnro is not None else None

    water = [row for row in rows.get("tss", ()) if row[0][0] in WATER_TSS]
    if "depth" in rows or water or "sea" in rows:
        depth = [[_depth_band(*_pad(p, 2)[:2]), *rings] for p, *rings in rows.get("depth", ())]
        # Dredged areas in the band of their least depth (deeper when not known), unsurveyed
        # ones as UNSURVEYED; the open sea at the border as deeper water.
        depth += [[UNSURVEYED if p[0] == "unsurveyed" else _depth_band(_pad(p, 3)[2], None), *rings]
                  for p, *rings in water]
        depth += [[4, *rings] for rings in rows.get("sea", ())]
        tile["depth"] = sorted(depth, key=lambda row: -row[0])  # deep first
    if "xdepth" in rows:
        tile["xdepth"] = sorted(([xdepth_band(p[0]), *rings] for p, *rings in rows["xdepth"]),
                                key=lambda row: row[0])  # shallow first
    if "contour" in rows:
        # [depth, line] or, zoomed out, [depth, line, the whole line's size] (see make_tile)
        tile["contour"] = [[_num(row[0][0]), *row[1:]] for row in rows["contour"]]
    if "contourx" in rows:
        tile["contourx"] = [[_num(p[0]), line] for p, line in rows["contourx"]]
    if "farea" in rows:
        tile["farea"] = [[_int(code), _num(draught), vl(jnro), *rings]
                         for p, *rings in rows["farea"] for code, draught, jnro in [_pad(p, 3)[:3]]]
    if "fline" in rows:
        # Overview lines carry their class (there are no routes to look it up in).
        # The number along a line is the route's navigable depth where Väylä gives it, as on
        # the paper chart; otherwise the line's design draught.
        depths = depths or {}
        tile["fline"] = [[depths.get(_int(jnro)) or _num(draught), vl(jnro) if vl(jnro) is not None else _int(own), line]
                         for p, line in rows["fline"] for draught, jnro, own in [_pad(p, 3)[:3]]]
    if "lead" in rows:
        # With the front mark's point and the seaward way when a mark is on the line.
        tile["lead"] = [[_num(_pad(p, 1)[0]), line, *solid] for p, line, *solid in rows["lead"]]
    if "route" in rows:
        # The small-craft trunk route (class 4) gets the chart's green band.
        tile["band"] = [[line] for p, line in rows["route"] if _int(p[0]) == 4]
    if "restrict" in rows:
        tile["restrict"] = [[p[0], _num(p[1]), *rings] for p, *rings in rows["restrict"]]
    if "shore" in rows or "pier" in rows:
        tile["shore"] = [[line] for _, line in rows.get("shore", []) + rows.get("pier", [])]
    if "tss" in rows:
        tile["tss"] = [[p[0], _num(_pad(p, 2)[1]), *rings] for p, *rings in rows["tss"]
                       if p[0] not in WATER_TSS or z >= WATER_TSS_LIMITS_Z]
    if "tssline" in rows:
        tile["tssline"] = [[p[0], line] for p, line in rows["tssline"]]
    if "reserve" in rows:
        tile["reserve"] = [line for _, line in rows["reserve"]]
    if "cable" in rows:
        tile["cable"] = [[p[0] or "cable", line] for p, line in rows["cable"]]
    if "pilot" in rows:
        tile["pilot"] = [[px, py] for px, py, _ in rows["pilot"]]
    if "call" in rows:
        tile["call"] = [[px, py, name, str(ch) if ch is not None else None, _num(orient)]
                        for px, py, p in rows["call"] for name, ch, orient in [_pad(p, 3)[:3]]]
    if "sign" in rows:
        tile["sign"] = [[px, py, *_sign(p), _pad(p, 4)[3]] for px, py, p in rows["sign"]]
    if "height" in rows:
        tile["height"] = [[_height_m(p[0]), line] for p, line in rows["height"]]
    if "lake" in rows:
        tile["lake"] = [rings for _, *rings in rows["lake"]]
    if "road" in rows:
        tile["road"] = [[ROAD_CLASSES.get(_int(p[0]), 2), line] for p, line in rows["road"]]
    if "rail" in rows:
        tile["rail"] = [[line] for _, line in rows["rail"]]
    if "buildarea" in rows:
        tile["buildarea"] = [[_building_kind(p[0]), *rings] for p, *rings in rows["buildarea"]]
    landmarks = [[px, py, *_pad(p, 3)[:3]] for px, py, p in rows.get("landmark", ())]
    if "building" in rows:
        buildings = []
        for px, py, p in rows["building"]:
            code, size, side = _pad(p, 3)[:3]
            if _int(code) == CHURCH:
                landmarks.append([px, py, "church", None, None])  # a church symbol, not a square
            elif size == 3 or (z >= 14 and side is not None and side * side >= OUTLINE_MIN):
                continue  # drawn by its outline
            else:
                buildings.append([px, py, 2 if size == 2 else 1, side])
        tile["building"] = buildings
    if landmarks:
        tile["landmark"] = landmarks
    if "rockarea" in rows:
        tile["rockarea"] = [[ROCK_TYPES.get(_int(_pad(p, 1)[0]), 0), *rings] for p, *rings in rows["rockarea"]]
    if "rockpt" in rows:
        tile["rockpt"] = [[px, py, ROCK_TYPES.get(_int(_pad(p, 1)[0]), 0)] for px, py, p in rows["rockpt"]]

    colours: dict[tuple[int, int], set] = {}
    for px, py, (a, b, c), *_ in rows.get("sector", ()):
        letter = LIGHT_COLOURS.get(str(c or "").lower())
        if letter:
            colours.setdefault((px, py), set()).add(letter)
    if "sector" in rows:
        # Light sectors: [x, y, from°, to°, colour], bearings towards the light as charts give them.
        # All-round rows only give a plain light its colour, read above.
        # A narrow white sector's wedge adds its reach and its dotted edges' (see sector_wedges).
        tile["sector"] = [[px, py, a, b, str(c or "v"), *reach] for px, py, a, b, c, reach in
                          ((px, py, _num(a), _num(b), c, reach) for px, py, (a, b, c), *reach in rows["sector"])
                          if a is not None and b is not None and (b - a) % 360 != 0]
    if "wedge" in rows:
        tile["wedge"] = rows["wedge"]
    if "aid" in rows:
        aids = []
        for px, py, (kind, cat, lit, name), *extra in rows["aid"]:
            lead, lean = (extra + [None, None])[:2]
            letter = AID_TYPES.get(str(kind or "").lower(), "o")
            lit = 1 if lit == "K" else 0
            # Zoomed out, only the major lights; then lit marks; all from zoom 13, as on charts.
            if letter not in MAJOR_AIDS and (z < LIT_AID_Z or (z < AID_ALL_Z and not lit)):
                continue
            found = colours.get((px, py)) or next(
                (colours[(px + dx, py + dy)] for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (px + dx, py + dy) in colours),
                set())
            row = [px, py, letter, _int(cat), lit, name, "".join(ch for ch in "WRGY" if ch in found)]
            if lead is not None or lean is not None:
                row.append(lead)  # on a leading line: its bearing out to sea
            if lean is not None:
                row.append(lean)  # a spar buoy's or buoy's lean, degrees clockwise from upright
            aids.append(row)
        tile["aid"] = thin_aids(aids, z, *xy) if xy is not None else aids
    if "light" in rows:
        # Light characters as printed next to the light, e.g. "Iso WRG 4s".
        # Zoomed out, only the characters of the major lights drawn (as overview charts do).
        major = None if z >= 13 else {((round(a[0]) >> 2) + dx, (round(a[1]) >> 2) + dy)
                                      for a in tile.get("aid", ()) if a[2] in MAJOR_AIDS
                                      for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        tile["light"] = [[px, py, str(t).strip()] for px, py, (t,) in rows["light"]
                         if t and str(t).strip() not in ("-", "")
                         and (major is None or (round(px) >> 2, round(py) >> 2) in major)]
    if "sounding" in rows:
        tile["sounding"] = _thin_soundings([[px, py, p[0]] for px, py, p in rows["sounding"]],
                                           64 if z == 13 else 128)  # sparse at zooms 11 and 12, as on charts
    if "rock" in rows:
        tile["rock"] = [[px, py, ROCK_TYPES.get(_int(p[0]), 1)] for px, py, p in rows["rock"]]
    if "wreck" in rows:
        tile["wreck"] = [[px, py, WRECK_TYPES.get(_int(p[0]), 1)] for px, py, p in rows["wreck"]]
    if "heritage" in rows:
        tile["heritage"] = _heritage_rows(rows["heritage"], tile.get("wreck", ()), z)
    if "name" in rows:
        tile["name"] = _names(rows["name"], tile, z, xy)


# Zoomed out, the lit marks that crowd each other (buoys along a fairway, beacons round a
# harbour: piles of flares, ben Nov 2026) are thinned to one in each cell of a grid fixed to
# the map, so every tile thins them alike: the most important in the cell (the one nearest
# its middle of those), none where a lighthouse or sector light is. A lone lit buoy out at
# sea stays (what you look for, ben, Oct 2026), and from zoom 12 every lit mark shows.
# Cells in tile units, a whole number of them across a tile. A tile has its blocks' points
# out to BLOCK_POINT_MARGIN past its edges (64 units at zoom 10), so the cells along its edge are
# whole in it, and the tiles either side of an edge judge the marks by it alike. Where there
# is room for their neighbours too (zoom 11), a mark also gives way to a better one right
# beside it in the next cell, or to a major light just over the cell's edge.
AID_THIN = {10: 64, 11: 32}
AID_RANK = {"d": 0, "b": 1, "a": 2, "l": 3, "t": 4, "u": 4, "r": 5, "k": 5, "o": 5, "p": 6, "v": 7}
AID_DRAWN = 56  # tile units a mark's flare reaches from it at zooms 10-11 (46 chart px)


def thin_aids(aids: list, z: int, x: int, y: int) -> list:
    """An overview's aids rows (see _format) with crowding lit marks thinned (see AID_THIN)."""
    cell = AID_THIN.get(z)
    if not cell or len(aids) < 2:
        return aids
    reach = BLOCK_POINT_MARGIN * EXTENT / UNITS * 2 ** (z - BLOCK_Z)  # points past the tile's edge
    neighbours = AID_DRAWN + 2 * cell <= reach
    gx0, gy0 = x * EXTENT, y * EXTENT  # the tile's corner on the map, in tile units

    def key_of(a: list) -> tuple[int, int]:
        return math.floor((gx0 + a[0]) / cell), math.floor((gy0 + a[1]) / cell)

    def rank(a: list) -> tuple:  # the same order in every tile
        cx, cy = key_of(a)
        mx, my = gx0 + a[0], gy0 + a[1]
        return AID_RANK.get(a[2], 5), math.hypot(mx - (cx + 0.5) * cell, my - (cy + 0.5) * cell), mx, my

    majors = [a for a in aids if a[2] in MAJOR_AIDS]
    lit = {key_of(a) for a in majors}
    best: dict[tuple[int, int], list] = {}
    for a in aids:
        if a[2] in MAJOR_AIDS:
            continue
        key = key_of(a)
        if key in lit or (neighbours and any(math.hypot(a[0] - m[0], a[1] - m[1]) < cell for m in majors)):
            continue
        if key not in best or rank(a) < rank(best[key]):
            best[key] = a
    kept = set()
    for (cx, cy), a in best.items():
        r = rank(a)
        if neighbours and any((b := best.get((cx + dx, cy + dy))) is not None and rank(b)[0] <= r[0]
                              and rank(b) < r and math.hypot(b[0] - a[0], b[1] - a[1]) < 0.8 * cell
                              for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy):
            continue
        kept.add(id(a))
    return [a for a in aids if a[2] in MAJOR_AIDS or id(a) in kept]


def _heritage_rows(rows: list, wrecks, z: int) -> list:
    """Wrecks, underwater sites and coastal defences:
    [x, y, id, name, class, kind, dating, accuracy, dup, sub-type]. dup 1: a chart wreck is
    drawn at the same spot. Thinned when zoomed out, protected wrecks first."""
    rows = sorted(rows, key=lambda r: (r[2][2] != 0, r[2][3] > 3, r[2][0]))
    out, cells = [], set()
    for px, py, props in rows:
        site, name, cls, kind, dating, acc = props[:6]
        sub = props[6] if len(props) > 6 else None
        if kind == 5 and z < DEFENCE_MIN_Z:
            continue
        if z <= 11:
            cell = (px // 64, py // 64)
            if cell in cells:
                continue
            cells.add(cell)
        dup = 1 if kind <= 3 and z >= 12 and any(abs(wx - px) <= 12 and abs(wy - py) <= 12 for wx, wy, _ in wrecks) else 0
        out.append([px, py, site, name, cls, kind, dating, acc, dup, sub])
    return out


# Name endings that mark islands, islets and capes, or bays and open water, in Finnish and
# Swedish: a fallback for when the feature class doesn't say.
ISLAND_ENDINGS = ("skär", "skäret", "holm", "holmen", "holmarna", "ö", "ön", "öarna", "saari", "saaret",
                  "luoto", "luodot", "kari", "karit", "klobb", "klobben", "kobb", "kobben", "kobbarna",
                  "harun", "hällen", "grund", "grundet", "grynnan", "båda", "bådan", "udd", "udden",
                  "niemi", "näs", "näset", "kallio", "lands", "landet")
WATER_ENDINGS = ("fjärd", "fjärden", "viken", "vik", "selkä", "lahti", "sund", "sundet", "salmi",
                 "fladan", "träsk", "träsket", "järvi", "bukt", "bukten", "strömmen", "ström", "selet")
OPEN_WATER_ENDINGS = ("fjärd", "fjärden", "selkä", "selät")  # big open waters, named sooner
# Coastal towns named on overview charts, the whole coast from the Gulf of Finland to the
# Bay of Bothnia. The feature classes can't tell towns from villages, and many villages,
# houses and bays inland share these names (Salo, Kotka, Hamina, Kokkola, Pohjanlahti...),
# which showed all over the lakes once the chart covered all of Finland (0.27.0): a name
# only counts as the town (or sea) where the town (or sea) is, see PLACE_AT and _big_name.
COASTAL_TOWNS = {"Hanko", "Hangö", "Tammisaari", "Ekenäs", "Inkoo", "Ingå", "Kirkkonummi", "Kyrkslätt",
                 "Espoo", "Esbo", "Helsinki", "Helsingfors", "Porvoo", "Borgå", "Loviisa", "Lovisa",
                 "Kotka", "Hamina", "Fredrikshamn", "Paldiski", "Tallinn",
                 "Turku", "Åbo", "Naantali", "Nådendal", "Parainen", "Pargas", "Uusikaupunki", "Nystad",
                 "Rauma", "Raumo", "Pori", "Björneborg", "Kristiinankaupunki", "Kristinestad",
                 "Kaskinen", "Kaskö", "Vaasa", "Vasa", "Uusikaarlepyy", "Nykarleby", "Pietarsaari",
                 "Jakobstad", "Kokkola", "Karleby", "Raahe", "Brahestad", "Oulu", "Uleåborg", "Kemi",
                 "Tornio", "Torneå", "Maarianhamina", "Mariehamn", "Salo", "Kemiönsaari", "Kimitoön",
                 # Across the gulfs (OpenStreetMap's names, see foreign.py).
                 "Stockholm", "Norrtälje", "Östhammar", "Öregrund", "Gävle", "Söderhamn", "Hudiksvall",
                 "Sundsvall", "Härnösand", "Örnsköldsvik", "Umeå", "Skellefteå", "Piteå", "Luleå", "Haparanda",
                 "Nynäshamn", "Kapellskär", "Grisslehamn", "Sillamäe", "Kunda", "Loksa", "Haapsalu",
                 "Narva-Jõesuu", "Kärdla", "Muuga", "Sankt-Peterburg", "Санкт-Петербург", "Vyborg", "Выборг",
                 "Primorsk", "Приморск", "Ust-Luga", "Усть-Луга", "Kronshtadt", "Кронштадт"}
# Seas named on overview charts (with names like "-lahti" that small bays have too).
BIG_WATERS = {"Suomenlahti", "Finska viken", "Saaristomeri", "Skärgårdshavet", "Selkämeri", "Bottenhavet",
              "Perämeri", "Bottenviken", "Merenkurkku", "Kvarken", "Norra Kvarken", "Ahvenanmeri", "Ålands hav",
              "Itämeri", "Östersjön", "Pohjanlahti", "Bottniska viken", "Saaristomeren", "Ahvenanmeren",
              "Soome laht", "Läänemeri", "Финский залив", "Balti meri"}

# Where each of them is (lon, lat): a town's name counts within PLACE_KM of it.
_TOWN_AT = {
    ("Hanko", "Hangö"): (22.95, 59.83), ("Tammisaari", "Ekenäs"): (23.43, 59.97), ("Inkoo", "Ingå"): (24.00, 60.05),
    ("Kirkkonummi", "Kyrkslätt"): (24.44, 60.12), ("Espoo", "Esbo"): (24.66, 60.21),
    ("Helsinki", "Helsingfors"): (24.94, 60.17), ("Porvoo", "Borgå"): (25.66, 60.39), ("Loviisa", "Lovisa"): (26.23, 60.46),
    ("Kotka",): (26.94, 60.47), ("Hamina", "Fredrikshamn"): (27.19, 60.57), ("Paldiski",): (24.05, 59.35),
    ("Tallinn",): (24.75, 59.44), ("Turku", "Åbo"): (22.27, 60.45), ("Naantali", "Nådendal"): (22.03, 60.47),
    ("Parainen", "Pargas"): (22.30, 60.30), ("Uusikaupunki", "Nystad"): (21.41, 60.80), ("Rauma", "Raumo"): (21.51, 61.13),
    ("Pori", "Björneborg"): (21.80, 61.48), ("Kristiinankaupunki", "Kristinestad"): (21.38, 62.27),
    ("Kaskinen", "Kaskö"): (21.22, 62.38), ("Vaasa", "Vasa"): (21.62, 63.10), ("Uusikaarlepyy", "Nykarleby"): (22.53, 63.52),
    ("Pietarsaari", "Jakobstad"): (22.70, 63.67), ("Kokkola", "Karleby"): (23.13, 63.84), ("Raahe", "Brahestad"): (24.48, 64.68),
    ("Oulu", "Uleåborg"): (25.47, 65.01), ("Kemi",): (24.56, 65.74), ("Tornio", "Torneå"): (24.15, 65.85),
    ("Maarianhamina", "Mariehamn"): (19.94, 60.10), ("Salo",): (23.13, 60.38), ("Kemiönsaari", "Kimitoön"): (22.70, 60.16),
    ("Stockholm",): (18.07, 59.33), ("Norrtälje",): (18.70, 59.76), ("Östhammar",): (18.37, 60.26), ("Öregrund",): (18.44, 60.34),
    ("Gävle",): (17.14, 60.67), ("Söderhamn",): (17.06, 61.30), ("Hudiksvall",): (17.10, 61.73), ("Sundsvall",): (17.31, 62.39),
    ("Härnösand",): (17.94, 62.63), ("Örnsköldsvik",): (18.72, 63.29), ("Umeå",): (20.26, 63.83), ("Skellefteå",): (20.95, 64.75),
    ("Piteå",): (21.48, 65.32), ("Luleå",): (22.15, 65.58), ("Haparanda",): (24.14, 65.84), ("Nynäshamn",): (17.95, 58.90),
    ("Kapellskär",): (19.06, 59.72), ("Grisslehamn",): (18.81, 60.10), ("Sillamäe",): (27.76, 59.40), ("Kunda",): (26.54, 59.50),
    ("Loksa",): (25.71, 59.58), ("Haapsalu",): (23.54, 58.94), ("Narva-Jõesuu",): (28.04, 59.46), ("Kärdla",): (22.75, 59.00),
    ("Muuga",): (24.96, 59.49), ("Sankt-Peterburg", "Санкт-Петербург"): (30.32, 59.94), ("Vyborg", "Выборг"): (28.75, 60.71),
    ("Primorsk", "Приморск"): (28.61, 60.37), ("Ust-Luga", "Усть-Луга"): (28.32, 59.66),
    ("Kronshtadt", "Кронштадт"): (29.77, 60.00),
}
TOWN_AT = {name: at for names, at in _TOWN_AT.items() for name in names}
PLACE_KM = 15
# The box (lon0, lat0, lon1, lat1) each sea's name is placed in; it must be out at sea too
# (Natural Earth's), so bays called Pohjanlahti on lakes and the coast stay small names.
_SEA_BOX = {
    ("Suomenlahti", "Finska viken", "Soome laht", "Финский залив"): (22.5, 59.2, 30.6, 60.8),
    ("Saaristomeri", "Skärgårdshavet", "Saaristomeren"): (20.5, 59.6, 22.9, 60.9),
    ("Selkämeri", "Bottenhavet"): (17.0, 60.4, 22.0, 63.0),
    ("Perämeri", "Bottenviken"): (20.5, 63.4, 25.8, 66.0),
    ("Merenkurkku", "Kvarken", "Norra Kvarken"): (19.5, 63.0, 22.0, 64.2),
    ("Ahvenanmeri", "Ålands hav", "Ahvenanmeren"): (18.3, 59.6, 20.3, 60.6),
    ("Pohjanlahti", "Bottniska viken"): (17.0, 60.3, 25.8, 66.0),
    ("Itämeri", "Östersjön", "Läänemeri", "Balti meri"): (13.0, 54.0, 30.6, 66.0),
}
SEA_BOX = {name: box for names, box in _SEA_BOX.items() for name in names}


def _ne_contains(kind: str, mx: float, my: float) -> bool:
    """Whether a web-mercator point is in Natural Earth's polygons of a kind (see ne_base)."""
    for (x0, y0, x1, y1), rings in ne_base()[kind]:
        if not (x0 <= mx <= x1 and y0 <= my <= y1):
            continue
        inside = False
        for ring in rings:
            n = len(ring)
            j = n - 2
            for i in range(0, n, 2):
                xi, yi, xj, yj = ring[i], ring[i + 1], ring[j], ring[j + 1]
                if (yi > my) != (yj > my) and mx < (xj - xi) * (my - yi) / (yj - yi) + xi:
                    inside = not inside
                j = i
        if inside:
            return True
    return False


def _big_name(text: str, lonlat: tuple[float, float] | None, at_m: tuple[float, float] | None = None) -> bool:
    """Whether a name is one of the coastal towns or seas named zoomed out, there: the same
    name elsewhere (a village, a house, a bay) is an ordinary name. Without a place, by
    name alone."""
    if text not in COASTAL_TOWNS and text not in BIG_WATERS:
        return False
    if lonlat is None:
        return True
    lon, lat = lonlat
    town = TOWN_AT.get(text)
    if town is not None:
        dx = (lon - town[0]) * 111.32 * math.cos(math.radians(lat))
        return math.hypot(dx, (lat - town[1]) * 110.57) <= PLACE_KM
    box = SEA_BOX.get(text)
    if box is not None:
        if not (box[0] <= lon <= box[2] and box[1] <= lat <= box[3]):
            return False
        return _ne_contains("sea", *(at_m or lonlat_to_mercator(lon, lat)))
    return text in COASTAL_TOWNS or text in BIG_WATERS


def _name_kind(code: int | None, text: str = "") -> str:
    """Name class for the panel: s settlement, w water, i island or cape, l other land."""
    low = text.lower()
    if code is not None and 48000 <= code < 49000:
        return "s"
    if (code is not None and 36000 <= code < 37000) or low.endswith(WATER_ENDINGS) or text in BIG_WATERS:
        return "w"
    if code in (35060, 35070) or low.endswith(ISLAND_ENDINGS):
        return "i"
    return "l"


def _name_min_z(code: int | None, kind: str, text: str, big: bool | None = None) -> int:
    """Zoom from which a name shows: big waters and towns first, islands next, inland names
    only up close. ``big``: whether it's the coastal town or sea itself (see _big_name);
    None judges by the name alone."""
    if big is None:
        big = text in COASTAL_TOWNS or text in BIG_WATERS
    if big and text in BIG_WATERS:
        return 8
    if kind == "s":
        return 8 if big else 13
    if text.isupper():
        return 16  # all-capital names are mostly stations, airports and the like
    if kind == "w":
        return 12 if text.lower().endswith(OPEN_WATER_ENDINGS) else 13
    if kind == "i":
        return 13
    return 15


INLAND_WATER_Z = 15  # lakes and ponds (water names on land) are named from this zoom, as inland names are


def _water_cells(tile: dict) -> set | None:
    """32-unit cells within about 50 px of the shoreline or a depth line, or None when the
    tile has no chart data to tell by."""
    if "depth" not in tile and "xdepth" not in tile and "land" not in tile:
        return None
    lo, hi = -TILE_BUFFER, EXTENT + TILE_BUFFER
    marked = set()
    for _, *rings in [*tile.get("depth", ()), *tile.get("xdepth", ())]:
        for ring in rings:
            n = len(ring)
            for i in range(0, n, 2):
                ax, ay, bx, by = ring[i], ring[i + 1], ring[(i + 2) % n], ring[(i + 3) % n]
                if (ax == bx and ax in (lo, hi)) or (ay == by and ay in (lo, hi)):
                    continue  # the tile's own edge, where an area was cut
                steps = max(abs(bx - ax), abs(by - ay)) // 16 + 1
                for s in range(steps + 1):
                    marked.add((int(ax + (bx - ax) * s / steps) >> 5, int(ay + (by - ay) * s / steps) >> 5))
    return {(cx + dx, cy + dy) for cx, cy in marked for dx in range(-3, 4) for dy in range(-3, 4)}


def _in_water(tile: dict, px: int, py: int) -> bool:
    """Whether a tile point is in one of its depth areas (each even-odd)."""
    for _, *rings in [*tile.get("depth", ()), *tile.get("xdepth", ())]:
        inside = False
        for ring in rings:
            n = len(ring)
            for i in range(0, n, 2):
                ax, ay, bx, by = ring[i], ring[i + 1], ring[(i + 2) % n], ring[(i + 3) % n]
                if (ay > py) != (by > py) and px < (bx - ax) * (py - ay) / (by - ay) + ax:
                    inside = not inside
        if inside:
            return True
    return False


def _names(rows: list, tile: dict, z: int, xy: tuple[int, int] | None = None) -> list:
    names = []
    cells = _water_cells(tile) if z < 15 else None
    size = 2 * HALF / 2 ** z

    def where(px: float, py: float) -> tuple[tuple[float, float], tuple[float, float]] | None:
        if xy is None:
            return None
        mx, my = -HALF + (xy[0] + px / EXTENT) * size, HALF - (xy[1] + py / EXTENT) * size
        return mercator_to_lonlat(mx, my), (mx, my)

    for px, py, (text, lang, code) in rows:
        text = str(text or "")
        if not text or ("," in text and text.isupper()):
            continue  # e.g. "HANKO, POHJOINEN": station names, not chart names
        code = _int(code)
        kind = _name_kind(code, text)
        big = False
        if text in COASTAL_TOWNS or text in BIG_WATERS:
            at = where(px, py)
            big = _big_name(text, *(at or (None, None)))
        if z < _name_min_z(code, kind, text, big):
            continue
        if kind == "w" and z < INLAND_WATER_Z and not big and ("depth" in tile or "xdepth" in tile) \
                and -TILE_BUFFER < px < EXTENT + TILE_BUFFER and -TILE_BUFFER < py < EXTENT + TILE_BUFFER \
                and not _in_water(tile, px, py):
            continue  # a lake or pond on an island: only up close, not over the island's own name
        if cells is not None and kind != "i" and not big and (px >> 5, py >> 5) not in cells:
            # Away from the shore: inland villages, bogs and lakes stay off the sea chart
            # until zoomed right in. Open-water names far out at sea stay.
            if kind != "w" or not _in_water(tile, px, py):
                continue
        names.append([px, py, text, kind, 0 if lang in (None, "fin", "fi") else 1])
    # Finnish first, so where both languages share a spot the panel keeps the Finnish one.
    return [row[:4] for row in sorted(names, key=lambda r: r[4])]


def _int(value: Any) -> int | None:
    v = _num(value)
    return int(v) if v is not None else None


def _thin_soundings(rows: list, cell: int = 64) -> list:
    """Keep the shallowest sounding in each small square, as charts do. The squares line
    up across tiles (cell divides EXTENT and the sounding buffer), so neighbouring tiles
    keep the same soundings near their shared edge and none is cut in half."""
    best: dict[tuple[int, int], list] = {}
    for px, py, depth in rows:
        d = _num(depth)
        if d is None:
            continue
        key = (px // cell, py // cell)
        if key not in best or d < best[key][2]:
            best[key] = [px, py, round(d, 1)]
    return list(best.values())


DEBUG_ZOOMS = (12, 11, 10, 9, 8)  # the tiles VectorChart.sample saves (closest first: its blocks then go into the overviews)
DEBUG_WAIT = 60  # s it waits for each


def _layer_stats(layer: Layer) -> dict[str, Any]:
    """Counts of a layer's rows, rings and vertices, and of its rows by properties (the first
    20), for a sample."""
    by: dict[str, int] = {}
    for i in range(layer.n):
        k = json.dumps(layer.props[layer.pi[i]], ensure_ascii=False)
        by[k] = by.get(k, 0) + 1
    return {"kind": layer.kind, "rows": layer.n, "rings": len(layer.vo) - 1 if layer.kind == "area" else None,
            "vertices": len(layer.co) // 2, "by_props": dict(sorted(by.items(), key=lambda kv: -kv[1])[:20])}


def _layer_rows(layer: Layer | None) -> list | None:
    """An area layer as [props, bbox, ring, ...] rows (flat block units), for a sample."""
    if layer is None or layer.kind != "area":
        return None
    co = layer.co
    return [[list(layer.props[layer.pi[i]]), list(layer.bbox(i)),
             *[list(co[2 * layer.vo[r]:2 * layer.vo[r + 1]]) for r in layer.rings(i)]] for i in range(layer.n)]


def _tile_mercator(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    size = 2 * HALF / 2**z
    minx = -HALF + x * size
    maxy = HALF - y * size
    return minx, maxy - size, minx + size, maxy


def blocks_for(z: int, x: int, y: int) -> list[tuple[int, int]]:
    if z >= BLOCK_Z:
        s = z - BLOCK_Z
        return [(x >> s, y >> s)]
    n = 2 ** (BLOCK_Z - z)
    return [(x * n + i, y * n + j) for j in range(n) for i in range(n)]

class _Skipped(Exception):
    pass


def mercator_to_lonlat(x: float, y: float) -> tuple[float, float]:
    return x * 180 / HALF, math.degrees(2 * math.atan(math.exp(y * math.pi / HALF)) - math.pi / 2)


def _mml_features(page: dict) -> Iterator[dict]:
    """MML features (lon/lat, for build_into's ``lonlat``) with the name text under one key.
    Each is taken out of the page as it's used, so a big page is never held twice."""
    feats = page.get("features") or []
    feats.reverse()
    while feats:
        f = feats.pop()
        geom = f.get("geometry")
        if not geom or not geom.get("coordinates"):
            continue
        props = f.get("properties") or {}
        text = props.get("teksti") or props.get("nimi") or props.get("teksti_fin") or props.get("name")
        if isinstance(text, dict):  # a text with its language
            text = text.get("teksti") or text.get("text") or next(iter(text.values()), None)
        props["teksti"] = text
        yield f


def wfs_type_names(caps: str) -> set[str]:
    """Feature type names in a WFS GetCapabilities document."""
    names = set()
    for block in re.findall(r"<(?:\w+:)?FeatureType\b.*?</(?:\w+:)?FeatureType>", caps, re.S):
        m = re.search(r"<(?:\w+:)?Name>\s*([^<\s]+)\s*</(?:\w+:)?Name>", block)
        if m:
            names.add(m.group(1))
    return names


def _wfs_match(name: str, names: set[str]) -> str | None:
    """A type name as a WFS lists it: the same, or with another prefix or none (matched by
    the part after the colon, ignoring case)."""
    if name in names:
        return name
    local = name.split(":")[-1].lower()
    return next((n for n in sorted(names) if n.split(":")[-1].lower() == local), None)


def _mml_match(candidate: str, ids: set[str]) -> str | None:
    """A Land Survey collection id for a guessed one: the same, or the same but for case,
    underscores and dashes."""
    if candidate in ids:
        return candidate
    norm = candidate.lower().replace("_", "").replace("-", "")
    return next((i for i in sorted(ids) if i.lower().replace("_", "").replace("-", "") == norm), None)


def _unknown_type(err: Exception) -> bool:
    """Whether a failed request says the service has no such layer (rather than being down)."""
    if not isinstance(err, _HTTPError):
        return False
    text = err.text.lower()
    # 200: some WFS servers send their exception report with it.
    return err.status == 404 or (err.status in (200, 400) and any(
        s in text for s in ("typename", "feature type", "unknown", "not found", "no such", "does not exist")))


_COORDS_KEY = re.compile(rb'"coordinates"\s*:\s*\[')
_COORD_TOKEN = re.compile(rb"[\[\]]|[-+0-9.eE]+")


class LeanGeoJSON:
    """A GeoJSON answer too big to parse whole (one Traficom depth area around the Archipelago
    Sea is more than MAX_RESPONSE by itself), fed a chunk at a time. Everything but the
    geometries' coordinates is kept as text and parsed at the end; the coordinates are read
    number by number, and each ring or line that doesn't reach into ``bbox`` (most of such an
    area's island holes) is dropped as soon as it ends, so only what the block needs is held."""

    def __init__(self, bbox: tuple[float, float, float, float]):
        self.bbox = bbox
        self.text = bytearray()  # the answer with each coordinates array replaced by its index
        self.geoms: list[list] = []
        self.kept = self.dropped = 0  # rings and lines
        self._buf = bytearray()
        self._stack: list[list] | None = None  # open arrays while inside coordinates

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk
        while self._buf:
            if self._stack is None:
                m = _COORDS_KEY.search(self._buf)
                if m is None:
                    keep = len(self._buf) - 32  # the key may be cut by the chunk's end
                    if keep > 0:
                        self.text += self._buf[:keep]
                        del self._buf[:keep]
                    return
                self.text += self._buf[:m.start()] + b'"coordinates":' + str(len(self.geoms)).encode()
                del self._buf[:m.end()]
                self._stack = [[]]
            elif not self._coords():
                return

    def _coords(self) -> bool:
        """Read coordinates from the buffer; True once the array closed."""
        stack, buf = self._stack, bytes(self._buf)
        end, closed = 0, False
        for m in _COORD_TOKEN.finditer(buf):
            tok = m.group()
            if tok == b"[":
                stack.append([])
            elif tok == b"]":
                arr = stack.pop()
                if not stack:
                    self.geoms.append(arr)
                    self._stack = None
                    end, closed = m.end(), True
                    break
                if arr and isinstance(arr[0], list) and arr[0] and isinstance(arr[0][0], float):
                    if self._reaches(arr):  # a ring or a line
                        stack[-1].append(arr)
                        self.kept += 1
                    else:
                        self.dropped += 1
                elif arr:
                    stack[-1].append(arr)
            elif m.end() == len(buf):
                break  # a number the chunk's end may have cut: read with the next one
            else:
                stack[-1].append(float(tok))
            end = m.end()
        del self._buf[:end]
        return closed

    def _reaches(self, run: list) -> bool:
        x0, y0, x1, y1 = self.bbox
        xs = [p[0] for p in run]
        if max(xs) < x0 or min(xs) > x1:
            return False
        ys = [p[1] for p in run]
        return not (max(ys) < y0 or min(ys) > y1)

    def close(self) -> dict:
        if self._stack is not None:
            raise ValueError("answer ended inside a geometry")
        self.text += self._buf
        page = json.loads(self.text)
        self.text = bytearray()
        for feature in page.get("features") or []:
            geom = feature.get("geometry") or {}
            if isinstance(geom.get("coordinates"), int):
                geom["coordinates"] = self.geoms[geom["coordinates"]]
        self.geoms = []
        return page


def _with_limit(url: str, params: dict[str, str] | None, limit: int) -> tuple[str, dict[str, str] | None]:
    """The same request for fewer features a page (``limit`` in the params, or in a next-page link)."""
    if params is not None:
        return url, {**params, "limit": str(limit)}
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "limit"]
    return urlunsplit(parts._replace(query=urlencode(query + [("limit", str(limit))]))), None



def finish_part(built: dict[str, Layer]) -> dict[str, Layer]:
    """A fetched part as it's stored: landmarks get their heights and the height labels go."""
    labels = built.pop("markh", None)
    if "landmark" in built:
        built["landmark"] = join_heights(built["landmark"], labels)
    return built


# --- overviews (zoom 9) ---------------------------------------------------------------
# Overview tiles are cut from the overview level at the head of each block file on disk,
# not from downloads of their own: a WFS query over a large area would bring every vertex
# of the archipelago's depth areas only to throw nearly all of it away, where the blocks
# already hold a simplified copy. A tile reads its 16 blocks one at a time and keeps
# nothing in RAM; a whole region's overview kept in memory would take
# 100 MB and more in the archipelago. Cut tiles are kept on disk until a block in them
# changes. So the overview shows the blocks that have been fetched (all of the Gulf of
# Finland with "Keep chart on NAS"), and tiles say how much of them is there ("cover").

# Parts with anything for overviews; the rest aren't read.
OVERVIEW_PARTS = tuple(p for p, keys in PARTS.items()
                       if any(LAYER_MIN_Z.get(k, 99) <= OVERVIEW_LEVEL[0] for k in keys))


def overview_blocks(files: dict[tuple[int, int], list[Path]]) -> Iterator[tuple[tuple[int, int], dict]]:
    """Each block's overview layers, read as they're asked for (for make_tile). ``files``
    are a block's part files in PARTS order: a layer in a later part replaces an earlier one's."""
    from .foreign import merge_into
    for key, paths in files.items():
        layers: dict[str, Layer] = {}
        for path in paths:
            try:
                if path.name.endswith(f".{FOREIGN_PART}{SUFFIX}"):
                    merge_into(layers, read_overview(path))  # foreign rows add to the Finnish ones
                    continue
                layers.update(read_overview(path))
            except (OSError, ValueError, EOFError, KeyError) as err:
                _LOGGER.debug("Overview skips %s: %s", path.name, err)
        yield key, layers


# --- zoomed far out (zooms 5-8) --------------------------------------------------------
# Tiles below OVERVIEW_MIN_Z are made from their four children (zoom 8 from four zoom-9
# overview tiles, zoom 7 from four zoom-8 ones, and so on), each halved and cut to its quarter: one child at a time, so a
# zoom-5 tile over half of Finland never holds more than itself and one child, and it reads
# no blocks. Further out fewer contours, smoother, and only the major lights and the seas'
# names, as on small-scale charts. Made tiles are kept on disk (see VectorChart._overview_body).
PYRAMID_TOWNS_Z = 7  # from this zoom coastal towns are named too; further out only the seas
PYRAMID_CONTOURS = {8: (20, 50, 100, 200), 7: (20, 50, 100, 200), 6: (50, 100, 200), 5: (50, 100, 200)}
# Aid types kept (from MAJOR_AIDS): the lighthouses at zooms 7-8 (ben, Nov 2026: zoom 8 had
# too many sector lights, "the same level of detail as" zoom 7); none further out.
PYRAMID_AIDS = {8: ("m",), 7: ("m",)}
POINT_REACH = 32  # tile units a point (a label) is kept past the tile's edge


def _halved(flat: list, ox: float, oy: float) -> list[tuple[float, float]]:
    return [(ox + flat[i] / 2, oy + flat[i + 1] / 2) for i in range(0, len(flat) - 1, 2)]


def merge_tiles(z: int, children: Iterable[tuple[int, int, dict]]) -> dict[str, Any]:
    """A tile from its four children's tiles (quarter dx, dy in 0..1, and the tile), each
    halved into its quarter (see above). The children are read as they come."""
    lo, hi = -TILE_BUFFER, EXTENT + TILE_BUFFER
    half = EXTENT / 2
    tol = 0.5
    out: dict[str, list] = {}
    covers: list[float] = []
    contours = set(PYRAMID_CONTOURS.get(z, OVERVIEW_CONTOURS))
    aids = PYRAMID_AIDS.get(z, ())
    for dx, dy, child in children:
        ox, oy = dx * half, dy * half
        # The child's quarter: areas a unit past where children meet (no seam shows), lines
        # just to it (they meet end to end), and out to the buffer at the tile's own edges.
        area = (lo if dx == 0 else half - 1, lo if dy == 0 else half - 1,
                half + 1 if dx == 0 else hi, half + 1 if dy == 0 else hi)
        line = (lo if dx == 0 else half, lo if dy == 0 else half, half if dx == 0 else hi, half if dy == 0 else hi)
        point = (-POINT_REACH if dx == 0 else half, -POINT_REACH if dy == 0 else half,
                 half if dx == 0 else EXTENT + POINT_REACH, half if dy == 0 else EXTENT + POINT_REACH)
        ce = child.get("e", EXTENT)
        clo, chi = -TILE_BUFFER + 1, ce + TILE_BUFFER - 1

        def rings_of(rings: list) -> list:
            kept = []
            for flat in rings:
                if not isinstance(flat, list) or len(flat) < 6:
                    continue
                part = simplify(clip_ring(_halved(flat, ox, oy), *area), tol)
                if len(part) < 3:
                    continue
                x0, y0, x1, y1 = _bbox(part)
                if x1 - x0 < 1 and y1 - y0 < 1:
                    continue  # smaller than a pixel
                f = _flat(part)
                if len(f) >= 6:
                    kept.append(f)
            return kept

        def lines_of(flat: list, smooth: bool = False) -> list:
            pieces = []
            for part in clip_line(_halved(flat, ox, oy), *line):
                f = _flat(chaikin(simplify(part, tol), tol) if smooth else simplify(part, tol))
                if len(f) >= 4:
                    pieces.append(f)
            return pieces

        if "cover" in child:
            covers.append(child["cover"])
        for key, value in child.items():
            if key in ("e", "cover") or not isinstance(value, list):
                continue
            target = out.setdefault(key, [])
            if key == "land":
                target += rings_of(value)
            elif key == "lake":
                target += [r for r in (rings_of(rings) for rings in value) if r]
            elif key in ("depth", "xdepth"):
                target += [[row[0], *r] for row in value if (r := rings_of(row[1:]))]
            elif key == "tss":
                target += [[row[0], row[1], *r] for row in value if (r := rings_of(row[2:]))]
            elif key == "contour":
                small = CONTOUR_MIN_AT.get(z, CONTOUR_MIN)
                for row in value:
                    depth, flat = row[0], row[1]
                    if depth not in contours:
                        continue
                    whole = row[2] if len(row) > 2 else None
                    if whole is not None:
                        # The whole line's size, judged across blocks (see judge_contours): the
                        # same in every tile it crosses, so no tile keeps half of a small ring.
                        if 0 <= whole and whole / 2 < small:
                            continue
                        size = whole / 2 if whole >= 0 else -1
                        target += [[depth, f, size] for f in lines_of(flat, True)]
                        continue
                    xs, ys = flat[0::2], flat[1::2]
                    # A small one is left out; one cut at the child's edge goes on beyond it,
                    # so it's judged by half the size (see make_tile).
                    cut_off = min(xs) <= clo or min(ys) <= clo or max(xs) >= chi or max(ys) >= chi
                    if max(max(xs) - min(xs), max(ys) - min(ys)) / 2 \
                            < small * (CUT_CONTOUR_SHARE if cut_off else 1):
                        continue
                    target += [[depth, f] for f in lines_of(flat, True)]
            elif key in ("fline", "tssline"):
                target += [[*row[:-1], f] for row in value for f in lines_of(row[-1])]
            elif key in ("aid", "name"):
                for row in value:
                    if key == "aid" and row[2] not in aids:
                        continue
                    if key == "name" and (row[2] not in BIG_WATERS if z < PYRAMID_TOWNS_Z else
                                          row[2] not in BIG_WATERS and row[2] not in COASTAL_TOWNS):
                        continue
                    px, py = ox + row[0] / 2, oy + row[1] / 2
                    if point[0] <= px < point[2] and point[1] <= py < point[3]:
                        target.append([round(px), round(py), *row[2:]])
        del child
    tile: dict[str, Any] = {"e": EXTENT, **{k: v for k, v in out.items() if v}}
    if "depth" in tile:
        tile["depth"].sort(key=lambda row: -row[0])  # deep first
    if "xdepth" in tile:
        tile["xdepth"].sort(key=lambda row: row[0])  # shallow first
    if covers:
        tile["cover"] = round(sum(covers) / len(covers), 2)
    return tile


class VectorChart:
    def __init__(self, directory: Path, session: aiohttp.ClientSession | None,
                 fetch_layer: Callable[[str, tuple[float, float, float, float]], Any] | None = None,
                 mml_key: str = ""):
        self.dir = directory
        self.session = session
        # None: the real services, a page at a time. A stand-in may have a ``catalog``
        # attribute, service url -> the type names it has, standing in for capabilities.
        self.fetch_layer = fetch_layer
        self.mml_key = mml_key
        self._memory: OrderedDict[tuple[int, int, int], tuple[dict, int]] = OrderedDict()
        self._memory_bytes = 0
        self._pending: dict[tuple[int, int, int], asyncio.Task] = {}
        self._fetching: dict[tuple, asyncio.Task] = {}  # part downloads and conversions in flight
        self._wanted: dict[tuple[int, int], float] = {}  # when a block was last asked for
        self._gen: dict[tuple[int, int], int] = {}  # block -> times a part of it was written
        self._limit = asyncio.Semaphore(1)  # one download at a time: gentle on the services and on RAM
        self._reading = asyncio.Semaphore(2)  # block files read at once
        self._cutting = asyncio.Semaphore(1)
        self._water: OrderedDict[tuple, bytes] = OrderedDict()  # water_gz's last few, gzipped
        self._failed: dict[tuple, float] = {}
        self._down: dict[str, float] = {}  # service -> until when it's left alone, after timing out
        self._down_streak: dict[str, int] = {}  # service -> times it timed out in a row
        self._ok_at: dict[str, float] = {}  # service -> when it last answered
        self._fail_since: dict[str, float] = {}  # service -> when it started failing (until it answers)
        # file name -> (mtime, some layer failed, type names the services didn't have then)
        self._missing: dict[str, tuple[float, bool, tuple]] = {}
        self._filled: dict[str, float] = {}  # part "" file -> mtime it was seen without 0.16.5's drawn contours
        self._regions: OrderedDict[tuple[int, int], Layer] = OrderedDict()  # heritage, mercator metres
        self._coast: OrderedDict[tuple[int, int], tuple] = OrderedDict()  # block -> (region, coastal sites)
        self._sea: dict[tuple[int, int], list] = {}  # block -> sea_gaps, from its zoomed-out level
        self._judge_kept: OrderedDict[tuple[int, int, int], tuple[list, list]] = OrderedDict()  # see _ring_pieces
        self._judge_lock = threading.Lock()
        self._caps: dict[str, set[str]] = {}  # service -> type names (collection ids) it has
        self._caps_at: dict[str, float] = {}  # service -> when they were read
        self._caps_loaded = False
        self._absent: set[str] = set()  # type names a service answered it doesn't have
        self._logged: dict[str, str] = {}  # what was last logged about a thing, so it's logged once
        self._logged_props: set[str] = set()
        self.errors: dict[str, str] = {}  # layer -> last error, for the panel
        self.blocks_fetched = 0
        self.tiles_from_disk = 0
        self.keep_status: dict[str, Any] | None = None  # progress of keep(), None while it's off
        self._last_tile = 0.0
        self._idle: tuple[asyncio.AbstractEventLoop, asyncio.TimerHandle] | None = None
        from .foreign import ForeignSource
        self.foreign = ForeignSource(self)  # outside Finnish waters

    def set_foreign(self, on: bool) -> None:
        """Draw the Swedish and Estonian side (it costs some RAM), or Finnish waters only."""
        on = bool(on) and self.foreign.available
        if on != self.foreign.enabled:
            self.foreign.enabled = on
            self.foreign.forget()
            self._forget()

    def set_mml_key(self, key: str) -> None:
        """A new Land Survey key: blocks are read again so rocks, names and land get fetched."""
        self.mml_key = key.strip()
        self._forget()
        self._failed = {k: t for k, t in self._failed.items() if k[-1] not in MML_PARTS and k[-1] != MML_API}
        self._caps.pop(MML_API, None)
        self._caps_at.pop(MML_API, None)
        for part in MML_PARTS:
            for layer in PARTS[part]:
                self.errors.pop(layer, None)

    def _forget(self) -> None:
        self._memory.clear()
        self._memory_bytes = 0

    def _touch(self) -> None:
        """A tile was asked for: RAM caches are kept until IDLE_FORGET after the last one."""
        self._last_tile = time.monotonic()
        loop = asyncio.get_running_loop()
        if self._idle is None or self._idle[0] is not loop:
            self._idle = (loop, loop.call_later(IDLE_FORGET, self._idle_check))

    def _idle_check(self) -> None:
        loop = self._idle[0]
        left = IDLE_FORGET - (time.monotonic() - self._last_tile)
        if left > 0:
            self._idle = (loop, loop.call_later(left, self._idle_check))
            return
        self._idle = None
        freed = self._memory_bytes / 1e6
        self._forget()
        self._coast.clear()
        self._sea.clear()
        self._regions.clear()
        self.foreign.forget()
        _LOGGER.debug("Chart not looked at for %s s: %.1f MB let go", IDLE_FORGET, freed)

    def _scrub(self, text: str) -> str:
        """Text for a log or the panel, without the API key in it."""
        return text.replace(self.mml_key, "***") if self.mml_key else text

    def _log_once(self, what: str, msg: str, *args: Any) -> None:
        line = msg % args
        if self._logged.get(what) != line:
            self._logged[what] = line
            _LOGGER.info("%s", self._scrub(line))

    async def check_mml_key(self, key: str) -> str | None:
        """None if the Land Survey accepts the key, else what went wrong."""
        if self.session is None:
            return None
        try:
            await self._get_json(f"{MML_API}/collections/vesikivi/items",
                                 {"bbox": "24.40,59.98,24.42,59.99", "limit": "1", "api-key": key.strip()}, "rock")
        except aiohttp.ClientError as err:
            return str(err).replace(key.strip(), "***") if key.strip() else str(err)
        except (asyncio.TimeoutError, ValueError) as err:
            return str(err) or type(err).__name__
        return None

    def _parts(self, level: int | None = None) -> list[str]:
        """The parts blocks are made of (those a tile of a level of detail needs)."""
        max_z = LEVELS[level][0] if level is not None else 99
        return [part for part in PARTS if (part not in MML_PARTS or self.mml_key)
                and (part != FOREIGN_PART or self.foreign.enabled) and PART_MIN_Z.get(part, 0) <= max_z]

    def _path(self, bx: int, by: int, part: str = "", suffix: str = SUFFIX) -> Path:
        return self.dir / "blocks" / f"{bx}_{by}{'.' + part if part else ''}{suffix}"

    def _contour_parts(self) -> list[str]:
        """The parts a block's contours come in (Traficom's, and the foreign side's)."""
        return [part for part in self._parts() if part in ("", FOREIGN_PART)]

    def _judge(self, z: int, x: int, y: int, blocks: dict, level: int) -> dict[tuple[int, int], list]:
        """judge_contours for a tile cut from blocks' levels (in a chart thread): its own blocks'
        contours as cut, those round it from RAM or disk (never downloaded for this)."""
        pieces = {key: contour_pieces(data.get("contour")) for key, data in blocks.items() if data}
        for key in ring_of(z, x, y, JUDGE_RING[z]):
            got = self._ring_pieces(key, level)
            if got is not None:
                pieces[key] = got
        return judge_contours(pieces, JUDGE_TOL * LEVELS[level][1])

    def _ring_pieces(self, key: tuple[int, int], level: int) -> list | None:
        """contour_pieces of a block round a tile: kept a while (JUDGE_KEEP blocks), read again
        when its files change; None when it isn't on disk."""
        paths = [self._path(*key, part) for part in self._contour_parts()]
        stamp = []
        for path in paths:
            try:
                stamp.append(path.stat().st_mtime)
            except FileNotFoundError:
                stamp.append(0.0)
        if not any(stamp):
            return None
        mkey = (*key, level)
        with self._judge_lock:
            got = self._judge_kept.get(mkey)
            if got is not None and got[0] == stamp:
                self._judge_kept.move_to_end(mkey)
                return got[1]
        held = self._memory.get(mkey)
        layer = held[0].get("contour") if held is not None else \
            block_contours([p for p, t in zip(paths, stamp) if t], level)
        pieces = contour_pieces(layer)
        with self._judge_lock:
            self._judge_kept[mkey] = (stamp, pieces)
            while len(self._judge_kept) > JUDGE_KEEP:
                self._judge_kept.popitem(last=False)
        return pieces

    def _disk_use(self) -> tuple[int, float]:
        """(blocks on disk, MB): the last count, made again at most once every DISK_COUNT_S
        (20 s while blocks are kept fresh). With all of Finland that is tens of thousands of
        files, seconds on the NAS, so it is counted in a thread, never on the main loop
        (Settings and the state the panel asks for every 30 s show it)."""
        now = time.monotonic()
        kept = getattr(self, "_disk_count", None)
        busy = bool(self.keep_status and self.keep_status.get("running"))
        if kept and now - kept[0] < (20 if busy else DISK_COUNT_S):
            return kept[1]
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # not served (tests, tools): counted now
            self._disk_count = (now, self._count_disk())
            return self._disk_count[1]
        if not getattr(self, "_disk_counting", False):
            self._disk_counting = True

            def counted(fut: asyncio.Future) -> None:
                self._disk_counting = False
                if not fut.cancelled() and fut.exception() is None:
                    self._disk_count = (time.monotonic(), fut.result())
            loop.run_in_executor(None, self._count_disk).add_done_callback(counted)
        return kept[1] if kept else (0, 0.0)

    def _count_disk(self) -> tuple[int, float]:
        root = self.dir / "blocks"
        n, size, names = 0, 0, set()
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if entry.name.endswith((SUFFIX, OLD_SUFFIX)):
                        names.add(entry.name.split(".")[0])
                    try:
                        if entry.is_file():
                            size += entry.stat().st_size
                    except OSError:
                        pass
            n = len(names)
        except OSError:
            pass
        return n, round(size / 1e6, 1)

    def status(self) -> dict[str, Any]:
        blocks, mb = self._disk_use()
        return {"blocks": blocks,
                "mb": mb,
                "errors": {**self.errors, **self.foreign.errors}, "attribution": ATTRIBUTION, "min_zoom": MIN_Z, "block_zoom": BLOCK_MIN_Z,
                "keep": self.keep_status, "mml_key": bool(self.mml_key), "foreign": self.foreign.enabled,
                "memory_mb": round(self._memory_bytes / 1e6, 1),
                "layers": self.layer_report(), "rev": self._rev(), "services": self.service_report()}

    def service_report(self) -> list[dict[str, Any]]:
        """Each chart data provider asked so far: when it last answered, and since when it has
        been failing (None while it answers), for Settings' list of data sources."""
        out: dict[str, dict[str, Any]] = {}
        for service in {*self._ok_at, *self._fail_since}:
            name = SERVICE_NAMES.get(urlsplit(service).hostname or "", urlsplit(service).hostname or service)
            row = out.setdefault(name, {"name": name, "ok": None, "failing": None})
            if service in self._ok_at:
                row["ok"] = max(row["ok"] or 0, self._ok_at[service])
            if service in self._fail_since:
                row["failing"] = min(row["failing"] or math.inf, self._fail_since[service])
        return sorted(out.values(), key=lambda r: r["name"])

    def memory_bytes(self) -> dict[str, int]:
        """What the chart holds in RAM: block layers, heritage sites, foreign depth grids."""
        heritage = sum(L.nbytes() for L in self._regions.values()) + \
            sum(hit[1].nbytes() for hit in self._coast.values())
        return {"blocks": self._memory_bytes, "heritage": heritage, "grids": self.foreign.grid_bytes()}

    def _base(self) -> str:
        """The base map's kind (see add_base): Finland's sea only, where the foreign side draws."""
        return BASE_FINNISH if self.foreign.enabled else BASE_ALL

    def _rev(self) -> str:
        """Changes whenever tiles would: a new tile format, or parts added or dropped."""
        return f"{TILE_REV}{''.join(p[:1] for p in self._parts())}"

    # --- which layers the services have ---

    def layer_report(self) -> dict[str, list[str]]:
        """Type names found and missing at the services whose capabilities have been read."""
        found, missing = set(), set()
        for key in SOURCES:
            for _, name in source_names(key):
                service = service_of(name)
                if service == MML_API and not self.mml_key:
                    continue
                got = self._resolve(name)
                if got is None:
                    missing.add(name)
                elif service in self._caps:
                    found.add(name if got == name else f"{name} ({got})")
        return {"found": sorted(found), "missing": sorted(missing)}

    def _resolve(self, name: str) -> str | None:
        """The name to ask a service for, or None when it's known not to have it. Names are
        tried as they are while a service's capabilities can't be read."""
        if name in self._absent:
            return None
        service = service_of(name)
        have = self._caps.get(service)
        if have is None:
            return name
        return _mml_match(name, have) if service == MML_API else _wfs_match(name, have)

    def _targets(self, key: str) -> tuple[list[tuple[str | None, str, str]], list[str]]:
        """A layer's (tag, type name, name to ask for) the services have, and the type names they don't."""
        targets, absent = [], []
        for tag, name in source_names(key):
            # Depths are always asked for: without them there's no chart, and a block made
            # without them because of a misread list would stay blank for a month.
            got = self._resolve(name) or (name if key == "depth" and name not in self._absent else None)
            if got is None:
                absent.append(name)
            else:
                targets.append((tag, name, got))
        # OpenStreetMap only for what no official service has.
        official = {tag for tag, name, _ in targets if service_of(name) != OSM_OVERPASS}
        return [t for t in targets if service_of(t[1]) != OSM_OVERPASS or t[0] not in official], absent

    def _caps_path(self) -> Path:
        return self.dir / "layers.json"

    def _load_caps(self) -> None:
        if self._caps_loaded:
            return
        self._caps_loaded = True
        try:
            saved = json.loads(self._caps_path().read_text())["services"]
        except (OSError, ValueError, KeyError, TypeError):
            return
        for service, entry in saved.items():
            if service not in self._caps and isinstance(entry, dict):
                self._set_caps(service, set(entry.get("names") or ()), entry.get("t", 0), save=False)

    def _set_caps(self, service: str, names: set[str], at: float | None = None, save: bool = True) -> None:
        wanted = sorted({name for key in SOURCES for _, name in source_names(key) if service_of(name) == service})
        match = _mml_match if service == MML_API else _wfs_match
        if not any(match(n, names) for n in wanted):
            # A list that has none of what the chart has always fetched is more likely misread
            # than right: rather try every layer than draw none.
            self._log_once(f"caps {service}", "Chart layers at %s: none of ours among %s listed; trying them all",
                           urlsplit(service).netloc, len(names))
            self._failed[("caps", service)] = time.time()
            return
        self._caps[service] = names
        self._caps_at[service] = time.time() if at is None else at
        self._absent = {n for n in self._absent if service_of(n) != service}
        if save:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = self._caps_path().with_suffix(".tmp")
                tmp.write_text(json.dumps({"services": {s: {"t": self._caps_at[s], "names": sorted(n)}
                                                        for s, n in self._caps.items()}}))
                os.replace(tmp, self._caps_path())
            except OSError as err:
                _LOGGER.warning("Could not store the chart layer list: %s", err)
        found =[n for n in wanted if self._resolve(n)]
        missing = [n for n in wanted if not self._resolve(n)]
        self._log_once(f"caps {service}", "Chart layers at %s: found %s; missing %s", urlsplit(service).netloc,
                       ", ".join(found) or "none", ", ".join(missing) or "none")
        if service == MML_API and missing:
            # The guessed collection ids that didn't match, beside the real ones, to put right.
            self._log_once("mml ids", "Land Survey collections: %s", ", ".join(sorted(names)))

    async def _discover(self, service: str) -> None:
        """Read which layers a service has (WFS capabilities, or the Land Survey's collection
        list) once a day, kept on disk so a restart needn't ask again."""
        if service == OSM_OVERPASS:
            return  # no list to read: the queries are ours
        if self.fetch_layer is not None:
            catalog = getattr(self.fetch_layer, "catalog", None)
            if catalog is not None and service not in self._caps:
                names = catalog(service)
                if names is not None:
                    self._set_caps(service, set(names), save=False)
            return
        self._load_caps()
        if self.session is None or time.time() - self._caps_at.get(service, 0) < CAPS_MAX_AGE:
            return
        if (service == MML_API and not self.mml_key) or \
                time.time() - self._failed.get(("caps", service), 0) < FAILED_RETRY:
            return
        key = ("caps", service)
        task = self._fetching.get(key)
        if task is None:
            task = asyncio.create_task(self._read_caps(service))
            self._fetching[key] = task
            task.add_done_callback(lambda _t, key=key: self._fetching.pop(key, None))
        await asyncio.shield(task)

    async def _read_caps(self, service: str) -> None:
        try:
            if service == MML_API:
                page = await self._get_json(f"{MML_API}/collections", {"f": "json", "api-key": self.mml_key},
                                            "collections")
                names = {c["id"] for c in page.get("collections") or [] if isinstance(c, dict) and c.get("id")}
            else:
                body = await self._get_bytes(service, {"service": "WFS", "version": "2.0.0",
                                                       "request": "GetCapabilities"}, "capabilities")
                names = await in_thread(wfs_type_names, body.decode("utf-8", "replace"))
            if not names:
                raise ValueError("no layers listed")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            self._failed[("caps", service)] = time.time()
            self._log_once(f"caps {service}", "Could not read which chart layers %s has (%s); trying them all",
                           urlsplit(service).netloc, str(err) or type(err).__name__)
            return
        self._set_caps(service, names)

    def _fresh(self, key: tuple[int, int], parts: Iterable[str] | None = None) -> bool:
        for part in self._parts() if parts is None else parts:
            age = _age(self._path(*key, part))
            if age is None or age >= MAX_AGE or self._path(*key, part, OLD_SUFFIX).exists():
                return False
        return True

    def _settled(self, key: tuple[int, int], parts: Iterable[str] | None = None) -> bool:
        """Fresh, or whatever isn't failed recently and will be tried again later: what the
        download progress counts, so one service being down doesn't hold it at nought."""
        now = time.time()
        for part in self._parts() if parts is None else parts:
            age = _age(self._path(*key, part))
            if (age is None or age >= MAX_AGE) and now - self._failed.get((*key, part), 0) >= FAILED_RETRY:
                return False
        return True

    async def keep(self, blocks: list[tuple[int, int]] | None = None) -> None:
        """Download every block of Finnish waters (keep_blocks) to disk, one at a time, and
        keep them fresh: first the parts the zoomed-out chart is drawn from, everywhere (so
        the whole country's overview fills in within hours), then the rest.

        Runs until cancelled. Panel requests still go first: they queue for the same
        one-download-at-a-time lock, and this only asks for its next block after the
        previous one is done. Nothing is read into memory here. Zoomed-out tiles are made
        again as blocks come in (see precut), so zooming out stays quick.
        """
        blocks = keep_blocks() if blocks is None else blocks
        try:
            while True:
                for stage in ("overview", "detail"):
                    await self._keep_stage(blocks, stage)
                self.keep_status["running"] = False
                await self.precut(blocks)
                await asyncio.sleep(KEEP_RECHECK)
        finally:
            self.keep_status = None

    async def _keep_stage(self, blocks: list[tuple[int, int]], stage: str) -> None:
        def parts() -> list[str]:
            return [p for p in self._parts() if p in OVERVIEW_PARTS] if stage == "overview" else self._parts()

        settled = set(await in_thread(lambda: [k for k in blocks if self._settled(k, parts())]))
        failed: set[tuple[int, int]] = set()
        self.keep_status = {"total": len(blocks), "done": len(settled), "running": len(settled) < len(blocks),
                            "stage": stage, "failed": 0,
                            "last_ok": self.keep_status and self.keep_status.get("last_ok")}
        failures = 0
        since_precut = 0
        for key in blocks:
            if stage == "detail":
                await self._ensure_heritage(*key)
            if self._fresh(key, parts()):
                if await self._gap_filled(self._path(*key)):
                    await self._ensure_part(*key, "")  # fetched again without them
                    await asyncio.sleep(KEEP_PAUSE)
                continue
            await self._panel_quiet()
            self._wanted[key] = math.inf  # never skipped as "the map moved on"
            ok = True
            for part in parts():
                ok = await self._ensure_part(*key, part) and ok
            ok = ok and self._fresh(key, parts())
            settled.add(key) if self._settled(key, parts()) else settled.discard(key)
            failed.discard(key) if ok else failed.add(key)
            self.keep_status["done"] = len(settled)
            self.keep_status["failed"] = len(failed & settled)
            if ok:
                self.keep_status["last_ok"] = time.time()
            failures = 0 if ok else failures + 1
            since_precut += 1
            if stage == "overview" and since_precut >= PRECUT_EVERY:
                since_precut = 0
                await self.precut(blocks)
            # Several failures in a row back off, so a service that's down isn't hammered;
            # one failed area just moves on to the next.
            await asyncio.sleep(KEEP_PAUSE if failures < 3 else min(600, 60 * (failures - 2)))
        if since_precut:
            await self.precut(blocks)

    async def precut(self, blocks: list[tuple[int, int]]) -> None:
        """Make the zoomed-out tiles over these blocks again where blocks in them changed,
        closest first (the farther-out ones are made from those), so zooming out finds
        them made. Only tiles whose blocks changed are cut; the rest are a few file checks."""
        for z in range(BLOCK_MIN_Z - 1, MIN_Z - 1, -1):
            s = BLOCK_Z - z
            for x, y in sorted({(bx >> s, by >> s) for bx, by in blocks}):
                await self._panel_quiet()
                if z >= OVERVIEW_MIN_Z:
                    await self._overview_body(z, x, y, None)
                else:
                    await self._merge_children(z, x, y)  # only made again if a child was
                await asyncio.sleep(0)

    async def tile(self, z: int, x: int, y: int,
                   wait: float | None = None) -> tuple[dict[str, Any], bool] | None:
        """The tile, and whether every block it needs was available.

        With ``wait``, gives up after that many seconds and returns None while the
        blocks keep downloading in the background: a browser only opens a few
        connections to Home Assistant, and a tile request held open for half a
        minute would stall the rest of the panel (and Home Assistant's own UI).
        """
        result = await self._cut(z, x, y, wait)
        return None if result is None else result[:2]

    async def _cut(self, z: int, x: int, y: int,
                   wait: float | None) -> tuple[dict[str, Any], bool, float] | None:
        """``tile``, and when the blocks it was cut from were last read."""
        self._touch()
        if z < BLOCK_MIN_Z:
            result = await self._overview_tile(z, x, y, wait)
            return None if result is None else (*result, time.time())
        keys = blocks_for(z, x, y)
        level = level_for(z)
        now = time.monotonic()
        if len(self._wanted) > 1024:
            self._wanted = {k: t for k, t in self._wanted.items() if now - t < FORGET_AFTER}
        for key in keys:
            self._wanted[key] = now
        tasks = [self._block_task(key, level) for key in keys]
        regions = {self._region(*key) for key in keys} if z >= LAYER_MIN_Z["heritage"] else set()
        heritage = [self._ensure_heritage_task(*r) for r in regions]
        pending = [t for t in tasks + heritage if not t.done()]
        if pending:
            done, still = await asyncio.wait([asyncio.shield(t) for t in pending], timeout=wait)
            if still:
                return None
        loaded = [t.result() for t in tasks]
        regions_ok = all(t.result() for t in heritage)
        blocks = {}
        for key, data in zip(keys, loaded):
            if data is not None and z >= LAYER_MIN_Z["heritage"]:
                data = {**data, "heritage": await self._coastal_sites(key, data)}
            blocks[key] = data
        read_at = time.time()  # each part written since was dropped from RAM (see _written)
        async with self._cutting:  # one tile cut at a time keeps the web server responsive
            whole = await in_thread(self._judge, z, x, y, blocks, level) if z in JUDGE_RING else None
            tile = await in_thread(make_tile, z, x, y, blocks, self._base(), whole)
        return tile, regions_ok and all(b is not None and b["_complete"] for b in loaded), read_at

    async def tile_gz(self, z: int, x: int, y: int,
                      wait: float | None = None) -> tuple[bytes, bool] | None:
        """The tile as gzipped JSON, and whether it's complete: from the disk cache when the
        blocks it's cut from haven't changed since, else cut (see ``tile``)."""
        self._touch()
        if z < BLOCK_MIN_Z:
            # Made from blocks on disk (or kept made): worth waiting for, see DISK_WAIT.
            return await self._overview_body(z, x, y, None if wait is None else max(wait, DISK_WAIT))
        path = self._tile_path(z, x, y)
        sources = self._tile_sources(z, x, y)
        body = await in_io(_fresh_tile, path, sources)
        if body is not None:
            self.tiles_from_disk += 1
            return body, True
        if wait is not None and await in_io(self._on_disk, blocks_for(z, x, y)):
            wait = max(wait, DISK_WAIT)
        result = await self._cut(z, x, y, wait)
        if result is None:
            return None
        tile, complete, read_at = result
        body = await in_thread(_gzip_json, tile)
        if complete:
            try:
                await in_thread(_write_tile, path, body, read_at)
            except OSError as err:
                self._log_once("tile cache", "Could not keep a chart tile on disk: %s", err)
        return body, complete

    async def water_gz(self, z: int, x: int, y: int,
                       wait: float | None = None) -> tuple[bytes, bool] | None:
        """The tile's water alone (see water_of), gzipped, and whether it's complete; the
        last few kept, as each is read out of the whole tile."""
        result = await self.tile_gz(z, x, y, wait)
        if result is None:
            return None
        body, complete = result
        key = (z, x, y, len(body), zlib.crc32(body))
        water = self._water.get(key)
        if water is None:
            water = await in_thread(water_body, body, z, x, y)
            self._water[key] = water
            while len(self._water) > WATER_KEEP:
                self._water.popitem(last=False)
        else:
            self._water.move_to_end(key)
        return water, complete

    def _on_disk(self, keys: Iterable[tuple[int, int]]) -> bool:
        """Whether these blocks' depths are all on disk: a tile from them only needs reading
        and cutting, no download."""
        return all(self._path(*key).exists() for key in keys)

    async def _panel_quiet(self) -> None:
        """Background work (keeping blocks fresh, making zoomed-out tiles) waits while the
        panel is asking for tiles, so the chart threads are free for those; it goes on after
        a pause in them, or after PANEL_YIELD_MAX at most."""
        start = time.monotonic()
        while time.monotonic() - self._last_tile < PANEL_QUIET and time.monotonic() - start < PANEL_YIELD_MAX:
            await asyncio.sleep(0.25)

    def _tile_path(self, z: int, x: int, y: int) -> Path:
        return self.dir / "tiles" / self._rev() / str(z) / f"{x}_{y}.json.gz"

    def _tile_sources(self, z: int, x: int, y: int) -> list[Path]:
        """The files a tile is cut from: its blocks' parts, and their heritage regions; zoomed
        out also the contours of the blocks round it (judge_contours), so the tile is cut
        again when one of those comes or changes."""
        level = level_for(z)
        keys = blocks_for(z, x, y)
        paths = [self._path(*key, part) for key in keys for part in self._parts(level)]
        if z >= LAYER_MIN_Z["heritage"]:
            paths += [self._heritage_path(*r) for r in {self._region(*key) for key in keys}]
        if z in JUDGE_RING:
            parts = self._contour_parts()
            paths += [self._path(*key, part) for key in ring_of(z, x, y, JUDGE_RING[z]) for part in parts]
        return paths

    async def sample(self, lon: float, lat: float, zooms: Iterable[int] = DEBUG_ZOOMS) -> dict[str, Any]:
        """What the chart has at a spot, for working out what goes wrong there (the panel's
        "Save chart tile on long press"): the tiles over it at several zooms as the panel
        gets them, and the depth areas of the block under it at each stored level."""
        mx, my = lonlat_to_mercator(lon, lat)
        out: dict[str, Any] = {"lon": lon, "lat": lat, "rev": self._rev(), "made": time.time(), "tiles": {}}
        for z in zooms:
            n = 2 ** z
            x = min(n - 1, max(0, int((mx + HALF) / (2 * HALF) * n)))
            y = min(n - 1, max(0, int((HALF - my) / (2 * HALF) * n)))
            result = await self.tile(z, x, y, wait=DEBUG_WAIT)
            out["tiles"][f"{z}/{x}/{y}"] = {"pending": True} if result is None else \
                {"complete": result[1], "tile": result[0]}
        n = 2 ** BLOCK_Z
        bx, by = int((mx + HALF) / (2 * HALF) * n), int((HALF - my) / (2 * HALF) * n)
        path = self._path(bx, by)

        def read() -> dict[str, Any]:
            block: dict[str, Any] = {"block": [bx, by], "near_sea_border": near_sea_border(bx, by)}
            try:
                block["meta"] = read_meta(path)
                block["age_h"] = round((time.time() - path.stat().st_mtime) / 3600, 1)
                levels = {"overview": read_overview(path)}
                for i in range(len(LEVELS)):
                    levels[str(i)] = read_block(path, i)[1]
            except (OSError, ValueError, EOFError) as err:
                block["error"] = str(err)
                return block
            block["levels"] = {name: {"layers": {k: _layer_stats(L) for k, L in layers.items()},
                                      # The detailed level is big; the stats say enough there.
                                      "depth": _layer_rows(layers.get("depth")) if name != str(len(LEVELS) - 1) else None}
                               for name, layers in levels.items()}
            return block

        async with self._reading:
            out["block"] = await in_thread(read)
        return out

    async def block(self, bx: int, by: int, level: int = len(LEVELS) - 1) -> dict | None:
        self._wanted[(bx, by)] = time.monotonic()
        return await asyncio.shield(self._block_task((bx, by), level))

    def _block_task(self, key: tuple[int, int], level: int) -> "asyncio.Future[dict | None]":
        mkey = (*key, level)
        if mkey in self._memory:
            self._memory.move_to_end(mkey)
            future = asyncio.get_running_loop().create_future()
            future.set_result(self._memory[mkey][0])
            return future
        task = self._pending.get(mkey)
        if task is None:
            task = asyncio.create_task(self._load(*key, level))
            self._pending[mkey] = task
            task.add_done_callback(lambda _t, mkey=mkey: self._pending.pop(mkey, None))
        return task

    def _stale(self, key: tuple[int, int]) -> bool:
        return time.monotonic() - self._wanted.get(key, time.monotonic()) > FORGET_AFTER

    async def _load(self, bx: int, by: int, level: int) -> dict | None:
        parts = self._parts(level)
        have = []
        settled = True
        try:
            if "" in parts and not self._path(bx, by).exists():
                # Without depths there's no chart to draw: only these are waited for.
                if not await self._ensure_part(bx, by, ""):
                    return None
            # The rest is drawn from the copy on disk while a newer one downloads, or left
            # out until its first download is done: a slow or busy service (as OpenStreetMap's
            # often is) never holds the chart up.
            running = {part for part in parts if (bx, by, part) in self._fetching}
            tasks = {part: self._ensure_task(bx, by, part) for part in parts}
            # Each is given a moment (enough to see it's fresh, or for a quick download), but
            # one already downloading for an earlier look isn't waited for again.
            # (asyncio.wait leaves them running when it times out; a shield round each would be
            # a future of its own that nobody looks at, logged as an error when it fails.)
            new = [t for part, t in tasks.items() if part not in running]
            if new:
                await asyncio.wait(new, timeout=PART_WAIT)
            for part, task in tasks.items():
                if not task.done():
                    settled = False
                    ok = self._path(bx, by, part).exists()
                elif task.cancelled() or task.exception() is not None:
                    if isinstance(task.exception(), _Skipped):
                        raise _Skipped
                    settled = ok = False
                else:
                    ok = task.result()
                    settled = settled and ok
                if ok:
                    have.append(part)
                elif part == "":
                    return None
        except _Skipped:
            return None
        gen = self._gen.get((bx, by), 0)
        async with self._reading:
            if self._stale((bx, by)):
                return None  # the map moved on while this block waited its turn
            layers = await in_thread(self._read_parts, bx, by, have, level)
        if layers is None:
            return None
        # A part written while this was read: drawn as read, but not kept or cached as complete.
        layers["_complete"] = settled and len(have) == len(parts) and self._gen.get((bx, by), 0) == gen
        if layers["_complete"]:
            self._remember((bx, by, level), layers)
        return layers

    def _read_parts(self, bx: int, by: int, parts: list[str], level: int) -> dict | None:
        layers: dict[str, Any] = {}
        for part in parts:
            path = self._path(bx, by, part)
            try:
                meta, got = read_block(path, level)
            except (OSError, ValueError, EOFError) as err:
                _LOGGER.warning("Chart block file %s unreadable, fetched again later: %s", path.name, err)
                try:
                    path.unlink()
                except OSError:
                    pass
                if part == "":
                    return None
                continue
            self._missing[path.name] = (path.stat().st_mtime, _fetch_again(meta, path.name),
                                        tuple(meta.get("absent") or ()))
            if part == FOREIGN_PART:
                from .foreign import merge_into
                merge_into(layers, got)  # foreign rows add to the Finnish ones
                continue
            if part == "" and level == 0 and meta.get("lit", 0) < LIT_LEVEL and "aid" in got:
                # Written before the zoom-10/11 level kept the lit marks: from the next level.
                try:
                    _, more = read_block(path, 1, ("aid",))
                except (OSError, ValueError, EOFError):
                    more = {}
                aid = more.get("aid")
                if aid is not None:
                    b = LayerBuilder("point")
                    for i in range(aid.n):
                        props = aid.props[aid.pi[i]]
                        if _point_shown("aid", props, LEVELS[0][0]):
                            b.point(props, aid.co[2 * i], aid.co[2 * i + 1])
                    got["aid"] = b.layer
            layers.update(got)
            if part == "mml" and level < len(LEVELS) - 1:
                # Zoomed-out levels leave small rock clusters out: their middles, from the
                # full level, so that each still gets a sign (see merge_rocks).
                try:
                    _, full = read_block(path, len(LEVELS) - 1)
                except (OSError, ValueError, EOFError):
                    full = {}
                area = full.get("rockarea")
                b = LayerBuilder("point")
                for i in range(area.n if area is not None else 0):
                    r0 = area.rings(i)[0]
                    v0, v1 = area.vo[r0], area.vo[r0 + 1]
                    if v1 > v0:
                        b.point(area.props[area.pi[i]], sum(area.co[2 * v] for v in range(v0, v1)) / (v1 - v0),
                                sum(area.co[2 * v + 1] for v in range(v0, v1)) / (v1 - v0))
                layers["rockctr"] = b.layer
        depth = layers.get("depth")
        if depth is not None and not (depth.n and near_sea_border(bx, by)):
            layers["_sea"] = self._sea_gaps(bx, by, level, layers)
        return layers

    def _sea_gaps(self, bx: int, by: int, level: int, layers: dict) -> list:
        """The block's sea_gaps, worked out once from its zoomed-out level (quicker, and the
        same at every zoom) and kept until the block changes."""
        key = (bx, by)
        sea = self._sea.get(key)
        if sea is not None:
            return sea
        gen = self._gen.get(key, 0)
        if level:
            low: dict[str, Any] = {}
            for part in ("", "tss"):
                try:
                    low.update(read_block(self._path(bx, by, part), 0)[1])
                except (OSError, ValueError, EOFError):
                    pass
            layers = {**layers, **low}
        depth = layers.get("depth")
        found = depth is not None and depth.n > 0
        sea = sea_gaps(bx, by, depth if found else None, layers.get("tss"), GAP_CELLS if found else GAP_CELLS_OVERVIEW)
        if self._gen.get(key, 0) == gen:  # not if a part was written meanwhile
            if len(self._sea) >= 4096:
                self._sea.clear()
            self._sea[key] = sea
        return sea

    def _written(self, bx: int, by: int) -> None:
        """A part of a block was written: the copies of it in RAM are out of date."""
        self._gen[(bx, by)] = self._gen.get((bx, by), 0) + 1
        for key in [k for k in self._memory if k[:2] == (bx, by)]:
            self._memory_bytes -= self._memory.pop(key)[1]
        self._coast.pop((bx, by), None)
        self._sea.pop((bx, by), None)

    def _remember(self, key: tuple[int, int, int], layers: dict) -> None:
        size = sum(L.nbytes() for k, L in layers.items() if k[0] != "_")
        old = self._memory.pop(key, None)
        if old:
            self._memory_bytes -= old[1]
        self._memory[key] = (layers, size)
        self._memory_bytes += size
        while len(self._memory) > 1 and (self._memory_bytes > MEMORY_BYTES or len(self._memory) > MEMORY_BLOCKS):
            _, (_, dropped) = self._memory.popitem(last=False)
            self._memory_bytes -= dropped

    # --- parts on disk ---

    async def _ensure_part(self, bx: int, by: int, part: str) -> bool:
        """Make sure a block part is on disk (fetching or converting it if need be). True if
        a copy is there, even an old one after a failed download."""
        return await asyncio.shield(self._ensure_task(bx, by, part))

    def _ensure_task(self, bx: int, by: int, part: str) -> "asyncio.Future[bool]":
        key = (bx, by, part)
        task = self._fetching.get(key)
        if task is None:
            task = asyncio.create_task(self._ensure(bx, by, part))
            self._fetching[key] = task

            def finished(t: "asyncio.Task[bool]", key: tuple = key) -> None:
                self._fetching.pop(key, None)
                if not t.cancelled():
                    t.exception()  # left running in the background: nobody else may look
            task.add_done_callback(finished)
        return task

    async def _ensure(self, bx: int, by: int, part: str) -> bool:
        path = self._path(bx, by, part)
        old = self._path(bx, by, part, OLD_SUFFIX)
        if old.exists():
            await self._convert(old, path)
        age = _age(path)
        if age is not None and age < MAX_AGE and not (age > FAILED_RETRY and await self._has_missing(path)):
            return True
        if time.time() - self._failed.get((bx, by, part), 0) < FAILED_RETRY:
            return age is not None  # an old copy beats none
        if await self._fetch_part(bx, by, part):
            return True
        self._failed[(bx, by, part)] = time.time()
        return age is not None

    async def _gap_filled(self, path: Path) -> bool:
        """Whether a part file has the contours 0.16.5 drew along depth-area edges ("fill" in
        its meta). They made lines the paper chart doesn't have (along fairway areas), and
        which lines were Traficom's isn't kept, so such files are fetched again."""
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return False
        if self._filled.get(path.name) == mtime:
            return False
        try:
            meta = await in_thread(read_meta, path)
        except (OSError, ValueError, EOFError):
            return False  # unreadable: _read_parts deals with it
        if not meta.get("fill"):
            self._filled[path.name] = mtime
            return False
        return True

    async def _has_missing(self, path: Path) -> bool:
        """Whether some layer of a part failed when it was fetched, the part's PART_REV is
        newer, or a service has since listed one it didn't have then (the part is then
        fetched again sooner)."""
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return False
        known = self._missing.get(path.name)
        if known is None or known[0] != mtime:
            try:
                meta = await in_thread(read_meta, path)
            except (OSError, ValueError, EOFError):
                return True
            known = self._missing[path.name] = (mtime, _fetch_again(meta, path.name), tuple(meta.get("absent") or ()))
        return known[1] or any(service_of(n) in self._caps and self._resolve(n) for n in known[2])

    async def _convert(self, old: Path, path: Path) -> None:
        """Rewrite a block file from the earlier JSON format, keeping its age."""
        try:
            async with self._reading:
                mtime = old.stat().st_mtime

                def convert() -> None:
                    meta, levels = convert_old(old)
                    write_block(path, meta, levels, make_overview(levels[-1]))

                await in_thread(convert)
                os.utime(path, (mtime, mtime))
                self._written(*map(int, path.name.split(".")[0].split("_")))
        except FileNotFoundError:
            return
        except (OSError, ValueError, EOFError) as err:
            _LOGGER.warning("Could not convert chart block %s, fetching it again: %s", old.name, err)
        try:
            old.unlink()
        except OSError:
            pass

    async def _fetch_part(self, bx: int, by: int, part: str) -> bool:
        if part == FOREIGN_PART:
            return await self.foreign.fetch_part(bx, by)
        bounds = block_bounds(bx, by)
        size = bounds[2] - bounds[0]
        keys = PARTS[part]
        builders = {key: LayerBuilder(SOURCES[key][2]) for key in keys}
        missing: list[str] = []
        absent: list[str] = []
        near = near_finland(bounds)  # nothing to fetch out there
        fetched = [key for key in keys if key not in DERIVED] if near else []
        for service in {service_of(name) for key in fetched for _, name in source_names(key)}:
            await self._discover(service)
        started = time.monotonic()
        for i, key in enumerate(fetched):
            # Only the services actually asked (OpenStreetMap's stand-ins aren't asked where
            # an official one has the layer), so a failure is put down to the right one.
            services = {service_of(name) for _, name, _ in self._targets(key)[0]} \
                or {service_of(name) for _, name in source_names(key)}
            # The download slot is held a layer at a time, so a block someone is looking at
            # never waits for the whole of a big part being kept on disk. OpenStreetMap has
            # its own (see foreign.py), and a wait for its busy server doesn't hold this one.
            async with (contextlib.nullcontext() if services == {OSM_OVERPASS} else self._limit):
                if i == 0 and self._stale((bx, by)):
                    raise _Skipped  # the map moved on while this block waited its turn
                # Points reach further past the block than lines and areas need to.
                margin = POINT_MARGINS.get(key, BLOCK_POINT_MARGIN) if SOURCES[key][2] == "point" \
                    else UNITS * TILE_BUFFER / EXTENT
                pad = margin / UNITS * size
                bbox = (bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad)
                derived = DERIVED_BY.get(key)
                down = [s for s in services if time.time() < self._down.get(s, 0)]
                if down and key != "depth":
                    # A service that just timed out isn't asked again for every layer of every
                    # block: those layers count as missing and are fetched again later.
                    missing.append(key)
                    continue
                try:
                    absent += await self._fetch_into(builders[key], key, bx, by, bbox, builders.get(derived))
                    self.errors.pop(key, None)
                    for service in services:
                        self._down_streak.pop(service, None)
                        self._ok_at[service] = time.time()
                        self._fail_since.pop(service, None)
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as err:
                    busy = isinstance(err, _HTTPError) and err.status in (429, 502, 503, 504) \
                        and services == {OSM_OVERPASS}  # still full after its own retry: left alone a while
                    if busy or isinstance(err, (asyncio.TimeoutError, aiohttp.ClientConnectionError)):
                        for service in services:
                            self._service_down(service)
                    for service in services:
                        self._fail_since.setdefault(service, time.time())
                    msg = self._scrub(str(err) or type(err).__name__)
                    if self.errors.get(key) != msg:
                        _LOGGER.warning("Chart data %s for block %s,%s failed: %s", key, bx, by, msg)
                    self.errors[key] = msg
                    if key == "depth":
                        return False  # without depths there's no chart to draw
                    builders[key] = LayerBuilder(SOURCES[key][2])
                    if derived:
                        builders[derived] = LayerBuilder(SOURCES[derived][2])
                    missing.append(key)
        if part and fetched and len(missing) == len(fetched):
            return False  # nothing of this part came through; tried again later
        built = finish_part({key: b.layer for key, b in builders.items()})
        del builders
        if "sign" in built:
            sign = built["sign"]
            self._log_once("sign codes", "Water traffic sign types seen: %s", ", ".join(sorted(
                {f"{p[0]}/{p[1]}={_sign(p)[0]}" for p in sign.props})[:40]) or "none")
        path = self._path(bx, by, part)

        def write() -> None:
            meta = {"v": 2, "missing": missing, "absent": absent, "rev": part_rev(part, (bx, by)), "lit": LIT_LEVEL}
            write_block(path, meta, make_levels(built), make_overview(built))

        await in_thread(write)
        self._written(bx, by)
        self._missing[path.name] = (path.stat().st_mtime, bool(missing), tuple(absent))
        self.blocks_fetched += 1
        _LOGGER.info("Chart block %s,%s%s: %s in %.1f s", bx, by, f" ({part})" if part else "",
                     ", ".join(f"{L.n} {k}" for k, L in built.items()), time.monotonic() - started)
        return True

    async def _fetch_into(self, builder: LayerBuilder, key: str, bx: int, by: int,
                          bbox: tuple[float, float, float, float], extra: LayerBuilder | None = None) -> list[str]:
        """Fetch one layer for a block from each of its sources, building each page into the
        layer as it comes so only one page of raw data is ever in memory. Returns the type
        names the services turned out not to have."""
        targets, absent = self._targets(key)
        if len({tag for tag, _, _ in targets}) < len(targets):
            builder.seen = set()  # two names for one thing: the same feature may come under both

        for tag, name, ask in targets:
            def add(features: Iterable[dict], tag: str | None = tag, lonlat: bool = False) -> None:
                it = iter(features)
                first = next(it, None)
                if first is None:
                    return
                if key not in self._logged_props:
                    # Logged once, to show which fields a service actually returns.
                    self._logged_props.add(key)
                    _LOGGER.info("Chart data %s fields: %s", key, ", ".join(sorted(first.get("properties") or {})))
                build_into(builder, bx, by, key, chain((first,), it), tag, extra, lonlat)

            try:
                if self.fetch_layer is not None:
                    features = await self.fetch_layer(key if tag is None else f"{key}.{tag}", bbox)
                    await in_thread(add, features)
                elif service_of(name) == OSM_OVERPASS:
                    await in_thread(add, await self._fetch_osm(name, bbox, (bx, by)), tag, True)
                elif service_of(name) == MML_API:
                    await self._fetch_mml(key, bbox, lambda feats, add=add: add(feats, lonlat=True), ask)
                else:
                    await self._fetch_wfs(key, bbox, add, ask)
            except _HTTPError as err:
                if not _unknown_type(err) or key == "depth":
                    raise
                # The service hasn't got it (its capabilities couldn't be read, or are out
                # of date): an empty layer, not a failure.
                self._absent.add(name)
                absent.append(name)
                self._log_once(f"absent {name}", "Chart layer %s is not there: %s", name, str(err)[:120])
        return absent

    def _service_down(self, service: str) -> None:
        """Leave a service that timed out alone for a while: a quarter of an hour, doubling
        while it keeps timing out (the NAS couldn't reach the Land Survey for days on end)."""
        streak = self._down_streak.get(service, 0) + 1
        self._down_streak[service] = streak
        pause = min(SERVICE_DOWN_FOR * 2 ** (streak - 1), SERVICE_DOWN_MAX)
        self._down[service] = time.time() + pause
        if streak > 1:
            self._log_once(f"down {service} {min(streak, 6)}", "Chart service %s still can't be reached; "
                           "asked again in %.1f h", urlsplit(service).hostname, pause / 3600)

    async def _get_bytes(self, url: str, params: dict[str, str] | None, what: str) -> bytearray:
        for wait in GET_RETRIES:
            try:
                return await self._get_once(url, params, what)
            except asyncio.TimeoutError:
                raise  # no answer at all (not even a connection): asking again at once won't help
            except _HTTPError as err:
                if err.status not in BUSY_STATUS:
                    raise
                # Busy, or shedding load (Väylä's nginx answered a burst with 403s): once more, later.
                _LOGGER.debug("Chart %s request answered %s, again in %s s", what, err.status, wait)
                await asyncio.sleep(wait)
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError) as err:
                # A dropped connection (often a pooled one the server had already closed, or a
                # busy server shedding load) is worth asking again after a pause.
                _LOGGER.debug("Chart %s request dropped (%s), again in %s s", what, err, wait)
                await asyncio.sleep(wait)
        return await self._get_once(url, params, what)

    async def _get_once(self, url: str, params: dict[str, str] | None, what: str) -> bytearray:
        async with self.session.get(url, params=params, headers={"User-Agent": USER_AGENT},
                                    timeout=aiohttp.ClientTimeout(total=120, sock_connect=20, sock_read=60)) as resp:
            body = bytearray()  # grown in place: never the chunks and their join at once
            async for chunk in resp.content.iter_chunked(65536):
                if len(body) + len(chunk) > MAX_RESPONSE:
                    raise _TooBig(f"more than {MAX_RESPONSE // 1048576} MB of {what} data for one area")
                body += chunk
            if resp.status != 200:
                raise _HTTPError(resp.status, self._scrub(body[:2000].decode("utf-8", "replace").strip()))
        return body

    async def _get_lean(self, url: str, params: dict[str, str], what: str) -> dict:
        x0, y0, x1, y1 = (float(v) for v in params["bbox"].split(",")[:4])
        lean = LeanGeoJSON((x0, y0, x1, y1))
        size = 0
        async with self.session.get(url, params=params, headers={"User-Agent": USER_AGENT},
                                    timeout=aiohttp.ClientTimeout(total=600, sock_connect=20, sock_read=60)) as resp:
            if resp.status != 200:
                text = (await resp.content.read(2000)).decode("utf-8", "replace")
                raise _HTTPError(resp.status, self._scrub(text.strip()))
            async for chunk in resp.content.iter_chunked(1 << 18):
                size += len(chunk)
                if size > LEAN_MAX:
                    raise _TooBig(f"more than {LEAN_MAX // 1048576} MB of {what} data in one feature")
                await in_thread(lean.feed, chunk)
        page = await in_thread(lean.close)
        _LOGGER.info("Chart data %s: one feature of %.1f MB read in parts (%s rings or lines kept, %s outside "
                     "the area dropped)", what, size / 1048576, lean.kept, lean.dropped)
        return page

    async def _get_json(self, url: str, params: dict[str, str] | None, what: str) -> dict:
        body = await self._get_bytes(url, params, what)
        if not body[:256].lstrip().startswith(b"{"):
            # Some services answer an error with 200 and an XML exception report.
            raise _HTTPError(200, self._scrub(body[:2000].decode("utf-8", "replace").strip()))
        return await in_thread(json.loads, body)  # off the event loop

    async def _fetch_wfs(self, key: str, bbox: tuple[float, float, float, float],
                         sink: Callable[[list[dict]], None] | None = None, name: str | None = None) -> list[dict]:
        """A WFS layer in a bbox, a page at a time. Each page goes to ``sink`` (in a
        thread) and is then dropped; without a sink the features are returned."""
        type_name = name or source_names(key)[0][1]
        url, props = service_of(type_name), SOURCES[key][3]
        params = {
            "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": type_name,
            "srsName": "EPSG:3857", "outputFormat": "application/json",
            "bbox": ",".join(f"{v:.1f}" for v in bbox) + ",EPSG:3857",
        }
        if url == VAYLA_WFS:
            params["propertyName"] = ",".join((*(p for p in props if p[0] != "_"), "geom"))
        delivered = False

        def through(features: list[dict]) -> None:
            nonlocal delivered
            delivered = True
            sink(features)

        try:
            return await self._paged(url, params, key, through if sink else None)
        except _HTTPError as err:
            if err.status != 400 or "propertyName" not in params or delivered:
                raise
            del params["propertyName"]  # a field the layer doesn't have: ask for all of them
            return await self._paged(url, params, key, sink)

    async def _paged(self, url: str, params: dict[str, str], what: str,
                     sink: Callable[[list[dict]], None] | None) -> list[dict]:
        features: list[dict] = []
        start, count, got_total = 0, PAGE, 0
        while True:
            params["startIndex"] = str(start)
            params["count"] = str(count)
            try:
                page = await self._get_json(url, params, what)
            except _TooBig:
                if count > 1:
                    count //= 2  # dense area: the same page again, in halves
                    continue
                # One feature bigger than that by itself: read it keeping only what's in the bbox.
                page = await self._get_lean(url, params, what)
            got = page.get("features") or []
            got_total += len(got)
            if sink is None:
                features += got
            else:
                await in_thread(sink, got)
            total = page.get("numberMatched", page.get("totalFeatures"))
            del page
            if isinstance(total, int):
                if not got or got_total >= total:
                    return features
            elif len(got) < count:
                return features
            start += len(got)
            del got
            count = min(PAGE, count * 2)  # back up to full pages after a dense stretch

    async def _fetch_osm(self, name: str, bbox: tuple[float, float, float, float],
                         near: tuple[int, int]) -> list[dict]:
        """OpenStreetMap ways for an "osm:" name in a bbox (EPSG:3857), as lon/lat features."""
        (w, s), (e, n) = mercator_to_lonlat(bbox[0], bbox[1]), mercator_to_lonlat(bbox[2], bbox[3])
        b = f"({s:.5f},{w:.5f},{n:.5f},{e:.5f})"
        # Geometry cut to the box: a national park's outline can run on for a hundred km.
        query = f"[out:xml][timeout:60];({OSM_QUERIES[name].format(b=b)});out geom{b} qt;"
        feats: list[dict] = []

        def line(pts: list) -> None:
            if len(pts) >= 2:
                feats.append({"geometry": {"type": "LineString", "coordinates": [list(p) for p in pts]},
                              "properties": {}})

        def sink(el: dict) -> None:
            if el.get("type") == "way":
                line(el.get("geometry") or [])
            for m in el.get("members") or ():
                line(m.get("geometry") or [])

        await self.foreign._overpass(query, sink, name, near)
        return feats

    async def _fetch_mml(self, key: str, bbox: tuple[float, float, float, float],
                         sink: Callable[[Iterable[dict]], None], name: str | None = None) -> None:
        """An MML OGC API Features collection in a bbox, following its next-page links. A
        page over MAX_RESPONSE is asked for again with half the features."""
        collection = name or source_names(key)[0][1]
        lon0, lat0 = mercator_to_lonlat(bbox[0], bbox[1])
        lon1, lat1 = mercator_to_lonlat(bbox[2], bbox[3])
        limit = MML_PAGES.get(key, MML_PAGE)
        url: str = f"{MML_API}/collections/{collection}/items"
        params: dict[str, str] | None = {"bbox": f"{lon0:.6f},{lat0:.6f},{lon1:.6f},{lat1:.6f}",
                                         "limit": str(limit), "api-key": self.mml_key}
        for _ in range(5000):
            try:
                page = await self._get_json(url, params, key)
            except _TooBig:
                if limit <= 25:
                    raise
                limit //= 2
                url, params = _with_limit(url, params, limit)
                continue
            nxt = next((link.get("href") for link in page.get("links") or []
                        if link.get("rel") == "next" and link.get("href")), None)
            more = bool(page.get("features"))
            await in_thread(lambda p=page: sink(_mml_features(p)))
            del page
            if not nxt or not more:
                break
            url, params = nxt, None
            if "api-key=" not in url:
                url += ("&" if "?" in url else "?") + f"api-key={self.mml_key}"

    # --- overview tiles (zoom 9; further out made from their children) ---

    async def _overview_tile(self, z: int, x: int, y: int,
                             wait: float | None) -> tuple[dict[str, Any], bool] | None:
        result = await self._overview_body(z, x, y, wait)
        if result is None:
            return None
        body, complete = result
        return await in_thread(lambda: json.loads(gzip.decompress(body))), complete

    async def _overview_body(self, z: int, x: int, y: int,
                             wait: float | None) -> tuple[bytes, bool] | None:
        """A zoomed-out tile (below BLOCK_MIN_Z) as gzipped JSON, as kept on disk (served as
        it is, so zooming out stays quick), and whether it's complete."""
        key = ("overview", z, x, y)
        task = self._fetching.get(key)
        if task is None:
            make = self._make_overview_tile if z >= OVERVIEW_MIN_Z else self._make_pyramid_tile
            task = asyncio.create_task(make(z, x, y))
            self._fetching[key] = task
            task.add_done_callback(lambda _t, key=key: self._fetching.pop(key, None))
        if not task.done():
            done, still = await asyncio.wait([asyncio.shield(task)], timeout=wait)
            if still:
                return None
        return task.result()

    def _overview_path(self, z: int, x: int, y: int) -> Path:
        """Where a zoomed-out tile is kept (gzipped JSON); what it was made from is in the
        .json next to it."""
        return self.dir / "overview" / self._rev() / str(z) / f"{x}_{y}.gz"

    async def _overview_kept(self, z: int, x: int, y: int, body: bool = True) -> tuple[bytes, dict] | None:
        """A kept zoomed-out tile and what it was made from (with ``body`` False, just that)."""
        path = self._overview_path(z, x, y)

        def read() -> tuple[bytes, dict] | None:
            try:
                meta = json.loads(path.with_suffix(".json").read_text())
                if not path.stat().st_size:
                    return None  # its contents were lost (see diskfiles.py)
                return path.read_bytes() if body else b"", meta
            except (OSError, ValueError):
                return None

        return await in_io(read)

    async def _keep_overview(self, z: int, x: int, y: int, body: bytes | None, meta: dict) -> None:
        """Keep a zoomed-out tile on disk (with ``body`` None, only what it was made from)."""
        path = self._overview_path(z, x, y)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            if body is not None:
                tmp.write_bytes(body)
                os.replace(tmp, path)
            tmp.write_text(json.dumps(meta))
            os.replace(tmp, path.with_suffix(".json"))

        try:
            await in_thread(write)
        except OSError as err:
            _LOGGER.warning("Could not store chart overview tile %s/%s/%s: %s", z, x, y, err)

    async def _make_overview_tile(self, z: int, x: int, y: int) -> tuple[bytes, bool]:
        """The tile stored on disk while none of its blocks changed (or it was cut less
        than OVERVIEW_RECUT ago), else cut again from the blocks' overview levels."""
        parts = [p for p in self._parts() if p in OVERVIEW_PARTS]
        ring = JUDGE_RING.get(z, 0)

        def scan() -> tuple[dict[tuple[int, int], list[Path]], float, dict[tuple[int, int], list[Path]]]:
            files: dict[tuple[int, int], list[Path]] = {}
            newest = 0.0
            for bx, by in blocks_for(z, x, y):
                paths = []
                for part in parts:
                    path = self._path(bx, by, part)
                    try:
                        newest = max(newest, path.stat().st_mtime)
                    except FileNotFoundError:
                        if not part:
                            break  # no block here yet
                        continue
                    paths.append(path)
                if paths:
                    files[(bx, by)] = paths
            # The blocks round it, for their contours (see judge_contours): a tile is cut again
            # when one of those comes or changes too.
            around: dict[tuple[int, int], list[Path]] = {}
            for key in ring_of(z, x, y, ring) if ring else ():
                paths = []
                for part in self._contour_parts():
                    path = self._path(*key, part)
                    try:
                        newest = max(newest, path.stat().st_mtime)
                    except FileNotFoundError:
                        continue
                    paths.append(path)
                if paths:
                    around[key] = paths
            return files, newest, around

        files, newest, around = await in_io(scan)
        have = [list(k) for k in files]
        near_have = sorted([list(k) for k in around])
        kept = await self._overview_kept(z, x, y)
        if kept is not None:
            body, meta = kept
            fresh = meta.get("newest", 0) >= newest and meta.get("have") == have \
                and meta.get("ring", near_have) == near_have \
                and meta.get("foreign", True)  # a depth model that couldn't be had is asked for again
            if fresh or time.time() - meta.get("made", 0) < OVERVIEW_RECUT:
                return body, meta.get("complete", False) and fresh
        # Blocks that may hold Finnish data, and how many of them are there.
        near = await in_thread(lambda: [k for k in blocks_for(z, x, y) if near_finland(block_bounds(*k))])
        got = sum(k in files for k in near)
        def with_sea(blocks: Iterator[tuple[tuple[int, int], dict]]) -> Iterator[tuple[tuple[int, int], dict]]:
            for key, layers in blocks:
                if key in self._sea:
                    layers["_sea"] = self._sea[key]  # finer than the overview level's own
                yield key, layers

        def judged() -> dict[tuple[int, int], list]:
            contour_parts = set(self._contour_parts())
            pieces = {key: contour_pieces(block_contours([p for p in paths if _part_of(p) in contour_parts], None))
                      for key, paths in {**around, **files}.items()}
            return judge_contours(pieces, JUDGE_TOL * OVERVIEW_LEVEL[1])

        async with self._cutting:
            whole = await in_thread(judged) if ring else None
            tile = await in_thread(make_tile, z, x, y, with_sea(overview_blocks(files)), self._base(), whole)
        del whole
        if near:
            tile["cover"] = round(got / len(near), 2)
        complete = got == len(near)
        # Outside Finland the overview is drawn straight from the depth model.
        from .foreign import add_overview
        foreign, foreign_ok = await self.foreign.overview(z, x, y)
        add_overview(tile, foreign)
        complete = complete and foreign_ok
        body = await in_thread(_gzip_json, tile)
        del tile
        await self._keep_overview(z, x, y, body, {"newest": newest, "have": have, "ring": near_have,
                                                  "made": time.time(), "complete": complete, "foreign": foreign_ok})
        return body, complete

    async def _make_pyramid_tile(self, z: int, x: int, y: int) -> tuple[bytes, bool]:
        """A tile below OVERVIEW_MIN_Z (see merge_tiles): as kept on disk while it's less than
        PYRAMID_RECUT old; older, it's shown as it was while it's made again behind."""
        kept = await self._overview_kept(z, x, y)
        if kept is not None:
            body, meta = kept
            if time.time() - meta.get("made", 0) >= PYRAMID_RECUT:
                key = ("remake", z, x, y)
                if key not in self._fetching:
                    task = asyncio.create_task(self._merge_children(z, x, y))
                    self._fetching[key] = task
                    task.add_done_callback(lambda _t, key=key: self._fetching.pop(key, None))
                return body, False
            return body, meta.get("complete", False)
        return await self._merge_children(z, x, y)

    async def _merge_children(self, z: int, x: int, y: int) -> tuple[bytes, bool]:
        """Make a tile from its children (see merge_tiles), unless none of them was made
        again since it was (then it's kept as it is, for another PYRAMID_RECUT)."""
        kept = await self._overview_kept(z, x, y)
        complete = True
        children = []
        newest = 0.0
        for dy in (0, 1):
            for dx in (0, 1):
                cx, cy = 2 * x + dx, 2 * y + dy
                body, ok = await self._overview_body(z + 1, cx, cy, None)
                meta = await self._overview_kept(z + 1, cx, cy, body=False)
                complete = complete and ok
                newest = max(newest, meta[1].get("made", 0) if meta else time.time())
                children.append((dx, dy, body))
        if kept is not None and kept[1].get("newest", 0) >= newest and kept[1].get("complete") == complete:
            await self._keep_overview(z, x, y, None, {**kept[1], "made": time.time()})
            return kept[0], complete

        def merge() -> bytes:
            tile = merge_tiles(z, ((dx, dy, json.loads(gzip.decompress(body))) for dx, dy, body in children))
            return _gzip_json(tile)

        async with self._cutting:
            body = await in_thread(merge)
        del children
        await self._keep_overview(z, x, y, body, {"made": time.time(), "newest": newest, "complete": complete})
        return body, complete

    # --- heritage sites ---

    @staticmethod
    def _region(bx: int, by: int) -> tuple[int, int]:
        s = BLOCK_Z - HERITAGE_Z
        return bx >> s, by >> s

    def _ensure_heritage_task(self, rx: int, ry: int) -> "asyncio.Future[bool]":
        if (rx, ry) in self._regions:
            self._regions.move_to_end((rx, ry))
            future = asyncio.get_running_loop().create_future()
            future.set_result(True)
            return future
        key = ("heritage", rx, ry)
        task = self._fetching.get(key)
        if task is None:
            task = asyncio.create_task(self._load_region(rx, ry))
            self._fetching[key] = task
            task.add_done_callback(lambda _t, key=key: self._fetching.pop(key, None))
        return task

    async def heritage_in(self, south: float, west: float, north: float, east: float,
                          most: int = 400) -> list[list[Any]]:
        """Heritage sites in a small box, for the other maps at a deep zoom: [lat, lon, id,
        name, class, kind, dating, accuracy, None, sub-type] each (the drawn chart's tiles
        carry the same, with tile pixels for lat and lon). Regions are read as the chart
        reads them (fetched once a month, kept on disk)."""
        x0, y0 = lonlat_to_mercator(west, south)
        x1, y1 = lonlat_to_mercator(east, north)
        n = 1 << HERITAGE_Z
        half = 20037508.342789244

        def tile(x: float, y: float) -> tuple[int, int]:
            return (min(n - 1, max(0, int((x + half) / (2 * half) * n))),
                    min(n - 1, max(0, int((half - y) / (2 * half) * n))))
        (rx0, ry1), (rx1, ry0) = tile(x0, y0), tile(x1, y1)
        if (rx1 - rx0 + 1) * (ry1 - ry0 + 1) > 4:
            return []  # only for a close look
        out: list[list[Any]] = []
        for rx in range(rx0, rx1 + 1):
            for ry in range(ry0, ry1 + 1):
                if not await asyncio.shield(self._ensure_heritage_task(rx, ry)):
                    continue
                try:
                    rows = (await in_thread(_read_json, self._heritage_path(rx, ry)))["rows"]
                except (OSError, ValueError, KeyError):
                    continue
                for x, y, *props in rows:
                    if x0 <= x <= x1 and y0 <= y <= y1 and len(out) < most:
                        lon, lat = mercator_to_lonlat(x, y)
                        site, name, cls, kind, dating, accuracy, sub = (list(props) + [None] * 7)[:7]
                        out.append([round(lat, 6), round(lon, 6), site, name, cls, kind, dating, accuracy, None, sub])
        return out

    async def _ensure_heritage(self, bx: int, by: int) -> bool:
        return await asyncio.shield(self._ensure_heritage_task(*self._region(bx, by)))

    def _heritage_path(self, rx: int, ry: int) -> Path:
        return self.dir / "heritage" / f"{rx}_{ry}.v2.json.gz"  # v2 adds coastal defences

    async def _load_region(self, rx: int, ry: int) -> bool:
        """Heritage sites of a zoom-7 region into memory, fetched once a month."""
        path = self._heritage_path(rx, ry)
        age = _age(path)
        rows = None
        failed = time.time() - self._failed.get(("heritage", rx, ry), 0) < FAILED_RETRY
        if (age is None or age >= MAX_AGE) and not failed:
            rows = await self._fetch_region(rx, ry)
            if rows is None:
                self._failed[("heritage", rx, ry)] = time.time()
            else:
                try:
                    await in_thread(_write_json, path, {"v": 2, "rows": rows})
                except OSError as err:
                    _LOGGER.warning("Could not store heritage sites: %s", err)
        if rows is None and age is not None:
            try:
                rows = (await in_thread(_read_json, path))["rows"]
            except (OSError, ValueError, KeyError):
                rows = None
        if rows is None:
            return False
        b = LayerBuilder("point")
        for x, y, *props in rows:
            b.point(props, x, y)
        self._regions[(rx, ry)] = b.layer
        while len(self._regions) > HERITAGE_REGIONS:
            self._regions.popitem(last=False)
        return True

    async def _fetch_region(self, rx: int, ry: int) -> list | None:
        minx, miny, maxx, maxy = _tile_mercator(HERITAGE_Z, rx, ry)
        if not near_finland((minx, miny, maxx, maxy)):
            return []
        bbox = (minx, miny, maxx, maxy)
        async with self._limit:
            try:
                if self.fetch_layer is not None:
                    features = await self.fetch_layer("heritage", bbox)
                else:
                    features = await self._fetch_heritage(bbox)
                self.errors.pop("heritage", None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as err:
                msg = str(err) or type(err).__name__
                if self.errors.get("heritage") != msg:
                    _LOGGER.warning("Heritage sites for region %s,%s failed: %s", rx, ry, msg)
                self.errors["heritage"] = msg
                return None
        rows = []
        for f in features:
            props = heritage_props(f)
            pts = _points(f.get("geometry") or {"type": ""})
            if props and pts:
                rows.append([round(pts[0][0]), round(pts[0][1]), *props])
        _LOGGER.info("Heritage sites for region %s,%s: %s", rx, ry, len(rows))
        return rows

    async def _fetch_heritage(self, bbox: tuple[float, float, float, float]) -> list[dict]:
        """Underwater sites, wrecks and defence sites from each of Museovirasto's register
        layers. Defences come for land too; the tiles keep only those near the sea."""
        x0, y0, x1, y1 = bbox
        cql = (f"(vedenalainen ILIKE 'k' OR tyyppi ILIKE '%hyly%' OR tyyppi ILIKE '%puolustus%') AND "
               f"BBOX(Shape,{x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f},'EPSG:3857')")
        features: list[dict] = []
        failed: list[str] = []
        for type_name, cls in MV_TYPES.items():
            params = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": type_name,
                      "srsName": "EPSG:3857", "outputFormat": "application/json", "sortBy": "OBJECTID",
                      "propertyName": ",".join(("Shape", *MV_FIELDS)), "CQL_FILTER": cql}
            try:
                try:
                    got = await self._paged(MV_WFS, params, "heritage", None)
                except aiohttp.ClientError as err:
                    if not str(err).startswith("HTTP"):
                        raise
                    # A layer without one of the fields refuses the field list: ask for everything.
                    del params["propertyName"]
                    got = await self._paged(MV_WFS, params, "heritage", None)
            except (aiohttp.ClientError, ValueError) as err:
                failed.append(f"{type_name.split(':')[-1]}: {err}")
                continue
            for f in got:
                f.setdefault("properties", {})["_class"] = cls
                features.append(f)
        if failed:
            if len(failed) == len(MV_TYPES):
                raise aiohttp.ClientError("; ".join(failed))
            _LOGGER.info("Some heritage layers were left out: %s", "; ".join(failed))
        return features

    async def _coastal_sites(self, key: tuple[int, int], data: dict) -> Layer:
        """A block's heritage sites with inland defences left out, worked out once per block
        (and again when its region is reloaded)."""
        region = self._regions.get(self._region(*key))
        hit = self._coast.get(key)
        if hit is not None and hit[0] is region:
            self._coast.move_to_end(key)
            return hit[1]
        layer = await in_thread(coastal_filter, self._heritage_layer(*key), data.get("depth"))
        self._coast[key] = (region, layer)
        while len(self._coast) > MEMORY_BLOCKS:
            self._coast.popitem(last=False)
        return layer

    def _heritage_layer(self, bx: int, by: int) -> Layer:
        """A block's heritage sites (block units, with the usual point margin)."""
        region = self._regions.get(self._region(bx, by))
        b = LayerBuilder("point")
        if region is None:
            return b.layer
        minx, miny, maxx, maxy = block_bounds(bx, by)
        scale = UNITS / (maxx - minx)
        m = BLOCK_POINT_MARGIN
        co = region.co
        for i in range(region.n):
            x, y = (co[2 * i] - minx) * scale, (maxy - co[2 * i + 1]) * scale
            if -m <= x <= UNITS + m and -m <= y <= UNITS + m:
                b.point(region.props[region.pi[i]], x, y)
        return b.layer

    def prune(self) -> None:
        """Old zoomed-out tiles and finished helper files go. Chart blocks never go for age
        (0.71): they're only replaced by a newer download, so a chart service that goes
        away or breaks keeps the chart as last seen. Finland is finite, so they're bounded."""
        # Zoomed-out tiles: those of other revisions (and of the old one-file format) go.
        root = self.dir / "overview"
        rev = self._rev()
        for p in root.iterdir() if root.exists() else ():
            if p.name == rev:
                continue
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
        self._prune_tiles()
        # Foreign OpenStreetMap answers are only kept while their blocks are being built.
        from .foreign import OSM_MAX_AGE
        root = self.dir / "foreign"
        for p in root.glob("osm*") if root.exists() else ():
            try:
                if time.time() - p.stat().st_mtime > 2 * OSM_MAX_AGE:
                    p.unlink()
            except FileNotFoundError:
                pass


    def _prune_tiles(self) -> None:
        """Tiles of other revisions go; then the oldest, down to 3/4 of TILE_CACHE_BYTES."""
        root = self.dir / "tiles"
        if not root.exists():
            return
        rev = self._rev()
        for d in root.iterdir():
            if d.name != rev:
                shutil.rmtree(d, ignore_errors=True)
        files = []
        for p in (root / rev).glob("*/*.json.gz"):
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            files.append((st.st_mtime, st.st_size, p))
        total = sum(size for _, size, _ in files)
        if total <= TILE_CACHE_BYTES:
            return
        files.sort()
        for mtime, size, p in files:
            if total <= TILE_CACHE_BYTES * 3 // 4:
                break
            p.unlink(missing_ok=True)
            total -= size


class _TooBig(ValueError):
    pass


class _HTTPError(aiohttp.ClientError):
    """A service answered with an error; ``text`` is the start of what it said."""

    def __init__(self, status: int, text: str):
        super().__init__(f"HTTP {status}: {text[:200]}")
        self.status = status
        self.text = text


def _fetch_again(meta: dict, name: str) -> bool:
    """Whether a block part file is to be fetched again soon: a layer failed when it was
    fetched, the file is older than its part's PART_REV, or it has 0.16.5's drawn contours."""
    bits = name.split(".")
    part = bits[1] if len(bits) == 3 else ""
    return bool(meta.get("missing")) or meta.get("rev", 0) < part_rev(part, bits[0]) or bool(meta.get("fill"))


def part_rev(part: str, block: str | tuple[int, int] | None = None) -> int:
    """The revision a block's part file must have (PART_REV, or PART_REV_AREAS's where the
    block lies in one of its boxes); ``block`` as (bx, by) or its file name's "bx_by"."""
    rev = PART_REV.get(part, 0)
    if block is None:
        return rev
    try:
        bx, by = (int(v) for v in block.split("_")) if isinstance(block, str) else block
    except ValueError:
        return rev
    for p, r, (lon0, lat0, lon1, lat1) in PART_REV_AREAS:
        if p != part or r <= rev:
            continue
        minx, miny, maxx, maxy = block_bounds(bx, by)
        (w, s_), (e, n) = mercator_to_lonlat(minx, miny), mercator_to_lonlat(maxx, maxy)
        if w < lon1 and e > lon0 and s_ < lat1 and n > lat0:
            rev = r
    return rev


def _age(path: Path) -> float | None:
    """A kept file's age in seconds, or None without one (or an empty one, see diskfiles.py)."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return time.time() - st.st_mtime if st.st_size else None


def water_of(tile: dict, z: int, x: int, y: int) -> dict[str, Any]:
    """What the panel's sea layers (waves, sea temperature, sea level) are cut to, so they
    don't cover the land: the tile's water as lists of rings to fill even-odd (the depth
    areas but the drying ones; of the foreign side's nested depths only the outermost, which
    holds the rest), and the lakes to take out of it (the Land Survey's from zoom 10, Natural
    Earth's big ones everywhere: Traficom's depths cover the lakes with fairways too)."""
    water = [rings for band, *rings in tile.get("depth", ()) if band >= 1]
    foreign = [row for row in tile.get("xdepth", ()) if row[0] >= 1]
    if foreign:
        top = min(row[0] for row in foreign)
        water += [rings for band, *rings in foreign if band == top]
    edge = (-TILE_BUFFER, -TILE_BUFFER, EXTENT + TILE_BUFFER, EXTENT + TILE_BUFFER)
    lakes = [rings for rings in tile.get("lake", ()) if isinstance(rings, list) and rings]
    lakes += list(ne_clipped("lakes", z, x, y, edge))
    return {"e": tile.get("e", EXTENT), "water": water, "lake": lakes}


def water_body(body: bytes, z: int, x: int, y: int) -> bytes:
    """A gzipped tile's water (see water_of), gzipped."""
    return _gzip_json(water_of(json.loads(gzip.decompress(body)), z, x, y))


def _gzip_json(data: Any) -> bytes:
    return gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 5)


def _fresh_tile(path: Path, sources: list[Path]) -> bytes | None:
    """A cached tile, if it was cut after every one of its source files last changed."""
    try:
        made = path.stat().st_mtime
    except FileNotFoundError:
        return None
    if time.time() - made > MAX_AGE:
        return None
    for src in sources:
        try:
            if src.stat().st_mtime >= made:
                return None
        except FileNotFoundError:
            continue
    try:
        return path.read_bytes() or None  # empty: its contents were lost (see diskfiles.py)
    except FileNotFoundError:
        return None


def _write_tile(path: Path, body: bytes, read_at: float) -> None:
    """Dated when its blocks were read, so a block part written since makes it stale."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(body)
    os.utime(tmp, (read_at, read_at))
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=5) as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)
