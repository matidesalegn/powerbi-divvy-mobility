# Model design: the data modelling concepts, one by one

This page walks through the semantic model concept by concept: what the concept is, where it
appears in this model, and why. Where a concept does not fit the bike share data, it says so and
why, rather than forcing it in.

```
                     ┌──────────┐      ┌────────────────────┐
                     │   Date   │◄─────┤   Weather Daily    │  fact: one row per day
                     └────▲─────┘      └────────────────────┘
                          │
 ┌────────────┐      ┌────┴─────────┐      ┌──────────────┐
 │    Time    │◄─────┤    Trips     ├─────►│   Stations   │  start: active
 └────────────┘      │ one row per  ├ ─ ─ ►│ (from fact)  │  end: inactive (dashed)
 ┌────────────┐      │    trip      │      └──────▲───────┘
 │Trip Profile│◄─────┤ ~11.5M rows  │             │
 │   (junk)   │      └────┬─────────┘      ┌──────┴──────────────┐
 └────────────┘           │                │ Station Active Days │  factless fact
                     ┌────▼─────┐◄─────────┤  station x day      │
                     │  Areas   │          └─────────────────────┘
                     │  (RLS)   │  ◄ ─ ─  Area Access (security bridge, read by the role in DAX)
                     └──────────┘
```

Every arrow points from the many side to the one side and filters one way, from the dimension to
the fact.

## Fact and dimension tables

Facts hold events and measurements; dimensions hold the descriptions you filter and group by.

| Table | Kind | Grain (one row is...) | Rows |
|---|---|---|---|
| Trips | Transaction fact | one bike trip | about 11.5 million (24 months) |
| Weather Daily | Periodic (daily) observation fact | one day at O'Hare | about 700 |
| Station Active Days | Factless fact | one station on one day with at least one departure | about 545,000 |
| Date | Dimension | one calendar day | 730 |
| Time | Dimension | one minute of the day | 1,440 |
| Stations | Dimension (built from the fact) | one station id, plus one "Dockless" member | about 3,700 |
| Areas | Dimension (role-playing, secured) | one city area band | 7 |
| Trip Profile | Junk dimension | one combination of four flags | 32 |
| Area Access | Security bridge | one user-to-area grant | 6 sample rows |

## Grain of a fact table

The grain is the first decision and everything else follows it. Trips keeps the finest grain the
source offers, one trip, so any total can be rebuilt. Two details make that grain hold:

- The same ride can appear in two monthly files (35 rides did). Power Query removes duplicate
  `ride_id`s inside each partition, and each partition reads both files that can hold its rides.
- Trips under 60 seconds, over 24 hours or without an end point are dropped (313,760 of
  11,798,777 raw rows), following Divvy's own guidance. Measures never have to remember to
  exclude them.

Weather Daily is at a coarser grain (a day). It is a separate fact rather than columns on Trips,
because copying the day's weather onto 30,000 trips a day repeats it and invites wrong sums.

## Star, snowflake and galaxy schemas

- **Star:** each fact joins straight to flat dimensions. The core of this model is a star around
  Trips.
- **Snowflake:** a dimension that joins to another dimension (Station → Area → ...). Stations do
  sit in areas, but the area is stored as a plain attribute on Stations (`Station Area`) rather than
  a relationship from Stations to Areas. A Stations → Areas relationship would give Areas two paths
  to Trips (directly and through Stations), which Power BI treats as ambiguous, and it would make
  row-level security harder to reason about. So the model stays a star.
- **Galaxy (fact constellation):** several facts share conformed dimensions. Trips, Weather Daily
  and Station Active Days all use the same Date table; Trips and Station Active Days share Stations
  and Areas. One date slicer filters all three facts consistently.

## Model layer and visual layer

All logic lives in the model: 55 measures in one `_Measures` table, organised in display folders
(volume, duration, time intelligence, stations, weather, labels, SVG visuals). The report holds no
calculations of its own, only bindings and formatting, so every visual on every page agrees, and
the same numbers are available to anyone who connects to the model from Excel or another report.
Implicit measures are switched off (`discourageImplicitMeasures`) and so is auto date/time.

