# DAX notes: the measures worth explaining

All measures live in `DivvyMobility.SemanticModel/definition/tables/_Measures.tmdl`, each with a
description and a display folder. This page explains the ones that are not obvious.

## A comparable prior year

Data ends on 30 November 2026. A naive `SAMEPERIODLASTYEAR` for "2026" compares eleven months of
2026 with all twelve months of 2025 and reports a fall that never happened.

```dax
Trips PY =
VAR LastDate = [Last Data Date]                       -- MAX(Trips[StartDate]) with REMOVEFILTERS()
VAR DatesWithData =
    CALCULATETABLE ( VALUES ( 'Date'[Date] ), KEEPFILTERS ( 'Date'[Date] <= LastDate ) )
RETURN
    IF ( MIN ( 'Date'[Date] ) <= LastDate,
         CALCULATE ( [Trips], SAMEPERIODLASTYEAR ( DatesWithData ) ) )
```

Only the dates in context that have data are shifted back a year, so 2026 (Jan to Nov) is set
against Jan to Nov 2025: 6,085,201 trips against 5,263,358, **+15.6%**. `KEEPFILTERS` matters: a
plain `'Date'[Date] <= LastDate` would replace a date-slicer filter instead of intersecting it. The
outer `IF` blanks the measure for future periods, so charts stop at the last data point instead of
drawing a line to zero. `Trips PY YTD` uses the same idea with `DATESYTD` around the shifted dates.

## Same weekday last year

`CALCULATE ( [Trips], DATEADD ( 'Date'[Date], -364, DAY ) )`. Bike demand follows the week
(weekday commutes, weekend leisure). 364 days is exactly 52 weeks, so a Saturday is compared with a
Saturday; "same date last year" would compare a Saturday with a Friday.

## Calculation group: Time Comparison

Seven items (Actual, Prior Year, YoY, YoY %, YTD, Prior YTD, Rolling 28 Days) apply to any measure,
so the model does not need a PY, YoY and YTD copy of every measure. Points worth noting:

- **Sideways recursion**: `YoY` calls the `Prior Year` item by filtering the group's own column,
  `CALCULATE ( SELECTEDMEASURE (), 'Time Comparison'[Comparison] = "Prior Year" )`, so the
  comparable-year logic lives in one place.
- **Dynamic format string** on `YoY %`: percentage for numbers, the measure's own format otherwise.
- **The variant trap**: once a calculation group exists, every measure can be text or number. Each
  item checks `ISNUMERIC ( SELECTEDMEASURE () )` and passes text measures (titles, SVG images)
  through unchanged instead of failing.
- The items compute the last data date inline rather than calling `[Last Data Date]`, because a
  measure referenced inside an item would itself be shifted by the item.

On the Overview page the monthly chart puts `Time Comparison[Comparison]` in the legend, filtered to
Actual and Prior Year, so one measure draws both series.

## Role-playing station: arrivals and net flow

```dax
Arrivals = CALCULATE ( [Trips], USERELATIONSHIP ( Trips[EndStationId], Stations[StationId] ) )
Net Flow = [Arrivals] - [Departures]
```

`USERELATIONSHIP` turns on the inactive end-station relationship for this calculation only (and
turns off the active start-station one between the same tables). In 2026 the busiest station,
Navy Pier (CHI01747), had 65,081 departures and 64,779 arrivals, a net
flow of -302: it slowly loses bikes.

## The end area: TREATAS instead of USERELATIONSHIP

Power BI does not allow `USERELATIONSHIP` on a table that has row-level security, and Areas has it.

```dax
Trips Ending in Area =
CALCULATE (
    [Trips],
    TREATAS ( VALUES ( Areas[AreaKey] ), Trips[EndAreaKey] ),   -- selected areas become end areas
    REMOVEFILTERS ( Areas )                                     -- drop the start-area filter
)
```

`VALUES ( Areas[AreaKey] )` is evaluated before `REMOVEFILTERS` applies (filter arguments are
computed in the outer context). Security filters are never removed by `REMOVEFILTERS`, so a South
Side manager still sees only trips that started in the South Side, and now learns where they ended.

## Bridging two fact tables through the shared Date table

Weather Daily and Trips are both facts; neither filters the other. A chart with temperature bands
on the axis and plain `[Trips per Day]` would show the same number in every band. This measure fixes
that:

```dax
Trips per Day (by weather) =
AVERAGEX (
    FILTER ( VALUES ( 'Date'[Date] ), NOT ISEMPTY ( CALCULATETABLE ( 'Weather Daily' ) ) ),
    [Trips]
)
```

For each date, `CALCULATETABLE ( 'Weather Daily' )` runs with the date (context transition) and the
temperature band from the axis. It is empty unless that day's weather falls in the band, so only
matching days are averaged. The same pattern drives `Avg Daily Trips (Dry)` and `(Wet)`: in 2025 a
dry day averaged 16,049 trips and a day with rain or snow 11,468, **28.5% fewer**.

## Pearson correlation in DAX

`Temp-Trips Correlation` builds a day-level table with `ADDCOLUMNS` (daily high, daily trips),
drops days missing either value, and computes covariance over the product of the standard
deviations with `SUMX`. Over the whole period the daily high and daily trips correlate at **0.87**.

## Window functions

- `Station Rank` uses `RANK ( DENSE, ALLSELECTED ( Stations[Station Label] ), ORDERBY ( [Departures], DESC ) )`.
- `Trips MoM %` uses `OFFSET ( -1, ALLSELECTED ( 'Date'[Year Month], 'Date'[Year Month Number] ), ORDERBY ( 'Date'[Year Month Number] ) )`,
  guarded with `HASONEVALUE` so it only answers at month level.

## DAX user-defined functions

The model uses compatibility level 1702 and seven DAX user-defined functions
(`functions.tmdl`), documented with `///` JSDoc tags so they show in IntelliSense:

| Function | Used by |
|---|---|
| `Geo.AreaKey ( lat, lng )`, `Geo.AreaName ( key )` | the Stations calculated table; the same bands as `fnAreaKey` in Power Query |
| `Fmt.Change ( ratio )` | "▲ 15.6%" text in KPI cards |
| `Svg.SparkPoints ( axisRef EXPR, measureRef EXPR, width, height )` | sparklines; the `EXPR` parameters are evaluated lazily per month, so any measure can be passed in |
| `Svg.KpiCard ( ... )` | the five KPI cards on the Overview page |
| `Svg.Bar`, `Svg.DivergingBar` | in-cell bars for departures and net flow in the stations table |

## SVG visuals from DAX

The KPI cards and table bars are measures with data category `ImageUrl` that return
`data:image/svg+xml;utf8,<svg ...>`. Two details: every `#` in a colour is encoded as `%23` (a raw
`#` ends the URI), and numbers go through `FORMAT ( x, "0.0", "en-US" )` so a comma locale cannot
write `12,5` into an SVG coordinate. Images are native Power BI, no custom visual is installed.
