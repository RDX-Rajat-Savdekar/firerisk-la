# firerisk-la

**For each 1 km square of Los Angeles County: how likely is a satellite fire detection tomorrow?**

[![The January 2025 windstorm, hour by hour, over the county](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/hours.gif)](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/demo/firerisk-demo.mp4)

| ▶ [Watch it work, 1 minute](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/demo/firerisk-demo.mp4) | ▶ [The idea explained, 2 minutes, with sound](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/demo/firerisk-explainer.mp4) |
|---|---|
| [![Play the demo](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/watch-demo.png)](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/demo/firerisk-demo.mp4) | [![Play the explainer](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/watch-explainer.png)](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/demo/firerisk-explainer.mp4) |

## Tested on the real Palisades fire

Blue is what satellites saw burn, brown is the model.

![The simulator against the real Palisades fire: blue is what satellites saw burn](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/palisades.png)

## Start a fire, watch 10 simulations

Darkest is where the fire arrives first.

![A simulated fire growing hour by hour](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/spread.gif)

## Where town meets wild land

![Every square as wild land, town edge or city](https://cdn.jsdelivr.net/gh/RDX-Rajat-Savdekar/firerisk-la@9240181bdc650cb27b641a5259c318f77c41aa59/docs/media/town-edge.png)

## The honest result

**A simple 1970s formula beat my trained models when it mattered.** Share of newly burning squares found in the riskiest 5%:

```mermaid
xychart-beta
  x-axis ["Fosberg index", "Fire here lately", "LightGBM", "Blend of 3", "Logistic"]
  y-axis "Found, %" 0 --> 60
  bar [58, 15, 15, 14, 9]
```

75 days of one year, and two days hold 56% of those squares, so this can still change. The fire simulator beats a plain ring only slightly:
0.11 against 0.09 overlap with nine real fire windows. All numbers and limits: [RESULTS.md](RESULTS.md).

## How it fits together

```mermaid
flowchart LR
  A[NOAA forecast<br>made the day before] --> P[(One table<br>10,995 squares)]
  B[NASA satellites<br>fires seen] --> P
  C[LANDFIRE<br>fuel and terrain] --> P
  P --> M[Models and<br>simulator] --> T[Tested on<br>real fires] --> W[Map]
  P --> W
```

The phone app and the merged fire records live in [fire-ledger](https://github.com/RDX-Rajat-Savdekar/fire-ledger).

## The basics

```bash
uv sync
uv run pytest -q                                    # small made-up data, no download
uv run uvicorn --factory firerisk.api:create_app    # the map, once the data is there
```

The data (about 0.9 GB) is not in the repository: [how to rebuild it](docs/RUN.md).

| Decision | Why |
|---|---|
| Weather comes from a forecast made the day before | Otherwise the model peeks at the future |
| Split by date, never at random | Random splitting made a model look about ten times better |
| Missing is never zero | A cloud gap is not "no fire" |
| Keep the simple index as the rival to beat | A model that loses to it is not worth running |
| 10 simulations, not one | One line on a map looks more certain than it is |

Every choice with its alternatives: [DECISIONS.md](DECISIONS.md). Known problems: [REVIEW.md](REVIEW.md). Slides: [docs/slides.html](docs/slides.html).

**Not for safety decisions.** The simulator does not burn buildings, throw embers or model firefighting. It uses
[pyretechnics](https://pypi.org/project/pyretechnics/) under EPL 2.0 with the Commons Clause, which does not allow selling it.
Map: MapLibre GL, OpenFreeMap, © OpenMapTiles, data from OpenStreetMap.

My code is under the [MIT licence](LICENSE). Libraries (pyretechnics above all), map data and source data keep their own terms.