## Merge versus relationship

- **Merge** (a join in Power Query, done once at refresh): US federal holidays are merged into the
  Date table, because a holiday is simply a property of a day. The result is one wider dimension.
- **Relationship** (a link the engine follows at query time): Weather Daily is related to Date
  rather than merged into it. Weather is measured, has its own grain and quality flags, and is
  analysed on its own (precipitation totals, wet-day counts).

Rule of thumb used here: merge when the extra columns describe the dimension and never change its
grain; relate when the data is its own set of facts.

## Cardinality

Every relationship is many-to-one: many trips per day, per station, per area, per profile. Keys
on the one side are unique by construction (the Date and Time tables are generated; Stations is
grouped by id; Areas and Trip Profile are fixed lists). There are no many-to-many relationships.

## Filter direction

Every relationship filters one way, from the dimension to the fact. Two-way filtering is never
needed: where a question crosses two facts (trips on wet days), a measure answers it through the
shared Date table instead (see the DAX notes). Single direction keeps results predictable and
keeps row-level security from leaking through a back door.

## Active and inactive relationships

A trip has two stations. Trips relate to Stations twice:

- `Trips[StartStationId] → Stations[StationId]`: **active**, so slicing by a station counts
  departures by default.
- `Trips[EndStationId] → Stations[StationId]`: **inactive** (only one path between two tables can be
  active). The `Arrivals` measure switches it on for one calculation:
  `CALCULATE ( [Trips], USERELATIONSHIP ( Trips[EndStationId], Stations[StationId] ) )`.

`Net Flow` (arrivals minus departures) then shows which stations fill up and which run empty, the
question a rebalancing team asks every morning.

## Role-playing dimensions

A dimension that plays more than one role for the same fact. Here:

- **Stations** plays start station and end station (above).
- **Areas** plays start area and end area. Start area is the active relationship. The end area
  cannot use `USERELATIONSHIP`, because Areas carries row-level security and Power BI does not
  allow `USERELATIONSHIP` on a secured table. `Trips Ending in Area` uses `TREATAS` instead, a
  virtual relationship that maps the selected areas onto `Trips[EndAreaKey]` at query time.
- **Date** could play start date and end date. It does not, on purpose: 99.5% of trips end on the
  day they start, so a second date role would add complexity for almost no analytical value.

The alternative to one table with two relationships is two copies of the dimension (Start Station,
End Station). Copies let a report filter both at once; one table with `USERELATIONSHIP` keeps the
model smaller and the station list in one place. This model picks the single table.

## One-to-one relationships

There is no one-to-one relationship, and that is a choice. Weather Daily has exactly one row per
date, so its relationship to Date could have been set as one-to-one. Power BI makes one-to-one
relationships filter both ways, and a two-way filter between a dimension and a fact is what this
model avoids. Setting it as many-to-one (single direction) gives the same results for every
question asked here. If two tables were truly one-to-one and both descriptive, the better answer
would usually be to merge them.

## Dimensions hidden in facts

Divvy publishes no station list next to the trip files: station ids, names and coordinates live
only inside the trip rows, and the same id appears with up to three spellings of its name (for
example "Navy Pier" and "NAVY PIER"). The Stations table pulls this dimension out of the fact:

- one row per station id, from both the start and end columns;
- the name used on most trips, plus a unique label with the id, because a few names belong to more
  than one station;
- the average of the rounded trip coordinates as the station's position.

