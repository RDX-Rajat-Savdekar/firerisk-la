# Options: static and offshore heat sources in NRT FIRMS rows (2026-12-26)

For the owner to decide (REVIEW.md finding 1). No pipeline code or table was changed.

## Recommendation

Use **A**, a 375 m point mask from SP type 2/3 history, **but only once that history covers years before the training cut-off**. That history is not on disk, so getting it is a download you would have to approve. Until then, train and evaluate on SP days only (`coverage_daily.stream == "SP"`), where the current filter already works. This does not cover live NRT scoring: for that, A with a short history is the least harmful of the three, and its numbers should be reported as approximate.

## How this was measured

- Data: January 2025 SP files (3 satellites), confidence `n` and `h`, in-grid cells, LA dates.
- NRT was simulated by ignoring `type`. **Truth** is SP `type == 0`: 611 cell-days (equals the shipped table). **Before** (no filter): 905, so 294 are false. Of these, 290 involve type 2 (static) and only 4 are type 3 (offshore) alone: 22 of the 26 type 3 cell-days also have a type 0 detection.
- *Lost* = truth cell-days the filter removes. *Left* = false cell-days that remain.

| filter | rule tested | after | lost | left |
|---|---|---|---|---|
| none | | 905 | 0 | 294 |
| A, location mask | drop detections within 375 m of a type 2/3 detection from Jan 1-6 (before the fires) | 626 | 9 | 24 |
| B, persistence | drop if the cell was detected on 3 or more of the previous 6 days | 722 | 21 | 132 |
| C, land cover | drop detections on LF2024 fuel 91, 92, 93, 98, 99 (urban, snow, agriculture, water, barren) at the point | 669 | 85 | 143 |

Days Jan 7-31 only, which A's mask never saw (before 841, truth 601):

| filter | after | lost | left |
|---|---|---|---|
| A | 617 | 8 | 24 |
| B | 669 | 20 | 88 |
| C | 637 | 77 | 113 |

## What each would wrongly remove

| | A | B | C |
|---|---|---|---|
| truth cell-days lost (cells) | 9 (7) | 21 (17) | 85 (67) |
| type 0 detections removed, of 5,971 | 10 | 71 | 1,439 (24 %) |
| median / max FRP of detections in lost cell-days, MW | 0.8 / 2 | 8.7 / 290 | 2.2 / 131 |
| Palisades area cell-days lost, of 258 | 0 | 6 | 32 |
| Eaton area cell-days lost, of 168 | 0 | 5 | 13 |
| Hughes area cell-days lost, of 66 | 1 | 1 | 1 |

("Area" is a rough box of about 8 km each way around the fire, not a perimeter.)

- **A** removed only weak detections here. It would also hide a real fire starting within 375 m of a known industrial site, and it misses static sources absent from its history.
- **B** removes long-burning fires, the strongest cases included, and keeps every static source seen less often than the threshold.
- **C** removes structure fires: burning buildings sit in fuel 91. It is the wrong tool for a county with a wildland-urban interface.

## Leakage risk

- **A: high if built carelessly, low if dated.** A mask built from all of January looks perfect (375 m: after 583, lost 28, left 0), but it is made from the labels it is scored on. Build it only from data before the training cut-off and freeze it. SP `type` may itself be assigned using later observations (not checked). Apply one definition to both SP and NRT, or the label still changes at the switch.
- **B: no future data, but it couples label and features.** It decides today's label from earlier detections, which are the obvious persistence features, so a model can learn the filter instead of fire. Window and threshold were also picked on this same month.
- **C: yes for dates before 2025** (LF2024 is newer than them; LF2025 holds the January burn scars). Fuel is also a feature, so the model would learn "urban never burns" by construction.

## Other settings tried

| setting | after | lost | left |
|---|---|---|---|
| A, 750 m, Jan 1-6 | 618 | 14 | 21 |
| A, 1000 m, Jan 1-6 | 615 | 15 | 19 |
| A, 375 m, all other days (uses future days) | 595 | 20 | 4 |
| B, 2 of previous 6 | 614 | 80 | 83 |
| B, 5 of previous 6 | 840 | 4 | 233 |
| B, 3 of previous 30 | 665 | 29 | 83 |
| C, water only (98), at the point | 897 | 3 | 289 |
| C, cell's commonest fuel in the same five codes | 547 | 193 | 129 |

