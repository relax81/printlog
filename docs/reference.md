# printlog – reference

Technical details for people who want to feed printlog from their own automation or use its HTTP API.
The overview, installation and configuration are in the [README](../README.md).

*Deutsch: Diese Referenz gibt es nur auf Englisch; Feldnamen und Adressen sind in beiden Sprachen dieselben. Die
Export-Adressen heißen unabhängig von der Sprache `export/<id>/bon-kunde.png`, `bon-intern.png` und `etikett.png`.*

## The printlog event

If you want to feed printlog from something other than the blueprint, fire an event of type `printlog` with these fields:

| Field | Phases | Meaning |
|---|---|---|
| `phase` | all | `start`, `stop` or `final` |
| `printer` | all | Short key of the printer |
| `status` | stop | `finish` or `failed` |
| `energy_kwh` | all | Current meter reading in kWh (empty without plug) |
| `price` | stop, final | Price per kWh (empty = printlog reads `PRICE_ENTITY`) |
| `task_name`, `printer_name`, `printer_start_time`, `progress`, `weight_g` | start, stop | Job details |
| `materials` | start, stop | JSON list `[{slot, name, type, color, grams}]` |
| `gcode_plate`, `gcode_file` | start, stop | `…_gcode_filename` (plate number) and `…_gcode_file_downloaded` (print file), used to recognise models |
| `bed_type`, `bed_temp` | start, stop | Build plate (`…_print_bed_type`, e.g. `textured_plate`) and target bed temperature (`…_bed_target_temperature`), for the power statistics |
| `image_entity` | start, stop | Image entity of the cover picture |
| `status_entity`, `energy_entity`, `prefix`, `ams`, `ext` | start, stop | Entities printlog stores in its printer settings |

`final` is sent after the cool-down; its meter reading is used for the kWh. Without `final` within 20 minutes,
printlog closes the print with the reading from `stop`.

Pauses of any length are fine: the blueprint sends `start` again when the print resumes, and printlog uses
`printer_start_time` to recognise it as the same print (no new row). If `stop` arrives without a `start`, printlog takes
the meter reading at `printer_start_time` from the HA history, so the print still gets its kWh (rows from the last
7 days that missed this are repaired on the next connection to HA).

## What happens per print

| Phase | When | What printlog does |
|---|---|---|
| `start` | Status changes to `running` (also after a pause, not from offline) | Create the row, remember the meter reading, fetch the cover image |
| `stop` | Status changes from `running`/`pause`/`prepare` to `finish`/`failed` | Finished or failed, remember meter reading and progress |
| `final` | Power below standby (cool-down over, max. 5 min) + 70 s | kWh = end − start, cost = kWh × price |

Special cases:

- **Container off or connection lost** (redeploy, restart): after every connect printlog reads the history of the print
  status and meter sensors (since the last connection, max. 7 days) and replays missed `start`/`stop` by the same rules as
  the automation. Events already recorded are not created twice, prints in the trash are not brought back.
- **No `final` within 20 min**: the print is closed with the reading from `stop`.
- **Pauses** of any length (inserting magnets, checking the plate, a short error while preparing): the blueprint sends
  `start` again when the print resumes; printlog recognises the same print by `printer_start_time` and adds no new row.
- **New start without an end before** (different start time): the old row becomes *incomplete*.
- **End without a start**: printlog creates the row at the end and takes the meter reading at the printer's start time
  from the HA history. Only if that fails too, it stays *incomplete* without kWh; such rows of the last 7 days are
  repaired on the next connection.
- **Plug offline or meter reset**: no kWh, a hint on the row; with a fixed wattage the energy is estimated.
- **Failed prints** get their own row *failed*, filament only up to the point of the failure.

## HTTP API

- `GET /health` – 200 when connected to Home Assistant, otherwise 503
- `GET /api/jobs` – prints as JSON (filters as in the UI, e.g. `?printer=x1c&month=2026-11`, plus `limit`, `offset`)
- `GET /api/summary` – totals overall and per printer
- `GET /api/version` – running version (`version`, PR `number`, `commit`, `date`, `subject`, `built`)
- `GET /export.csv` – CSV export (filters as in the UI, e.g. `?month=2026-11&printer=x1c`)
- `GET /backup.zip` – full backup as ZIP
- `POST /api/jobs/{id}` – update task_name, customer_id, quantity, job_note
- `POST /api/customers/assign` (`ids=1,2,3`, `customer_id` or empty for none, or `new_name`) – set the customer of several prints;
  answers with the previous customer per print (`prev`) for undo; a print in a project changes the project
