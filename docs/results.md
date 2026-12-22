# Results in Power BI Service

Published from an Ubuntu laptop with `tools/publish.py` (Azure CLI sign-in, Fabric and Power BI
REST APIs) to a Power BI Pro trial workspace, on 22 December 2026. No Windows PC and no Power BI
Desktop were used.

| What | Result |
|---|---|
| Publish (Fabric REST API, semantic model + report) | done: workspace "Divvy Portfolio", semantic model and report "Chicago Bike Share" |
| First service refresh (builds the monthly partitions, about 11.5 million trips) | completed in 6 min 16 s |
| Later publish + refresh (the incremental policy reloads the last 2 months) | 46 to 48 s of data refresh, about 62 s end to end |
| Scheduled refresh | set: daily at 06:00 East Africa Time |
| Every measure evaluated against the live model (`tools/check_live.py --measures`) | 57 checked, 0 broken |
| Calculated tables evaluated live (`tools/check_live.py --tables`) | 6 checked, 0 broken; Stations has 3,745 rows and a unique key |
| DAX tests (`tools/run_dax_tests.py --skip-rls`) | 26 passed, 0 failed |
| Row-level security test (`rls_south_manager_2026`) | not run: it impersonates a user, which needs a real account in the tenant |
| Role check in the service (Security → Test as role, South Side analyst) | not done yet; expected 478,940 trips in 2026 |
| Model size (`INFO.STORAGETABLECOLUMNS`) | not measured |
| CI workflow on GitHub | not run yet |

## What the service found that the local checks did not

The static checks passed before the first publish, but the service import and the first live
queries found four problems. Each was fixed in the source and published again.

1. **`///` comments on relationships.** TMDL accepts descriptions on most objects, but the service
   rejected them on relationships. They were removed.
2. **Variable names that clash with DAX.** Variables called `LastDate`, `Id` and `Len` were
   rejected (`LASTDATE` and `LEN` are DAX functions). They are now `LastDataDay`, `ThisStation` and
   `BarLen`.
3. **Memory limit on the Stations calculated table.** `GROUPBY` with `CURRENTGROUP()` over 11.5
   million trips used 1,761 MB against the Pro per-query limit of 1,331 MB. `SUMMARIZE` with
   `COUNTROWS` and `SUM` computes the same table in one scan.
4. **Year-on-year over 23 months.** The KPI cards showed +118.2% because 23 months of data were set
   against the 11 months that have a prior year. Year-on-year now compares only days that have a day
   one year earlier (+15.6%), with two new DAX tests.

Smaller fixes came from looking at the rendered pages: a `%` in KPI card text broke the SVG images
until it was encoded as `%25`; the monthly median card was too heavy for a card and became the
average trip length; the heatmap's hour columns were narrowed so all 24 fit; the stations table
lost a column so it fits without scrolling.

## Screenshots

Cropped from the report in Power BI Service.

| Page | Image |
|---|---|
| Stations and flow | [stations-and-flow.png](images/stations-and-flow.png) |
| About the model | [about-the-model.png](images/about-the-model.png) |