The B windows are cut short by the data: nothing before Jan 1 is on disk.

## Limits

- One month, dominated by one extreme event; static sources may vary by season and year.
- Real NRT rows can differ from SP in position and in which detections exist. This was not measured, because no NRT file is on disk.
- A fourth option, an independent industrial site list, was not measured: none was found in this project's `data/`.

## Per day

Cell-days; filtered columns show `after (lost/left)`. `*` marks Jan 1-6, the days A's mask was built from, so A is in-sample there. B has little history on those days.

| date | SP truth | before | A after (lost/left) | B after (lost/left) | C after (lost/left) |
|---|---|---|---|---|---|
| 01-01* | 4 | 10 | 4 (0/0) | 10 (0/6) | 6 (2/4) |
| 01-02* | 0 | 13 | 0 (0/0) | 13 (0/13) | 6 (0/6) |
| 01-03* | 0 | 2 | 0 (0/0) | 2 (0/2) | 2 (0/2) |
| 01-04* | 0 | 6 | 0 (0/0) | 4 (0/4) | 3 (0/3) |
| 01-05* | 1 | 10 | 1 (0/0) | 8 (0/7) | 5 (1/5) |
| 01-06* | 5 | 23 | 4 (1/0) | 16 (1/12) | 10 (5/10) |
| 01-07 | 18 | 31 | 18 (0/0) | 24 (0/6) | 22 (2/6) |
| 01-08 | 229 | 244 | 232 (1/4) | 235 (0/6) | 196 (35/2) |
| 01-09 | 130 | 141 | 130 (1/1) | 131 (1/2) | 118 (17/5) |
| 01-10 | 60 | 71 | 61 (0/1) | 63 (0/3) | 62 (3/5) |
| 01-11 | 51 | 64 | 50 (1/0) | 47 (7/3) | 54 (4/7) |
| 01-12 | 12 | 25 | 13 (0/1) | 9 (5/2) | 17 (2/7) |
| 01-13 | 3 | 19 | 4 (1/2) | 7 (2/6) | 10 (1/8) |
| 01-14 | 2 | 12 | 4 (0/2) | 4 (1/3) | 4 (2/4) |
| 01-15 | 2 | 10 | 1 (2/1) | 1 (2/1) | 5 (1/4) |
| 01-16 | 2 | 18 | 2 (1/1) | 7 (1/6) | 8 (2/8) |
| 01-17 | 0 | 9 | 0 (0/0) | 2 (0/2) | 5 (0/5) |
| 01-18 | 3 | 8 | 3 (0/0) | 5 (0/2) | 3 (3/3) |
| 01-19 | 1 | 13 | 4 (0/3) | 6 (1/6) | 6 (1/6) |
| 01-20 | 0 | 1 | 0 (0/0) | 0 (0/0) | 1 (0/1) |
| 01-21 | 0 | 9 | 1 (0/1) | 3 (0/3) | 5 (0/5) |
| 01-22 | 76 | 76 | 76 (0/0) | 76 (0/0) | 75 (1/0) |
| 01-23 | 7 | 24 | 8 (0/1) | 18 (0/11) | 15 (1/9) |
| 01-24 | 2 | 16 | 4 (0/2) | 9 (0/7) | 8 (1/7) |
| 01-25 | 1 | 11 | 2 (0/1) | 4 (0/3) | 3 (1/3) |
| 01-26 | 0 | 0 | 0 (0/0) | 0 (0/0) | 0 (0/0) |
| 01-27 | 0 | 2 | 0 (0/0) | 0 (0/0) | 1 (0/1) |
| 01-28 | 1 | 8 | 0 (1/0) | 3 (0/2) | 5 (0/4) |
| 01-29 | 1 | 9 | 1 (0/0) | 3 (0/2) | 4 (0/3) |
| 01-30 | 0 | 11 | 2 (0/2) | 7 (0/7) | 6 (0/6) |
| 01-31 | 0 | 9 | 1 (0/1) | 5 (0/5) | 4 (0/4) |
| all | 611 | 905 | 626 (9/24) | 722 (21/132) | 669 (85/143) |