- `POST /api/locations/assign` (`ids=1,2,3` or `acc={id}`, `location_id` or empty for none, or `new_name`) – set the
  storage location of prints or of one accessory; answers with `prev` for undo
- `GET /loc?c=XXXX`, `GET /item?c=XXXX` – page of a location (L-XXXX) or an accessory (A-XXXX) at a fixed address; `GET /loc?id={id}`
  redirects to the fixed address of a location
- `POST /storage/item/photos` (multipart: `id`, `photo`, or `remove=1`) – set or remove the photo of an accessory
- `GET /loc?c=XXXX&scan=1` – a location in the mode *What are you taking out?*; `GET /go?q=L-XXXX&s=1` (the label's QR code)
  redirects there
- `POST /api/locations/{id}/take` (JSON: `customer_id` or `new_name` or none, `how` = `paid`/`open`/`gift`, `handed`,
  `amount`, `items` [{`id`, `qty`, `price`}], `acc` [{`id`, `qty`}]) – give stock away or book it out and take accessories
  from stock; `POST /api/locations/{id}/pickup` (JSON: `customer_id`, `how`, `amount`, `items` [{`id`, `qty`}]) – hand over
  what is ready for a customer; both answer with `undo` for `POST /api/locations/undo`
- `GET /export/loc/{XXXX}.png` (`size=s` narrow, `dl=1` download), `GET /export/lagerorte.pdf` (`ids=1,2`) – location labels
- `GET /export/item/{XXXX}.png` (`size=s`, `dl=1`), `GET /export/zubehoer.pdf` (`ids=1,2`) – accessory labels (QR opens `item?c=…&scan=1`)
- `POST /api/jobs/{id}/photos` – upload a photo (multipart field `photo`; `?back=order?id=…` or `models…` returns there)
- `GET /export/order/{id}.pdf`, `GET /export/job/{id}.pdf` (`prices=0` without prices, `costs=raw` raw costs, `costs=both` both, `status=0` without payments and hand-overs), `GET /export/model/{id}.pdf` – report for an order, a print/project or a model
- `POST /api/jobs/{id}/delete`, `POST /api/jobs/delete` (`ids=1,2,3`) – move to trash
- `GET /export/{id}/bon-kunde.png`, `bon-intern.png`, `etikett.png` – share exports (customer receipt, internal receipt, label with QR code); the old `kosten.pdf` redirects to the report
- `POST /api/projects` (`ids=1,2,3`, `name`, `customer_id`, `quantity`; or `mode=add&into={id}`) – group prints into a project
- `POST /api/projects/{id}/add` (`ids`), `POST /api/projects/{id}/dissolve`, `POST /api/jobs/{id}/unproject` – add, ungroup, remove one print
  (in `/api/jobs` a project is a row with `kind: "project"`; its prints carry `project_id`)
- `POST /api/calc/ocr` (image as request body) – read a screenshot (Bambu Studio slicing result or MakerWorld profile);
  `POST /api/calc/link` (JSON `{"url": …}`) – print profiles of a MakerWorld model page; `POST /api/calc/quote` (JSON with
  `plates`, `sets`, `pieces`, `printer`, `margin` …) – costs per printer and price, as used by the calculator
- `GET /api/share/v1`, `GET /api/share/v1/extract.js`, `POST /api/share/v1` (`url`, `text`, `t`, `img`, `d`) – stable
  interface of the Android share app: connection test, the page-reading script (also used by the bookmark button), and
  saving an idea; answers `{"open": "ideas?open=…"}`, the page the app opens next
- `GET /api/shipments` (`show=offen` not yet delivered, `show=zugestellt` delivered) – parcels as JSON: `id`, `customer`,
  `carrier`, `tracking`, `tracking_url`, `status`, `shipped`, `delivered`, `detail`, `items`, `pieces`
- `POST /api/shipments/{id}/status` (form or JSON: `status` = `sent`/`transit`/`out`/`delivered`/`problem`, optional `detail`)
  – set the delivery status of a parcel, e.g. from a Home Assistant automation with a parcel-tracking integration;
  `delivered` remembers the time
- `POST /api/shipments` (`customer`, `pick` per print id, `qty_{id}`, `carrier`, `tracking`, `cost`, `when`, `note`, or
  `into={id}` to add to an existing parcel) – ship several items in one parcel

There is no authentication in printlog itself. Keep it on your local network or put it behind a reverse proxy with access control.

## Barcode scanner (MQTT)

printlog connects to an MQTT broker (MQTT 5, no TLS) as set under *Settings → Scanner* and subscribes to
`<prefix>/+/scan` (QoS 1) and `<prefix>/+/health`. The default prefix `scanbridge` matches the
[scanbridge](https://github.com/slastra/scanbridge) firmware. Only one program may answer scans.

**Scan** (`<prefix>/<device>/scan`): `{"seq": 41, "id": "<device>", "code": "<scanned text>", "uptime_ms": 11840}`.
A plain-text payload counts as the code. A repeated `seq` from the same device is ignored (QoS 1 redelivery).

**Codes**

| Code | Kind |
|---|---|
| `https://api.myfilametrics.com/api/qr-codes/by-resource/<spools\|filaments\|locations>/<uuid>` | Filametrics QR (newer form): type and ID are in the address, no QR lookup needed; then like below (spool → its roll, location → destination) |
| `https://app.myfilametrics.com/qrcodes/<uuid>` | Filametrics QR, resolved via `GET /api/qr-codes/{uuid}` (cached): roll (item), spool (item: the roll on it, `GET /api/spools/{id}`), location or printer (destination) |
| `A-XXXX` | printlog accessory (item) |
| `PL-XXXX` | printlog print (item) |
| `L-XXXX` | printlog location (destination) |

printlog addresses such as `…/go?q=L-XXXX&s=1` (the label QR codes) work too. Scan the item, then the destination
within 60 seconds. A Filametrics roll is moved with `PATCH /api/filaments/{id}` (`location_id`) after reading its current
location for undo; accessories and prints are moved in printlog. If the destination is a printer whose slots are all taken, Filametrics
refuses the move ("Printer has no available slots for filaments"); printlog reports it as `printer_full` (red LED, log).
A dry run does not ask Filametrics, so it cannot show this.

**Empty spool:** a spool without a roll (`GET /api/spools/{id}`: no `filament`) is a refill target. Scan it and then the refill filament (or the other way round, within 60 s): `PATCH /api/spools/{id}/swap-filament` with `new_filament_id`. A spool that already has a roll is never overwritten (`spool_full`). Switch *Fill empty spools* (*Settings → Scanner*, default on); off = an empty spool is refused (`empty_spool`) as before. Not undoable from the log. Filament never goes to a printlog location and vice versa.

**Verdict** (to the device's MQTT 5 response topic with its correlation data, otherwise `<prefix>/<device>/verdict`):

```json
{"seq": 41, "result": "ok", "reason": "moved", "dry": false,
 "color": "#00c800", "brightness": 40, "blink": 2, "sustain": 3000}
```

`result` is `ok`, `wait` (item recognised, waiting for the destination) or `error`; `reason` is one of `moved`, `dry`,
`same`, `wait`, `unknown`, `not_found`, `no_item`, `timeout`, `fm_target`, `pl_target`, `empty_spool`, `fm_nokey`,
`fm_net`, `fm_api`, `printer_full`, `wait_refill` (empty spool, orange LED + `"beep": "info"`), `loaded`, `dry_load`, `spool_full`. `color`/`blink`/`sustain` drive the scanbridge LED (green 3 s, violet for the 60 s window, red until
the next scan); errors also carry `"beep": "error"` for the optional piezo on the scanbridge firmware (good scans stay silent, the scanner beeps itself); other hardware (LED strip, buzzer) can use `result` and `reason`. In *Off* mode printlog does not
connect; in *Dry run* it answers as if it had moved (`"dry": true`) but changes nothing.

**Health** (`<prefix>/<device>/health`): `battery_pct` (scanner) and `bridge_mv` (ESP) are shown under *Settings → Scanner*.

Test without hardware:

```sh
mosquitto_sub -h <broker> -u <user> -P <password> -t 'scanbridge/+/verdict' -v
mosquitto_pub -h <broker> -u <user> -P <password> -t scanbridge/test/scan -m '{"seq":1,"id":"test","code":"A-XXXX"}'
mosquitto_pub -h <broker> -u <user> -P <password> -t scanbridge/test/scan -m '{"seq":2,"id":"test","code":"L-XXXX"}'
```

Or use *Test scan* on the scanner log page (`/scanner`).

