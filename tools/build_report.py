"""Generate the Power BI report (PBIR) from one Python layout spec.

Writes DivvyMobility.Report/: the theme, designed page backgrounds (SVG source + PNG), pages and
visuals. Re-run after changing the layout; the output is plain JSON that diffs well in git.

    python tools/build_report.py

Design: every page has a 1280 x 720 background drawn as SVG (header band, white panels and panel
titles). Visuals sit inside the panels with transparent backgrounds and no titles of their own, so
the page reads as one designed surface. KPI cards are SVG images returned by DAX measures.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "DivvyMobility.Report"
DEF = REPORT / "definition"
REG = REPORT / "StaticResources" / "RegisteredResources"
SHARED = REPORT / "StaticResources" / "SharedResources" / "BaseThemes"
SRC = ROOT / "design"

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
VC = f"{SCHEMA}/visualContainer/2.4.0/schema.json"
M = "_Measures"

# ---------------------------------------------------------------- palette
NAVY, NAVY2 = "#0B1F33", "#12355B"
BLUE, TEAL, AMBER, ROSE, VIOLET = "#1F6FEB", "#0EA5A4", "#F59E0B", "#E11D48", "#8B5CF6"
GREEN, ORANGE = "#0E8A5F", "#C2410C"
INK, MUTED, PAGE, PANEL, LINE = "#0B1F33", "#5B6B82", "#F3F5F9", "#FFFFFF", "#E3E8EF"
FONT = "Segoe UI"
# With fallbacks, so the numbers do not turn into a serif font on Linux and Mac
SEMIBOLD = "'Segoe UI Semibold', wf_segoe-ui_semibold, helvetica, arial, sans-serif"


# ---------------------------------------------------------------- JSON helpers
def lit(value) -> dict:
    return {"expr": {"Literal": {"Value": value}}}


def s(text: str) -> str:  # a string literal for PBIR
    return "'" + text.replace("'", "''") + "'"


def color(hex_: str) -> dict:
    return {"solid": {"color": lit(s(hex_))}}


def col(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def meas(prop: str, entity: str = M) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def proj(field: dict, display: str | None = None, active: bool | None = None) -> dict:
    kind = "Column" if "Column" in field else "Measure"
    entity = field[kind]["Expression"]["SourceRef"]["Entity"]
    prop = field[kind]["Property"]
    p = {"field": field, "queryRef": f"{entity}.{prop}", "nativeQueryRef": display or prop}
    if display:
        p["displayName"] = display
    if active is not None:
        p["active"] = active
    return p


def qref(field: dict) -> str:
    kind = "Column" if "Column" in field else "Measure"
    return f"{field[kind]['Expression']['SourceRef']['Entity']}.{field[kind]['Property']}"


def vid(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()[:20]


def container_off() -> dict:
    """No title, background, border or shadow: the page background draws the panel."""
    return {
        "title": [{"properties": {"show": lit("false")}}],
        "background": [{"properties": {"show": lit("false")}}],
        "border": [{"properties": {"show": lit("false")}}],
        "dropShadow": [{"properties": {"show": lit("false")}}],
        "visualHeader": [{"properties": {"show": lit("false")}}],
    }


def categorical_filter(field: dict, values: list[str], name: str) -> dict:
    kind = "Column"
    entity = field[kind]["Expression"]["SourceRef"]["Entity"]
    alias = entity[0].lower()
    return {
        "name": vid(name),
        "field": field,
        "type": "Categorical",
        "filter": {
            "Version": 2,
            "From": [{"Name": alias, "Entity": entity, "Type": 0}],
            "Where": [{
                "Condition": {
                    "In": {
                        "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": alias}}, "Property": field[kind]["Property"]}}],
                        "Values": [[{"Literal": {"Value": s(v)}}] for v in values],
                    }
                }
            }],
        },
        "howCreated": "User",
        "isHiddenInViewMode": True,
    }


class Page:
    def __init__(self, key: str, title: str, subtitle: str):
        self.key, self.title, self.subtitle = key, title, subtitle
        self.name = vid("page-" + key)
        self.visuals: list[dict] = []
        self.panels: list[tuple] = []  # x, y, w, h, title, note
        self.z = 1000

    def panel(self, x, y, w, h, title="", note=""):
        self.panels.append((x, y, w, h, title, note))

    def add(self, name: str, x, y, w, h, visual: dict, filters: list | None = None):
        self.z += 100
        v = {
            "$schema": VC,
            "name": vid(self.key + "-" + name),
            "position": {"x": x, "y": y, "z": self.z, "height": h, "width": w, "tabOrder": self.z},
            "visual": visual,
        }
        if filters:
            v["filterConfig"] = {"filters": filters}
        self.visuals.append(v)


# ---------------------------------------------------------------- visual builders
def axis_style(objects: dict) -> dict:
    font = {"fontFamily": lit(s(FONT)), "fontSize": lit("9D"), "labelColor": color(MUTED)}
    objects.setdefault("categoryAxis", [{"properties": {**font, "showAxisTitle": lit("false"), "gridlineShow": lit("false")}}])
    objects.setdefault("valueAxis", [{"properties": {**font, "showAxisTitle": lit("false"), "gridlineColor": color("#EEF2F7"), "gridlineStyle": lit(s("dotted"))}}])
    return objects


def line_chart(category, ys, series=None, colors=None, legend=True) -> dict:
    qs = {"Category": {"projections": [proj(category, active=True)]}, "Y": {"projections": [proj(y, d) for y, d in ys]}}
    if series:
        qs["Series"] = {"projections": [proj(series)]}
    obj = axis_style({})
    obj["legend"] = [{"properties": {"show": lit("true" if legend else "false"), "position": lit(s("TopRight")), "fontSize": lit("9D"), "labelColor": color(MUTED)}}]
    obj["lineStyles"] = [{"properties": {"strokeWidth": lit("2L")}}]
    if colors:
        obj["dataPoint"] = [{"properties": {"fill": color(c)}, "selector": {"metadata": qref(y)}} for (y, _), c in zip(ys, colors)]
    return {"visualType": "lineChart", "query": {"queryState": qs}, "objects": obj,
            "visualContainerObjects": container_off(), "drillFilterOtherVisuals": True}


def column_chart(category, ys, series=None, colors=None, kind="clusteredColumnChart", sort_by=None, desc=True, labels=False,
                 parameter=None, parent=None) -> dict:
    """parameter: a field parameter that swaps the category. parent: an outer axis level, such as the year over months."""
    qs = {"Category": {"projections": [proj(category, active=True)]}, "Y": {"projections": [proj(y, d) for y, d in ys]}}
    if series:
        qs["Series"] = {"projections": [proj(series)]}
    if parameter:
        qs["Category"]["fieldParameters"] = [{"parameterExpr": parameter, "index": 0, "length": 1}]
    if parent:
        qs["Category"]["projections"].insert(0, proj(parent, active=True))
    query = {"queryState": qs}
    if sort_by:
        query["sortDefinition"] = {"sort": [{"field": sort_by, "direction": "Descending" if desc else "Ascending"}], "isDefaultSort": True}
    elif parent:
        query["sortDefinition"] = {"sort": [{"field": f, "direction": "Ascending"} for f in (parent, category)], "isDefaultSort": False}
    obj = axis_style({})
    if parent:
        obj["categoryAxis"][0]["properties"]["concatenateLabels"] = lit("false")
    obj["legend"] = [{"properties": {"show": lit("true" if (series or len(ys) > 1) else "false"), "position": lit(s("TopRight")), "fontSize": lit("9D"), "labelColor": color(MUTED)}}]
    if colors and not series:
        obj["dataPoint"] = [{"properties": {"fill": color(c)}, "selector": {"metadata": qref(y)}} for (y, _), c in zip(ys, colors)]
    elif colors:
        obj["dataPoint"] = [{"properties": {"fill": color(colors[0])}}]
    if labels:
        obj["labels"] = [{"properties": {"show": lit("true"), "fontSize": lit("9D"), "color": color(MUTED)}}]
    return {"visualType": kind, "query": query, "objects": obj,
            "visualContainerObjects": container_off(), "drillFilterOtherVisuals": True}


def svg_card(measure: str) -> dict:
    """A one-cell table that shows an SVG image measure; the header is painted the page colour."""
    return {
        "visualType": "tableEx",
        "query": {"queryState": {"Values": {"projections": [proj(meas(measure), " ")]}}},
        "objects": {
            "grid": [{"properties": {"imageHeight": lit("118D"), "imageWidth": lit("236D"), "gridVertical": lit("false"),
                                     "gridHorizontal": lit("false"), "outlineColor": color(PAGE), "rowPadding": lit("0D")}}],
            "columnHeaders": [{"properties": {"fontColor": color(PAGE), "backColor": color(PAGE), "fontSize": lit("6D"),
                                              "outline": lit(s("None"))}}],
            "values": [{"properties": {"backColorPrimary": color(PAGE), "backColorSecondary": color(PAGE), "outline": lit(s("None"))}}],
        },
        "visualContainerObjects": container_off(),
        "drillFilterOtherVisuals": True,
    }


def text_card(measure: str, size: int = 11, fg: str = INK, align: str = "left", bold=False) -> dict:
    return {
        "visualType": "card",
        "query": {"queryState": {"Values": {"projections": [proj(meas(measure))]}}},
        "objects": {
            "labels": [{"properties": {"fontSize": lit(f"{size}D"), "color": color(fg), "fontFamily": lit(s(SEMIBOLD if bold else FONT))}}],
            "categoryLabels": [{"properties": {"show": lit("false")}}],
            "wordWrap": [{"properties": {"show": lit("true")}}],
        },
        "visualContainerObjects": container_off(),
        "drillFilterOtherVisuals": True,
    }


def value_card(measure: str, label: str, fg: str = INK, size: int = 22) -> dict:
    v = text_card(measure, size, fg, bold=True)
    v["objects"]["categoryLabels"] = [{"properties": {"show": lit("true"), "fontSize": lit("9D"), "color": color(MUTED)}}]
    v["query"]["queryState"]["Values"]["projections"][0]["displayName"] = label
    return v


def slicer(field: dict, mode: str = "Dropdown", title: str = "", single: tuple[dict, str] | None = None) -> dict:
    """single = (column, value): one choice at a time, starting on that value."""
    v = {
        "visualType": "slicer",
        "query": {"queryState": {"Values": {"projections": [proj(field, active=True)]}}},
        "objects": {
            "data": [{"properties": {"mode": lit(s(mode))}}],
            "header": [{"properties": {"show": lit("true"), "fontColor": color(MUTED), "textSize": lit("9D"), "text": lit(s(title))}}] if title else [],
            "items": [{"properties": {"fontColor": color(INK), "textSize": lit("10D"), "background": color(PANEL)}}],
        },
        "visualContainerObjects": container_off(),
        "drillFilterOtherVisuals": True,
    }
    if single:
        field_, value = single
        v["objects"]["selection"] = [{"properties": {"strictSingleSelect": lit("true"), "selectAllCheckboxEnabled": lit("false")}}]
        v["objects"]["general"] = [{"properties": {"filter": {"filter": categorical_filter(field_, [value], "initial")["filter"]}}}]
    return v


def table(columns: list[tuple[dict, str]], sort_by: dict | None = None, desc: bool = True, image_height: int = 20) -> dict:
    query = {"queryState": {"Values": {"projections": [proj(f, d) for f, d in columns]}}}
    if sort_by:
        query["sortDefinition"] = {"sort": [{"field": sort_by, "direction": "Descending" if desc else "Ascending"}], "isDefaultSort": False}
    return {
        "visualType": "tableEx",
        "query": query,
        "objects": {
            "grid": [{"properties": {"imageHeight": lit(f"{image_height}D"), "imageWidth": lit("140D"), "gridVertical": lit("false"),
                                     "gridHorizontalColor": color("#EEF2F7"), "rowPadding": lit("3D"), "outlineColor": color(LINE)}}],
            "columnHeaders": [{"properties": {"fontColor": color(MUTED), "backColor": color(PANEL), "fontSize": lit("9D"), "fontFamily": lit(s(SEMIBOLD))}}],
            "values": [{"properties": {"fontColor": color(INK), "fontSize": lit("10D"), "backColorPrimary": color(PANEL), "backColorSecondary": color("#FAFBFD")}}],
            "total": [{"properties": {"totals": lit("false")}}],
        },
        "visualContainerObjects": container_off(),
        "drillFilterOtherVisuals": True,
    }


def heatmap(rows: dict, columns: dict, value: dict) -> dict:
    gradient = {
        "FillRule": {
            "Input": value,
            "FillRule": {"linearGradient2": {
                "min": {"color": {"Literal": {"Value": s("#F1F6FF")}}},
                "max": {"color": {"Literal": {"Value": s("#123C8C")}}},
                "nullColoringStrategy": {"strategy": {"Literal": {"Value": s("asZero")}}},
            }},
        }
    }
    font = {
        "FillRule": {
            "Input": value,
            "FillRule": {"linearGradient2": {
                "min": {"color": {"Literal": {"Value": s("#F1F6FF")}}},
                "max": {"color": {"Literal": {"Value": s("#123C8C")}}},
                "nullColoringStrategy": {"strategy": {"Literal": {"Value": s("asZero")}}},
            }},
        }
    }
    return {
        "visualType": "pivotTable",
        "query": {"queryState": {
            "Rows": {"projections": [proj(rows, active=True)]},
            "Columns": {"projections": [proj(columns, active=True)]},
            "Values": {"projections": [proj(value)]},
        }},
        "objects": {
            "values": [
                {"properties": {"fontSize": lit("7D"), "backColorPrimary": color(PANEL), "backColorSecondary": color(PANEL)}},
                {"properties": {"backColor": {"solid": {"color": {"expr": gradient}}}, "fontColor": {"solid": {"color": {"expr": font}}}},
                 "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": qref(value)}},
            ],
            "columnHeaders": [{"properties": {"fontColor": color(MUTED), "fontSize": lit("8D"), "backColor": color(PANEL)}}],
            "rowHeaders": [{"properties": {"fontColor": color(MUTED), "fontSize": lit("9D"), "backColor": color(PANEL)}}],
            "grid": [{"properties": {"gridVertical": lit("false"), "gridHorizontal": lit("false"), "rowPadding": lit("5D"), "outlineColor": color(PANEL)}}],
            "subTotals": [{"properties": {"rowSubtotals": lit("false"), "columnSubtotals": lit("false")}}],
        },
        "visualContainerObjects": container_off(),
        "drillFilterOtherVisuals": True,
    }


def scatter(details: dict, x: dict, y: dict, size: dict | None = None, series: dict | None = None, fill: str = BLUE,
            gradient_by: dict | None = None, bubble: int = -30) -> dict:
    qs = {"Category": {"projections": [proj(details, active=True)]}, "X": {"projections": [proj(x)]}, "Y": {"projections": [proj(y)]}}
    if size:
        qs["Size"] = {"projections": [proj(size)]}
    if series:
        qs["Series"] = {"projections": [proj(series)]}
    obj = axis_style({})
    obj["legend"] = [{"properties": {"show": lit("true" if series else "false"), "position": lit(s("TopRight")), "fontSize": lit("9D")}}]
    if gradient_by is not None:
        obj["dataPoint"] = [{
            "properties": {"fill": {"solid": {"color": {"expr": {"FillRule": {"Input": gradient_by, "FillRule": {"linearGradient3": {
                "min": {"color": {"Literal": {"Value": s(ORANGE)}}, "value": {"Literal": {"Value": "-1000D"}}},
                "mid": {"color": {"Literal": {"Value": s("#B4C1D3")}}, "value": {"Literal": {"Value": "0D"}}},
                "max": {"color": {"Literal": {"Value": s(GREEN)}}, "value": {"Literal": {"Value": "1000D"}}},
                "nullColoringStrategy": {"strategy": {"Literal": {"Value": s("asZero")}}},
            }}}}}}}},
            "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]},
        }]
    elif not series:
        obj["dataPoint"] = [{"properties": {"fill": color(fill)}}]
    obj["bubbles"] = [{"properties": {"bubbleSize": lit(f"{bubble}L")}}]
    return {"visualType": "scatterChart", "query": {"queryState": qs}, "objects": obj,
            "visualContainerObjects": container_off(), "drillFilterOtherVisuals": True}


def named_colors(visual: dict, series: dict, colors: dict[str, str]) -> dict:
    """Give each series value its own colour, the same on every page."""
    visual["objects"]["dataPoint"] = [
        {"properties": {"fill": color(c)},
         "selector": {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0, "Left": series, "Right": {"Literal": {"Value": s(value)}}}}}]}}
        for value, c in colors.items()
    ]
    return visual


def textbox(runs: list[tuple[str, dict]]) -> dict:
    paragraphs = []
    for text, style in runs:
        paragraphs.append({"textRuns": [{"value": text, "textStyle": {"fontFamily": FONT, "fontSize": "10pt", "color": INK, **style}}]})
    return {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": paragraphs}}]},
            "visualContainerObjects": container_off(), "drillFilterOtherVisuals": True}


# ---------------------------------------------------------------- pages
def build_pages() -> list[Page]:
    pages: list[Page] = []
    D = lambda p: col("Date", p)  # noqa: E731

    # 1. Overview ---------------------------------------------------------
    p = Page("overview", "Overview", "Trips, riders and the year so far")
    p.add("data-as-of", 820, 14, 440, 22, text_card("Data As Of", 9, "#BFD3EA", "right"))
    p.add("selection", 820, 34, 440, 22, text_card("Selection Label", 9, "#FFFFFF", "right"))
    p.add("s-date", 24, 64, 300, 58, slicer(D("Date"), "Between"))
    p.add("s-rider", 336, 64, 200, 58, slicer(col("Trip Profile", "Rider Type"), "Dropdown", "Rider type"))
    p.add("s-bike", 548, 64, 200, 58, slicer(col("Trip Profile", "Bike Type"), "Dropdown", "Bike type"))
    p.add("s-area", 760, 64, 250, 58, slicer(col("Areas", "Area"), "Dropdown", "Start area"))
    p.add("s-breakdown", 1022, 64, 234, 58, slicer(col("Breakdown", "Breakdown"), "Dropdown", "Split charts by",
          single=(col("Breakdown", "Breakdown Fields"), "'Trip Profile'[Rider Type]")))
    for i, k in enumerate(["KPI Trips", "KPI Ride Hours", "KPI Avg Duration", "KPI Member Share", "KPI E-bike Share"]):
        p.add(f"kpi-{i}", 13 + i * 248, 122, 264, 156, svg_card(k))
    p.panel(24, 282, 812, 236, "Daily trips", "Each day, with the 7-day average")
    p.add("daily", 36, 318, 788, 192, line_chart(D("Date"), [(meas("Trips"), "Trips"), (meas("Trips 7-Day Avg"), "7-day average")], colors=["#BCD3F7", BLUE]))
    p.panel(848, 282, 408, 236, "Trips by category", "Choose the split in the top-right box")
    p.add("by-breakdown", 860, 318, 384, 192, column_chart(col("Trip Profile", "Rider Type"), [(meas("Trips"), "Trips")], kind="clusteredBarChart", colors=[BLUE],
                                                               sort_by=meas("Trips"), labels=True, parameter=col("Breakdown", "Breakdown")))
    p.panel(24, 530, 812, 170, "Trips by month, this year against last year", "Prior year from the Time Comparison calculation group")
    p.add("monthly", 36, 566, 788, 128,
          named_colors(column_chart(D("Month"), [(meas("Trips"), "Trips")], series=col("Time Comparison", "Comparison"), parent=D("Year")),
                       col("Time Comparison", "Comparison"), {"Actual": BLUE, "Prior Year": AMBER}),
          filters=[categorical_filter(col("Time Comparison", "Comparison"), ["Actual", "Prior Year"], "f-comparison")])
    p.panel(848, 530, 408, 170, "In one sentence", "Written by a DAX measure from the current selection")
    p.add("insight", 860, 566, 384, 128, text_card("Overview Insight", 12, INK))
    pages.append(p)

    # 2. When people ride -------------------------------------------------
    p = Page("when", "When people ride", "Hour of day, day of week and the weather")
    p.add("data-as-of", 820, 14, 440, 22, text_card("Data As Of", 9, "#BFD3EA", "right"))
    p.add("s-date", 24, 64, 300, 58, slicer(D("Date"), "Between"))
    p.add("s-rider", 336, 64, 200, 58, slicer(col("Trip Profile", "Rider Type"), "Dropdown", "Rider type"))
    p.add("s-area", 548, 64, 250, 58, slicer(col("Areas", "Area"), "Dropdown", "Start area"))
    p.panel(24, 128, 744, 300, "Trips by weekday and hour", "Darker cells are busier")
    p.add("heatmap", 28, 164, 736, 256, heatmap(D("Day of Week"), col("Time", "Hour"), meas("Trips (thousands)")))
    p.panel(780, 128, 476, 300, "The daily rhythm of members and casual riders", "Trips by hour of the day")
    p.add("hourly", 792, 164, 452, 256, named_colors(line_chart(col("Time", "Hour"), [(meas("Trips"), "Trips")], series=col("Trip Profile", "Rider Type")),
                                                          col("Trip Profile", "Rider Type"), {"Member": BLUE, "Casual": AMBER}))
    p.panel(24, 440, 620, 260, "Warm days bring riders out", "One dot per day: daily high at O'Hare against trips")
    p.add("weather-scatter", 36, 476, 596, 216, named_colors(scatter(D("Date"), meas("Avg Max Temp (°C)"), meas("Trips"), series=D("Season"), bubble=-18),
                                                                    D("Season"), {"Winter": BLUE, "Spring": TEAL, "Summer": AMBER, "Autumn": ORANGE}))
    p.panel(656, 440, 600, 260, "Rain and temperature", "Average trips per day by weather, across two fact tables")
    p.add("wet-effect", 668, 478, 180, 70, value_card("Wet Day Effect %", "Wet day vs dry day", ORANGE))
    p.add("corr", 668, 552, 180, 70, value_card("Temp-Trips Correlation", "Temperature correlation", BLUE))
    p.add("wet-days", 668, 626, 180, 66, value_card("Wet Days", "Wet days in period", INK))
    p.add("by-band", 860, 476, 384, 216, column_chart(col("Weather Daily", "Temperature Band"), [(meas("Trips per Day (by weather)"), "Trips per day")], colors=[TEAL], labels=True))
    pages.append(p)

    # 3. Stations and flow ---------------------------------------------------
    p = Page("stations", "Stations and flow", "Where trips start and end, and where bikes pile up")
    p.add("data-as-of", 820, 14, 440, 22, text_card("Data As Of", 9, "#BFD3EA", "right"))
    p.add("s-date", 24, 64, 300, 58, slicer(D("Date"), "Between"))
    p.add("s-rider", 336, 64, 200, 58, slicer(col("Trip Profile", "Rider Type"), "Dropdown", "Rider type"))
    p.add("s-area", 548, 64, 250, 58, slicer(col("Areas", "Area"), "Dropdown", "Start area"))
    p.add("c-active", 820, 62, 140, 62, value_card("Active Stations", "Active stations", size=16))
    p.add("c-per-day", 968, 62, 140, 62, value_card("Trips per Active Station Day", "Trips per station-day", size=16))
    p.add("c-top10", 1116, 62, 140, 62, value_card("Top 10 Station Share %", "Top 10 stations' share", size=16))
    p.panel(24, 128, 380, 572, "Station map", "Size: departures. Colour: net flow (green gains bikes, orange loses)")
    docked = categorical_filter(col("Stations", "Station Type"), ["Docking station"], "f-docked")
    p.add("map", 36, 164, 356, 528, scatter(col("Stations", "Station Label"), meas("Station Longitude"), meas("Station Latitude"),
                                             size=meas("Departures"), gradient_by=meas("Net Flow")), filters=[docked])
    p.panel(416, 128, 840, 360, "Busiest docking stations", "Departures, arrivals and net flow. Arrivals use the inactive end-station relationship")
    p.add("stations-table", 428, 164, 816, 316, table([
        (meas("Station Rank"), "#"), (col("Stations", "Station Label"), "Station"),
        (meas("Bar Departures"), "Departures"), (meas("Arrivals"), "Arrivals"), (meas("Bar Net Flow"), "Net flow"), (meas("Imbalance %"), "Imbalance"),
    ], sort_by=meas("Station Rank"), desc=False), filters=[categorical_filter(col("Stations", "Station Type"), ["Docking station"], "f-docked-2")])
    p.panel(416, 500, 840, 200, "Trips starting and ending in each area", "End area reached with TREATAS, because the area table carries row-level security")
    p.add("areas", 428, 536, 816, 156, column_chart(col("Areas", "Area"), [(meas("Trips"), "Starting here"), (meas("Trips Ending in Area"), "Ending here")],
                                                     colors=[BLUE, AMBER], sort_by=meas("Trips")))
    pages.append(p)

    # 4. About the model ----------------------------------------------------
    p = Page("model", "About the model", "How the data is modelled, refreshed and secured")
    p.add("data-as-of", 820, 14, 440, 22, text_card("Data As Of", 9, "#BFD3EA", "right"))
    p.panel(24, 72, 760, 628, "Semantic model", "Galaxy schema: three fact tables share conformed dimensions")
    p.panel(796, 72, 460, 628, "Notes", "")
    p.add("notes", 808, 108, 436, 584, textbox([
        ("Data", {"fontWeight": "bold", "fontSize": "11pt"}),
        ("Divvy bike share trips (Chicago), loaded each month straight from Divvy's public S3 files. "
         "Daily weather from NOAA GHCN-Daily at O'Hare. Trips under 60 seconds, over 24 hours or without an end point are dropped.", {}),
        ("", {}),
        ("Refresh", {"fontWeight": "bold", "fontSize": "11pt"}),
        ("Incremental refresh keeps 24 months and reloads the last 2 each time. Each monthly partition reads only the zip "
         "files for its months, which does the job that query folding does for a database.", {}),
        ("", {}),
        ("Security", {"fontWeight": "bold", "fontSize": "11pt"}),
        ("Row-level security on Areas: two static roles and one dynamic role that reads the Area Access table with USERPRINCIPALNAME().", {}),
        ("", {}),
        ("Modelling choices", {"fontWeight": "bold", "fontSize": "11pt"}),
        ("Stations is a dimension recovered from the fact. Start and end station are roles of the same table (USERELATIONSHIP). "
         "Trip Profile is a junk dimension. Station Active Days is a factless fact. Areas are approximate latitude bands, not official community areas.", {}),
        ("", {}),
        ("Source: Divvy System Data (Lyft Bikes and Scooters, LLC) under the Divvy Data License Agreement; NOAA GHCN-Daily.", {"color": MUTED, "fontSize": "8pt"}),
    ]))
    pages.append(p)
    return pages


# ---------------------------------------------------------------- backgrounds
def background_svg(page: Page) -> str:
    parts = [
        "<svg xmlns='http://www.w3.org/2000/svg' width='1280' height='720' viewBox='0 0 1280 720'>",
        "<defs><linearGradient id='hdr' x1='0' y1='0' x2='1' y2='0'>"
        f"<stop offset='0' stop-color='{NAVY}'/><stop offset='1' stop-color='{NAVY2}'/></linearGradient>"
        "<filter id='sh' x='-5%' y='-5%' width='110%' height='120%'><feDropShadow dx='0' dy='1' stdDeviation='2' flood-color='#0B1F33' flood-opacity='0.06'/></filter></defs>",
        f"<rect width='1280' height='720' fill='{PAGE}'/>",
        "<rect width='1280' height='60' fill='url(#hdr)'/>",
        # bike-lane motif: two thin curves and a wheel on the right of the header
        "<path d='M700 60 C 820 10, 900 50, 1010 4' stroke='#1F6FEB' stroke-opacity='0.35' stroke-width='2' fill='none'/>",
        "<path d='M740 60 C 860 22, 950 58, 1060 10' stroke='#0EA5A4' stroke-opacity='0.30' stroke-width='2' fill='none'/>",
        "<circle cx='36' cy='30' r='13' fill='none' stroke='#FFFFFF' stroke-width='2'/>"
        "<circle cx='36' cy='30' r='2.5' fill='#FFFFFF'/>"
        "<path d='M36 17 L36 43 M23 30 L49 30 M27 21 L45 39 M45 21 L27 39' stroke='#FFFFFF' stroke-opacity='0.5' stroke-width='1'/>",
        f"<text x='60' y='27' font-family='Inter, Segoe UI, Arial' font-size='18' font-weight='600' fill='#FFFFFF'>Chicago Bike Share</text>",
        f"<text x='60' y='46' font-family='Inter, Segoe UI, Arial' font-size='12' fill='#BFD3EA'>{page.title}  ·  {page.subtitle}</text>",
    ]
    for x, y, w, h, title, note in page.panels:
        parts.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='12' fill='{PANEL}' stroke='{LINE}' filter='url(#sh)'/>")
        if title:
            parts.append(f"<text x='{x + 14}' y='{y + 20}' font-family='Inter, Segoe UI, Arial' font-size='13' font-weight='600' fill='{INK}'>{title}</text>")
        if note:
            parts.append(f"<text x='{x + 14}' y='{y + 34}' font-family='Inter, Segoe UI, Arial' font-size='10' fill='{MUTED}'>{note}</text>")
    if page.key == "model":
        parts.append(model_diagram_svg())
    parts.append("</svg>")
    return "\n".join(parts)


def model_diagram_svg() -> str:
    """Schematic of the galaxy schema drawn inside the 'Semantic model' panel."""
    fact, factline = "#EAF1FE", "#9DBDF5"
    dim, dimline = "#FFFFFF", "#C9D3E0"
    boxes = {  # name: x, y, w, h, title, lines, fill, stroke
        "date": (56, 128, 210, 62, "Date", ["Day grain, marked date table", "US holidays merged in Power Query"], dim, dimline),
        "time": (56, 268, 210, 62, "Time", ["Minute grain, 1,440 rows", "Hour, daypart"], dim, dimline),
        "profile": (56, 408, 210, 62, "Trip Profile (junk)", ["Rider x bike x docking x round trip", "32 rows, one key on the fact"], dim, dimline),
        "trips": (306, 258, 196, 82, "Trips", ["Transaction fact, 1 row per trip", "about 11.5M rows, 24 months", "Incremental refresh by month"], fact, factline),
        "sad": (306, 438, 196, 62, "Station Active Days", ["Factless fact", "station x day with a departure"], fact, factline),
        "weather": (306, 568, 196, 62, "Weather Daily", ["Daily observation fact", "NOAA GHCN at O'Hare"], fact, factline),
        "access": (548, 100, 210, 62, "Area Access (bridge)", ["User to area, many-to-many", "No relationship: read by RLS in DAX"], "#FFF7E6", "#F5C46B"),
        "areas": (548, 218, 210, 62, "Areas (role-playing, RLS)", ["Start area: relationship", "End area: TREATAS"], dim, dimline),
        "stations": (548, 358, 210, 62, "Stations", ["Recovered from the fact", "Start active, end inactive"], dim, dimline),
    }

    def centre(k, dy=0):
        x, y, w, h = boxes[k][:4]
        return x + w / 2, y + h / 2 + dy

    out = []
    solid = [("trips", "date"), ("trips", "time"), ("trips", "profile"), ("trips", "areas"), ("trips", "stations"),
             ("sad", "stations"), ("sad", "areas")]
    for a, b in solid:
        (x1, y1), (x2, y2) = centre(a, -8 if (a, b) == ("trips", "stations") else 0), centre(b, -8 if (a, b) == ("trips", "stations") else 0)
        out.append(f"<line x1='{x1:.0f}' y1='{y1:.0f}' x2='{x2:.0f}' y2='{y2:.0f}' stroke='#B8C4D4' stroke-width='1.3'/>")
    # Date to the two other facts: routed down the left edge so the lines do not cross Time and Trip Profile
    for k, frac in (("sad", 0.75), ("weather", 0.5)):
        x, y, w, h = boxes[k][:4]
        ty = y + h * frac
        out.append(f"<path d='M56 159 L44 159 L44 {ty:.0f} L{x} {ty:.0f}' stroke='#B8C4D4' stroke-width='1.3' fill='none'/>")
    (x1, y1), (x2, y2) = centre("trips", 14), centre("stations", 14)
    out.append(f"<line x1='{x1:.0f}' y1='{y1:.0f}' x2='{x2:.0f}' y2='{y2:.0f}' stroke='#94A3B8' stroke-width='1.3' stroke-dasharray='5 4'/>")
    out.append(f"<text x='452' y='392' font-family='Inter, Segoe UI, Arial' font-size='9' fill='{MUTED}'>end station (inactive)</text>")
    (x1, y1), (x2, y2) = centre("access"), centre("areas")
    out.append(f"<line x1='{x1:.0f}' y1='{y1 + 31:.0f}' x2='{x2:.0f}' y2='{y2 - 31:.0f}' stroke='#F5C46B' stroke-width='1.3' stroke-dasharray='3 3'/>")
    for x, y, w, h, title, lines, fill, stroke in boxes.values():
        out.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='8' fill='{fill}' stroke='{stroke}'/>")
        out.append(f"<text x='{x + 10}' y='{y + 18}' font-family='Inter, Segoe UI, Arial' font-size='12' font-weight='600' fill='{INK}'>{title}</text>")
        for i, ln in enumerate(lines):
            out.append(f"<text x='{x + 10}' y='{y + 34 + i * 13}' font-family='Inter, Segoe UI, Arial' font-size='9.5' fill='{MUTED}'>{ln}</text>")
    out.append(f"<text x='40' y='676' font-family='Inter, Segoe UI, Arial' font-size='9.5' fill='{MUTED}'>"
               "Blue: fact tables. White: dimensions. Every relationship is many-to-one and filters one way. Dashed grey: inactive.</text>")
    return "\n".join(out)


# ---------------------------------------------------------------- theme and report
def theme() -> dict:
    return {
        "name": "Lakefront",
        "dataColors": [BLUE, AMBER, TEAL, ROSE, VIOLET, "#64748B", GREEN, ORANGE, "#38BDF8", "#A3E635"],
        "foreground": INK, "foregroundNeutralSecondary": MUTED, "foregroundNeutralTertiary": "#94A3B8",
        "background": PANEL, "backgroundLight": "#F8FAFC", "backgroundNeutral": LINE,
        "tableAccent": BLUE, "good": GREEN, "neutral": "#D7DEE8", "bad": ORANGE,
        "maximum": "#123C8C", "center": "#8DB2F2", "minimum": "#F1F6FF",
        "textClasses": {
            "callout": {"fontSize": 24, "fontFace": "Segoe UI Semibold", "color": INK},
            "title": {"fontSize": 12, "fontFace": "Segoe UI Semibold", "color": INK},
            "header": {"fontSize": 11, "fontFace": "Segoe UI Semibold", "color": INK},
            "label": {"fontSize": 9, "fontFace": FONT, "color": MUTED},
        },
        "visualStyles": {
            "*": {"*": {
                "background": [{"show": False}],
                "border": [{"show": False}],
                "dropShadow": [{"show": False}],
                "title": [{"show": False}],
                "visualHeader": [{"show": False}],
            }},
            "page": {"*": {
                "outspace": [{"color": {"solid": {"color": PAGE}}}],
                "background": [{"transparency": 0}],
            }},
            "slicer": {"*": {"items": [{"fontColor": {"solid": {"color": INK}}, "background": {"solid": {"color": PANEL}}}]}},
        },
    }


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    import cairosvg

    if DEF.exists():
        shutil.rmtree(DEF)
    if REG.exists():
        shutil.rmtree(REG)
    pages = build_pages()
    REG.mkdir(parents=True, exist_ok=True)
    (SRC / "backgrounds").mkdir(parents=True, exist_ok=True)
    images = []
    for p in pages:
        svg = background_svg(p)
        svg_path = SRC / "backgrounds" / f"bg-{p.key}.svg"
        svg_path.write_text(svg, encoding="utf-8")
        png_name = f"bg-{p.key}.png"
        cairosvg.svg2png(bytestring=svg.encode(), write_to=str(REG / png_name), output_width=2560, output_height=1440)
        images.append(png_name)
    write_json(REG / "Lakefront.json", theme())
    SHARED.mkdir(parents=True, exist_ok=True)

    write_json(DEF / "version.json", {"$schema": f"{SCHEMA}/versionMetadata/1.0.0/schema.json", "version": "2.0.0"})
    write_json(DEF / "report.json", {
        "$schema": f"{SCHEMA}/report/3.0.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": "CY24SU10", "reportVersionAtImport": {"visual": "1.8.95", "report": "2.0.95", "page": "1.3.95"}, "type": "SharedResources"},
            "customTheme": {"name": "Lakefront.json", "reportVersionAtImport": {"visual": "1.8.95", "report": "2.0.95", "page": "1.3.95"}, "type": "RegisteredResources"},
        },
        "objects": {"outspacePane": [{"properties": {"expanded": lit("false"), "visible": lit("true")}}]},
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources", "items": [{"name": "CY24SU10", "path": "BaseThemes/CY24SU10.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources",
             "items": [{"name": "Lakefront.json", "path": "Lakefront.json", "type": "CustomTheme"}]
                      + [{"name": n, "path": n, "type": "Image"} for n in images]},
        ],
        "settings": {
            "useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
            "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True, "useEnhancedTooltips": True,
        },
    })
    write_json(DEF / "pages" / "pages.json", {
        "$schema": f"{SCHEMA}/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p.name for p in pages], "activePageName": pages[0].name,
    })
    for p, img in zip(pages, images):
        write_json(DEF / "pages" / p.name / "page.json", {
            "$schema": f"{SCHEMA}/page/2.0.0/schema.json",
            "name": p.name, "displayName": p.title, "displayOption": "FitToPage", "height": 720, "width": 1280,
            "objects": {
                "background": [{"properties": {
                    "image": {"image": {
                        "name": lit(s(img)),
                        "url": {"expr": {"ResourcePackageItem": {"PackageName": "RegisteredResources", "PackageType": 1, "ItemName": img}}},
                        "scaling": lit(s("Fit")),
                    }},
                    "transparency": lit("0D"),
                }}],
                "outspace": [{"properties": {"color": color(PAGE)}}],
            },
        })
        for v in p.visuals:
            write_json(DEF / "pages" / p.name / "visuals" / v["name"] / "visual.json", v)
    print(f"wrote {len(pages)} pages, {sum(len(p.visuals) for p in pages)} visuals, {len(images)} backgrounds")


if __name__ == "__main__":
    main()
