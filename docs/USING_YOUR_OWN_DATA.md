# Running grid-engine on your own network

Planning models are usually Critical Energy/Electric Infrastructure Information (CEII), so they can't be shared. They
don't need to be. Everything below runs on your own machine, reads your own files, and writes its results locally.
Nothing is uploaded anywhere.

## What you need

| Input | Formats | Notes |
|---|---|---|
| Network model | PSS/E RAW (v33 to v35), CGMES, UCTE, PowerFactory (via [PowSyBl](https://www.powsybl.org/)), or MATPOWER | Your bus numbers and circuit ids are kept, so your contingency file maps exactly. Three-winding transformers and HVDC lines are not handled yet: the loader stops and says so rather than guessing. |
| Authorized contingencies | PSS/E `.con` (`OPEN/TRIP/DISCONNECT BRANCH ... FROM BUS i TO BUS j CIRCUIT c`, `DISCONNECT BUS n`), or CSV (`name, from_bus, to_bus, ckt`) | Anything the engine can't model yet (generator or load trips, switched-shunt and HVDC actions) is listed in the report, never silently dropped. |
| Queue requests | CSV: `name, bus, mw, kind` (`kind` = `gen` or `load`) | Your bus numbers. |

## Commands

```bash
pip install -r requirements.txt pypowsybl

# every request's AC capacity, the best cluster answer and first-come, each re-checked in full AC
python bench/utility_study.py --network model.raw --con authorized.con --requests queue.csv --season summer_peak

# certify-or-defer, once per network and season: N sampled buses x {gen, load} through full AC and DC
python bench/utility_study.py --network model.raw --con authorized.con --requests queue.csv \
       --calibrate 200 --cod cod_summer.json --delta 0.05

# then every new queue: certify the requests the screen can, send the rest to the full AC study
python bench/utility_study.py --network model.raw --con authorized.con --requests queue.csv --cod cod_summer.json
```

## What the outputs mean, and what they don't

- **Capacities and cluster answers** are AC power-flow results against exactly the contingencies you listed, with the
  ratings in your model (RATE_A). Every final answer is re-checked in full AC before it is reported.
- **Certify-or-defer** certifies "fits" only when a calibrated fraction of the linear (DC) capacity covers the request.
  The fraction is a split-conformal lower bound from your own calibration rows, so for a new request like those rows,
  the chance of overpromising is at most `delta`. A calibration never carries over to another network (on test grids
  it failed badly when it did), and it can come out as zero, meaning the linear screen can't be trusted on that network
  and season and every request goes to the full study. That is the screen working as intended.
- **Speed-ups** are compute: AC power-flow solves and wall time on the same inputs. How long a real study takes also
  depends on people, data and restudies, which this does not model.
- Results so far are on public and synthetic grids (IEEE, Texas A&M ACTIVSg). A run on a real model is the step that
  needs you.
