# printlog

**[English](#english) · [Deutsch](#deutsch)**

---

<a id="english"></a>

## English

**A print history for your Bambu Lab printers, with evaluation and real costs, fed by Home Assistant.**

printlog is a small self-hosted web app that records every print automatically: when it ran, on which printer, what it
printed, how much filament from which AMS slot, how much electricity it used and how it ended. On top of that history
you get statistics, a calendar, photos and notes, and an exact cost calculation per print, with orders, customers,
payments and storage if you need them. It runs as a single Docker container next to Home Assistant and never talks to
the Bambu cloud. The interface is in **English and German**, **light and dark**, and works on the phone.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/prints.png"><img src="docs/screenshots/en/prints.png" alt="printlog: list of prints"></picture>

> **About this project:** printlog is built for my own setup (Bambu Lab printers, Home Assistant, a few smart plugs)
> and will stay tailored to it. You are welcome to use it as it is. If you want to change it substantially, please
> **fork it** and make it your own; larger feature pull requests will most likely not be merged. Bug reports and small
> fixes are welcome.

### Contents

[Features](#features) · [Screenshots](#screenshots) · [How it works](#how-it-works) · [Requirements](#requirements) ·
[Installation](#installation) · [Configuration](#configuration) · [Updating](#updating) ·
[Troubleshooting](#troubleshooting) · [Reference (event, API)](docs/reference.md)

### Features

**Print history**

- **Automatic log** of every print: start, end, duration, status (finished / failed / incomplete), printer, cover image,
  filament per AMS slot with colour, kWh, build plate and bed temperature. Prints missed during a restart are replayed
  from the Home Assistant history; multi-colour prints without grams per tray are estimated from the spool levels.
- **Find anything again** – live search (name, material, customer, notes, links, PL number), filter chips, and the views
  *Table*, *Gallery*, *Calendar*, *Open* and *Payments*. In the table, several prints of the same open order collapse
  into one 📋 order row (printers, time, cost, *2 running · 1 done*); click the row to expand the prints, the title opens the order; a single order print
  carries the order as a tag.
- **Your own details** – photos from the phone camera (or pasted with Ctrl+V on a computer), notes, MakerWorld / Printables links (also as a pill at the top of the print page), a local folder link (also on each order position, shown in the collection), a short
  PL number per print (`PL-7K3Q`). Your own photo becomes the main image instead of the slicer view (for a set of several
  models it stays with the order, the parts keep their slicer view). Wrong filament or 0 g reported? Correct it under *Edit*.
- **Pen & cut jobs are skipped** – if the printer reports a pen/cutter/laser tool (or a laser material) and the job has no layers and no filament weight, printlog moves it to the trash instead of logging it as a print. Anything with layers or grams is always kept.
- **Models** – prints of the same design are grouped automatically in the background (name, cover image, print file,
  plate, weight); they drive estimates and order matching. No menu item any more: you see them as cards in the
  📚 Collection, and each has its own page (photos, plates, all prints, orders, links, design time).
- **Failed prints** – cause, what the customer pays (nothing / a share / full), reprint link, and partial failures when
  only one part of a plate went wrong.
- **To do** (🔔) – one page with a *Just printed* card per new print that has no clear order (order, customer, quantity, labour and
  location pre-filled, one tap to apply) and the open questions (reprint? – with the original
  failed print shown as a tile –, which order? cause missing?). The bell only counts what would otherwise go wrong
  (stock booking, order choice, backup); every question type can be switched on or off in Settings → Bell (hidden, never deleted).

**Orders and planning**

- **Orders board** – *Open / In progress / Done · to bill*, customer orders on top, 🏠 private ones below, priorities
  (🔥 urgent, 💤 when there's time) and ⏸️ *Waiting* (e.g. for filament).
- **New order** from a **slicer file** (.gcode.3mf / .gcode), a **screenshot**, a **MakerWorld link** or by hand: plates,
  print time, grams, printer per plate and a price suggestion. 🎁 *Gift* for orders without a price. An agreed price
  is always the total; if the quantity changes later, the price tile offers *same price per piece* or *keep*.
  Customer, due date, title, note, agreed price and gift are changed right where they are shown on the order page
  (tap the chip, the ✎ or the note; *🎁 Gift?* sits next to the due date, and next to the customer on a print's page); the order cards on the board show the note.
- **Plates and parts** – prints are assigned to the open plates of an order automatically (if the printer reports a
  plate number that does not match the weight – e.g. Bambu Studio reordered the plates after switching printers – the
  print counts on the plate whose weight fits, marked ⚖); a table *part × set* shows
  done, running, open or *from stock*; ＋/− next to a part prints it extra times (e.g. spares to pack in). Shared parts come from stock, labour can be added for the whole order, and the
  page compares the estimate with the actual cost.
- **One list per order** – each item shows its prints right below it; a print's name always opens the print.
  ✂ on a print with several pieces hands pieces to **another order** (open or billed) or into **stock**, e.g. two heads
  on one plate for two customers. Each order counts and pays only its pieces.
- **Calculate up front** – costs and price for all your printers before anything is printed.
- **Printer timeline** (*Calendar → Printers*) – which printer runs when, when it is done, plates of the orders you
  scheduled with 📅 (⚑ menu on the order) queued behind it, idle printers and plates that would miss the due date. A slim
  status bar on top of *Prints* shows each printer's “done ~14:20” or “idle” and links there.
- **Collection** (Orders → 📚 Collection) – everything you want to (re)print as cards: ideas with picture, raw cost, cost
  and price, linked customers and one tap to make an order. A card stays after it became an order and shows 🖨 in an
  order, then ✅ printed with actual averages from its prints next to the earlier estimate. Finished orders can be added
  with 📚 Add (one card per item, its parts inside; parts printed as separate items can be bundled into one card);
  ★ favourites are always in. Model recognition runs quietly in the background: the bell only asks when an open order
  depends on the answer.
  Add ideas with the bookmark button or the [Android share app](android/README.md).
- **Filament** (own menu item) – *Needed*: rough estimate of the filament needed per colour for the next days (open
  orders as planned on the printer timeline, ideas separately), including how many spools you need when several printers
  print the same colour at once. Similar shades (e.g. two whites) share a row and open up per shade. *Stock*: with
  [Filametrics](https://myfilametrics.com) connected (optional) everything you have per material and colour with
  usage and range; the **Reorder** cards (now on the *Shopping* tab, with a short hint on the other tabs) cover colours that are short for the planned orders, lack enough rolls for
  printing on several printers at once, or run out within your lead time; each card unfolds to show which orders and plates
  cause the need. Ideas are listed separately ("+ n g from ideas") and never trigger a warning.
  *Shopping list* (**Filament → Shopping**): note down filaments to buy (by hand or with one click from a reorder card), sorted by
  brand with an estimated price from what you paid before, "Ordered" moves an entry down until the stock shows it arrived, and the list can be copied as text.
  Rarely used colours can be snoozed (💤 later, 30/90 days) or set to "only on demand"; a snoozed warning always comes back when a firm
  order needs more or the stock drops further, and everything can be undone in the "Snoozed" list. Colours are matched by hex value, or by colour name (English or German) when a roll has none. An open order warns when the stock does not
  cover its plates.

**Costs, customers and money**

- **Real costs per print** – electricity (smart plug or fixed wattage), filament per slot (€/kg by type or exact
  product), printer depreciation + maintenance per 1000 print hours. The *raw cost* (filament + power) shows in small print.
- **Labour & accessories** – preparation, post-processing and design time with their own hourly rates; accessories
  (key rings, magnets …) from an inventory, reserved and booked out once you confirm *Assembled* (or on hand-over). Work, accessories and cost price are colour-coded, open steps stand out in yellow, and ⓘ explains the unclear terms.
- **Prices** – two named margins, a margin per customer or a fixed final price; profit and effective hourly rate.
- **Customers** – partial payments and hand-overs with date, gifts, *No billing* for own use, a customer page with key
  figures and a history of prints and payments; a tap on *Gifts* breaks their costs down into power, filament, printer,
  accessories and labour.
- **Open items and payments** – what is still to be paid or handed over, per customer; *Payment for all* splits one amount
  over several items (rest open, tip, credit or discount); a payment history with receipts.
- **Shipping** – send items as a parcel instead of handing them over: several items (also from different orders) in one
  parcel, delivery address, phone and email per customer, approximate print weight (without packaging), list or photo gallery of the contents, carrier and tracking number with a link to the tracking page,
  delivery status (overview under *Prints → Parcels*), and a small API so a tracking
  integration (e.g. in Home Assistant) can update it.
- **Split** – share the pieces of one print between customers, an order and your stock.
- **Sharing** – receipt image for the customer, internal receipt with calculation and QR code, a small label, and a PDF
  report for a print, an order or a model.
- **Discreet mode** – one click blurs all internal figures when a customer is watching; the cost tiles above the print list disappear completely. The app remembers the setting after a reload.

**Storage**

- **Accessories, stock and locations** – an inventory with photos, stock and value; locations (box, shelf, drawer) for
  accessories and finished prints; every location and accessory has a fixed ID (L-XXXX, A-XXXX).
- **QR labels** – print a label per location; scanning it opens *What are you taking out?* to book out stock, record a
  customer pick-up (paid, open or gift) or take accessories.
  Accessories have labels too (A-…, on the item page or as an A4 PDF): scanning opens the item with *Take*; the print
  label (Share) of a stored print leads to taking it out at its location.
  Locations and accessories also get a 40 × 30 mm label (black header with type and code, name large, QR code right) that prints straight on a Niimbot B1 via *Print on Niimbot B1* (single item, or all at once); the accessory list is a gallery with large photos (switch to *Table* to edit).
- **Photo and note on accessories** – add a photo (📷) and a note (e.g. dimensions) right in the list to tell similar parts apart.
- **Barcode scanner (MQTT)** – scan a Filametrics roll or spool, an accessory (A-…) or a print (PL-…), then the
  destination (Filametrics location or printer, or a printlog location L-…); printlog moves it and answers with a
  green, violet or red LED. Dry run by default, a log with undo.

**Evaluation**

- **Statistics** in four tabs (*Overview, Printers, Failed prints, Money*) for any time range, optionally against the
  previous year: print hours, filament, success rate, *where the money goes* from raw cost to profit, *printer paid off*,
  average power per printer, material and build plate, profit per print hour and a customer ranking.
- **Calendar** with prints, hours and costs per day.

**Everything else**

- **Data & backup** – full ZIP backup and restore, CSV export, scheduled backups to a folder or Google Drive (optionally encrypted), guarded reset.
- **Phone** – own phone layout, installable as an app (PWA).
- **Demo mode** – *Settings → View → Open demo* shows the whole app with a year of made-up prints, without touching your data.
- **Version line** at the bottom of every page (`printlog v150 · commit · build time`).

### Screenshots

| | |
|---|---|
| <a href="docs/screenshots/en/open-items.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/open-items.png"><img src="docs/screenshots/en/open-items.png" alt="Open: still to be paid or handed over"></picture></a><br>**Open: still to be paid or handed over** | <a href="docs/screenshots/en/print-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/print-detail.png"><img src="docs/screenshots/en/print-detail.png" alt="Print page with costs and selling prices"></picture></a><br>**Print page with costs and selling prices** |
| <a href="docs/screenshots/en/hints.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/hints.png"><img src="docs/screenshots/en/hints.png" alt="To do: every new print on one card"></picture></a><br>**To do: every new print on one card** | <a href="docs/screenshots/en/failed-print.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/failed-print.png"><img src="docs/screenshots/en/failed-print.png" alt="Failed print: cause, charge and reprint"></picture></a><br>**Failed print: cause, charge and reprint** |
| <a href="docs/screenshots/en/orders.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/orders.png"><img src="docs/screenshots/en/orders.png" alt="Orders board with priorities and waiting"></picture></a><br>**Orders board with priorities and waiting** | <a href="docs/screenshots/en/order-new.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/order-new.png"><img src="docs/screenshots/en/order-new.png" alt="New order from slicer file, screenshot or link"></picture></a><br>**New order from slicer file, screenshot or link** |
| <a href="docs/screenshots/en/order-plates.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/order-plates.png"><img src="docs/screenshots/en/order-plates.png" alt="Plates per set: done, running, open, from stock"></picture></a><br>**Plates per set: done, running, open, from stock** | <a href="docs/screenshots/en/printer-timeline.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/printer-timeline.png"><img src="docs/screenshots/en/printer-timeline.png" alt="Printer timeline with queued plates"></picture></a><br>**Printer timeline with queued plates** |
| <a href="docs/screenshots/en/calc.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/calc.png"><img src="docs/screenshots/en/calc.png" alt="Calculate up front and compare printers"></picture></a><br>**Calculate up front and compare printers** | <a href="docs/screenshots/en/ideas.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/ideas.png"><img src="docs/screenshots/en/ideas.png" alt="Ideas: wish list with raw cost, cost and price"></picture></a><br>**Ideas: wish list with raw cost, cost and price** |
| <a href="docs/screenshots/en/statistics.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/statistics.png"><img src="docs/screenshots/en/statistics.png" alt="Statistics"></picture></a><br>**Statistics** | <a href="docs/screenshots/en/stats-money.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/stats-money.png"><img src="docs/screenshots/en/stats-money.png" alt="Statistics: money and customer ranking"></picture></a><br>**Statistics: money and customer ranking** |
| <a href="docs/screenshots/en/customers.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/customers.png"><img src="docs/screenshots/en/customers.png" alt="Customers"></picture></a><br>**Customers** | <a href="docs/screenshots/en/pay-all.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/pay-all.png"><img src="docs/screenshots/en/pay-all.png" alt="Payment for all: one amount for several items"></picture></a><br>**Payment for all: one amount for several items** |
| <a href="docs/screenshots/en/stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/stock.png"><img src="docs/screenshots/en/stock.png" alt="Storage: prints & stock with value"></picture></a><br>**Storage: prints & stock with value** | <a href="docs/screenshots/en/take-out.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/take-out.png"><img src="docs/screenshots/en/take-out.png" alt="Scan a location: what are you taking out?"></picture></a><br>**Scan a location: what are you taking out?** |
| <a href="docs/screenshots/en/models.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/models.png"><img src="docs/screenshots/en/models.png" alt="Models with order cards"></picture></a><br>**Models with order cards** | <a href="docs/screenshots/en/gallery.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/gallery.png"><img src="docs/screenshots/en/gallery.png" alt="Gallery"></picture></a><br>**Gallery** |

| Phone: prints | Phone: print page | Phone: open items | Phone: stock |
|---|---|---|---|
| <a href="docs/screenshots/en/phone-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-list.png"><img src="docs/screenshots/en/phone-list.png" alt="Phone: prints"></picture></a> | <a href="docs/screenshots/en/phone-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-detail.png"><img src="docs/screenshots/en/phone-detail.png" alt="Phone: print page"></picture></a> | <a href="docs/screenshots/en/phone-open.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-open.png"><img src="docs/screenshots/en/phone-open.png" alt="Phone: open items"></picture></a> | <a href="docs/screenshots/en/phone-stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-stock.png"><img src="docs/screenshots/en/phone-stock.png" alt="Phone: stock"></picture></a> |

| Receipt for the customer | Internal receipt with calculation | PDF report |
|---|---|---|
| <a href="docs/screenshots/en/receipt-customer.png"><img src="docs/screenshots/en/receipt-customer.png" alt="Receipt for the customer"></a> | <a href="docs/screenshots/en/receipt-internal.png"><img src="docs/screenshots/en/receipt-internal.png" alt="Internal receipt with calculation"></a> | <a href="docs/screenshots/en/cost-sheet.png"><img src="docs/screenshots/en/cost-sheet.png" alt="PDF report"></a> |

*All screenshots show made-up sample data from the built-in demo mode. Light or dark images follow your GitHub theme.
Click an image to enlarge it. To redo them, see [`docs/screenshots/capture.js`](docs/screenshots/capture.js).*

### How it works

```
 Bambu printer ──► Home Assistant ──(event "printlog")──► printlog container ──► SQLite + images
                    │  Bambu Lab integration                 │  web UI on port 8095
                    │  smart plug (optional)                 │  reads states/history/images via HA API
                    └─ one automation per printer (blueprint)
```

1. The **Bambu Lab integration** in Home Assistant exposes print status, task name, weight per AMS slot and the cover image.
2. An **automation per printer** (from the included blueprint) fires a `printlog` event at print start, at print end,
   and once more after the cool-down with the final meter reading.
3. The **printlog container** listens on Home Assistant's WebSocket API, stores each print and calculates its costs.

Home Assistant stays lean: it only sends events. All logic and evaluation happen in the container. Details on the event,
special cases and the HTTP API: [docs/reference.md](docs/reference.md).

### Requirements

| What | Notes |
|---|---|
| Home Assistant | Recent version (the blueprint needs 2024.10 or newer). |
| [Bambu Lab integration](https://github.com/greghesp/ha-bambulab) | Installed via HACS. Provides `…_print_status`, `…_print_weight`, `…_task_name`, the AMS tray sensors and `image.…_cover_image`. |
| Smart plug per printer *(optional)* | Needs an **energy** sensor (kWh, total) and ideally a **power** sensor (W). Shelly, Tasmota, Zigbee plugs etc. all work. Without a plug, set a fixed wattage per printer in printlog. |
| Electricity price | Set it in printlog (*Settings → Electricity*), or *(optional)* an entity holding €/kWh. |
| Docker | Docker Compose or Portainer on any host that can reach Home Assistant. |

Other printer brands are not supported: printlog relies on the Bambu Lab integration (status names, AMS weights, cover
image). Feeding it from Prusa, Klipper or OctoPrint would need your own automation that fires the
[printlog event](docs/reference.md#the-printlog-event); a fork is the way to go.

### Installation

#### 1. Prepare Home Assistant

1. Install the **Bambu Lab** integration via HACS and add your printers.
2. *(Optional)* Add a smart plug for each printer.
3. *(Optional, if you don't enter the price in printlog)* Create a number helper for the price (€/kWh, step 0.001).
   printlog reads `input_number.strompreis` by default; set `PRICE_ENTITY` or pick it in the blueprint for another name.
4. Create a **long-lived access token**: your user profile → *Security* → *Long-lived access tokens* → *Create token*.

#### 2. Run the container

**Docker Compose**

```bash
git clone https://github.com/relax81/printlog.git
cd printlog
cp .env.example .env      # set HA_URL and HA_TOKEN
docker compose up -d --build
```

Open `http://<docker-host>:8095`. `http://<docker-host>:8095/health` returns `200` once printlog is connected to Home Assistant.

**Portainer (Git stack)**: *Stacks → Add stack → Repository*, this repo, branch `main`, compose path `docker-compose.yml`,
environment variables `HA_URL` and `HA_TOKEN`. Update later with *Pull and redeploy* (or GitOps polling).

#### 3. Install the blueprint

Pick one language, both work the same:
[`printlog_printer.yaml`](blueprints/automation/printlog/printlog_printer.yaml) (English) or
[`printlog_drucker.yaml`](blueprints/automation/printlog/printlog_drucker.yaml) (German).
Import it under *Settings → Automations & scenes → Blueprints → Import blueprint* with the file's GitHub URL, or copy it to
`/config/blueprints/automation/printlog/` and reload automations.

#### 4. Create one automation per printer

*Blueprints → "printlog: record prints (Bambu Lab)" → Create automation*:

| Input | What to pick |
|---|---|
| **Short name** | Short unique key, lowercase, e.g. `x1c`. Prints are stored under it, so don't change it later. |
| **Print status** | The printer's `sensor.…_print_status`. All other printer entities are found by the same name prefix. |
| **AMS units** | For each AMS its *tray 1* sensor (`sensor.…_tray_1`), in order AMS 1, AMS 2 … Empty without AMS. |
| **External spool** | `sensor.…_external_spool` *(optional)* |

Grams per slot come straight from the integration (`…_print_weight` attributes such as `AMS 1 Tray 2` or `AMS 3H Tray 5`, the slicer's values). Only where it reports just the total, printlog estimates the split from the spools' remaining amounts (±10 g steps). Prints that were estimated are recalculated from the real values once, if Home Assistant's history still has them; a split across several rolls and the booking log follow the new grams as long as nothing is booked yet. After updating, re-import the blueprint so the automation understands names like `AMS 3H Tray 5`.
| **Energy meter** / **Power** | The plug's kWh and W sensors *(optional; power detects the end of the cool-down)* |
| **Electricity price** | Your price entity *(optional)* |
| *Fine-tuning* | Standby threshold (30 W), maximum cool-down (5 min), meter delay (70 s). Defaults fit Shelly plugs. |

Repeat for every printer. Start a print: it shows up in printlog within a minute, the cover image shortly after.

#### 5. Finish the setup in printlog

Under **Settings**:

- **Printer** – purchase price, *Depreciate over* (your target in print hours), maintenance per 1000 print hours, fixed
  wattage for printers without a plug. The Home Assistant entities are filled in from the first event (✓ live value,
  ⚠ entity missing). A printer counts as paid off once customers have paid its purchase price, even before the hour
  target; what they pay beyond that can go towards the other printers (evenly or by remaining amount).
- **Electricity** – price per kWh, stored with each print (optionally retroactive from a date).
- **Filament** – €/kg per type, optionally per product, and your own filaments with brand.
- **Margins**, **Labour time** (hourly rates), **Receipt & PDF** (logo, QR codes and the address they open),
  **View** (language, colour scheme), **Automation** (assign prints to orders, HA notification) and **Data & backup**.
- **Filametrics** (optional) – API key from Filametrics (*Settings → API Keys*, `ak_…`), lead time and minimum stock for
  reorder warnings. printlog reads your rolls and keeps them in its database, so pages never wait for the API. By
  default it asks Filametrics what changed only when needed: when you open the filament page (at most every 5 minutes,
  in the background, with a status dot), a few minutes after a print ends and once a day; the rolls are fetched again
  only after a change. Alternatively regularly (15 min Pro, hourly Free) or manually. The key is kept in its own file in
  the data folder, never in the database or a backup. Alternatively set `FILAMETRICS_API_KEY` in the stack.
  **Purchase price:** each roll's price ÷ starting weight (€/kg) is kept next to your fixed customer price per material.
  printlog works out which roll was in the printer: *Settings → Filametrics → Assign printers* links each printlog
  printer to a Filametrics location (automatic by name, names may differ slightly); only rolls in that location count,
  never shelf rolls. AMS slots are ignored, material + colour decide and shows the purchase cost per print. The bell no longer asks about the purchase price: a unique spool is assigned automatically (the location at print time counts, also for spools deleted or moved since; brand does not matter, the colour only has to match roughly, spools without a colour match by name, spools without a price are recognised too), otherwise the purchase price stays empty. The spool can be chosen on the print page. *Statistics → Money → Purchasing
  advantage* = (customer price − purchase) × grams, by brand and month. No extra API calls. If no matching spool is
  found (e.g. you forgot to load it in Filametrics), the bell asks too, with a drop-down: the spools that were in the printer
  at print time come first, then other matching ones (closest colour first), everything else via "Other spool…". A colour
  that Filametrics only has as a name (no hex) is a hint, never a reason to rule a spool out. **Spool chip:** Bambu spools
  carry a chip; Home Assistant shows its number at the tray (`tray_uuid`). printlog reads it per print and silently links
  the number to the Filametrics spool (one matching spool, or the best of several by remaining weight); from then on that
  number always means that spool, no colour matching and no question. Zeros (empty tray, spool without chip) never link. A deleted spool never wins over a matching spool that is in the printer. If only a deleted spool is known for the print time but a matching one is in the printer now, the chip decides (silently); without a chip printlog asks instead of silently skipping. Prints that were skipped as "spool no longer in Filametrics" are re-checked automatically.
  Changing the spool on a print or answering a question updates the link. "Other spool…" searches all spools (text, ID,
  pasted spool address or a 📷 scan of the spool's QR code). On a print's Material section the spool can be changed
  later; if the usage was already booked, printlog rebooks it (old spool +g, new spool −g). **AMS backup:** if a
  material came from two spools of the same colour, the bell offers a split ("88 g from the small spool + the rest from
  the next") with one tap, or "Split…" to enter grams per spool. The purchase price is weighted, booking is done per
  spool. Similar but not identical colours or an unclear order are always asked, never guessed.
  **Deduct usage** (off by default): *Log only (dry run)* notes after each print which roll printlog would deduct how many
  grams from, without writing anything; *Filament → ⚖ Deduct* compares that with your own weigh-ins in Filametrics (between
  two weigh-ins of a roll). *Really deduct* (Filametrics Pro) books the usage via the API, each print at most once and
  only for prints that finish after switching. With 0 g, estimated grams (multicolour without per-slot values), an
  unclear roll or too little left on the roll, the bell asks instead. If Filametrics already shows a decrease since the
  print started (e.g. you weighed), printlog does not deduct again.
  Rolls in the log, the scale comparison, the job page, the bell and *Stock* (click "n rolls") link to the roll in the
  Filametrics app (↗, new tab).
- **Swatch labels** – *Filament → 🏷 Labels*: pick materials (search, select all), set the print date (today by default,
  shown small at the bottom to compare batches) and get 40 × 30 mm labels (brand, type, colour left, QR code right) as
  PNG, ZIP of PNGs or a PDF with 40 × 30 mm pages (one label per page) to print directly. The QR code and an NFC tag (button *Link*) contain only the link to the
  material page in Filametrics, so they work on the go and without printlog. The printer is remembered (Chrome's saved Bluetooth permission), so after a reload or going back the page reconnects without a new pairing dialog. The search on the labels tab and the new search on the stock tab find every word in any order, in the name, type, tags (Silk, Matte …) and in English or German colour names (e.g. `silk silber`). *Mark as printed* works without reloading the page (the printer connection stays). *Mark as printed* shows which swatches are
  still missing. With a Niimbot B1, *Print on Niimbot B1* prints the selected labels (203 dpi, 320 × 240 px) straight from the
  browser over Web Bluetooth (Chrome/Edge over HTTPS, not embedded in Home Assistant; the server needs no Bluetooth; before printing it reads the loaded roll from the printer
  (size, labels left) and warns on another size or too few labels; library
  [NiimBlueLib](https://github.com/MultiMote/niimbluelib), MIT, in `app/static`). printlog also reads the Filametrics material tag "Swatch" (read-only, at most once a day) and lists tagged
  materials even without stock (all materials are scanned once and then weekly in the background, not on every page view); filters: swatch exists, swatch exists but new label missing, not printed yet. *No swatch, roll opened* shows materials without a swatch of which a roll is already started (current weight clearly below starting weight). A bookmarklet on that tab opens the label of the Filametrics material page you are on. Read-only.
- **Barcode scanner** (optional) – a handheld scanner (e.g. NETUM C750) pairs over Bluetooth with an ESP32 running
  [scanbridge](https://github.com/slastra/scanbridge), which publishes every scan to your MQTT broker (e.g. the Mosquitto
  add-on in Home Assistant). *Settings → Scanner*: broker, port, user, password (or the stack variable
  `SCANNER_MQTT_PASSWORD`), topic prefix (default `scanbridge`) and mode: *Dry run* (default: recognise, answer and log,
  move nothing), *Live* or *Off*. Scan the item first, then within 60 seconds the destination. Filament rolls are only
  moved in Filametrics (`PATCH location_id`, needs Pro; a spool QR moves the roll on it), accessories and prints only in
  printlog. A printer whose slots are all taken refuses the roll (Filametrics rejects it, printlog shows "printer full"). An *empty* spool plus a refill filament (either order) puts the filament on the spool (`PATCH /api/spools/{id}/swap-filament`; orange LED and an info beep on the empty spool; switch *Fill empty spools* in the tab, on by default). Anything unclear is refused (red LED, reason in the log) and never booked later. *Scanner log* (from the
  settings tab) lists every scan with reason (new scans appear live within ~1–2 s, no reload), undoes a move, and has a *Test scan* field. The *ESP firmware* button opens the
  web flasher of [printlog-scanbridge](https://github.com/relax81/printlog-scanbridge) (flash from the browser, then set WiFi,
  MQTT and pins on the ESP's own setup page). Only one program may answer
  scans. Test by hand: `mosquitto_sub -t 'scanbridge/+/verdict' -v` and
  `mosquitto_pub -t scanbridge/test/scan -m '{"seq":1,"id":"test","code":"L-XXXX"}'`. Details in
  [docs/reference.md](docs/reference.md#barcode-scanner-mqtt).

#### 6. Optional extras

- **Reverse proxy** (Nginx Proxy Manager, Traefik, Caddy …): point a hostname to `<docker-host>:8095`, enable WebSockets.
- **Home Assistant dashboard**: embed printlog with a *Webpage* card; use HTTPS if HA runs on HTTPS.
- **Windows folder links**: *Settings → Windows* offers a double-click setup that registers a `printlog-open:` link to open
  a print's folder in Explorer (3D files only inside a project folder you choose; a link never starts programs).
- **Android share app** for ideas: see [`android/README.md`](android/README.md).

### Configuration

Environment variables (in `.env` or the Portainer stack); everything else is set in the web UI.

| Variable | Default | Purpose |
|---|---|---|
| `HA_URL` | `http://homeassistant.local:8123` | Home Assistant address as reachable from the container. |
| `HA_TOKEN` | – (required) | Long-lived access token. |
| `PRICE_ENTITY` | `input_number.strompreis` | Price per kWh if an event carries none. Ignored once a price is set under *Settings → Electricity*. |
| `TZ` | `Europe/Berlin` | Time zone for dates, statistics and backups. |
| `PRINTLOG_PORT` | `8095` | Port on the Docker host. |
| `BACKUP_DIR` | empty (off) | Backup target inside the container, e.g. `/backup` (mount a folder there). |
| `BACKUP_HOUR` | `3` | Default hour for the backup schedule. |
| `IMPORT_MAX_MB` | `4096` | Largest ZIP accepted for a restore. |
| `SAFETY_KEEP` | `5` | Automatic backups kept before a restore or reset. |
| `IMAGE_DELAY_S` | `60` | Seconds before fetching the cover image after a start. |
| `FILAMETRICS_API_KEY` | empty | Optional Filametrics API key; overrides the key field under *Settings → Filametrics*. |
| `SCANNER_MQTT_PASSWORD` | empty | Optional MQTT password for the barcode scanner; overrides the field under *Settings → Scanner*. |
| `ENERGY_ENTITY` | empty | Only for upgrades from very old versions. |
| `LOG_LEVEL` | `INFO` | Python log level. |

- **Data** lives in the Docker volume `printlog-data`: `printlog.db` (SQLite), `images/` (covers, photos, logo), kept
  slicer files in `slicer/` and the demo's own copy in `demo/` (safe to delete).
- **Backups**: *Settings → Data & backup* downloads everything as one ZIP and restores it (with a preview, and an automatic
  safety copy in `sicherungen/` first). With `BACKUP_DIR` set, a scheduled backup keeps the last 14 database copies and a
  mirror of the images. *Reset* (only prints, or everything) asks for a code and makes a backup first.
- **Google Drive backup** (optional, bring your own Google credentials): the same schedule can upload the full ZIP to
  your Drive, into a folder `printlog-backup`, and keep only the newest N (default 5). printlog only sees files it created
  itself (scope `drive.file`) and needs no public address. One-time setup, about 10 minutes, free:
  1. In the [Google Cloud Console](https://console.cloud.google.com/) create a project and enable the **Google Drive API**.
  2. *OAuth consent screen*: app name "printlog", audience **External**, add the scope `.../auth/drive.file`, then
     **publish the app** ("In production"). In "Testing" the sign-in expires every 7 days. No Google review is needed for this scope.
     Google asks for a home page and a privacy policy URL: use this repository and
     [PRIVACY.md](https://github.com/relax81/printlog/blob/main/PRIVACY.md).
  3. *Clients → Create client*, type **TVs and Limited Input devices**. Copy client ID and secret.
  4. In printlog: *Settings → Data & backup → Google Drive*, enter both, save, click **Connect to Google**, enter the shown
     code at the shown Google address and allow access (on "unverified app": *Advanced → Go to printlog*).

  Backups can be encrypted with a password (AES-256-GCM); they contain customer addresses and photos. Without the password
  an encrypted backup is useless, so keep it safe. To restore, download the file from Drive and upload it under *Restore a
  backup* (enter the password for `.zip.enc`), or decrypt it elsewhere with `python -m app.gdrive decrypt file.zip.enc file.zip`.
  Client secret, token and password live in `gdrive.json` in the data folder, never in the database or a backup. If a backup
  fails, the bell shows a card. Optional stack variables: `GDRIVE_CLIENT_ID`, `GDRIVE_CLIENT_SECRET`, `GDRIVE_KEEP`.
- **Language** applies to the interface, receipts, PDF and CSV (English CSV with commas, German with semicolons).
- **Demo mode** (`/demo/`) uses its own database, never receives Home Assistant events and never writes backups.
- **No login**: keep printlog on your local network or put it behind a reverse proxy with access control.

### Updating

`git pull && docker compose up -d --build` (Portainer: *Pull and redeploy*). The database is migrated on start. If the
blueprint changed, re-import it and reload automations; existing automations keep their inputs.

The line at the bottom of every page shows the running version, e.g. `printlog v53 · 1a2b3c4 · Build 28 Nov 2026 06:31`:
the number is the pull request of the last merge on `main`. Portainer builds without `.git`, so a GitHub Action
(`.github/workflows/version.yml`) writes it to `app/release.json` after every merge; in a fork allow the action to push
(*Settings → Actions → General → Workflow permissions → Read and write*). Also available as `GET /api/version`.

### Troubleshooting

- **`/health` returns 503** – not connected. Check `HA_URL` (reachable from the container?) and `HA_TOKEN`; see `docker logs printlog`.
- **Prints don't appear** – check the automation's trace in Home Assistant and that the short name is set.
- **No kWh / "Meter reading missing"** – the plug was offline or the energy sensor is wrong; check *Settings → Printer* or set a fixed wattage.
- **Prints appear twice** – two automations report the same printer. Keep only one per printer.
- **No cover image** – the integration loads it a moment after the start; printlog fetches it again at the end.

---

<a id="deutsch"></a>

## Deutsch

**Eine Druck-Historie für Bambu-Lab-Drucker, mit Auswertung und echten Kosten, gespeist aus Home Assistant.**

printlog ist eine kleine selbst gehostete Web-App, die jeden Druck automatisch festhält: wann er lief, auf welchem
Drucker, was gedruckt wurde, wie viel Filament aus welchem AMS-Fach, wie viel Strom er gebraucht hat und wie er
ausgegangen ist. Darauf bauen Statistik, Kalender, Fotos und Notizen auf, dazu eine genaue Kostenrechnung pro Druck,
bei Bedarf mit Aufträgen, Kunden, Zahlungen und Lager. Sie läuft als einzelner Docker-Container neben Home Assistant
und spricht nie mit der Bambu-Cloud. Die Oberfläche gibt es auf **Deutsch und Englisch**, **hell und dunkel**, auch fürs Handy.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/prints.png"><img src="docs/screenshots/de/prints.png" alt="printlog: Liste der Drucke"></picture>

> **Zu diesem Projekt:** printlog ist auf mein eigenes Setup zugeschnitten (Bambu-Lab-Drucker, Home Assistant, ein paar
> Steckdosen mit Strommessung) und bleibt das auch. Du kannst es gern so nutzen, wie es ist. Wer es stark verändern
> möchte, legt am besten einen **Fork** an und macht ihn zu seinem eigenen; größere Feature-Pull-Requests werde ich
> voraussichtlich nicht übernehmen. Fehlermeldungen und kleine Korrekturen sind willkommen.

### Inhalt

[Funktionen](#funktionen) · [Bilder](#bilder) · [Ablauf](#ablauf) · [Voraussetzungen](#voraussetzungen) ·
[Installation](#installation-1) · [Konfiguration](#konfiguration) · [Aktualisieren](#aktualisieren) ·
[Fehlersuche](#fehlersuche) · [Referenz (Event, API)](docs/reference.md)

### Funktionen

**Druck-Historie**

- **Automatisches Protokoll** jedes Drucks: Start, Ende, Dauer, Status (fertig / abgebrochen / unvollständig), Drucker,
  Vorschaubild, Filament pro AMS-Fach mit Farbe, kWh, Druckplatte und Betttemperatur. Verpasste Drucke (Neustart,
  Verbindung weg) holt printlog aus dem Verlauf von Home Assistant nach; bei Mehrfarbdrucken ohne Gramm pro Fach schätzt
  es die Mengen aus den Spulenständen.
- **Alles wiederfinden** – Live-Suche (Name, Material, Kunde, Notizen, Links, PL-Nummer), Filter als Chips und die
  Ansichten *Tabelle*, *Galerie*, *Kalender*, *Offen* und *Zahlungen*. In der Tabelle werden mehrere Drucke desselben
  offenen Auftrags zu einer 📋 Auftragszeile gebündelt (Drucker, Zeit, Kosten, *2 laufen · 1 fertig*), die sich zu den
  Drucken aufklappen lässt (Klick auf die Zeile, der Titel öffnet den Auftrag); ein einzelner Auftragsdruck trägt den Auftrag als Schild.
- **Eigene Angaben** – Fotos von der Handykamera (am PC auch per Strg+V eingefügt), Notizen, MakerWorld-/Printables-Links (auch als Pille oben auf der Druckseite), ein lokaler Ordner-Link (auch an jeder Auftragsposition, in der Sammlung sichtbar) und eine
  kurze PL-Nummer pro Druck (`PL-7K3Q`). Ein eigenes Foto wird zum Hauptbild statt der Slicer-Ansicht (bei einem Set aus
  mehreren Modellen am Auftrag, die Teile behalten ihre Slicer-Ansicht). Falsches Filament oder 0 g gemeldet? Unter *Bearbeiten* korrigieren.
- **Stift- und Schneidejobs werden übersprungen** – meldet der Drucker Stift-/Schneid-/Laser-Werkzeug (oder ein Lasermaterial) und der Job hat weder Schichten noch Filamentgewicht, legt printlog ihn in den Papierkorb statt ihn als Druck zu erfassen. Was Schichten oder Gramm hat, bleibt immer erhalten.
- **Modelle** – Drucke desselben Designs werden im Hintergrund automatisch zusammengefasst (Name, Vorschaubild,
  Druckdatei, Platte, Gewicht); daraus kommen Schätzungen und die Auftrags-Zuordnung. Kein eigener Menüpunkt mehr: du
  siehst sie als Karten in der 📚 Sammlung, jedes hat seine Modellseite (Fotos, Platten, Drucke, Aufträge, Links, Designzeit).
- **Fehldrucke** – Ursache, was der Kunde zahlt (nichts / anteilig / voll), Nachdruck verknüpfen, und Teil-Fehldrucke,
  wenn nur ein Teil auf der Platte misslungen ist.
- **Zu erledigen** (🔔) – eine Seite mit einer Karte *Neu gedruckt* pro neuem Druck ohne eindeutigen Auftrag (Auftrag, Kunde, Stückzahl,
  Arbeit und Lagerort vorausgefüllt, ein Tipp übernimmt alles) und den offenen Fragen (Nachdruck? – mit dem
  ursprünglichen Fehldruck als Kachel –, Welcher Auftrag? Ursache fehlt?). Die Glocke zählt standardmäßig nur, was sonst
  wirklich falsch wird (Abbuchen, Auftragswahl, Backup); jede Frageart lässt sich unter Einstellungen → Glocke ein- und ausschalten
  (nur ausgeblendet, nie gelöscht). *Mehrere wegklicken* markiert viele Fragen
  und blendet sie mit einem Klick aus (Modell-Fragen ausgenommen, damit nichts Falsches gelernt wird).

**Aufträge und Planung**

- **Auftrags-Board** – *Offen / In Arbeit / Fertig · abrechnen*, Kundenaufträge oben, 🏠 Privates darunter, Prioritäten
  (🔥 eilig, 💤 wenn Zeit ist) und ⏸️ *Wartet* (z. B. auf Filament).
- **Neuer Auftrag** aus einer **Slicer-Datei** (.gcode.3mf / .gcode), einem **Screenshot**, einem **MakerWorld-Link** oder
  von Hand: Platten, Druckzeit, Gramm, Drucker pro Platte und ein Preisvorschlag. 🎁 *Geschenk* für Aufträge ohne Preis.
  Ein vereinbarter Preis ist immer der Gesamtpreis; ändert sich danach die Stückzahl, bietet die Preis-Kachel
  *gleicher Stückpreis* oder *bleibt* an.
  Kunde, Termin, Titel, Notiz, vereinbarter Preis und Geschenk änderst du direkt dort, wo sie auf der Auftragsseite
  stehen (Chip, ✎ oder Notiz antippen; *🎁 Geschenk?* steht neben dem Termin, auf der Druckseite neben dem Kunden); die Karten im Auftrags-Board zeigen die Notiz.
- **Platten und Teile** – Drucke landen automatisch auf den offenen Platten eines Auftrags (meldet der Drucker eine
  andere Plattennummer, als das Gewicht hergibt – etwa weil Bambu Studio nach einem Druckerwechsel umsortiert –, zählt
  der Druck auf der Platte mit passendem Gewicht, markiert mit ⚖); eine Tabelle *Teil × Satz*
  zeigt fertig, läuft, offen oder *aus Vorrat*; ＋/− neben einem Teil druckt es zusätzlich (z. B. Ersatzteile zum Beipacken). Gemeinsame Teile kommen aus dem Vorrat, Arbeit lässt sich für den ganzen
  Auftrag eintragen, und die Seite vergleicht Schätzung und echte Kosten.
- **Eine Liste pro Auftrag** – unter jeder Position stehen ihre Drucke; ein Druckname öffnet immer den Druck.
  ✂ an einem Druck mit mehreren Stück gibt Stück an einen **anderen Auftrag** (offen oder abgerechnet) oder in den
  **Vorrat**, z. B. zwei Köpfe auf einer Platte für zwei Kunden. Jeder Auftrag zählt und zahlt nur seine Stück.
- **Vorab kalkulieren** – Kosten und Preis für alle eigenen Drucker, bevor etwas gedruckt ist.
- **Drucker-Zeitstrahl** (*Kalender → Drucker*) – welcher Drucker wann läuft, wann er fertig ist, Platten der Aufträge, die
  du mit 📅 eingeplant hast (⚑-Menü am Auftrag), in der Warteschlange dahinter, freie Drucker und Platten, die den Termin
  reißen würden. Eine schmale Statusleiste oben auf *Drucke* zeigt pro Drucker „fertig ~14:20“ bzw. „frei“ und führt dorthin.
- **Sammlung** (Aufträge → 📚 Sammlung) – alles, was du (wieder) drucken willst, als Karten: Ideen mit Bild, Rohkosten,
  Kosten und Preis, verknüpften Kunden und einem Tipp zum Auftrag. Die Karte bleibt nach dem Auftrag stehen und zeigt
  🖨 im Auftrag, dann ✅ gedruckt mit echten Ø-Werten aus den Drucken neben der Schätzung von vorher. Fertige Aufträge
  nimmst du mit 📚 Aufnehmen auf (eine Karte pro Position, ihre Teile darin; einzeln angelegte Teile lassen sich zu einer
  Karte bündeln); ★ Favoriten sind immer dabei. Die Modell-Erkennung läuft still im Hintergrund: die Glocke fragt nur,
  wenn ein offener Auftrag von der Antwort abhängt.
  Ideen kommen per Lesezeichen-Knopf oder [Android-Teilen-App](android/README.md) dazu.
- **Filament** (eigener Menüpunkt) – *Bedarf*: grobe Schätzung, wie viel Filament pro Farbe in den nächsten Tagen gebraucht
  wird (offene Aufträge so eingeplant wie im Drucker-Zeitstrahl, Ideen getrennt), inklusive wie viele Spulen nötig sind,
  wenn mehrere Drucker gleichzeitig dieselbe Farbe drucken. Ähnliche Töne (z. B. zwei Weiß) teilen sich eine Zeile und
  lassen sich pro Ton aufklappen. *Bestand*: mit angebundenem [Filametrics](https://myfilametrics.com) (optional)
  alles, was du hast, pro Material und Farbe mit Verbrauch und Reichweite; die **Nachbestellen**-Karten (jetzt im Tab *Einkauf*, auf den anderen Tabs nur ein Hinweis) gelten für
  Farben, die für die geplanten Aufträge fehlen, für gleichzeitiges Drucken auf mehreren Druckern zu wenige Rollen haben
  oder innerhalb deiner Vorwarnzeit leer sind; jede Karte zeigt aufgeklappt, welche Aufträge und Platten den Bedarf
  auslösen. Ideen stehen getrennt dabei („+ n g aus Ideen“) und lösen nie eine Warnung aus.
  *Einkaufsliste* (**Filament → Einkauf**): Filamente vormerken (von Hand oder mit einem Klick aus einer Nachbestell-Karte), nach
  Hersteller sortiert mit geschätztem Preis aus früheren Einkäufen; „Bestellt“ schiebt einen Eintrag nach unten, bis der Bestand zeigt,
  dass es angekommen ist; die Liste lässt sich als Text kopieren.
  Selten gebrauchte Farben lassen sich zurückstellen (💤 später, 30/90 Tage) oder auf „nur bei Bedarf“ setzen; eine zurückgestellte
  Warnung kommt immer wieder, wenn ein fester Auftrag mehr braucht oder der Bestand weiter sinkt. Alles lässt sich in der Liste „Zurückgestellt“ zurücknehmen. Farben werden über den Hex-Wert zugeordnet, ohne Hex über den Farbnamen (Englisch oder Deutsch). Ein offener Auftrag warnt, wenn der Bestand für seine Platten nicht reicht.

**Kosten, Kunden und Geld**

- **Echte Kosten pro Druck** – Strom (Steckdose oder feste Leistung), Filament pro Fach (€/kg nach Typ oder Sorte),
  Drucker-Abschreibung + Wartung pro 1000 Druckstunden. Die *Rohkosten* (Filament + Strom) stehen klein darunter.
- **Arbeit & Zubehör** – Vorbereitung, Nachbearbeitung und Designzeit mit eigenen Stundensätzen; Zubehör
  (Schlüsselringe, Magnete …) aus einem Inventar, reserviert und ausgebucht, sobald du *Montiert* bestätigst (oder bei der Übergabe). Arbeit, Zubehör und Selbstkosten sind farblich getrennt, offene Schritte stehen gelb hervorgehoben, ⓘ erklärt unklare Begriffe.
- **Preise** – zwei benannte Margen, eine Marge pro Kunde oder ein fester Endpreis; Gewinn und effektiver Stundenlohn.
- **Kunden** – Teilzahlungen und Teilübergaben mit Datum, Geschenke, *Keine Abrechnung* für Eigenbedarf, eine Kundenseite
  mit Kennzahlen und einem Verlauf aus Drucken und Zahlungen; ein Tipp auf *Verschenkt* schlüsselt deren Kosten nach Strom,
  Filament, Drucker, Zubehör und Arbeit auf.
- **Offene Posten und Zahlungen** – was noch zu bezahlen oder zu übergeben ist, pro Kunde; *Zahlung für alle* verteilt
  einen Betrag auf mehrere Posten (Rest offen, Trinkgeld, Guthaben oder Rabatt); eine Zahlungshistorie mit Bons.
- **Versand** – Posten als Paket verschicken statt übergeben: mehrere Posten (auch aus verschiedenen Aufträgen) in einem
  Paket, Lieferadresse, Telefon und E-Mail pro Kunde, ungefähres Druckgewicht (ohne Verpackung), Inhalt als Liste oder Fotogalerie, Versender und Sendungsnummer mit Link zur Sendungsverfolgung,
  Zustellstatus (Übersicht unter *Drucke → Pakete*) und eine kleine Schnittstelle, über
  die eine Paketverfolgung (z. B. in Home Assistant) den Status nachträgt.
- **Aufteilen** – die Stück eines Drucks auf Kunden, einen Auftrag und den Vorrat verteilen.
- **Teilen** – Bon-Bild für Kunden, interner Bon mit Kalkulation und QR-Code, ein kleines Etikett und ein PDF-Bericht
  für Druck, Auftrag oder Modell.
- **Diskret-Modus** – ein Klick verwischt alle internen Zahlen, wenn ein Kunde zuschaut; die Kostenkacheln über der Druckliste verschwinden ganz. Die Einstellung bleibt nach dem Neuladen erhalten.

**Lager**

- **Zubehör, Vorrat und Lagerorte** – ein Inventar mit Fotos, Bestand und Wert; Lagerorte (Kiste, Regal, Schublade) für
  Zubehör und fertige Drucke; jeder Lagerort und jedes Zubehör hat eine feste Kennung (L-XXXX, A-XXXX).
- **Foto und Notiz am Zubehör** – direkt in der Liste ein Foto hinzufügen (📷) und eine Notiz eintragen (z. B. Abmessungen), damit man ähnliche Teile unterscheidet.
- **QR-Etiketten** – pro Lagerort ein Etikett drucken; der Scan öffnet *Was nimmst du raus?*, um Vorrat abzugeben, eine
  Abholung zu verbuchen (bezahlt, offen oder Geschenk) oder Zubehör zu entnehmen. Auch Zubehör hat ein Etikett (A-…, Seite des Artikels oder A4-PDF): der Scan öffnet den Artikel mit *Entnehmen*; das Druck-Etikett (Teilen) eines eingelagerten Drucks führt zur Entnahme an seinem Lagerort.
  Lagerorte und Zubehör haben außerdem ein 40-×-30-mm-Etikett (schwarze Kopfzeile mit Art und Kennung, Name groß, QR rechts), das *Auf Niimbot B1 drucken* direkt druckt (einzeln oder alle auf einmal); die Zubehörliste ist eine Galerie mit großen Fotos (*Tabelle* zum Bearbeiten).
- **Barcode-Scanner (MQTT)** – eine Filametrics-Rolle oder -Spule, Zubehör (A-…) oder einen Druck (PL-…) scannen, dann
  das Ziel (Filametrics-Lagerort oder -Drucker bzw. printlog-Lagerort L-…); printlog verschiebt und antwortet mit grüner,
  violetter oder roter LED. Standard Probelauf, Protokoll mit Rückgängig.

**Auswertung**

- **Statistik** in vier Tabs (*Übersicht, Drucker, Fehldrucke, Geld*) für jeden Zeitraum, wahlweise mit Vorjahr:
  Druckstunden, Filament, Erfolgsquote, *wohin das Geld geht* von den Rohkosten bis zum Gewinn, *Drucker abbezahlt*,
  Ø Leistung pro Drucker, Material und Druckplatte, Gewinn pro Druckstunde und eine Kundenrangliste.
- **Kalender** mit Drucken, Stunden und Kosten pro Tag.

**Sonst noch**

- **Daten & Backup** – Komplettsicherung als ZIP mit Einspielen, CSV-Export, geplante Backups in einen Ordner oder nach Google Drive (wahlweise verschlüsselt),
  geschütztes Zurücksetzen.
- **Handy** – eigenes Handy-Layout, als App installierbar (PWA).
- **Demo-Modus** – *Einstellungen → Ansicht → Demo öffnen* zeigt die ganze App mit einem Jahr erfundener Drucke, ohne
  deine Daten anzufassen.
- **Versionszeile** unten auf jeder Seite (`printlog v150 · Commit · Build-Zeit`).

### Bilder

| | |
|---|---|
| <a href="docs/screenshots/de/open-items.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/open-items.png"><img src="docs/screenshots/de/open-items.png" alt="Offen: noch zu bezahlen oder zu übergeben"></picture></a><br>**Offen: noch zu bezahlen oder zu übergeben** | <a href="docs/screenshots/de/print-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/print-detail.png"><img src="docs/screenshots/de/print-detail.png" alt="Druckseite mit Kosten und Verkaufspreisen"></picture></a><br>**Druckseite mit Kosten und Verkaufspreisen** |
| <a href="docs/screenshots/de/hints.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/hints.png"><img src="docs/screenshots/de/hints.png" alt="Zu erledigen: jeder neue Druck auf einer Karte"></picture></a><br>**Zu erledigen: jeder neue Druck auf einer Karte** | <a href="docs/screenshots/de/failed-print.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/failed-print.png"><img src="docs/screenshots/de/failed-print.png" alt="Fehldruck: Ursache, Berechnung und Nachdruck"></picture></a><br>**Fehldruck: Ursache, Berechnung und Nachdruck** |
| <a href="docs/screenshots/de/orders.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/orders.png"><img src="docs/screenshots/de/orders.png" alt="Auftrags-Board mit Prioritäten und Wartet"></picture></a><br>**Auftrags-Board mit Prioritäten und Wartet** | <a href="docs/screenshots/de/order-new.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/order-new.png"><img src="docs/screenshots/de/order-new.png" alt="Neuer Auftrag aus Slicer-Datei, Screenshot oder Link"></picture></a><br>**Neuer Auftrag aus Slicer-Datei, Screenshot oder Link** |
| <a href="docs/screenshots/de/order-plates.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/order-plates.png"><img src="docs/screenshots/de/order-plates.png" alt="Platten pro Satz: fertig, läuft, offen, aus Vorrat"></picture></a><br>**Platten pro Satz: fertig, läuft, offen, aus Vorrat** | <a href="docs/screenshots/de/printer-timeline.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/printer-timeline.png"><img src="docs/screenshots/de/printer-timeline.png" alt="Drucker-Zeitstrahl mit geplanten Platten"></picture></a><br>**Drucker-Zeitstrahl mit geplanten Platten** |
| <a href="docs/screenshots/de/calc.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/calc.png"><img src="docs/screenshots/de/calc.png" alt="Vorab kalkulieren und Drucker vergleichen"></picture></a><br>**Vorab kalkulieren und Drucker vergleichen** | <a href="docs/screenshots/de/ideas.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/ideas.png"><img src="docs/screenshots/de/ideas.png" alt="Ideen: Merkliste mit Rohkosten, Kosten und Preis"></picture></a><br>**Ideen: Merkliste mit Rohkosten, Kosten und Preis** |
| <a href="docs/screenshots/de/statistics.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/statistics.png"><img src="docs/screenshots/de/statistics.png" alt="Statistik"></picture></a><br>**Statistik** | <a href="docs/screenshots/de/stats-money.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/stats-money.png"><img src="docs/screenshots/de/stats-money.png" alt="Statistik: Geld und Kundenrangliste"></picture></a><br>**Statistik: Geld und Kundenrangliste** |
| <a href="docs/screenshots/de/customers.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/customers.png"><img src="docs/screenshots/de/customers.png" alt="Kunden"></picture></a><br>**Kunden** | <a href="docs/screenshots/de/pay-all.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/pay-all.png"><img src="docs/screenshots/de/pay-all.png" alt="Zahlung für alle: ein Betrag für mehrere Posten"></picture></a><br>**Zahlung für alle: ein Betrag für mehrere Posten** |
| <a href="docs/screenshots/de/stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/stock.png"><img src="docs/screenshots/de/stock.png" alt="Lager: Drucke & Vorrat mit Wert"></picture></a><br>**Lager: Drucke & Vorrat mit Wert** | <a href="docs/screenshots/de/take-out.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/take-out.png"><img src="docs/screenshots/de/take-out.png" alt="Lagerort scannen: Was nimmst du raus?"></picture></a><br>**Lagerort scannen: Was nimmst du raus?** |
| <a href="docs/screenshots/de/models.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/models.png"><img src="docs/screenshots/de/models.png" alt="Modelle mit Auftragskarten"></picture></a><br>**Modelle mit Auftragskarten** | <a href="docs/screenshots/de/gallery.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/gallery.png"><img src="docs/screenshots/de/gallery.png" alt="Galerie"></picture></a><br>**Galerie** |

| Handy: Drucke | Handy: Druckseite | Handy: Offen | Handy: Vorrat |
|---|---|---|---|
| <a href="docs/screenshots/de/phone-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-list.png"><img src="docs/screenshots/de/phone-list.png" alt="Handy: Drucke"></picture></a> | <a href="docs/screenshots/de/phone-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-detail.png"><img src="docs/screenshots/de/phone-detail.png" alt="Handy: Druckseite"></picture></a> | <a href="docs/screenshots/de/phone-open.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-open.png"><img src="docs/screenshots/de/phone-open.png" alt="Handy: Offen"></picture></a> | <a href="docs/screenshots/de/phone-stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-stock.png"><img src="docs/screenshots/de/phone-stock.png" alt="Handy: Vorrat"></picture></a> |

| Bon für Kunden | Bon intern mit Kalkulation | PDF-Bericht |
|---|---|---|
| <a href="docs/screenshots/de/receipt-customer.png"><img src="docs/screenshots/de/receipt-customer.png" alt="Bon für Kunden"></a> | <a href="docs/screenshots/de/receipt-internal.png"><img src="docs/screenshots/de/receipt-internal.png" alt="Bon intern mit Kalkulation"></a> | <a href="docs/screenshots/de/cost-sheet.png"><img src="docs/screenshots/de/cost-sheet.png" alt="PDF-Bericht"></a> |

*Alle Bilder zeigen erfundene Beispieldaten aus dem eingebauten Demo-Modus. Hell oder dunkel folgt deinem GitHub-Design.
Zum Vergrößern anklicken. Neu erstellen: siehe [`docs/screenshots/capture.js`](docs/screenshots/capture.js).*

### Ablauf

```
 Bambu-Drucker ──► Home Assistant ──(Event „printlog“)──► printlog-Container ──► SQLite + Bilder
                    │  Bambu-Lab-Integration                 │  Weboberfläche auf Port 8095
                    │  Steckdose (optional)                  │  liest Zustände/Verlauf/Bilder über die HA-API
                    └─ eine Automation pro Drucker (Blueprint)
```

1. Die **Bambu-Lab-Integration** in Home Assistant liefert Druckstatus, Auftragsname, Gewicht pro AMS-Fach und Vorschaubild.
2. Eine **Automation pro Drucker** (aus dem mitgelieferten Blueprint) schickt beim Start, beim Ende und nach der
   Abkühlphase mit dem letzten Zählerstand ein `printlog`-Event.
3. Der **printlog-Container** hört über die WebSocket-API von Home Assistant mit, speichert jeden Druck und rechnet die Kosten.

Home Assistant bleibt schlank: Es schickt nur Events, Logik und Auswertung passieren im Container. Event, Sonderfälle
und HTTP-API im Detail: [docs/reference.md](docs/reference.md).

### Voraussetzungen

| Was | Hinweise |
|---|---|
| Home Assistant | Aktuelle Version (der Blueprint braucht 2024.10 oder neuer). |
| [Bambu-Lab-Integration](https://github.com/greghesp/ha-bambulab) | Über HACS. Liefert `…_print_status`, `…_print_weight`, `…_task_name`, die AMS-Fach-Sensoren und `image.…_cover_image`. |
| Steckdose pro Drucker *(optional)* | Braucht einen **Energie**-Sensor (kWh, Gesamtzähler) und am besten einen **Leistungs**-Sensor (W). Shelly, Tasmota, Zigbee usw. Ohne Steckdose trägst du in printlog eine feste Leistung pro Drucker ein. |
| Strompreis | In printlog eintragen (*Einstellungen → Strom*) oder *(optional)* eine Entität mit €/kWh. |
| Docker | Docker Compose oder Portainer auf einem Rechner, der Home Assistant erreicht. |

Andere Druckermarken werden nicht unterstützt: printlog baut auf der Bambu-Lab-Integration auf (Statusnamen, AMS-Gewichte,
Vorschaubild). Für Prusa, Klipper oder OctoPrint bräuchte es eine eigene Automation, die das
[printlog-Event](docs/reference.md#the-printlog-event) schickt; dafür bietet sich ein Fork an.

### Installation

#### 1. Home Assistant vorbereiten

1. Die **Bambu-Lab**-Integration über HACS installieren und die Drucker hinzufügen.
2. *(Optional)* Pro Drucker eine Steckdose mit Strommessung einbinden.
3. *(Optional, falls du den Preis nicht in printlog einträgst)* Einen Zahlenwert-Helfer für den Strompreis anlegen
   (€/kWh, Schrittweite 0,001). printlog liest standardmäßig `input_number.strompreis`; bei anderem Namen `PRICE_ENTITY`
   setzen oder ihn im Blueprint wählen.
4. Ein **langlebiges Zugriffstoken** erstellen: Benutzerprofil → *Sicherheit* → *Langlebige Zugriffstokens* → *Token erstellen*.

#### 2. Container starten

**Docker Compose**

```bash
git clone https://github.com/relax81/printlog.git
cd printlog
cp .env.example .env      # HA_URL und HA_TOKEN eintragen
docker compose up -d --build
```

Dann `http://<docker-host>:8095` öffnen. `http://<docker-host>:8095/health` liefert `200`, sobald printlog mit Home Assistant verbunden ist.

**Portainer (Git-Stack)**: *Stacks → Add stack → Repository*, dieses Repo, Branch `main`, Compose-Pfad `docker-compose.yml`,
Umgebungsvariablen `HA_URL` und `HA_TOKEN`. Updates später mit *Pull and redeploy* (oder GitOps-Polling).

#### 3. Blueprint installieren

Eine Sprache wählen, beide funktionieren gleich:
[`printlog_drucker.yaml`](blueprints/automation/printlog/printlog_drucker.yaml) (Deutsch) oder
[`printlog_printer.yaml`](blueprints/automation/printlog/printlog_printer.yaml) (Englisch).
Unter *Einstellungen → Automationen & Szenen → Blueprints → Blueprint importieren* mit der GitHub-Adresse der Datei
importieren, oder die Datei nach `/config/blueprints/automation/printlog/` kopieren und die Automationen neu laden.

#### 4. Eine Automation pro Drucker anlegen

*Blueprints → „printlog: Druck erfassen (Bambu Lab)“ → Automation erstellen*:

| Eingabe | Was auswählen |
|---|---|
| **Kurzname** | Kurz und eindeutig, Kleinbuchstaben, z. B. `x1c`. Darunter speichert printlog die Drucke, also später nicht ändern. |
| **Druckstatus** | `sensor.…_print_status` des Druckers. Die übrigen Entitäten findet die Automation über denselben Namensanfang. |
| **AMS-Einheiten** | Pro AMS der Sensor von Fach 1 (`sensor.…_tray_1`), in der Reihenfolge AMS 1, AMS 2 … Ohne AMS leer lassen. |
| **Externe Spule** | `sensor.…_external_spool` *(optional)* |

Die Gramm pro Fach kommen direkt aus der Integration (Attribute von `…_print_weight`, z. B. `AMS 1 Tray 2` oder `AMS 3H Tray 5`, die Werte des Slicers). Nur wo sie bloß die Gesamtmenge meldet, schätzt printlog die Aufteilung aus den Restmengen der Spulen (±10-g-Schritte). Bisher geschätzte Drucke werden einmal mit den echten Werten neu berechnet, sofern der Verlauf in Home Assistant sie noch hat. Ändern sich die Gramm eines Drucks, zieht auch die Aufteilung auf mehrere Rollen und das Abbuch-Protokoll mit (soweit noch nichts abgebucht ist). Nach dem Update den Blueprint neu importieren, damit die Automation Namen wie `AMS 3H Tray 5` versteht.
| **Energiezähler** / **Leistung** | kWh- und W-Sensor der Steckdose *(optional; die Leistung erkennt das Ende der Abkühlphase)* |
| **Strompreis** | Deine Preis-Entität *(optional)* |
| *Feinheiten* | Standby-Leistung (30 W), Abkühlphase höchstens (5 min), Nachlauf für den Zähler (70 s). Die Standardwerte passen zu Shelly. |

Für jeden Drucker wiederholen. Beim nächsten Druck erscheint er nach spätestens einer Minute in printlog, das Vorschaubild kurz danach.

#### 5. Einrichtung in printlog abschließen

Unter **Einstellungen**:

- **Drucker** – Anschaffungspreis, *Abschreiben über* (dein Ziel in Druckstunden), Wartung pro 1000 Druckstunden, feste
  Leistung für Drucker ohne Steckdose. Die Entitäten aus Home Assistant füllt printlog mit dem ersten Event selbst aus
  (✓ aktueller Wert, ⚠ Entität fehlt). Ein Drucker gilt als abbezahlt, sobald Kunden seinen Kaufpreis bezahlt haben,
  auch vor dem Stundenziel; was sie darüber hinaus zahlen, kann in die Abzahlung der anderen gehen (gleichmäßig oder
  nach Restbetrag).
- **Strom** – Preis pro kWh, wird mit jedem Druck gespeichert (optional rückwirkend ab einem Datum).
- **Filament** – €/kg pro Typ, optional pro Sorte, und eigene Filamente mit Hersteller.
- **Margen**, **Arbeitszeit** (Stundensätze), **Bon & PDF** (Logo, QR-Codes und die Adresse, die sie öffnen),
  **Ansicht** (Sprache, Farbschema), **Automatik** (Drucke Aufträgen zuordnen, Nachricht an HA) und **Daten & Backup**.
- **Filametrics** (optional) – API-Schlüssel aus Filametrics (*Einstellungen → API Keys*, `ak_…`), Vorwarnzeit und
  Mindestbestand für die Nachbestell-Warnung. printlog liest deine Rollen und merkt sie sich in seiner Datenbank,
  Seiten warten also nie auf die API. Standardmäßig fragt es nur bei Bedarf nach, was sich geändert hat: beim Öffnen
  der Filament-Seite (höchstens alle 5 Minuten, im Hintergrund, mit Statuspunkt), ein paar Minuten nach Druckende und
  einmal am Tag; die Rollen holt es nur nach einer Änderung neu. Alternativ regelmäßig (15 min Pro, stündlich Free)
  oder nur von Hand. Der
  Schlüssel liegt in einer eigenen Datei im Datenordner, nie in der Datenbank oder einem Backup. Alternativ
  `FILAMETRICS_API_KEY` im Stack setzen.
  **Einkaufspreis:** Rollenpreis ÷ Startgewicht (€/kg) steht neben deinem festen Kundenpreis pro Material. printlog
  ermittelt, welche Rolle im Drucker lag: *Einstellungen → Filametrics → Drucker zuordnen* verknüpft jeden
  printlog-Drucker mit einem Filametrics-Lagerort (automatisch nach dem Namen, er darf leicht abweichen); nur Rollen
  dieses Lagerorts zählen, nie Regal-Rollen. AMS-Fächer zählen nicht, Material + Farbe entscheiden und zeigt die Einkaufskosten pro Druck. Die Glocke fragt nicht mehr nach dem Einkaufspreis: Eine eindeutige Rolle wird automatisch zugeordnet (es zählt der Lagerort zum Druckzeitpunkt, auch für inzwischen gelöschte oder umgezogene Rollen; die Marke ist egal, die Farbe muss nur grob passen, Rollen ohne Farbwert werden über den Namen erkannt, Rollen ohne Preis ebenfalls), sonst bleibt der Einkaufspreis leer. Die Rolle ist auf der Druckseite wählbar. *Statistik → Geld →
  Einkaufsvorteil* = (Kundenpreis − Einkauf) × Gramm, nach Hersteller und Monat. Keine zusätzlichen API-Abrufe. Wird keine passende Rolle gefunden (z. B. nicht
  in Filametrics eingelegt), fragt die Glocke ebenfalls, mit einer Auswahlliste: oben die Rollen, die beim Druck im Drucker
  lagen, darunter weitere passende (Farbnähe zuerst), alles andere über „Andere Rolle…“. Eine Farbe, die Filametrics nur als
  Namen kennt (ohne Hex), ist nur ein Hinweis und schließt nie eine Rolle aus. **Spulen-Chip:** Bambu-Spulen haben einen
  Chip, Home Assistant zeigt seine Nummer am Fach (`tray_uuid`). printlog liest sie je Druck und verknüpft die Nummer still
  mit der Filametrics-Rolle (eine passende Rolle, oder bei mehreren die mit dem besten Restgewicht); ab dann gilt diese
  Nummer immer für diese Rolle, ohne Farbvergleich und ohne Frage. Nullen (leeres Fach, Spule ohne Chip) verknüpfen nie. Eine gelöschte Rolle gewinnt nie gegen eine passende Rolle im Drucker. Kennt printlog zum Druckzeitpunkt nur eine gelöschte Rolle, liegt aber jetzt eine passende im Drucker, entscheidet der Chip (still); ohne Chip fragt printlog, statt still zu überspringen. Als „Rolle gibt es in Filametrics nicht mehr“ übersprungene Drucke werden automatisch neu geprüft.
  Ändern der Rolle am Druck oder eine Antwort aktualisieren die Verknüpfung. „Andere Rolle…“ durchsucht alle Rollen (Text, ID, eingefügte
  Rollen-Adresse oder 📷 Scan des QR-Codes der Rolle). Im Abschnitt Material eines Drucks lässt sich die Rolle
  nachträglich ändern; war der Verbrauch schon abgebucht, bucht printlog um (alte Rolle +g, neue Rolle −g).
  **AMS-Backup:** Kam ein Material aus zwei Rollen derselben Farbe, schlägt die Glocke eine Aufteilung vor („88 g von der
  kleinen Rolle + der Rest von der nächsten“) und übernimmt sie mit einem Tipp, oder „Aufteilen…“ für Gramm je Rolle.
  Der Einkaufspreis wird gewichtet, abgebucht wird je Rolle. Ähnliche, aber nicht gleiche Farben oder eine unklare
  Reihenfolge fragt sie immer, nie raten.
  **Verbrauch abbuchen** (standardmäßig aus): *Nur protokollieren (Probelauf)* notiert nach jedem Druck, wie viel Gramm
  printlog von welcher Rolle abbuchen würde, ohne etwas zu schreiben; *Filament → ⚖ Abbuchen* vergleicht das mit deinen
  eigenen Wiegungen in Filametrics (zwischen zwei Wiegungen einer Rolle). *Wirklich abbuchen* (Filametrics Pro) bucht
  den Verbrauch über die API, jeden Druck höchstens einmal und nur für Drucke, die nach dem Umschalten fertig werden.
  Bei 0 g, geschätzten Gramm (Mehrfarbig ohne Werte pro Fach), unklarer Rolle oder zu wenig Rest fragt stattdessen die
  Glocke. Zeigt Filametrics seit Druckstart schon eine Abnahme (z. B. gewogen), bucht printlog nicht noch einmal.
  Rollen im Protokoll, im Waage-Vergleich, auf der Druckseite, in der Glocke und im *Bestand* („n Rollen“ anklicken)
  verlinken auf die Rolle in der Filametrics-App (↗, neuer Tab).
- **Swatch-Etiketten** – *Filament → 🏷 Etiketten*: Materialien wählen (Suche, alle auswählen), Druckdatum einstellen
  (Standard heute, steht klein unten, damit man Chargen vergleichen kann) und 40-×-30-mm-Etiketten (links Hersteller,
  Sorte, Farbe, rechts QR-Code) als PNG, ZIP mit PNGs oder PDF mit 40-×-30-mm-Seiten (ein Etikett pro Seite) zum direkten Drucken ausgeben. Der QR-Code und ein NFC-Tag
  (Knopf *Link*) enthalten nur den Link zur Materialseite in Filametrics, funktionieren also auch unterwegs und ohne
  printlog. Der Drucker wird gemerkt (gespeicherte Bluetooth-Erlaubnis von Chrome): nach Neuladen oder Zurück verbindet die Seite ohne neues Pairing-Fenster. Die Suche im Tab Etiketten und im neuen Tab Bestand findet alle Wörter in beliebiger Reihenfolge, in Name, Sorte, Tags (Silk, Matte …) und mit englischen oder deutschen Farbnamen (z. B. `silk silber`). *Als gedruckt markieren* lädt die Seite nicht neu (die Druckerverbindung bleibt). *Als gedruckt markieren* zeigt, welche Swatches noch fehlen. Mit einem Niimbot B1 druckt *Auf Niimbot B1 drucken* die gewählten Etiketten (203 dpi,
  320 × 240 px) direkt aus dem Browser per Web Bluetooth (Chrome/Edge über HTTPS, nicht eingebettet in Home Assistant; vor dem Druck liest es die eingelegte Rolle aus dem Drucker (Größe, Rest) und warnt
  bei anderer Größe oder zu wenigen Etiketten; der
  Server braucht kein Bluetooth; Bibliothek [NiimBlueLib](https://github.com/MultiMote/niimbluelib), MIT, in `app/static`).
  printlog liest außerdem den Filametrics-Material-Tag „Swatch“ (nur lesend, höchstens
  einmal am Tag) und zeigt Materialien mit Tag auch ohne Bestand (alle Materialien werden einmal und dann wöchentlich im Hintergrund durchgesehen, nicht bei jedem Aufruf); Filter: Swatch vorhanden, Swatch da aber neues Etikett
  fehlt, noch nicht gedruckt, ohne Swatch aber angebrochene Rolle (Restgewicht deutlich unter Startgewicht). Ein Lesezeichen auf dem Tab öffnet das Etikett
  der Filametrics-Materialseite, auf der man gerade ist. Nur lesend.
- **Barcode-Scanner** (optional) – ein Handscanner (z. B. NETUM C750) koppelt per Bluetooth mit einem ESP32 mit
  [scanbridge](https://github.com/slastra/scanbridge), der jeden Scan an deinen MQTT-Broker schickt (z. B. das
  Mosquitto-Add-on in Home Assistant). *Einstellungen → Scanner*: Broker, Port, Benutzer, Passwort (oder Stack-Variable
  `SCANNER_MQTT_PASSWORD`), Topic-Präfix (Standard `scanbridge`) und Modus: *Probelauf* (Standard: erkennen, antworten,
  protokollieren, nichts verschieben), *Scharf* oder *Aus*. Erst den Gegenstand scannen, innerhalb von 60 Sekunden das
  Ziel. Filament-Rollen werden nur in Filametrics verschoben (`PATCH location_id`, braucht Pro; der QR einer Spule
  verschiebt die Rolle darauf), Zubehör und Drucke nur in printlog. Ein Drucker, dessen Slots alle belegt sind, nimmt keine Rolle mehr an (Filametrics lehnt ab, printlog meldet „Drucker voll“). Eine *leere* Spule plus ein Nachfüll-Filament (in beliebiger Reihenfolge) legt das Filament auf die Spule (`PATCH /api/spools/{id}/swap-filament`; orange LED und Info-Ton bei der leeren Spule; Schalter *Leere Spulen auffüllen* im Tab, standardmäßig an). Unklares wird abgelehnt (rote LED, Grund im
  Protokoll) und nie später nachgebucht. Das *Scanner-Protokoll* (Link im Tab) zeigt jeden Scan mit Grund (neue Scans erscheinen live nach ca. 1–2 s, ohne Neuladen), macht
  Verschiebungen rückgängig und hat ein Feld *Testscan*. Der Knopf *ESP-Firmware* öffnet den Webflasher von
  [printlog-scanbridge](https://github.com/relax81/printlog-scanbridge) (im Browser flashen, dann WLAN, MQTT und Pins auf der
  Einrichtungsseite des ESP eintragen). Es darf nur ein Programm auf Scans antworten. Test von Hand:
  `mosquitto_sub -t 'scanbridge/+/verdict' -v` und
  `mosquitto_pub -t scanbridge/test/scan -m '{"seq":1,"id":"test","code":"L-XXXX"}'`. Details in
  [docs/reference.md](docs/reference.md#barcode-scanner-mqtt).

#### 6. Optional

- **Reverse Proxy** (Nginx Proxy Manager, Traefik, Caddy …): einen Hostnamen auf `<docker-host>:8095` zeigen lassen, WebSocket an.
- **Home-Assistant-Dashboard**: printlog mit einer *Webseite*-Karte einbetten; läuft HA über HTTPS, auch printlog über HTTPS aufrufen.
- **Ordner-Links unter Windows**: *Einstellungen → Windows* bietet eine Einrichtung per Doppelklick, die den Link-Typ
  `printlog-open:` einträgt und den Ordner eines Drucks im Explorer öffnet (3D-Dateien nur innerhalb eines gewählten
  Projektordners; ein Link startet nie Programme).
- **Android-Teilen-App** für Ideen: siehe [`android/README.md`](android/README.md).

### Konfiguration

Umgebungsvariablen (in `.env` oder im Portainer-Stack); alles andere stellst du in der Oberfläche ein.

| Variable | Standard | Zweck |
|---|---|---|
| `HA_URL` | `http://homeassistant.local:8123` | Adresse von Home Assistant, wie der Container sie erreicht. |
| `HA_TOKEN` | – (Pflicht) | Langlebiges Zugriffstoken. |
| `PRICE_ENTITY` | `input_number.strompreis` | Preis pro kWh, falls ein Event keinen mitbringt. Unwichtig, sobald unter *Einstellungen → Strom* ein Preis steht. |
| `TZ` | `Europe/Berlin` | Zeitzone für Datum, Statistik und Backup. |
| `PRINTLOG_PORT` | `8095` | Port auf dem Docker-Host. |
| `BACKUP_DIR` | leer (aus) | Backup-Ziel im Container, z. B. `/backup` (dort einen Ordner einhängen). |
| `BACKUP_HOUR` | `3` | Standard-Uhrzeit für den Backup-Zeitplan. |
| `IMPORT_MAX_MB` | `4096` | Größtes ZIP, das sich einspielen lässt. |
| `SAFETY_KEEP` | `5` | So viele automatische Sicherungen vor Einspielen/Zurücksetzen bleiben. |
| `IMAGE_DELAY_S` | `60` | Sekunden bis zum Abruf des Vorschaubilds nach dem Start. |
| `FILAMETRICS_API_KEY` | leer | Optionaler Filametrics-API-Schlüssel; geht dem Feld unter *Einstellungen → Filametrics* vor. |
| `SCANNER_MQTT_PASSWORD` | leer | Optionales MQTT-Passwort für den Barcode-Scanner; geht dem Feld unter *Einstellungen → Scanner* vor. |
| `ENERGY_ENTITY` | leer | Nur für Updates von sehr alten Ständen. |
| `LOG_LEVEL` | `INFO` | Log-Level. |

- **Daten** liegen im Docker-Volume `printlog-data`: `printlog.db` (SQLite), `images/` (Vorschaubilder, Fotos, Logo),
  behaltene Slicer-Dateien in `slicer/` und die eigene Kopie der Demo in `demo/` (kann jederzeit weg).
- **Backups**: *Einstellungen → Daten & Backup* lädt alles als ein ZIP herunter und spielt es wieder ein (mit Vorschau und
  vorher einer automatischen Sicherung in `sicherungen/`). Mit `BACKUP_DIR` hält ein geplantes Backup die letzten 14
  Datenbank-Kopien und einen Spiegel der Bilder. *Zurücksetzen* (nur Drucke oder alles) fragt einen Code ab und sichert vorher.
- **Backup nach Google Drive** (optional, mit eigenen Google-Zugangsdaten): Nach demselben Zeitplan lädt printlog die
  Komplett-ZIP in dein Drive hoch, in den Ordner `printlog-backup`, und behält nur die neuesten N (Standard 5). printlog
  sieht nur Dateien, die es selbst angelegt hat (Bereich `drive.file`), und braucht keine Adresse von außen. Einmalige
  Einrichtung, etwa 10 Minuten, kostenlos:
  1. In der [Google Cloud Console](https://console.cloud.google.com/) ein Projekt anlegen und die **Google Drive API** aktivieren.
  2. *OAuth-Zustimmungsbildschirm*: App-Name „printlog“, Zielgruppe **Extern**, Bereich `.../auth/drive.file` hinzufügen und
     die App **veröffentlichen** („In Produktion“). Im Status „Test“ läuft die Anmeldung alle 7 Tage ab. Für diesen Bereich
     ist keine Google-Prüfung nötig. Google fragt nach Startseite und Datenschutzerklärung: dieses Repository und
     [PRIVACY.md](https://github.com/relax81/printlog/blob/main/PRIVACY.md) angeben.
  3. *Clients → Client erstellen*, Typ **Fernseher und Geräte mit begrenzter Eingabe**. Client-ID und Schlüssel kopieren.
  4. In printlog: *Einstellungen → Daten & Backup → Google Drive*, beides eintragen, speichern, **Mit Google verbinden**
     klicken, den angezeigten Code unter der angezeigten Google-Adresse eingeben und den Zugriff erlauben (bei „nicht
     bestätigter App“: *Erweitert → Weiter zu printlog*).

  Die Sicherungen lassen sich mit einem Passwort verschlüsseln (AES-256-GCM); sie enthalten Kundenadressen und Fotos. Ohne
  das Passwort ist eine verschlüsselte Sicherung wertlos, also gut aufheben. Zum Wiederherstellen die Datei aus Drive laden
  und unter *Sicherung einspielen* hochladen (bei `.zip.enc` das Passwort eintragen) oder anderswo mit
  `python -m app.gdrive decrypt datei.zip.enc datei.zip` entschlüsseln. Client-Schlüssel, Token und Passwort liegen in
  `gdrive.json` im Datenordner, nie in der Datenbank oder einer Sicherung. Schlägt eine Sicherung fehl, zeigt die Glocke eine
  Karte. Optionale Stack-Variablen: `GDRIVE_CLIENT_ID`, `GDRIVE_CLIENT_SECRET`, `GDRIVE_KEEP`.
- **Sprache** gilt für Oberfläche, Bons, PDF und CSV (deutsches CSV mit Semikolon, englisches mit Komma).
- **Demo-Modus** (`/demo/`) nutzt eine eigene Datenbank, bekommt keine Events von Home Assistant und schreibt nie ins Backup.
- **Keine Anmeldung**: printlog nur im Heimnetz betreiben oder hinter einen Reverse Proxy mit Zugangsschutz stellen.

### Aktualisieren

`git pull && docker compose up -d --build` (Portainer: *Pull and redeploy*). Die Datenbank wird beim Start angepasst. Hat
sich der Blueprint geändert, ihn neu importieren und die Automationen neu laden; bestehende Automationen behalten ihre Eingaben.

Die Zeile unten auf jeder Seite zeigt den laufenden Stand, z. B. `printlog v53 · 1a2b3c4 · Build 28.11.26 06:31`: Die Zahl
ist der Pull Request des letzten Merges auf `main`. Portainer baut ohne `.git`, deshalb schreibt eine GitHub Action
(`.github/workflows/version.yml`) sie nach jedem Merge in `app/release.json`; im Fork der Action das Pushen erlauben
(*Settings → Actions → General → Workflow permissions → Read and write*). Auch abrufbar unter `GET /api/version`.

### Fehlersuche

- **`/health` liefert 503** – keine Verbindung. `HA_URL` (vom Container erreichbar?) und `HA_TOKEN` prüfen, `docker logs printlog` ansehen.
- **Drucke erscheinen nicht** – Ablaufverfolgung der Automation in Home Assistant prüfen und ob der Kurzname gesetzt ist.
- **Keine kWh / „Zählerstand fehlte“** – Steckdose war offline oder der Energie-Sensor stimmt nicht; *Einstellungen → Drucker* prüfen oder eine feste Leistung eintragen.
- **Drucke doppelt** – zwei Automationen melden denselben Drucker. Pro Drucker nur eine behalten.
- **Kein Vorschaubild** – die Integration lädt es erst kurz nach dem Start; printlog holt es am Druckende noch einmal.