It is a calculated table. The first version used `GROUPBY` with `CURRENTGROUP()`, which avoids
context transition. In Power BI Service it went over the Pro per-query memory limit (1,761 MB used
against a 1,331 MB limit) because `GROUPBY` keeps every row of the group in memory. The published
version groups with `SUMMARIZE` and plain aggregations (`COUNTROWS ( Trips )`,
`SUM ( Trips[StartLat] )`), which the engine computes in one scan without holding the rows, and
there is no `CALCULATE` in it, so it still has no circular dependency on the relationships that
point at it. The area of each station is written out inline with `SWITCH` instead of calling the
`Geo.AreaKey` function. It is rebuilt at every refresh, which costs one pass over the fact table in
memory instead of a second download of every file. In the service it has 3,745 rows, with a unique
key (checked by `tools/check_live.py --tables`).

## Junk dimension

Four low-cardinality flags describe a trip: rider type (member or casual), bike type (classic or
electric), docking pattern (station to station, station to dockless, and so on) and round trip
(yes or no). Four text columns on 11.5 million rows would be four dictionaries and four slicers'
worth of clutter. The Trip Profile junk dimension holds all 32 combinations, and the fact carries
one small integer key computed in Power Query:
`1 + rider*16 + bike*8 + docking*2 + roundTrip`. Combinations that cannot happen (a classic bike
left away from a dock) stay in the table, flagged `Is Possible = FALSE`, so the key formula stays
simple and complete.

## Multiple fact tables, bridge and shared dimensions

- **Shared (conformed) dimensions:** Date is shared by all three facts; Stations and Areas by Trips
  and Station Active Days. A measure can divide trips by active station-days because both facts see
  the same station and the same day.
- **Bridge table:** Area Access says which user may see which areas. A user can have several areas
  and an area several users, so this is a many-to-many mapping. It has no relationship in the model;
  the dynamic role reads it in DAX. This avoids a bidirectional many-to-many relationship, the usual
  alternative, which is slower and easier to get wrong.
- A product-style bridge (for example trips with several riders) does not exist in this data: a
  trip has exactly one rider type and one bike.

## Special fact types

| Type | In this model |
|---|---|
| Transaction fact | Trips: one row per event, fully additive |
| Periodic snapshot / observation | Weather Daily: one row per day per station, values measured at that grain; temperatures are averaged, never summed |
| Factless fact | Station Active Days: no numeric column at all; it records that a station was in use on a day. `Active Stations` counts it, and `Trips per Active Station Day` divides by it |
| Accumulating snapshot | Not used. It fits processes with milestones (order placed, packed, shipped, delivered). A bike trip has only a start and an end, already on one row |
| Aggregate fact | Not used. The model is small enough for Import mode on Pro, and user-defined aggregations need DirectQuery tables, which this source cannot serve |

## Row-level security (RLS)

Security filters Areas, and through the start-area relationship, Trips and Station Active Days.

| Role | Rule | Sees |
|---|---|---|
| South Side analyst | `Areas[AreaKey] IN { 5, 6 }` | South Side and Far South Side |
| Central analyst | `Areas[AreaKey] = 3` | Central (Loop and Near North) |
| Area manager (dynamic) | `Areas[AreaKey] IN CALCULATETABLE ( VALUES ( 'Area Access'[AreaKey] ), 'Area Access'[UserPrincipalName] = USERPRINCIPALNAME () )` | whatever Area Access lists for the signed-in user |

Weather and the station list are public data and stay unfiltered. A secured user still sees where
their own trips end (through `TREATAS`), because the security filter on Areas keeps applying to the
start area. The sample users in Area Access are fictitious (`contoso.example`); in Power BI Service
the roles are tested with **Security → Test as role**. The DAX test file has one RLS test, which
impersonates a user through `EffectiveUserName`; it needs a real account in the tenant, so it has not
run. The role check in the service (South Side analyst, expected 478,940 trips in 2026) is still to do.

## Areas: an honest approximation

Chicago's 77 official community areas would be the right geography, but the city's boundary file
was not reachable from the build machine, and a spatial join inside Power Query would not run in
the service. The model uses six latitude and longitude bands (Far North, North, Central, West,
South, Far South), defined the same way in Power Query (`fnAreaKey`), DAX (the `Geo.AreaKey` function and the
Stations table) and the Python reference pipeline. The report and the README call them approximate bands.
