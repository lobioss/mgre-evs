# EV Station Data GitHub Action

## What it does

* Runs manually (`workflow\_dispatch`) or daily at 05:00 Thailand time (cron `0 22 * * *` UTC).
* Fetches the JSON endpoint configured in the `EV\_STATIONS\_SOURCE\_URL` repository variable.
* Validates the response before replacing existing files.
* Writes raw JSON, normalized JSON and sync metadata under `data/ev-stations/`.
* Commits changes to the repository if the data changed.

## Enable the workflow

1. In GitHub: Settings → Secrets and variables → Actions → Variables.
2. Add repository variable `EV\_STATIONS\_SYNC\_ENABLED` with value `true`.
3. Add repository variable `EV\_STATIONS\_SOURCE\_URL` with the authorized JSON endpoint URL.
4. Ensure Actions are enabled and the workflow has permission to write repository contents.
5. Run Actions → Update EV Stations → Run workflow.

Until the variable is set to `true`, the workflow intentionally stops before making a request.

## Output files

* `data/ev-stations/stations.raw.json` — original response, preserved.
* `data/ev-stations/stations.normalized.json` — normalized records.
* `data/ev-stations/metadata.json` — source dates, fetch time and counts.

## Data mapping

Array positions are 1-based:

* 1 name
* 2 province
* 3 address
* 4 max power (numeric when supplied)
* 5 connector count (numeric when supplied)
* 7 tentative DC indicator (`has\_dc\_candidate`, not confirmed)
* 8 provider
* 10 latitude
* 11 longitude
* 6, 9, 12, 13 retained in `unmapped\_fields` without guessing their meaning.
* Full original row retained in `raw\_record`.

The mapping is based on the supplied JSON snapshot. Verify it against current source documentation before production use.

