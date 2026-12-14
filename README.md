# printlog

**[English](#english) · [Deutsch](#deutsch)**

---

<a id="english"></a>

## English

**A print history for your Bambu Lab printers, with evaluation and real costs, fed by Home Assistant.**

printlog is a small self-hosted web app that keeps a complete log of every print automatically: when it ran, on which
printer, what it printed, how much filament from which AMS slot, how much electricity it used and how it ended. On top of
that history you get statistics, a calendar, your own photos and notes, and an exact cost calculation per print, with
selling prices, customers and payments if you need them. It runs as a single Docker container next to Home Assistant
and never talks to the Bambu cloud.

The interface is available in **English and German** (Settings → View → Language, or automatically from your browser),
in a **light and a dark** colour scheme (Settings → View → Colour scheme, or automatically like the device).

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/prints.png"><img src="docs/screenshots/en/prints.png" alt="printlog: list of prints"></picture>

> **About this project:** printlog is built for my own setup (Bambu Lab printers, Home Assistant, a few smart plugs)
> and will stay tailored to it. You are welcome to use it as it is. If you want to change it substantially, please
> **fork it** and make it your own; larger feature pull requests will most likely not be merged. Bug reports and small
> fixes are welcome.

### Contents

[Features](#features) · [Screenshots](#screenshots) · [How it works](#how-it-works) · [Requirements](#requirements) ·
[Installation](#installation) · [Configuration](#configuration) · [Updating](#updating) · [The printlog event](#the-printlog-event) ·
[Other printers](#other-printers) · [Troubleshooting](#troubleshooting) · [API](#api)

### Features

**Print history**

- **Automatic log** of every print: start, end, duration, status (finished / failed / incomplete), task name, printer,
  cover image, filament per AMS slot with colour, and kWh.
- **Find anything again** – live search over name, material, customer, notes and model links; filters for printer,
  month, status, material, customer and payment as compact chips (an active filter shows its value and an ✕ to remove it);
  table or gallery, optionally grouped by day. Newest first by default; an order counts with its latest print, so it
  moves to the top as soon as you print something for it again (even if an older print from stock was added). A small
  "Sorted:" line below the tiles switches to oldest first, most expensive first or name A–Z, and the browser remembers it.
  The tiles above the list follow the filters, including **Open**: what is still to be paid for the filtered prints
  (e.g. one customer).
- **Open items** – the **Open** view next to Table and Gallery lists every print that is not fully paid or handed over yet,
  grouped by customer with the open amount and pieces per customer and buttons to record a payment or hand-over right there.
  Customers with **No billing** and failed prints that are not charged are left out; gifted prints only show up until they are handed over.
  The counter on the tab, the **Open** tile and the tiles in the view all count the same open items ("44 of 47 items" with money, "26 of 47 items" to hand over).
  On a print's **Billing** tab, **✓ Fully paid** books the open rest dated today, like the menu under **Open**; the form below is for partial amounts or another date.
- **One payment for several items** – when a customer pays one lump sum for several prints or orders, **💶 Payment for all**
  (in the customer's header under **Open**, on the customer page and in the **Open** tile when the list is filtered to one customer) or **💶 Payment** in the multi-select bar opens a window
  with all open items of that customer. Tick what the money is for, enter the amount (it starts with the open total) and see right
  away what each item gets: *oldest first* or *proportional*. Too little leaves the rest open; too much goes as a tip to the newest
  item, is spread across all of them or is kept as **credit** for the customer, which the next payment can use. Every item gets a
  normal partial payment, and *Undo* takes the whole booking back.
  If a customer paid more than the price (a tip), it already counts in revenue and profit: the profit tile on the customer page
  and in statistics says *incl. … in tips*, and the customer page shows a **Tips** tile marked *included in profit*.
  If the customer pays a bit less and that's fine, choose *That's fine: take off … as a discount* instead of leaving the rest
  open. The missing amount is saved as a one-time **discount** on each item: the receipt shows *Subtotal* and *Discount*, the PDF
  lists it under prices, the detail page shows it with *Remove discount*, and profit (customer page and statistics) says
  *after … discount*. The customer page also has a **Discount** tile. *Undo* takes the discount back too.
- **Payment history** – the **Payments** view in the print list (next to *Open*) lists every payment, newest first, with
  month totals and tiles for the amount received, number of payments and customers. Month and customer filter by the payment
  date. A *Payment for all* shows as one row (“Payment for 6 items”) that opens to its items. Every payment has a **Receipt**
  button that shows the receipt as it was on the payment day (payments and handovers up to the end of that day); a payment for several
  items also has a **Payment receipt** listing all items with amount and note. On the customer page payments sit in the **History** together with the prints.
- **Assign customers in two taps** – a print without a customer shows a **👤 ＋ Customer** chip right in the list (also on
  the phone and on the print page). Tap it, pick a customer, done: no Edit tab, no Save button, and an *Undo* for ten seconds.
  The picker has a search, the three most recent customers and a suggestion: if you printed the same model for someone
  before, the chip already reads *Tom ? ✓* and the ✓ alone assigns it. For many prints at once use *Select → 👤 Assign customer*
  (e.g. together with the filter *Customer: none*). **＋ New customer** creates one with just a name. In an order the customer
  applies to all its prints.
- **Your own details** – photos (camera upload, auto-resized; on the print's overview, no extra tab), notes (editable right in the overview), filament notes (e.g. the exact colour name),
  MakerWorld / Printables links with their title, a local folder path, and a short PL number per print (e.g. `PL-7K3Q`).
- **Multi-colour prints without grams per tray** – some printers/AMS units (e.g. an AMS reported with ID 32) only give
  Home Assistant the total weight. printlog then takes the trays the print used from `…_task_name` (`ams_mapping`) and
  estimates the grams per tray from the spool levels before and after the print (shown with ≈, about ±5 g). This runs
  automatically about 10 minutes after a print ends, and for prints of the last days; *Edit → ↻ Estimate filaments from
  Home Assistant* does it by hand (HA keeps about 10 days of history).
- **Correct filaments** – under *Edit* you can change filament, colour and grams of a finished print, e.g. when the printer
  reported the wrong material (also your own filaments with brand) or 0 g (happens with the Bambu integration right after a cancelled print; the print then
  shows a hint). **＋ Add filament** adds more filaments from your settings with a colour note (e.g. a multi-colour print that only reported one),
  ✕ removes them again. Costs are recalculated, changed entries are marked with ✎.
- **Failed prints** – cancelled prints count as failed automatically, and you can mark any print yourself with
  **⚠ Failed print** at the top of the print page (next to Share), e.g. when it finished but the settings were off; the red
  box opens right away, and *Not a failed print* in it takes the mark back. Pick a cause (filament broke, settings, material, adhesion, printer fault, customer changed their mind,
  other) and decide what the customer pays: nothing, a share (in % or as an amount) or the full price. A charged failed
  print then shows under **Open**, on the receipt and in the PDF like any other print. Notes and photos document what
  happened (the note can be typed right in the failed-print box; with **Other** the text field opens straight away), and
  the reprint can be linked. Statistics show failed prints by cause, what was charged and what you carry yourself.
- **Partial failures** – if only one part on a plate failed (e.g. the badge came out fine but the flag goes in the bin),
  mark the print as failed and tap **✓ fine** on the good parts under *What failed?*. The good parts count as done in the
  order and are charged as usual; the failed ones stay open there (marked ✕) until they are reprinted (a whole failed print
  also shows as ✕ on its open field; if you entered the parts on the print, the field reads e.g. *Badge ✓ | Flag ✕ open*, good parts green, missing ones red), and the bell then asks
  *Is this the missing … from PL-XXXX?*. The failed share of the cost is suggested by weight (if printlog knows the grams of
  every part) or by count, and can be changed with a slider; *nothing / share / full* then only applies to that share.
  In an order, printlog uses the parts it knows (from the slicer file or *What is on this plate?*); if a plate has only one
  known part (e.g. *Badge & Flag*), you enter what was on it (suggested from the name or the slicer objects); the field in
  the order then stays open until the failed piece is reprinted. For a print without an order you enter the parts yourself (suggested from
  the slicer file's objects or from the name, e.g. *…_Badge & Flag*); then the share goes by count.
- **Group prints into an order** – things made of many parts are often printed on several printers at once. Select the prints
  (*Select → 📦 Make order*), give it a name, a customer and the number of finished items, and printlog creates an order that is
  already printed. The list shows it as one row with the summed costs and a ▾ to fold out the single prints; the order page has
  all prints, a timeline per printer (short prints that are too narrow for their name get a number and a legend below) and
  photos, and it is billed as a whole: price, payments, hand-overs, receipt and PDF run through the order. Failed prints in it
  that are not charged do not count towards the price. The single prints keep their details and can be removed from the order
  again; *Ungroup* (under *⋯ → Open billing row*) turns everything back into single prints. Statistics keep counting prints.
  **＋ Add print** opens a searchable list of prints without an order (same customer and closest in time first); failed prints
  carry a red **⚠ Failed print** pill with their cause, so they are not added by mistake. Internally a billed order keeps a
  billing row (formerly called *project*); the interface only says *order*.
- **Split pieces between customers and stock** – printed 10 clips, 2 go to Tom, 4 to Anna and 4 stay on the shelf?
  **✂ Split** on the print page shares the quantity between customers; whatever is left over is your **stock**. The list keeps
  one row with chips like *Tom 2 · Anna 4 · 📦 Stock 4*, and each customer gets their own share with its own price
  (cost per piece incl. accessories and work + their margin, or a final price), payments, hand-overs and receipt, so **Open** shows exactly what each one
  still owes. Stock lives under **Storage → Prints & stock** (the **Stock ↗** button in the print list jumps there): it lists everything on the shelf with its value at cost; **Give …** hands pieces to
  a customer later (the price suggestion is configurable under *Settings → Margins*) or writes them off without a customer
  (used myself, broken, lost). Orders of several prints are split in **sets** (the order's quantity), and single parts of a set can be given
  away on their own, e.g. just one head of a figure kit. Pieces can also go into an **order** (an existing one or a new one
  named right in the split window), e.g. 4 of 10 clips for the workshop wall: their share of the cost then counts in the order.
  Later pieces from stock go the same way: **Give …** → *Into an order …*, or **＋ From stock** below the prints of an order,
  which lists every split print with pieces left and takes the chosen number into the order.
- **Models** – a model is a design you print more than once, on whatever printer or plate. When a print finishes,
  printlog assigns it to a model by points: same name (or a learned alias) +60, similar name +35, very similar cover
  image +25, same print file +10, same plate +5, weight per piece within ±15 % +5. From 85 points it assigns the model
  automatically; 60–84 it assigns it tentatively and asks; 35–59 it only suggests one; below that it creates a new model.
  If two models fit almost equally well, it always asks. Your answers are remembered: a confirmed name becomes an alias,
  a rejected pair is never suggested again. A running print is already recognised when the match is certain (85+ points
  without the weight); otherwise recognition waits for the end. A print that gets a model automatically or by your answer
  takes over the model link, title and folder of the model's last print if it has none of its own. Recognised wrongly?
  Open the 🧩 model badge on the print page (▾) and choose **✕ Not this model …**; after a second confirmation it is detached: the print gets its own model, inherited
  links are removed and that name is never matched to the old model again. The **Models** page (top menu) lists every model with its prints and lets you rename (the old name stays as an alias, so
  new prints with the old file name are still recognised), merge (pick the target in a searchable list) and remove aliases; design time is set per model with a switch
  **Once / Spread** (over N prints) and saves right away. On the first start the existing history is sorted into models silently, without questions.
  Mark models you print a lot with a **★ favourite**; filter chips show favourites, models printed often (5+), models not
  printed for a while, or the models of one customer. Each model shows who it is mostly printed for and how many pieces fit
  on a plate, and **Print again** puts it straight into an order (see below). One-off models you will not need again can be
  **🙈 hidden**: they leave the list (filter chip *Hidden* brings them back), prints and costs stay, and recognition still
  knows them, so printing one again puts it back in the list by itself. Models without any prints (e.g. after deleting a
  test print) are not listed.
- **Photos, model link and report** – an order page has a **📷 Photos** box with every photo of its prints (take one or
  pick from the gallery right there). Photos always belong to a print, so the same photos show on the order, on
  the model (small strip in its row on the **Models** page, with *＋ Photo*) and in the gallery.
  An item that has a model links to it (*🧩 Model*), and a model shows its orders (*📋 Order: …*). Models are still created
  by themselves when a print finishes: a sliced file with several plates becomes one model with its parts, a part printed
  with its own file name becomes its own model. **📄 Report** (order: costs incl. printer, raw costs only – filament and electricity –, both side by side, or without prices; model) creates a PDF for your
  archive: photos, QR codes for the model link (MakerWorld, Printables …) and for printlog, key figures, a table of the
  plates/parts with average time, grams and cost and, below each part, its prints (date, PL number, failed ones in red), and
  the note. The printlog QR code opens wherever printlog is reachable (*Address for QR codes* in the settings).
- **Share an order** – the order page has the same **📤 Share** button as a print: once billed it offers the customer and
  internal receipt image and the label once it is billed, and always the report; pills below it switch between its four variants, the last choice is
  remembered (on a phone via the share sheet, otherwise as a download). *Print again* and *Delete* sit behind **⋯**.
- **Order page tabs** – an order has the tabs *Overview* (items, assigned prints, billing step), *Billing*, *Work* and
  *Photos*. Before billing, *Billing* holds the deposit; afterwards final price, payment, handover and split, and saving there
  brings you back to the order. *Costs in detail* lives in *Billing* too.
  After billing, prints added later count too (with a timeline), and *Work & accessories* is edited right on the order.
- **Projects → orders** – *Settings → Data & backup → Projects → orders* turns every project without an order into an
  order (same customer and title, one item per model, billed through the project). It shows a preview first, makes a safety
  backup when you click *Switch now*, and *Undo* removes those orders again; payments, hand-overs, photos and costs are not
  touched. Afterwards a project opens its order (the project page stays reachable via *⋯ → Open billing row*), grouping
  prints via *Select* creates an order right away, and every order has its own **PL number** (billed: the project's),
  so search and QR codes find it.
- **Orders** – what a customer ordered, from the request to the bill. An order has a customer, a title, an optional due
  date and an **agreed price**, a note, and one or more items: a known model or **free text** for something you have never printed.
  Each item can carry a **model link** (MakerWorld, Printables …); leave the item empty and the page title becomes its name.
  For free text you can enter an optional estimate (plates per set, pieces per plate, print time per plate) right away;
  ✏️ next to an item edits these later. The link is copied to the prints assigned to the item.
  **New order** is laid out in three cards: *1 What gets printed?* with the sources as large tiles right on the page
  (slicer file, screenshot, MakerWorld link, by hand – drop a file or paste a screenshot onto it, *Keep file* next to it),
  after which the per-plate table appears there; *2 For whom and by when?*; *3 Price* with the calculated price to take
  over in one click and a **🎁 Gift** tick: the order has no price, never counts as open, and *To billing* marks the order
  as given away (costs stay in the statistics). The tick is also under ✏️ *Edit* of an order.
  The **Orders** page is a board *Open / In progress / Done · to bill* (tabs on the phone). In every column customer orders
  come first and a section **🏠 Private** below holds orders without a customer or for a customer with *No billing* (own
  use, stock); a 🎁 gift follows its customer. The **⚑** on a card sets the **priority** – 🔥 *Urgent* (top of the column,
  planned first), normal, 💤 *When there's time* (planned last) – or **⏸️ Waiting** with a reason (default *Filament*) and an
  optional *from* date: the card gets an orange frame and strip, its plates are planned from that day (without a date not
  at all), and the pause ends on that day, with *▶ Resume* or as soon as a print of the order starts. Assign prints to an item and
  printlog counts the pieces (failed prints do not count), shows a running print live, sets the order's customer on the
  print and estimates what is left from the model's recent prints: plates, print time and a price with the customer margin.
  Once everything is printed, the price uses the actual costs instead of the estimate. For a customer with **No billing**
  the order shows no price and no profit, but the raw cost (filament + power, without printer); a customer without a margin
  sees the raw cost in small print under the costs.
  Plates of an item show the actual time, grams and cost of their print once printed (green *actual* tag), with the
  estimate in a dashed tag next to it; a finished order compares *Estimate before* with the actual cost and grams.
  A small *Cost / Raw cost* switch above the plates shows either the full cost or only filament + power (remembered).
  Prints made before the order: *＋ Assign print* has a search for older prints (name, file or PL number) and, for items
  per plate, a plate choice – if the plate's name is in the print (e.g. *…_Beine* → *Beine*) it is preselected. An open
  field's menu lists up to three matching prints without an order (those whose name fits the plate first) to pick with one
  tap, plus *Assign an existing print …* for the search; a print's page has *📋 To order …* with the open orders, items
  and plates. A print of a single part keeps the item's name and plates: a free-text item with several plates only takes
  over a model from a print of its own slicer file or a model of the same name.
  Started printing before setting up the order? *📋 To order …* → **＋ New order from this print** (also while it is
  still running) creates an order with one item from the print – model or name, customer, model link and slicer file –
  and assigns the print right away, on its plate if the model has several. Without open orders the button reads
  *📋 New order*; the *Just printed* card has the same choice under *Order*.
  Below the figures, **Cost details** (folded, hidden in discreet mode) lists what the assigned prints cost so far:
  electricity, filament, printer (depreciation + maintenance), accessories and work, how much went into failed prints and
  the raw costs (filament + electricity, plus accessories and per set or piece, if raw costs are shown), next to the prices
  with margin, the estimate for the whole order and the profit (against the estimated costs while not everything is printed).
  **⏱ Labour** below it holds work for the whole order: preparation once, post-processing per set/piece or once, at the
  hourly rate from the settings. It counts in *costs so far*, the price and the cost details (instead of the labour guessed
  from earlier prints of the model), *To billing* moves it into the order's *Labour & accessories* tab, and *Print again* copies it.
  **To billing** groups the prints (a single print stays single) and the agreed price becomes the final price;
  the quantity is the sum of the items. Payment and hand-over then
  work as usual, with the same 💶/📦 pills on the order page as in the print list, and once both are done the order moves to the archive. Until then the order's prints are not listed one by
  one under **Open**: the customer gets one order row (agreed or estimated price, how much is printed) with
  **💶 Deposit** (folded on the order page until something is paid), which counts as the first payment at **To billing**. **Print again** on the
  Models and customer pages suggests the customer, the last quantity and an open order of that customer.
  **↻ Print again** on an order (and on every row of the searchable archive) turns an old order into a template: a new order
  with the same items, quantities, plates, estimates and links; you only pick the customer and title. Prints, payments,
  due date and agreed price start fresh. *New order* links to the archive via *Repeat an old order*.
  Archive rows also show the order's model links (MakerWorld, Printables …) as small 🔗 pills, so you can quickly look up
  what it was; one link shows its domain, several show the item name.
  Each row shows the order's own photos first (📷 count), then the model pictures; **☰ List / ▦ Tiles** switches
  to a gallery with large photos, and the choice is remembered.
  **Automatic:** when a print starts that matches an open item (same model by name, file and plate, or the same name for a
  free-text item), printlog assigns it, fills in the pieces per plate from the model's last good print and marks it
  *automatic*. If several orders match, the 🔔 bell asks which one (due first is suggested), or *no order* for stock and own
  use. A free-text item takes over the model once its first print has one. If you printed more than ordered (orders with one
  item), **To billing** offers to put the extra pieces into stock: the customer gets a share with the ordered quantity.
  Settings → Automation → *Orders: assign prints* switches between *automatic, ask when unsure*, *always ask* and *off*; only
  prints from the moment it is switched on are matched.
  **Plates per set:** projects with several build plates (e.g. from MakerWorld) are tracked per plate. printlog learns
  the plates of a model from the plate number in the print file; for something never printed you enter the number of
  plates. The item then counts sets, and a table *plate × set* shows each field as done, running, open, *from stock* or
  *not needed* – a tap on a field opens a small menu: print, take from stock or not needed. Plates in a **choice group**
  (e.g. “Design” A or B) are alternatives: one per set, pick the other one with *Choose for set n*. New prints are assigned to the plate they belong to, and only
  while that plate is still needed. Without a plate number (e.g. a plain .gcode sent from the slicer) the plate is
  recognised by its name in the print name (“…_Antler tips” → plate “Antler tips”). *From stock* fields are booked out of stock for the customer at **To billing**
  (at 0 € when an agreed price is set). Plate names and groups are set under *Edit parts* and apply to every order
  with that model. Each row shows its **printer** as a coloured pill (same colour as in the statistics): the printer it
  is running or was printed on, otherwise the one from the estimate. With several printers a bar above the table lists
  each printer with its open plates and remaining time; tap one to highlight only its plates.
  **Parts instead of plate numbers:** the rows of the table are really *parts* of a set (e.g. “Arms + hands”, “Legs”).
  By default part n is plate n of the file the model was first printed with. Print the same figure split differently
  – everything on one plate, or finer on a smaller printer – and each print simply ticks off the parts it contains, on
  whichever printer it ran (costs are always calculated per real print and printer). When a print for an order comes from
  a new print file, or its weight does not fit the part, the bell asks **“What is on this plate?”**: tick the parts, add
  a new part, or split one (✂, e.g. “Arms + legs” → “Arms”, “Legs”; older prints then count as both). The answer is
  remembered for that file and plate. On the order page every assigned print has a ▦ chip to correct its parts later.
  *Edit parts* also lets you split or merge parts. Prints with several parts do not distort the per-part averages
  (time, grams, cost). A print whose file name has an extra suffix (model only suggested) is now asked about in the bell
  instead of being left without an order.
  **Shared parts:** a plate can be marked as a *shared part* – its own model such as “Head + hands” that several
  figures use. Stock of that part is then shared: when an order needs it and pieces are in stock (split prints of the part
  or of any plate marked as the same part), the order page suggests *take from stock* for the open sets. Colours are
  compared with the colours of the plate’s last print; stock in another colour is listed separately and can be taken
  anyway. To ask for a different colour, set an optional *colour* per plate under *Edit plates* (this order only, picked
  from your filament colours or typed as hex); it then decides the colour dot and the stock match. printlog
  cannot tell on its own which parts sit on a plate (Bambu only reports project name and plate number), so you mark the
  shared part once under *Edit plates*; the part needs its own plate.
- **Calculate costs up front** – before anything is printed: paste a **MakerWorld link** (Orders → 🧮 *Calculate*) and
  printlog reads the model page's print profiles: per plate the print time, grams per filament and colour, the profile's
  printer and the compatible printers. No login is needed; if MakerWorld blocks the request now and then, paste a
  **screenshot** instead (Ctrl+V, drag & drop or 📋 *Screenshot*): the *Slicing result* of Bambu Studio (grams per
  filament incl. colour, total time, printer; a missing decimal point is corrected against the total) or the profile box of
  a MakerWorld model page (plates, time, grams, filament chips, compatible printers). Text recognition runs in the
  container (Tesseract) and is a typing aid – check the values. Or enter them **by hand** (time per plate, grams per filament).
  Every value stays editable, plates can be left out. printlog then
  compares **all your printers**: filament from your prices, printer from depreciation + maintenance, power from the
  printer's average draw in your past prints (or its fixed wattage) × your electricity price (*Settings → Electricity*, otherwise the average of your past prints).
  The printer from the profile is preselected (*detected*), others use the same time as an estimate (~); printers that
  MakerWorld does not list as compatible are greyed out. Each plate also has its own **printer** dropdown (e.g. legs on
  the A1 mini, multicolour parts on the H2C): as soon as a plate uses a different printer, the table shows **Your split**
  on top (each plate with its printer, ≈ cost per plate shown at the plate) and the price uses it; tapping a printer below
  puts all plates back on that one. Below the costs the *raw cost* (filament + power) shows as well, with accessories
  *raw cost + accessories = sum* and the raw cost per set or piece. After *Apply* the item keeps the calculation **per plate** instead of averages: a table
  with every plate (preview, parts, printer, time, grams, cost), the total per set and the price; *🧮 Change* reopens the
  calculation, *✕ Remove* brings back the plain fields. On the order page each part shows its estimate (≈ cost, printer)
  until it has been printed, and *Still to print* adds up the plates' own times. This is only the first estimate – the real cost still comes from the actual prints. **How many complete sets?** (one set = every plate printed once,
  e.g. one finished figure) sets all plates at once; *How often* at a plate prints just that plate more or less often (e.g.
  a spare flag). The order then shows *+1 extra* at that part and counts it in *Still to print*; plates printed less often
  are *not needed* in the last sets. **＋ Stock** at a plate covers printing more than the order
  needs: *sets per print* (e.g. 3 heads on one plate) and *of which stock* – those sets are not charged (shown separately
  as stock cost). On *To billing* printlog splits the newest prints of that plate: the stock part goes into stock, the
  rest into the order (this works with a single plate too). An order without a customer that goes entirely
  into stock becomes one stock entry in *Storage* (counted in pieces for a single plate), is archived right away and shows
  *📦 Stock* instead of a customer. With one plate you enter the *pieces on the plate* instead. Work and accessories per
  set and a margin (general or a customer's) give the total price and the price per set; every field has a short
  explanation. **Create as new order** or **Add** to an open order makes a
  free-text item with plates, print time and cost per plate (plate names included), so the order shows an estimated price
  right away. In the new-order form and on an order page the same calculator opens as a dialog and fills in the item
  (and the agreed price, if empty). Quicker still, when creating or **editing a free-text item**: under *Estimate and
  cost* paste a screenshot right there (Ctrl+V, drag & drop or 📋 *Paste screenshot*) or type time, grams and printer
  yourself; the cost per plate is calculated as you go and can be overwritten.
- **Ideas** – a wish list for models you might print some day: on the *Orders* page switch to **💡 Ideas** and paste a
  link (MakerWorld, Printables, Thingiverse, …). printlog fetches title, picture and – for MakerWorld – time and grams,
  and every card shows **raw cost → full cost → price** (price uses the customer's margin, else Margin 1; hidden for
  customers with *No billing*, or via *Hide price*). Optionally link customers who are **eyeing** an idea, add tags and a
  note; filter by tag or customer, sort by customer, search. **→ Order** turns an idea into an order with the estimate,
  archived ideas stay findable. The customer page shows a box *👀 Eyeing*. Adding from elsewhere: on Android, with
  printlog installed as an app (Chrome menu → *Install app*, not just *Add to home screen*; Chrome only installs real
  apps over HTTPS – on plain http in the home network set the printlog address under `chrome://flags` →
  *Insecure origins treated as secure*), **Share → printlog** from the MakerWorld app or browser; on desktop drag the
  *💡 → printlog* bookmark button (in the add dialog) to the bookmarks bar; it sends title, picture and
  print data straight from the open page, so it also works when MakerWorld blocks printlog's own request (clicking it
  again on the same model fills in what an idea is missing). Best on Android: the small **share app** in
  [`android/`](android/README.md) – share a model page with *printlog idea* and it arrives with picture and print data.
- **Slicer file** – the most precise source for an estimate: in the calculator (and under *Estimate and cost* of an item)
  choose 📄 *Slicer file* or drop the file onto it. Best is the sliced file from Bambu Studio or OrcaSlicer (**.gcode.3mf**,
  *File → Export*): per plate printlog reads print time, filaments (type, colour, grams per slot), the plate name, the
  objects on the plate (shown as *Parts*, used as plate names if the plate has none) and a small preview image; the
  printer from the project is preselected. With a single plate the number of objects becomes *pieces per set*. A plain
  **.gcode** (Bambu Studio, OrcaSlicer, PrusaSlicer …) counts as one plate; only its header and end are read. An unsliced
  project .3mf has no times – printlog says so. The file is only read and **deleted right away**. Tick **Keep file** before
  uploading to keep it: it is then attached to the item (📄 link to download) and deleted together with the item or order;
  kept files that never make it into an order are removed after a day. They live under `/data/slicer` and are not part of
  the ZIP backup. The item remembers the file name, so prints of that file are matched to it even if the print job is named
  differently.
  While such a print is **running**, its page shows the estimate for its plate instead of empty tiles: total, power,
  filament and printer cost plus the sale prices, each marked with **≈** and a dashed frame, calculated with the printer
  it actually runs on. When the print ends, the real costs replace it.
- **To do** – one place for everything printlog wants to know from you. The 🔔 bell at the top and the bar above the print
  list (*N to do · new prints · more questions*) show the same number and open the same page: on top one **Just printed**
  card per new print with *all* questions about it (including *Reprint?* and *What is on this plate?*), below that
  **More questions** about prints that were already reviewed or are still running, and accessories to restock. A question
  about a print that is still waiting as a card is not counted twice.
- **Just printed** – a card per finished print with
  everything that is still open, pre-filled: model (recognised or the bell's suggestion), order (open or already billed), customer (from
  the order, or whoever this model is usually printed for), quantity, work & accessories like last time, and storage location.
  Buttons **⏱ Labour**, **🔗 Accessories** and **✎ Item** add prep/post-processing time, accessories from the inventory or a one-off
  item right on the card; **✓ Looks good, apply all** saves them together with everything else.
  The quantity is suggested from the weight per piece of the model's recent prints, so the same plate with 23 instead of 6
  objects is noticed; anything unsure is marked orange with the reason. **✓ Looks good, apply all** saves the card,
  **Later** goes to the next one, **✕ Not needed** stops asking. For a cancelled print the card asks for the cause, whether to keep it or move it to the trash, and (for a
  customer) whether to charge it. If the print looks like the reprint of a failed print, the card asks right there whether
  it is and what happens to the failed print; for an order print from a new file it asks which parts are on the plate; for an
  unsure model it shows the suggested model's image with coloured chips. Only prints that finish after the update are asked about.
- **More questions** – questions about prints that are no longer waiting as a card (reviewed, ✕ *Not needed* or still
  running): which order a print belongs to, whether it is the
  reprint of a failed print, what caused a failed print and whether it is the same design as a known model. Each of these cards shows the print on the left and the suggestion on the
  right, each with its preview image; the words in which the names differ are highlighted, and coloured chips say whether
  name, image and weight per piece match (green), are unsure (orange) or differ (red). One tap answers (*Yes, same model* /
  *Other model …*); **✕ Fine, own model** keeps the print as its own model and never suggests that pair again. Names with
  the same start but a different suffix (e.g. `…Figure_hat` and `…Figure_body`) count as different parts, not as the same
  model. **Belongs to order?** – printlog also suggests adding a finished print to an already billed order if it was printed within a
  week of it and is the same model, a part that was in an order with one of its models before, or has the same start of its
  name: *＋ Add to order* or *✕ Doesn't belong*. On the *Just printed* card this is no extra question: the billed order
  simply appears pre-selected in the same order choice as open orders. **Reprint?** – if a finished
  print is the same model (or name) as a failed print from the week before and not for a different customer, the bell asks
  *Is this the reprint of PL-XXXX?* and, for a customer you bill, right away what happens to the failed print: *Don't charge*,
  *Partly* (in %) or *Charge in full*; *✕ Not a reprint* drops the question. A yes links the reprint, takes over the customer
  and puts it into the failed print's order. **Failed print: cause missing** – failed prints without a cause show the causes
  as buttons in the bell (*Other* jumps to the note), plus *Not a failed print* and *✕ Don't know*; older ones are linked to the
  print list. Both only apply to prints finished after the update. On the **Models** page models
  that were printed together in an order are bundled under an **order card** (pictures, parts, prints, customer). It folds
  open to show the single parts, and **↻ Print again** opens the same dialog as on the order. With a search or filter
  the card opens and shows only the matching parts. Accessories to restock are listed on the page but do not count
  in the bell. The list shows a coloured dot on prints with an open model question and the print page a banner. Optionally
  printlog also sends a Home Assistant notification (*Settings → Automation*).
- **Trash bin** with restore; deleted prints are removed for good only after a configurable number of days.
- **Robust** – after a restart or a lost connection, printlog replays missed prints from Home Assistant's history (up to 7 days).

**Evaluation**

- **Statistics** by day, week or month, in four tabs that share the time range: **Overview** (key figures, print hours
  per printer, filament by material, yearly heat map of print hours), **Printers** (table per printer with success rate,
  energy and costs, plus average power), **Failed prints** and **Money** (revenue, profit, cost split, customers).
  **Time range:** quick picks (30 days, this month, last month, this year, 12 months, everything), a **custom range**
  with two date fields (the phone's own date picker), arrows ‹ › to step to the previous or next range of the same length,
  bars per day, week or month (automatic by length) and an optional **previous year** comparison under the key figures and
  revenue/profit. The range is part of the address, so it survives a reload and can be bookmarked.
  **Where the money goes** (Overview) breaks costs down step by step: raw cost (filament + power) → + printer
  (depreciation + maintenance) → + accessories & work → own costs → income → profit. Switch between *Customers* (same
  figures as under Money), *Own use* (customers with **No billing**: printer costs and your own time are only shown struck
  through, the main figure is what you actually spent) and *All*. **What you printed for** shows four boxes: customers
  (profit), own use (raw cost), gifts and prints without a customer (with a link to assign them). Internally costs are
  always counted in full. **Printer paid off** (Printers tab, whole lifetime): per printer one bar for *depreciation
  reached* (hours before printlog + recorded hours, all prints, against your *Depreciate over* target; it keeps going past
  100 %) and one for *paid by customers* (depreciation share of paid customer prints, without maintenance, plus an optional
  amount from before printlog), with an estimate of when the target is reached. Under Money: **profit per print hour**
  and a **customer ranking** sortable by profit per print hour, profit or revenue. **Average power by printer and material** (or by build plate):
  watts per printer from the smart plug's meter (start to end, including heat-up), with number of prints and hours;
  failed prints and prints under 10 minutes are left out, multi-material prints count under the material with the most
  grams. The build plate (e.g. Textured PEI, Cool Plate) and bed temperature come from the Bambu integration's
  `print_bed_type` and `bed_target_temperature` sensors and also show on the print page. **Income and profit**: revenue, paid, open, own costs, profit
  and gifts, a chart revenue = own costs + profit and a table per customer.
- **Calendar** with the prints, hours, costs and thumbnails of each day – a view of the print list next to *Table* and *Gallery*
  (it has no menu entry of its own any more).
- **Printer timeline** – *Calendar → Printers* shows one row per printer on a shared time axis (day, week or month), so
  you see at a glance which printers are busy, when they finish and where there are gaps. Printed jobs are solid bars
  (cancelled ones hatched, failed prints with a red edge), a running print shows its progress and *done ~15:35* (end
  time from `…_end_time`/`…_remaining_time` of the Bambu Lab integration, otherwise from earlier prints of the same model
  or the order estimate), and a red line marks *now*. A row *All printers* on top shows how many printers ran at the
  same time, and each printer gets its utilisation in percent. Open plates of open orders appear as dashed bars, queued
  behind the running print on their printer (from the estimate, otherwise the one that last printed the plate, otherwise
  the first free printer). They are never stored: if you print a plate on another printer, it moves there and the rest
  moves up. Order: 🔥 urgent first, then by due date, then without a date (customers before private), 💤 last; waiting
  orders start at their *from* date. A printer that is idle while plates wait says *idle · 2 plates waiting*; a plate that would finish after the
  order's due date gets a red edge. *Planned* hides them. The week runs from five days back to tomorrow; the month shows
  the hours per day as tiles. The page reloads every minute while something is printing.
- **Data & backup** in the settings: full backup as one **ZIP** (database, photos, logo, all settings) to download and restore,
  **CSV export** (Excel-friendly), a scheduled **backup** to a mounted folder and a guarded **reset**.

**Costs and customers**

- **Real costs per print**
  - *Electricity* from a smart plug's kWh meter (start → end of cool-down), or an estimate from a fixed wattage if you have no plug.
  - *Filament* per AMS slot (grams × €/kg), priced by type (PLA, PETG …) or by exact product (e.g. "Bambu PLA Matte").
  - *Printer* depreciation and maintenance per 1000 print hours.
  - *Raw cost* – filament + electricity only, without printer, accessories, labour and margins – appears as a small grey line
    below the costs in the print list, print page, statistics and customer page (handy for prints just for yourself).
    If the print has accessories, they are added right after it (*raw cost 0.84 € + accessories 3.30 € = 4.14 €*), and with more
    than one piece the raw cost per piece follows (*0.41 €/pc.*); the cost popup in the list shows the same steps.
    Never on receipts or PDFs; switch it off under *Settings → View → Raw cost*.
- **Labour and accessories** – a **Labour & accessories** box on the print page adds what a print costs beyond the printer:
  - *Labour* with − / + steppers: preparation per plate (slicing, plate, starting the print), post-processing per piece
    (or once per print) and design time, each with its own hourly rate (*Settings → Labour time*).
    Design time belongs to the **model**: it is billed once with the first billed print of the model (own prints, gifts and
    "No billing" customers do not count), or spread over the first N billed prints.
  - *Accessories* from an **inventory** (key rings, chains, magnets, bags …) with pack price, price per piece, stock,
    low-stock warning and a buy link. Tap **＋ From inventory**, pick tiles, done; amounts are per piece and multiplied by
    the quantity. One-off items (e.g. a special box) are added as free text with a price. A new pack is booked as an
    *addition*, the price per piece is averaged. The inventory has its own page **Storage** in the top menu. Every field saves
    as soon as you leave it (no separate edit mode); an *addition* is booked once quantity and price are filled in, deleting asks first,
    and a new item gets its own **＋ Add** button. If the stock does
    not cover what is reserved, or has gone below zero, the row says how many pieces are missing.
  - Assigned accessories are **reserved**; they leave the stock when you count pieces as **🔧 Assembled** (partial amounts
    are fine) or when the pieces are handed over.
  - **Take over** copies labour and accessories from the last print with the same name.
  - Price = (print + accessories + labour) × (1 + margin). Whether the margin also applies to labour is set once under
    Settings → Margins (*Default: margin also on labour*, on unless you turn it off). Exceptions: a checkbox per margin
    and a setting per customer (default / yes / no). With it off, labour is added after the margin.
  - The price box shows **profit over cost** and the **effective hourly rate** of the final price
    ((final price − print − accessories) ÷ hours of labour and design).
  - Paid more than the price (rounded up, a tip)? The amount paid then counts as the actual price: shown in the list,
    the billing tab and the price box, and profit is calculated from it. One click turns it into the final price.
  - The customer receipt can list what it contains (accessories, labour minutes) without prices; tick it when sharing.
- **Storage** – a page of its own in the top menu with three tabs:
  - *Accessories*: the inventory (search, filter by group or location, stock value, what to restock soon). An item can have
    a **photo** (taken with the phone camera or uploaded on the item's page); it then replaces the emoji in the inventory,
    on the location page and in the picker on the print page. Photos are part of every backup.
  - *Prints & stock*: the home of your **stock** and of everything stored – prints with a location plus everything left over
    after splitting (e.g. keychains printed ahead without a customer). Tiles show how much is in stock, its value at cost,
    how often something was given from stock in the last 90 days and the oldest piece. Search by name, PL ID, customer or
    location, filter by **Available / For customers / Handed over** and by location. Each row shows how many are
    **available** (free, not reserved: after splitting, the rest in stock; without a customer or with “No billing”, the
    whole quantity) and how many are still waiting for customers; **Give …** hands stock to a customer, into an order or
    writes it off – also for prints without a customer that were never split (they are split quietly on the first give). Giving to a customer can be marked 🎁 *as a gift* (not charged). Prints for customers carry the same **💶 payment / 📦 hand-over** pills as the print list (tap for the menu; split prints show a summary that opens the split, order prints link to the order).
    The **Stock ↗** button in the print list opens this tab, already filtered to *Available*.
  - *Locations* (box, shelf, drawer …) work like customers: type a new one in the picker, pick it again later. A location
    can hold accessories and finished prints, e.g. leftover pieces in stock. Assign it with the **📦 Location** chip in the
    inventory, on a print's page, under *Prints & stock*, or for several prints at once via **Select → 📦 Location**.
    The print list has a **Location** filter, and the search finds the location name.
  - **Locations are clickable everywhere**: the name in a 📦 chip (print page, *Prints & stock*, accessory
    inventory and accessory page – one chip style everywhere) opens the location, the small **▾** next to it moves the print or accessory. Picking a location filter in the Storage tabs shows *See everything at this
    location →*. A location's page lists **everything stored there** – prints with how many are available or reserved for
    customers (with **Give …** for stock) and accessories with photo, stock and reservations – with **⇄ Move** per entry.
  - Every location and every accessory has a **fixed ID** (L-XXXX, A-XXXX) and its own page at a fixed address
    (`loc?c=XXXX`, `item?c=XXXX`) that stays the same when you rename it. An item's page shows its photo, stock, reserved
    and free pieces, books a new pack or takes pieces out, and lists the prints that use it. The IDs also work in
    `go?q=L-XXXX`.
  - **QR code at a storage location – take things out by scan**: every location has a **🏷 Label** (QR code, name, L-ID;
    large for 62 mm tape or narrow for 24 mm, as PNG or A4 PDF; *Storage → Locations → All labels (PDF)* prints all at once).
    Scanning it with the phone opens the location in the mode **What are you taking out?** (also via **▣ Take out** on the
    location page). Three sections: **Ready for customers** (bundled per customer; **Pick-up …** records the hand-over and,
    if you like, the payment – or marks unpaid items as given away), **Stock** and **Accessories**, each with −/+. **Next →**
    asks *To whom?* (recent customers, search, or *Nobody · just book out*), *How?* (**Paid**, **Open** or **Gift**) and the
    price per item (suggested like *Give …*, editable), with *Hand over right away* ticked. Paid without an amount means exactly
    the price; more counts as a tip, less stays open (like *Pay for all*). Accessories are only taken from stock (used up),
    not sold. A note at the bottom confirms the booking with **Undo**. The QR code uses *Address for QR codes*
    (Settings → Receipt & PDF), so it only opens where printlog is reachable.
- **Selling prices** – two named margins, an optional margin per customer and a fixed final price per print.
- **Hand-over with date and time** – marking a print as handed over saves when it happened (quick menu: now; Billing tab: any date and time). The badge reads e.g. "handed over 4 Dec", the menu and Billing tab show the exact time, and ✎ changes date, time or note later. The date also shows in the customer history, on the receipt and as "Handed over on" in the CSV.
- **Customers** – partial payments and partial hand-overs, gifts, open amounts per customer. Tick **No billing** for
  a customer you only use for your own prints (e.g. models you upload): costs and statistics still count, but there are
  never open amounts, unpaid or not-handed-over badges, no "Billing" tab and no payment status on receipt or PDF.
  Such customers carry an **Own use** pill (🏠) in the customer list and on their page, and 🏠 in the customer chip; statistics group them as own use.
  Click a name for the **customer page**: prints, revenue, paid/open, own costs, profit and gifts (all time, this year or
  last 12 months), revenue per month, print hours, filament, average days until paid, oldest open amount, failed prints,
  hand-overs, a **history** of prints and payments, filament used, the customer's **orders** and what they **order often** (with **Print again** to reorder).
  The **History** puts prints and payments in one timeline, newest first: a print shows price, **profit**, own costs
  (incl. work), any tip and status with *paid on …* (anything still open gets the tappable 💶 payment / 📦 hand-over pills from the print list); a payment shows amount, note, which prints it covered (*printed on …,
  after n days*) and its receipt. Profit stays with the print, never with the payment. On a wide window prints and
  payments run in two lanes left and right of a date axis; on narrower windows and phones it switches to a compact list.
  *All / Prints / Payments* filters it (remembered per browser). For split prints only this customer's share counts.
  Discreet mode blurs costs like everywhere else.
  The customer list stays compact: **Edit** opens the fields right in the row, **+ New customer** sits top right. A click on a customer's open amount opens **Pay for all** directly.
- **Sharing** – a receipt-style PNG for the customer (WhatsApp etc.), an internal version with the full calculation,
  and the **📄 Report** as an A4 PDF (photos, prints, costs, prices with margins, payments and hand-overs; four variants as
  pills, like on an order), in the language of the interface. The internal receipt ends with a real **QR code**: scanning it
  opens the print in printlog (via `go?q=PL-XXXX`, so only where printlog is reachable). **Label** exports just name, QR code
  and PL number as a compact black-and-white PNG for small labels, to enclose or stick on a bag.
- **Discreet mode** – one click blurs all internal figures when a customer is watching.
- **Phone menu** – on a phone the top menu shows Prints, Orders, Customers and Storage; Statistics and Models are under **More**. Settings sit behind the **⚙** next to the bell and the eye, on every screen size. The print list's tiles sit in one swipeable row there, so the first prints show up on the first screen.
- **Same layout everywhere** – every list page starts with the same title row (title left, main button right); detail pages (print, order, customer) put *← back* on the left and small buttons on the right.
- **Demo mode** – *Settings → View → Open demo* shows the whole app with a year of made-up prints (three Bambu printers,
  customers with partial payments and open hand-overs, gifts, failed prints, running prints, photos). Handy for screenshots
  and for trying printlog out. The demo has its own database; your real prints, Home Assistant and the backup are never touched.

### Screenshots

| | |
|---|---|
| <a href="docs/screenshots/en/prints-filtered.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/prints-filtered.png"><img src="docs/screenshots/en/prints-filtered.png" alt="Search and filter chips"></picture></a><br>**Search and filter chips** | <a href="docs/screenshots/en/gallery.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/gallery.png"><img src="docs/screenshots/en/gallery.png" alt="Gallery with cover images"></picture></a><br>**Gallery with cover images** |
| <a href="docs/screenshots/en/open-items.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/open-items.png"><img src="docs/screenshots/en/open-items.png" alt="Open: still to be paid or handed over"></picture></a><br>**Open: still to be paid or handed over** | <a href="docs/screenshots/en/print-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/print-detail.png"><img src="docs/screenshots/en/print-detail.png" alt="Print detail with costs and selling prices"></picture></a><br>**Print detail with costs and selling prices** |
| <a href="docs/screenshots/en/print-billing.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/print-billing.png"><img src="docs/screenshots/en/print-billing.png" alt="Billing: final price, payments, hand-overs"></picture></a><br>**Billing: final price, payments, hand-overs** | <a href="docs/screenshots/en/statistics.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/statistics.png"><img src="docs/screenshots/en/statistics.png" alt="Statistics"></picture></a><br>**Statistics** |
| <a href="docs/screenshots/en/calendar.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/calendar.png"><img src="docs/screenshots/en/calendar.png" alt="Calendar"></picture></a><br>**Calendar** | <a href="docs/screenshots/en/customers.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/customers.png"><img src="docs/screenshots/en/customers.png" alt="Customers"></picture></a><br>**Customers** |
| <a href="docs/screenshots/en/failed-print.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/failed-print.png"><img src="docs/screenshots/en/failed-print.png" alt="Failed print: cause, charge and reprint"></picture></a><br>**Failed print: cause, charge and reprint** | <a href="docs/screenshots/en/failed-print-stats.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/failed-print-stats.png"><img src="docs/screenshots/en/failed-print-stats.png" alt="Failed prints by cause and what they cost"></picture></a><br>**Failed prints by cause and what they cost** |
| <a href="docs/screenshots/en/project-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/project-list.png"><img src="docs/screenshots/en/project-list.png" alt="Order: one row, prints folded out"></picture></a><br>**Order: one row, prints folded out** | <a href="docs/screenshots/en/project-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/project-detail.png"><img src="docs/screenshots/en/project-detail.png" alt="Order prints with timeline"></picture></a><br>**Order prints with timeline** |
| <a href="docs/screenshots/en/assign-customer.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/assign-customer.png"><img src="docs/screenshots/en/assign-customer.png" alt="Assign a customer: chip in the list with a suggestion"></picture></a><br>**Assign a customer: chip in the list with a suggestion** | <a href="docs/screenshots/en/split-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/split-list.png"><img src="docs/screenshots/en/split-list.png" alt="Split print: one row, one chip per customer and stock"></picture></a><br>**Split print: one row, one chip per customer and stock** |
| <a href="docs/screenshots/en/split-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/split-detail.png"><img src="docs/screenshots/en/split-detail.png" alt="Split: each customer with price, payment and hand-over, rest in stock"></picture></a><br>**Split: each customer with price, payment and hand-over, rest in stock** | <a href="docs/screenshots/en/split-dialog.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/split-dialog.png"><img src="docs/screenshots/en/split-dialog.png" alt="Split window: pieces per customer, stock is calculated"></picture></a><br>**Split window: pieces per customer, stock is calculated** |
| <a href="docs/screenshots/en/stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/stock.png"><img src="docs/screenshots/en/stock.png" alt="Storage: prints & stock with value and Give"></picture></a><br>**Storage: prints & stock with value and Give** | <a href="docs/screenshots/en/work-accessories.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/work-accessories.png"><img src="docs/screenshots/en/work-accessories.png" alt="Labour & accessories on the print page"></picture></a><br>**Labour & accessories on the print page** |
| <a href="docs/screenshots/en/accessory-picker.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/accessory-picker.png"><img src="docs/screenshots/en/accessory-picker.png" alt="Pick accessories from the inventory"></picture></a><br>**Pick accessories from the inventory** | <a href="docs/screenshots/en/accessory-inventory.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/accessory-inventory.png"><img src="docs/screenshots/en/accessory-inventory.png" alt="Storage: accessory inventory with location and buy link"></picture></a><br>**Storage: accessory inventory with location and buy link** |
| <a href="docs/screenshots/en/orders.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/orders.png"><img src="docs/screenshots/en/orders.png" alt="Orders: open, in progress, done"></picture></a><br>**Orders: open, in progress, done** | <a href="docs/screenshots/en/order-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/order-detail.png"><img src="docs/screenshots/en/order-detail.png" alt="An order: items, assigned prints, billing"></picture></a><br>**An order: items, assigned prints, billing** |
| <a href="docs/screenshots/en/order-plates.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/order-plates.png"><img src="docs/screenshots/en/order-plates.png" alt="Plates per set: choice group, from stock"></picture></a><br>**Plates per set: choice group, from stock** | <a href="docs/screenshots/en/order-shared.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/order-shared.png"><img src="docs/screenshots/en/order-shared.png" alt="Shared part: suggestion from stock with colour check"></picture></a><br>**Shared part: suggestion from stock with colour check** |
| <a href="docs/screenshots/en/hints.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/hints.png"><img src="docs/screenshots/en/hints.png" alt="To do: every new print with all its questions on one card"></picture></a><br>**To do: every new print with all its questions on one card** | <a href="docs/screenshots/en/models.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/models.png"><img src="docs/screenshots/en/models.png" alt="Models: order card with parts, favourites, design time"></picture></a><br>**Models: order card with parts, favourites, design time** |
| <a href="docs/screenshots/en/locations.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/locations.png"><img src="docs/screenshots/en/locations.png" alt="Storage: locations for accessories and prints"></picture></a><br>**Storage: locations for accessories and prints** | <a href="docs/screenshots/en/location.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/location.png"><img src="docs/screenshots/en/location.png" alt="A location: everything stored there"></picture></a><br>**A location: everything stored there** |
| <a href="docs/screenshots/en/accessory-item.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/accessory-item.png"><img src="docs/screenshots/en/accessory-item.png" alt="An accessory with photo, stock and fixed ID"></picture></a><br>**An accessory with photo, stock and fixed ID** | |
| <a href="docs/screenshots/en/pay-all.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/pay-all.png"><img src="docs/screenshots/en/pay-all.png" alt="Payment for all: one amount for several open items"></picture></a><br>**Payment for all: one amount for several open items** | <a href="docs/screenshots/en/calc.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/calc.png"><img src="docs/screenshots/en/calc.png" alt="Calculate costs up front: MakerWorld link, printer comparison"></picture></a><br>**Calculate costs up front: MakerWorld link, printer comparison** |
| <a href="docs/screenshots/en/ideas.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/ideas.png"><img src="docs/screenshots/en/ideas.png" alt="Ideas: wish list with raw cost, cost and price"></picture></a><br>**Ideas: wish list with raw cost, cost and price** | <a href="docs/screenshots/en/idea-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/idea-detail.png"><img src="docs/screenshots/en/idea-detail.png" alt="Idea details: customers eyeing it, tags, → Order"></picture></a><br>**Idea details: customers eyeing it, tags, → Order** |

| Phone: prints | Phone: print detail | Phone: open items | Phone: stock |
|---|---|---|---|
| <a href="docs/screenshots/en/phone-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-list.png"><img src="docs/screenshots/en/phone-list.png" alt="Phone: prints"></picture></a> | <a href="docs/screenshots/en/phone-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-detail.png"><img src="docs/screenshots/en/phone-detail.png" alt="Phone: print detail"></picture></a> | <a href="docs/screenshots/en/phone-open.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-open.png"><img src="docs/screenshots/en/phone-open.png" alt="Phone: open items"></picture></a> | <a href="docs/screenshots/en/phone-stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/en-dark/phone-stock.png"><img src="docs/screenshots/en/phone-stock.png" alt="Phone: stock"></picture></a> |

| Receipt for the customer | Internal receipt with calculation | PDF report |
|---|---|---|
| <a href="docs/screenshots/en/receipt-customer.png"><img src="docs/screenshots/en/receipt-customer.png" alt="Receipt for the customer"></a> | <a href="docs/screenshots/en/receipt-internal.png"><img src="docs/screenshots/en/receipt-internal.png" alt="Internal receipt with calculation"></a> | <a href="docs/screenshots/en/cost-sheet.png"><img src="docs/screenshots/en/cost-sheet.png" alt="PDF report"></a> |

*All screenshots show made-up sample data from the built-in demo mode (see [Features](#features)). Light or dark images follow your GitHub theme. Click an image to enlarge it. To redo them, see [`docs/screenshots/capture.js`](docs/screenshots/capture.js).*

### How it works

```
 Bambu printer ──► Home Assistant ──(event "printlog")──► printlog container ──► SQLite + images
                    │  Bambu Lab integration                 │  web UI on port 8095
                    │  smart plug (optional)                 │  reads states/history/images via HA API
                    └─ one automation per printer (blueprint)
```

1. The **Bambu Lab integration** in Home Assistant exposes print status, task name, weight per AMS slot and the cover image.
2. An **automation per printer** (from the included blueprint) fires a `printlog` event at print start, at print end,
   and once more after the cool-down phase with the final meter reading.
3. The **printlog container** listens on Home Assistant's WebSocket API, stores each print and calculates its costs.

Home Assistant stays lean: it only sends events. All logic and evaluation happen in the container.

### Requirements

| What | Notes |
|---|---|
| Home Assistant | Recent version (the blueprint needs 2024.10 or newer). |
| [Bambu Lab integration](https://github.com/greghesp/ha-bambulab) | Installed via HACS. Provides the `…_print_status`, `…_print_weight`, `…_task_name`, AMS tray sensors and `image.…_cover_image`. |
| Smart plug per printer *(optional)* | Needs an **energy** sensor (kWh, total) and ideally a **power** sensor (W). Shelly, Tasmota, Zigbee plugs etc. all work. Without a plug, set a fixed wattage per printer in printlog. |
| Electricity price | Set it in printlog (*Settings → Electricity*), or *(optional)* an entity holding €/kWh, e.g. a number helper. |
| Docker | Docker Compose or Portainer on any host that can reach Home Assistant. |

Other printer brands are not supported out of the box (see [Other printers](#other-printers)).

### Installation

#### 1. Prepare Home Assistant

1. Install the **Bambu Lab** integration via HACS and add your printers.
2. *(Optional)* Add a smart plug for each printer.
3. *(Optional, if you don't enter the price in printlog under Settings → Electricity)* Create the electricity price helper: *Settings → Devices & services → Helpers → Create helper → Number*,
   unit €/kWh, step 0.001, and set your price. printlog reads `input_number.strompreis` by default; if you name it
   differently (e.g. `input_number.electricity_price`), set `PRICE_ENTITY` accordingly or pick it in the blueprint.
4. Create a **long-lived access token**: click your user profile → *Security* → *Long-lived access tokens* → *Create token*.
   Name it `printlog` and copy it.

#### 2. Run the container

**Docker Compose**

```bash
git clone https://github.com/relax81/printlog.git
cd printlog
cp .env.example .env      # set HA_URL and HA_TOKEN
docker compose up -d --build
```

Open `http://<docker-host>:8095`. `http://<docker-host>:8095/health` returns `200` once printlog is connected to Home Assistant.

**Portainer (Git stack)**

*Stacks → Add stack → Repository*: repository URL of this repo, branch `main`, compose path `docker-compose.yml`.
Under *Environment variables* add at least `HA_URL` and `HA_TOKEN`. Deploy. To update later: *Pull and redeploy*
(or enable GitOps polling).

#### 3. Install the blueprint

The blueprint comes in two languages with identical function; pick one:

- English: [`blueprints/automation/printlog/printlog_printer.yaml`](blueprints/automation/printlog/printlog_printer.yaml)
- German: [`blueprints/automation/printlog/printlog_drucker.yaml`](blueprints/automation/printlog/printlog_drucker.yaml)

Import it under *Settings → Automations & scenes → Blueprints → Import blueprint* with the file's GitHub URL, or copy
the file to `/config/blueprints/automation/printlog/` on your Home Assistant and reload automations.

#### 4. Create one automation per printer

*Settings → Automations & scenes → Blueprints → "printlog: record prints (Bambu Lab)" → Create automation*, then fill in:

| Input | What to pick |
|---|---|
| **Short name** | Short unique key, lowercase, e.g. `x1c`. Prints are stored under this key, so don't change it later. |
| **Print status** | The printer's `sensor.…_print_status`. All other printer entities are found by the same name prefix. |
| **AMS units** | For each AMS, its *tray 1* sensor (`sensor.…_tray_1`), in order AMS 1, AMS 2 … Leave empty without AMS. |
| **External spool** | `sensor.…_external_spool` *(optional)* |
| **Energy meter** | The plug's kWh sensor *(optional)* |
| **Power** | The plug's W sensor *(optional, used to detect the end of the cool-down)* |
| **Electricity price** | Your price entity *(optional, otherwise printlog reads `PRICE_ENTITY` itself)* |
| *Fine-tuning* | Standby threshold (30 W), maximum cool-down (5 min), meter delay (70 s). Defaults fit Shelly plugs. |

Repeat for every printer. Start a print: it shows up in printlog within a minute, the cover image follows shortly after.

#### 5. Finish the setup in printlog

Open **Settings**:

- **Printer** – costs per printer at the top: purchase price, **Depreciate over** (your target in print hours for when the purchase price should be paid back, not a lifetime), maintenance per 1000 print hours (everything that wears with running time: nozzle, belts, grease, filters, build plate). **Track depreciation** below: per printer whether it shows under *Printer paid off*, the **print hours on the printer** as the printer menu shows them now (printlog works out the hours from before it started) and optionally what customers paid before printlog. The switch **Once the target is reached, maintenance only** (off by default) drops depreciation for prints from when you switch it on, starting with the hour the target is reached; older prints keep their costs and prices. Older values (maintenance per year, wear per hour) are converted automatically so the hourly rate stays the same.
  Below that the Home Assistant entities: printlog fills them in from the first event of each automation. A ✓ shows the live value from Home Assistant,
  ⚠ an entity that does not exist. Set **Fixed power (W)** for printers without a plug. You can also add printers by hand.
- **Electricity** – your price per kWh. It is stored with each print when it ends, so a change only applies to new prints; optionally retroactively from a date (e.g. after a tariff change) or for prints that have no price yet. Empty = the price comes from Home Assistant as before. The consumption (kWh) still comes from the smart plug via Home Assistant.
- **Filament** – €/kg per filament type, optionally per exact product. Under **Your filaments** you add your own with brand,
  product and type (e.g. Sunlu · PLA Silk · PLA), since printers usually only report "Generic" or "Bambu". Without a price of
  their own they use the type price. You pick them under *Edit* on a print.
- **Margins** – up to two named margins (e.g. private / business). Each one can be switched off with the tick box in front of it: its selling-price column then disappears everywhere (list, detail page, receipt, PDF, CSV), name and percentage stay saved. Customer margins are not affected. If a print has a customer with a margin, the list and detail page show only that price; the general margins appear on hover or tap ("+ 2 more margins").
- **Receipt & PDF** – your own logo for the receipt image and the PDF. *QR code*: on the internal receipt only (default), on both or off (decorative bar pattern as before); *Address for QR codes*: the address your phone opens (empty = the address printlog is currently opened with).
- **View** – language, colour scheme (automatic / light / dark), start tab of the detail page, how long prints stay in the trash.
- **Automation** – whether printlog assigns new prints to orders by itself, and an optional Home Assistant notification for hints.
- **Data & backup** – ZIP backup and restore, CSV export, backup schedule (needs `BACKUP_DIR`, see below), reset.

#### 6. Optional extras

- **Reverse proxy** (Nginx Proxy Manager, Traefik, Caddy …): point a hostname to `<docker-host>:8095` and enable WebSocket support.
- **Home Assistant dashboard**: embed printlog with a *Webpage* card (`type: iframe`); use the HTTPS URL if HA itself runs on HTTPS.
- **Windows folder links**: each print can store a local folder or file path. *Settings → Windows* offers a double-click
  setup (`printlog-einrichten.cmd`) that registers a `printlog-open:` link handler for the current user. Folders open in Explorer;
  3D files (3MF, STL, STEP, OBJ) open in their default app only if they lie inside a project folder chosen on the PC during setup,
  everything else is just highlighted in Explorer. A link never starts programs or scripts.
- **Android share app** for ideas: see [`android/README.md`](android/README.md).

### Configuration

All settings are environment variables (in `.env` or the Portainer stack). Everything else is configured in the web UI.

| Variable | Default | Purpose |
|---|---|---|
| `HA_URL` | `http://homeassistant.local:8123` | Home Assistant address as reachable from the container. |
| `HA_TOKEN` | – (required) | Long-lived access token. |
| `PRICE_ENTITY` | `input_number.strompreis` | Price per kWh, read when an event carries no price. Ignored once a price is set under *Settings → Electricity*. |
| `TZ` | `Europe/Berlin` | Time zone for dates, statistics and backups. |
| `PRINTLOG_PORT` | `8095` | Port on the Docker host. |
| `BACKUP_DIR` | empty (off) | Backup target inside the container, e.g. `/backup` (mount a folder there in `docker-compose.yml`). |
| `BACKUP_HOUR` | `3` | Default hour for the backup schedule. |
| `IMPORT_MAX_MB` | `4096` | Largest ZIP accepted for a restore. A reverse proxy may need a higher upload limit, too. |
| `SAFETY_KEEP` | `5` | Automatic backups kept before a restore or reset. |
| `IMAGE_DELAY_S` | `60` | Seconds to wait before fetching the cover image after a start. |
| `ENERGY_ENTITY` | empty | Only for upgrades from very old versions: energy entity pattern with `{printer}` placeholder. |
| `LOG_LEVEL` | `INFO` | Python log level. |

**Language:** *Settings → View → Language* switches between *Automatic* (browser language, English if neither English
nor German is preferred), *Deutsch* and *English*. It applies to the interface, receipt images, PDF and CSV export
(English CSV uses commas and decimal points, German CSV semicolons and decimal commas). Installations that existed
before the language setting stay German until you change it.

**Data** is stored in the Docker volume `printlog-data`: `printlog.db` (SQLite) and `images/` (cover images, photos, logo).
The demo mode keeps its own copy in `demo/` (about 30 MB, safe to delete at any time).
**Backups** with `BACKUP_DIR` set: a database copy per run in `db/printlog-YYYY-MM-DD.db` (the last 14 are kept) and a mirror of all images in `images/`.

**Full backup as ZIP** (*Settings → Data & backup*): *Download ZIP* packs `printlog.db` (prints, customers, payments,
trash and all settings incl. printer mapping and prices), `images/` (covers, photos, receipt logo), `manifest.json` and a
readable `einstellungen.json`. *Restore a backup* takes such a ZIP back. printlog only accepts the files listed above (no
paths outside the data folder, no links, size limits, a valid printlog database without triggers), shows a preview
(now vs. after the restore) and only replaces data after you confirm. Before every restore or reset it automatically
saves the current state as a ZIP in `sicherungen/` inside the data volume; the last ones are listed in the same tab
for download or restoring. The language setting is kept.

**Demo mode** (*Settings → View → Open demo*, or simply `/demo/`): the same interface with made-up sample data, e.g.
for screenshots without showing your own prints, or to try printlog without a printer. A banner and a *Demo* badge next to
the logo make clear where you are; the banner can be hidden for screenshots (the badge stays). Everything in the demo can
be changed freely: it uses its own database and images in `demo/`, receives no Home Assistant events, never fetches
anything from Home Assistant and never writes to the backup target. The sample data covers one year relative to today
and is regenerated after 12 hours, after a restart, when the demo language changes, or with *Regenerate* in the banner.
All names and contacts are invented (`example.com` addresses).

**Reset** (*Settings → Data & backup → Reset …*): choose *Only prints and history* (prints, photos, payments, handovers,
trash; customers and settings stay) or *Everything* (like a fresh installation, only the language stays) and type the
code shown on the page. An automatic backup is made first.

### Updating

Pull the new version and rebuild: `git pull && docker compose up -d --build` (Portainer: *Pull and redeploy*).
The database is migrated automatically on start. If the blueprint changed, re-import it (or copy the file again)
and reload automations; existing automations keep their inputs. Since the models update the blueprint also sends the
plate number and the print file; with an older blueprint models are recognised by name and image only. Since the power
statistics update it also sends the build plate and bed temperature; for prints of the last 10 days printlog looks them up
in the Home Assistant history once.

**Which version is live?** The small line at the bottom of every page shows the running version, e.g.
`printlog v53 · 1a2b3c4 · Build 28 Nov 2026 06:31`. The number is the pull request of the last merge on `main`, so it goes
up with every merge on its own; nothing has to be maintained by hand. The build reads it from `.git` when the build context
has one (`docker compose` in a clone). Portainer builds without `.git`, so a GitHub Action (`.github/workflows/version.yml`)
writes the same details to `app/release.json` after every merge on `main` and commits it (`Version v53 [skip ci]`).
In a fork, allow the action to push: *Settings → Actions → General → Workflow permissions → Read and write*. If Portainer
happens to poll between the merge and that commit, the line shows the previous number for one more polling interval.
The build time is always shown. Also available as `GET /api/version`.

### The printlog event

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

### Other printers

printlog is built around the Bambu Lab integration (status names, AMS weights per slot, cover image). Electricity
tracking via a smart plug or fixed wattage works for any printer, but for Prusa, Klipper/Moonraker or OctoPrint you
would need your own automation that maps their states to `running` / `finish` / `failed` and fires the event above;
filament weight per slot is usually not available there. Support for other brands is not planned; a fork is the way to go.

### Troubleshooting

- **`/health` returns 503** – printlog is not connected. Check `HA_URL` (reachable from the container?) and `HA_TOKEN`; see `docker logs printlog`.
- **Prints don't appear** – check the automation's trace in Home Assistant (*Automations → … → Traces*) and that the short name is set.
- **No kWh / "Meter reading missing"** – the plug was offline or the energy sensor is wrong; check *Settings → Printer*. Set a fixed wattage as a fallback.
- **Prints appear twice** – two automations report the same printer (e.g. an old automation next to the blueprint one). Keep only one per printer.
- **No cover image** – the Bambu integration loads it a moment after the start; printlog fetches it again at the end of the print.

### API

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

There is no authentication in printlog itself. Keep it on your local network or put it behind a reverse proxy with access control.

---

<a id="deutsch"></a>

## Deutsch

**Eine Druck-Historie für Bambu-Lab-Drucker, mit Auswertung und echten Kosten, gespeist aus Home Assistant.**

printlog ist eine kleine selbst gehostete Web-App, die jeden Druck automatisch festhält: wann er lief, auf welchem
Drucker, was gedruckt wurde, wie viel Filament aus welchem AMS-Fach, wie viel Strom er gebraucht hat und wie er
ausgegangen ist. Auf dieser Historie bauen Statistik, Kalender, eigene Fotos und Notizen auf, dazu eine genaue
Kostenrechnung pro Druck, bei Bedarf mit Verkaufspreisen, Kunden und Zahlungen. Sie läuft als einzelner
Docker-Container neben Home Assistant und spricht nie mit der Bambu-Cloud.

Die Oberfläche gibt es auf **Deutsch und Englisch** (Einstellungen → Ansicht → Sprache, oder automatisch nach Browser),
in **hell und dunkel** (Einstellungen → Ansicht → Farbschema, oder automatisch wie das Gerät).

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/prints.png"><img src="docs/screenshots/de/prints.png" alt="printlog: Liste der Drucke"></picture>

> **Zu diesem Projekt:** printlog ist auf mein eigenes Setup zugeschnitten (Bambu-Lab-Drucker, Home Assistant, ein paar
> Steckdosen mit Strommessung) und bleibt das auch. Du kannst es gern so nutzen, wie es ist. Wer es stark verändern
> möchte, legt am besten einen **Fork** an und macht ihn zu seinem eigenen; größere Feature-Pull-Requests werde ich
> voraussichtlich nicht übernehmen. Fehlermeldungen und kleine Korrekturen sind willkommen.

### Inhalt

[Funktionen](#funktionen) · [Bilder](#bilder) · [Ablauf](#ablauf) · [Voraussetzungen](#voraussetzungen) · [Installation](#installation-1) ·
[Konfiguration](#konfiguration) · [Aktualisieren](#aktualisieren) · [Ablauf pro Druck im Detail](#ablauf-pro-druck-im-detail) ·
[Oberfläche im Detail](#oberfläche-im-detail) · [Fehlersuche](#fehlersuche) · [API](#api-1)

### Funktionen

**Druck-Historie**

- **Automatisches Protokoll** jedes Drucks: Start, Ende, Dauer, Status (fertig / abgebrochen / unvollständig),
  Auftragsname, Drucker, Vorschaubild, Filament pro AMS-Fach mit Farbe und kWh.
- **Alles wiederfinden** – Live-Suche über Name, Material, Kunde, Notizen und Modell-Links; Filter nach Drucker, Monat,
  Status, Material, Kunde und Zahlung als schmale Chips (ein aktiver Filter zeigt seinen Wert und ein ✕ zum Entfernen);
  Tabelle oder Galerie, wahlweise nach Tagen gruppiert. Neueste stehen oben; ein Auftrag zählt dabei mit seinem letzten
  Druck und rutscht nach oben, sobald wieder etwas dafür gedruckt wird (auch wenn ein älterer Druck aus dem Vorrat
  dazukam). Die kleine Zeile „Sortiert:“ unter den Kacheln stellt auf Älteste, Teuerste oder Name A–Z um, der Browser
  merkt sich die Wahl. Die Kacheln über der Liste folgen den Filtern, auch **Offen**: was für die gefilterten Drucke
  (z. B. eines Kunden) noch zu zahlen ist.
- **Offene Posten** – die Ansicht **Offen** neben Tabelle und Galerie zeigt alle Drucke, die noch nicht ganz bezahlt oder
  übergeben sind, nach Kunden gruppiert mit offenem Betrag und Stückzahl pro Kunde und Knöpfen, um Zahlung oder Übergabe
  direkt einzutragen. Kunden mit **Keine Abrechnung** und Fehldrucke, die nicht berechnet werden, fehlen; verschenkte Drucke stehen nur bis zur Übergabe darin.
  Zähler am Reiter, Kachel **Offen** und die Kacheln in der Ansicht zählen dieselben offenen Posten („44 von 47 Posten“ mit Geld, „26 von 47 Posten“ zu übergeben).
  Im Tab **Abrechnung** eines Drucks bucht **✓ Alles bezahlt** den offenen Rest mit heutigem Datum, wie das Menü unter **Offen**; das Formular darunter ist für Teilbeträge oder ein anderes Datum.
- **Eine Zahlung für mehrere Posten** – zahlt ein Kunde einen Pauschalbetrag für mehrere Drucke oder Aufträge, öffnet
  **💶 Zahlung für alle** (im Kundenkopf unter **Offen**, auf der Kundenseite und in der Kachel **Offen**, wenn die Liste auf einen Kunden gefiltert ist) oder **💶 Zahlung** in der Mehrfachauswahl
  ein Fenster mit allen offenen Posten des Kunden. Anhaken, wofür das Geld ist, Betrag eingeben (vorbelegt mit der offenen Summe)
  und sofort sehen, was jeder Posten bekommt: *Älteste zuerst* oder *Nach Anteil*. Zu wenig lässt den Rest offen; zu viel geht als
  Trinkgeld an den neuesten Posten, wird anteilig verteilt oder als **Guthaben** beim Kunden gemerkt, das die nächste Zahlung
  mitverwenden kann. Jeder Posten bekommt eine normale Teilzahlung, *Rückgängig* nimmt die ganze Buchung zurück.
  Hat ein Kunde mehr als den Preis gezahlt (Trinkgeld), steckt das schon in Umsatz und Gewinn: Die Gewinn-Kachel auf der
  Kundenseite und in der Statistik zeigt *inkl. … Trinkgeld*, die Kundenseite eine Kachel **Trinkgeld** mit *im Gewinn enthalten*.
  Zahlt der Kunde etwas weniger und das passt so, wählt man *Passt so: … als Rabatt abziehen* statt *Rest bleibt offen*. Der
  fehlende Betrag wird pro Posten als einmaliger **Rabatt** gespeichert: Der Bon zeigt *Zwischensumme* und *Rabatt*, das PDF führt
  ihn unter den Preisen, die Detailseite zeigt ihn mit *Rabatt entfernen*, und der Gewinn (Kundenseite und Statistik) sagt
  *nach … Rabatt*. Auf der Kundenseite gibt es dazu eine Kachel **Rabatt**. *Rückgängig* nimmt auch den Rabatt zurück.
- **Zahlungshistorie** – die Ansicht **Zahlungen** in der Druckliste (neben *Offen*) zeigt alle Zahlungen, neueste zuerst, mit
  Monatssummen und Kacheln für Eingenommenes, Anzahl Zahlungen und Kunden. Monat und Kunde filtern nach dem Zahlungsdatum.
  Eine *Zahlung für alle* steht als eine Zeile („Zahlung für 6 Posten“) und klappt ihre Posten auf. Zu jeder Zahlung gibt es
  den Knopf **Bon** mit dem Stand vom Zahlungstag (Zahlungen und Übergaben bis zum Ende dieses Tages); eine Zahlung für mehrere Posten hat
  zusätzlich eine **Quittung** mit allen Posten, Betrag und Notiz. Auf der Kundenseite stehen die Zahlungen zusammen mit den Drucken im **Verlauf**.
- **Kunde mit zwei Tipps zuordnen** – ein Druck ohne Kunde zeigt direkt in der Liste einen Chip **👤 ＋ Kunde** (auch am
  Handy und auf der Druckseite). Antippen, Kunde wählen, fertig: kein Tab Bearbeiten, kein Speichern-Knopf, zehn Sekunden lang
  *Rückgängig*. Die Auswahl hat eine Suche, die drei zuletzt genutzten Kunden und einen Vorschlag: Hast du das gleiche Modell
  schon für jemanden gedruckt, steht im Chip gleich *Tom ? ✓*, und das ✓ allein ordnet zu. Für viele Drucke auf einmal gibt es
  *Auswählen → 👤 Kunde zuweisen* (z. B. mit dem Filter *Kunde: ohne Kunde*). **＋ Neuer Kunde** legt einen Kunden nur mit Namen an.
  In einem Auftrag gilt der Kunde für alle seine Drucke.
- **Eigene Angaben** – Fotos (direkt mit der Kamera, automatisch verkleinert; in der Übersicht des Drucks, kein eigener Tab), Notizen (direkt in der Übersicht änderbar), Filament-Notizen (z. B. der
  genaue Farbname), MakerWorld-/Printables-Links mit Titel, ein lokaler Ordner und eine kurze PL-Nummer pro Druck (z. B. `PL-7K3Q`).
- **Mehrfarbige Drucke ohne Gramm pro Fach** – manche Drucker/AMS-Einheiten (z. B. ein AMS mit der Kennung 32) melden
  Home Assistant nur die Gesamtmenge. printlog holt dann die benutzten Fächer aus `…_task_name` (`ams_mapping`) und
  schätzt die Gramm pro Fach aus den Restmengen der Spulen vor und nach dem Druck (mit ≈ markiert, etwa ±5 g). Das läuft
  automatisch etwa 10 Minuten nach Druckende und für Drucke der letzten Tage; *Bearbeiten → ↻ Filamente aus Home Assistant
  schätzen* macht es von Hand (HA hält den Verlauf etwa 10 Tage).
- **Filamente korrigieren** – unter *Bearbeiten* lassen sich Filament, Farbe und Gramm eines fertigen Drucks ändern, z. B.
  wenn der Drucker ein falsches Material oder 0 g gemeldet hat (auch eigene Filamente mit Hersteller) (passiert bei der Bambu-Integration direkt nach einem
  abgebrochenen Druck; der Druck zeigt dann einen Hinweis). **＋ Filament hinzufügen** ergänzt weitere Filamente aus den
  Einstellungen samt Farbnotiz (z. B. mehrfarbiger Druck, der nur eins gemeldet hat), ✕ entfernt sie wieder. Die Kosten werden neu
  berechnet, geänderte Einträge sind mit ✎ markiert.
- **Fehldrucke** – abgebrochene Drucke zählen automatisch als Fehldruck, jeder Druck lässt sich auch selbst markieren:
  oben auf der Druckseite mit **⚠ Fehldruck** (neben Teilen), z. B. wenn er fertig ist, aber die Einstellungen nicht gepasst
  haben. Der rote Kasten öffnet sich gleich, *Kein Fehldruck* darin nimmt es wieder zurück. Dazu eine Ursache (Filament gebrochen, Einstellungen, Material, Haftung,
  Drucker-Defekt, Kundenwunsch geändert, Sonstiges) und die Wahl, was der Kunde zahlt: nichts, anteilig (in % oder als Betrag)
  oder voll. Ein berechneter Fehldruck steht dann wie jeder andere Druck unter **Offen**, auf dem Bon und im PDF. Notiz und
  Fotos dokumentieren, was passiert ist (die Notiz lässt sich direkt im Fehldruck-Kasten eintippen, bei **Sonstiges** steht
  das Textfeld gleich offen), der Nachdruck lässt sich verknüpfen. Die Statistik zeigt Fehldrucke nach Ursache,
  was berechnet wurde und was du selbst trägst.
- **Teil-Fehldrucke** – ist auf einer Platte nur ein Teil misslungen (z. B. Brustschild gut, Fahne für die Tonne), markiere
  den Druck als Fehldruck und tippe unter *Was ist misslungen?* bei den guten Teilen auf **✓ gut**. Die guten Teile zählen im
  Auftrag als fertig und werden normal berechnet; die misslungenen bleiben dort offen (mit ✕ markiert), bis sie nachgedruckt
  sind (auch ein ganzer Fehldruck steht mit ✕ an seinem offenen Feld; hast du die Teile am Druck eingetragen, steht dort z. B. *Brustschild ✓ | Fahne ✕ offen*, gute Teile grün, fehlende rot), und die Glocke fragt dann *Sind das die fehlenden … aus PL-XXXX?*. Den Anteil an den Kosten schlägt printlog nach
  Gewicht (wenn es die Gramm aller Teile kennt) oder nach Anzahl vor, per Schieber änderbar; *nichts / anteilig / voll* gilt
  dann nur für diesen Anteil. Im Auftrag nimmt printlog die Teile, die es kennt (aus der Slicer-Datei oder *Was ist auf
  dieser Platte?*); kennt es auf der Platte nur ein Teil (z. B. *Brustschild & Fahne*), trägst du
  ein, was darauf lag (Vorschlag aus dem Namen oder den Objekten der Slicer-Datei); das Feld im Auftrag bleibt dann offen,
  bis das misslungene Stück nachgedruckt ist. Bei einem Druck ohne
  Auftrag trägst du die Teile selbst ein (Vorschlag aus den Objekten der Slicer-Datei oder aus dem Namen, z. B.
  *…_Brustschild & Fahne*); der Anteil geht dann nach Anzahl.
- **Drucke zu einem Auftrag zusammenfassen** – Dinge aus vielen Teilen laufen oft auf mehreren Druckern gleichzeitig. Drucke
  auswählen (*Auswählen → 📦 Auftrag bilden*), Name, Kunde und Zahl der fertigen Objekte angeben, und printlog legt einen schon
  gedruckten Auftrag an. Die Liste zeigt ihn als eine Zeile mit den summierten Kosten und einem ▾, das die einzelnen Drucke
  aufklappt; die Auftragsseite hat alle Drucke, eine Zeitleiste pro Drucker (kurze Drucke, in die der Name nicht passt,
  bekommen eine Nummer und eine Legende darunter) und Fotos, abgerechnet wird als Ganzes: Preis, Zahlungen, Übergaben, Bon und
  PDF laufen über den Auftrag. Fehldrucke darin, die nicht berechnet werden, zählen nicht zum Preis. Die einzelnen Drucke
  behalten ihre Details und lassen sich wieder aus dem Auftrag lösen; *Auflösen* (unter *⋯ → Abrechnungszeile öffnen*) macht
  alles wieder zu Einzeldrucken. Die Statistik zählt weiter die Drucke. **＋ Druck hinzufügen** öffnet eine durchsuchbare Liste
  der Drucke ohne Auftrag (gleicher Kunde und zeitlich nah zuerst); Fehldrucke tragen eine rote Pille **⚠ Fehldruck** mit
  Ursache, damit man sie nicht versehentlich dazunimmt. Intern behält ein abgerechneter Auftrag eine Abrechnungszeile
  (früher *Projekt* genannt); die Oberfläche spricht nur noch vom *Auftrag*.
- **Stückzahl auf Kunden und Vorrat aufteilen** – 10 Clips gedruckt, 2 gehen an Tom, 4 an Anna und 4 bleiben im Regal?
  **✂ Aufteilen** auf der Druckseite verteilt die Stückzahl auf mehrere Kunden; was übrig bleibt, ist dein **Vorrat**. Die Liste
  behält eine Zeile mit Chips wie *Tom 2 · Anna 4 · 📦 Vorrat 4*, und jeder Kunde bekommt einen eigenen Anteil mit eigenem Preis
  (Kosten pro Stück inkl. Zubehör und Arbeit + seine Marge oder ein Endpreis), eigenen Zahlungen, Übergaben und eigenem Bon. **Offen** zeigt so genau,
  was jeder noch zahlen oder abholen muss. Der Vorrat wohnt unter **Lager → Drucke & Vorrat** (der Knopf **Vorrat ↗** in der Druckliste springt dorthin) und listet alles im Regal mit seinem Wert zu
  Selbstkosten; **Abgeben …** gibt später Stück an einen Kunden (der Preisvorschlag ist unter *Einstellungen → Margen*
  einstellbar) oder bucht sie ohne Kunde aus (selbst verwendet, kaputt, verloren). Aufträge aus mehreren Drucken werden in **Sätzen**
  aufgeteilt (die Stückzahl des Auftrags), und einzelne Teile eines Satzes lassen sich extra abgeben, z. B. nur ein Kopf eines Figuren-Bausatzes.
  Stück lassen sich auch einem **Auftrag** zuteilen (einem bestehenden oder einem neuen, direkt im Fenster benannt), z. B. 4 von
  10 Clips für die Werkstatt-Wand: ihr Anteil an den Kosten zählt dann im Auftrag. Später geht das auch aus dem Vorrat:
  **Abgeben …** → *In einen Auftrag …* oder **＋ Aus Vorrat** unter den Drucken eines Auftrags, das alle aufgeteilten Drucke mit
  Restbestand zeigt und die gewählte Anzahl in den Auftrag übernimmt.
- **Modelle** – ein Modell ist ein Design, das du öfter druckst, egal auf welchem Drucker oder welcher Platte. Ist ein
  Druck fertig, ordnet printlog ihn per Punkten einem Modell zu: gleicher Name (oder gelernter Alias) +60, ähnlicher Name
  +35, sehr ähnliches Vorschaubild +25, gleiche Druckdatei +10, gleiche Platte +5, Gewicht pro Stück ±15 % +5. Ab 85 Punkten
  ordnet es automatisch zu, bei 60–84 vorläufig mit Nachfrage, bei 35–59 macht es nur einen Vorschlag, darunter legt es ein
  neues Modell an. Passen zwei Modelle fast gleich gut, fragt es immer. Deine Antworten merkt es sich: ein bestätigter Name
  wird Alias, ein abgelehntes Paar wird nie wieder vorgeschlagen. Ein laufender Druck wird schon erkannt, wenn der Treffer
  sicher ist (ab 85 Punkten ohne Gewicht), sonst erst am Druckende. Bekommt ein Druck automatisch oder durch deine Antwort
  ein Modell, übernimmt er Modell-Link, Titel und Ordner vom letzten Druck des Modells, wenn er selbst keine hat. Falsch
  erkannt? Im 🧩-Modellschild auf der Druckseite (▾) **✕ Nicht dieses Modell …** wählen und noch einmal bestätigen, dann wird er wieder getrennt: Der Druck bekommt ein
  eigenes Modell, geerbte Links verschwinden, und dieser Name wird nie wieder dem alten Modell zugeordnet. Die Seite **Modelle** (Menü oben) zeigt alle Modelle mit ihren Drucken;
  dort lassen sie sich umbenennen (der alte Name bleibt als Alias, neue Drucke mit
  dem alten Dateinamen werden weiter erkannt), zusammenlegen (Ziel in einer Liste mit Suchfeld wählen) und Aliase entfernen; die
  Designzeit stellst du pro Modell mit dem Umschalter **Einmalig / Verteilt** (auf N Drucke) ein, sie speichert sofort. Beim ersten Start sortiert printlog die vorhandene
  Historie still in Modelle ein, ohne Rückfragen.
  Modelle, die du oft druckst, markierst du mit einem **★ Favoriten**; Filter-Chips zeigen Favoriten, oft gedruckte (5+),
  lange nicht gedruckte oder die Modelle eines Kunden. Jedes Modell zeigt, für wen es meist gedruckt wird und wie viele Stück
  auf eine Platte passen, und **Nochmal drucken** legt es direkt in einen Auftrag (siehe unten). Einmal-Modelle, die du nicht
  mehr brauchst, kannst du **🙈 ausblenden**: Sie verschwinden aus der Liste (Filter-Chip *Ausgeblendet* holt sie zurück),
  Drucke und Kosten bleiben, und die Erkennung kennt sie weiter – druckst du eins wieder, steht es von selbst wieder in der
  Liste. Modelle ganz ohne Drucke (z. B. nach dem Löschen eines Testdrucks) stehen nicht in der Liste.
- **Fotos, Modell-Link und Bericht** – die Auftragsseite hat einen Kasten **📷 Fotos** mit allen Fotos ihrer Drucke
  (Foto direkt aufnehmen oder aus der Galerie). Fotos hängen immer an einem Druck, deshalb erscheinen dieselben
  Fotos am Auftrag, am Modell (kleine Leiste in seiner Zeile auf der Seite **Modelle**, mit *＋ Foto*) und in der Galerie. Eine Position mit Modell verlinkt darauf (*🧩 Modell*), ein Modell zeigt seine Aufträge
  (*📋 Auftrag: …*). Modelle entstehen weiter von selbst, sobald ein Druck fertig ist: eine Slicer-Datei mit mehreren
  Platten wird ein Modell mit ihren Teilen, ein Teil mit eigenem Dateinamen ein eigenes Modell. **📄 Bericht** (Auftrag: Kosten
  inkl. Drucker, nur Rohkosten – Filament und Strom –, beides nebeneinander oder ohne Preise; Modell) erstellt ein PDF zum Archivieren: Fotos, QR-Codes zum Modell-Link (MakerWorld, Printables …)
  und zu printlog, Kennzahlen, eine Tabelle der Platten/Teile mit Ø Zeit, Gramm und Kosten und unter jedem Teil seine
  Drucke (Datum, PL-Nummer, Fehldrucke rot) sowie die Notiz. Der printlog-QR-Code öffnet überall dort, wo printlog
  erreichbar ist (*Adresse für QR-Codes* in den Einstellungen).
- **Auftrag teilen** – die Auftragsseite hat denselben Knopf **📤 Teilen** wie ein Druck: nach der Abrechnung mit Bon für
  Kunden, Bon intern und Etikett (sobald abgerechnet), immer mit dem Bericht; Pillen darunter wechseln zwischen seinen vier Varianten, die letzte Wahl
  bleibt gemerkt (am Handy über das Teilen-Menü, sonst als Download). *Nochmal drucken* und *Löschen* liegen hinter **⋯**.
- **Tabs am Auftrag** – ein Auftrag hat die Tabs *Übersicht* (Positionen, zugeordnete Drucke, Abrechnen), *Abrechnung*,
  *Arbeit* und *Fotos*. Vor der Abrechnung steht unter *Abrechnung* die Anzahlung, danach Endpreis,
  Zahlung, Übergabe und Aufteilung; nach dem Speichern bleibst du auf dem Auftrag. *Kosten im Detail* liegt ebenfalls dort.
  Nach der Abrechnung zählen auch später hinzugefügte Drucke mit (mit Zeitleiste), und *Arbeit & Zubehör* bearbeitest du direkt am Auftrag.
- **Projekte → Aufträge** – *Einstellungen → Daten & Backup → Projekte → Aufträge* macht aus jedem Projekt ohne Auftrag
  einen Auftrag (gleicher Kunde und Titel, eine Position pro Modell, abgerechnet über das Projekt). Erst kommt eine Vorschau,
  beim Klick auf *Jetzt umstellen* legt printlog eine Sicherung an, und *Rückgängig machen* entfernt diese Aufträge wieder;
  Zahlungen, Übergaben, Fotos und Kosten bleiben unberührt. Danach öffnet ein Projekt seinen Auftrag (die Projektseite
  bleibt über *⋯ → Abrechnungszeile öffnen* erreichbar), *Auswählen → Zusammenfassen* legt gleich einen Auftrag an, und
  jeder Auftrag hat eine eigene **PL-Nummer** (abgerechnet: die des Projekts), die Suche und QR-Codes finden.
- **Aufträge** – was ein Kunde bestellt hat, von der Anfrage bis zur Abrechnung. Ein Auftrag hat Kunde, Titel, optional
  „bis“ (Datum), einen **vereinbarten Preis**, eine Notiz sowie eine oder mehrere Positionen: ein bekanntes Modell oder
  **Freitext** für etwas, das du noch nie gedruckt hast. Jede Position kann einen **Modell-Link** (MakerWorld, Printables …)
  haben; lässt du die Position leer, wird der Seitentitel ihr Name. Für Freitext trägst du gleich beim Anlegen optional eine
  Schätzung ein (Platten pro Satz, Stück pro Platte, Druckzeit je Platte); ✏️ neben der Position ändert das später. Der Link
  wandert an die Drucke, die der Position zugeordnet werden. **Neuer Auftrag** besteht aus drei Karten: *1 Was wird
  gedruckt?* mit den Quellen als große Kacheln direkt auf der Seite (Slicer-Datei, Screenshot, MakerWorld-Link, von Hand –
  Datei hineinziehen oder Screenshot einfügen, daneben *Datei behalten*), danach steht dort die Tabelle pro Platte; *2 Für
  wen und bis wann?*; *3 Preis* mit dem kalkulierten Preis zum Übernehmen per Klick und dem Häkchen **🎁 Geschenk**: Der
  Auftrag hat keinen Preis, zählt nirgends als offen, und *Zur Abrechnung* markiert den Auftrag als verschenkt (Kosten
  bleiben in der Statistik). Das Häkchen gibt es auch unter ✏️ *Bearbeiten* eines Auftrags. Die Seite **Aufträge** ist ein Board *Offen / In Arbeit / Fertig · abrechnen* (am Handy
  als Reiter). In jeder Spalte stehen Kundenaufträge oben, darunter der Abschnitt **🏠 Privat** für Aufträge ohne Kunde oder
  für einen Kunden mit *Keine Abrechnung* (Eigenbedarf, Vorrat); ein 🎁 Geschenk folgt seinem Kunden. Über **⚑** an der Karte
  setzt du die **Priorität** – 🔥 *Eilig* (oben in der Spalte, wird zuerst eingeplant), normal, 💤 *Wenn Zeit* (zuletzt) – oder
  **⏸️ Wartet** mit Grund (vorbelegt *Filament*) und optionalem Datum *ab*: Die Karte bekommt einen orangen Rahmen und Streifen,
  ihre Platten werden erst ab diesem Tag eingeplant (ohne Datum gar nicht), und die Pause endet an dem Tag, mit *▶ Weiter* oder
  sobald ein Druck des Auftrags startet. Ordnest du Drucke einer Position zu, zählt printlog die Stück mit (Fehldrucke zählen nicht), zeigt einen
  laufenden Druck live, trägt den Kunden des Auftrags am Druck ein und schätzt aus den letzten Drucken des Modells, was noch
  fehlt: Platten, Druckzeit und einen Preis mit Kundenmarge. Ist alles gedruckt, rechnet der Preis mit den echten Kosten
  statt der Schätzung. Bei Kunden mit **Keine Abrechnung** zeigt der Auftrag keinen Preis und keinen Gewinn, sondern die
  Rohkosten (Filament + Strom, ohne Drucker); bei Kunden ohne Marge stehen die Rohkosten klein unter den Kosten.
  Gedruckte Platten zeigen die echte Zeit, Gramm und Kosten ihres Drucks (grünes Schild *echt*), die Schätzung gestrichelt
  daneben; ein fertiger Auftrag vergleicht *Schätzung vorher* mit den echten Kosten und Gramm.
  Ein kleiner Umschalter *Kosten / Rohkosten* über den Platten zeigt die vollen Kosten oder nur Filament + Strom (wird gemerkt).
  Drucke von vor dem Auftrag: *＋ Druck zuordnen* hat eine
  Suche für ältere Drucke (Name, Datei oder PL-Nummer) und bei Positionen pro Platte eine Auswahl der Platte – steht ihr Name
  im Druck (z. B. *…_Beine* → *Beine*), ist sie schon gewählt. Das Menü eines offenen Felds zeigt bis zu drei passende
  Drucke ohne Auftrag (zuerst die, deren Name zur Platte passt) zum direkten Antippen, dazu *Vorhandenen Druck zuordnen …*
  für die Suche; auf der Seite eines Drucks gibt es *📋 Zu Auftrag …* mit offenen Aufträgen, Positionen und Platten. Ein
  einzeln gedrucktes Teil ändert Name und Platten der Position nicht: Eine Freitext-Position mit mehreren Platten übernimmt
  Druck schon gestartet, bevor der Auftrag angelegt war? *📋 Zu Auftrag …* → **＋ Neuer Auftrag aus diesem Druck** (auch
  während er noch läuft) legt einen Auftrag mit einer Position aus dem Druck an – Modell bzw. Name, Kunde, Modell-Link und
  Slicer-Datei – und ordnet den Druck gleich zu, bei Modellen mit mehreren Platten auf seine Platte. Ohne offene Aufträge
  heißt der Knopf *📋 Neuer Auftrag*; die Karte *Neu gedruckt* bietet dasselbe unter *Auftrag*.
  Unter den Kennzahlen zeigt **Kosten im Detail** (eingeklappt, im Diskret-Modus ausgeblendet), was die zugeordneten
  Drucke bisher gekostet haben: Strom, Filament, Drucker (Abschreibung + Wartung), Zubehör und Arbeit, was davon auf
  Fehldrucke entfällt und die Rohkosten (Filament + Strom, mit Zubehör und pro Satz bzw. Stück, wenn Rohkosten angezeigt
  werden), daneben die Preise mit Marge, die Schätzung für den ganzen Auftrag und den Gewinn (solange nicht alles gedruckt
  ist, gegen die geschätzten Selbstkosten).
  Darunter nimmt **⏱ Arbeit** Arbeit für den ganzen Auftrag auf: Vorbereitung einmalig, Nachbearbeitung pro Satz/Stück
  oder einmalig, zum Stundensatz aus den Einstellungen. Sie zählt in *Kosten bisher*, im Preis und in Kosten im Detail
  (statt der aus früheren Drucken des Modells geschätzten Arbeit), nach *Zur Abrechnung* steht sie im Tab *Arbeit &
  Zubehör*, *Nochmal drucken* kopiert sie mit.
  ein Modell nur von einem Druck ihrer eigenen Slicer-Datei oder einem Modell gleichen Namens. **Zur Abrechnung** fasst die Drucke zusammen (ein
  einzelner Druck bleibt einzeln), der vereinbarte Preis wird Endpreis, die Stückzahl ist die Summe der
  Positionen. Zahlung und Übergabe laufen dann wie gewohnt, mit denselben 💶/📦-Pillen auf der Auftragsseite wie in der Druckliste, danach wandert der
  Auftrag ins Archiv. Bis dahin stehen die Drucke eines Auftrags unter **Offen** nicht einzeln da: Der Kunde bekommt eine
  Auftragszeile (vereinbarter oder geschätzter Preis, wie viel gedruckt ist) mit **💶 Anzahlung** (auf der Auftragsseite eingeklappt, bis etwas angezahlt ist); die Anzahlung zählt
  bei **Zur Abrechnung** als erste Zahlung. **Nochmal drucken** auf der Modell- und der Kundenseite schlägt Kunde, letzte Stückzahl und
  einen offenen Auftrag dieses Kunden vor.
  **↻ Nochmal drucken** am Auftrag (und in jeder Zeile des durchsuchbaren Archivs) macht einen alten Auftrag zur Vorlage: neuer
  Auftrag mit denselben Positionen, Stückzahlen, Platten, Schätzungen und Links; du wählst nur Kunde und Titel. Drucke,
  Zahlungen, Termin und vereinbarter Preis fangen neu an. *Neuer Auftrag* führt über *Alten Auftrag wiederholen* ins Archiv.
  Im Archiv stehen außerdem die Modell-Links des Auftrags (MakerWorld, Printables …) als kleine 🔗-Pillen, so siehst du
  schnell nach, was es war; ein Link zeigt die Domain, mehrere zeigen den Positionsnamen.
  Jede Zeile zeigt zuerst die eigenen Fotos des Auftrags (📷 Anzahl), dann die Modellbilder; **☰ Liste / ▦ Kacheln**
  schaltet auf eine Galerie mit großen Fotos um, die Auswahl bleibt gespeichert.
  **Automatik:** Startet ein Druck, der zu einer offenen Position passt (gleiches Modell über Name, Datei und Platte, bei
  Freitext der gleiche Name), ordnet printlog ihn zu, trägt die Stück pro Platte vom letzten guten Druck des Modells ein und
  markiert ihn als *automatisch*. Passen mehrere Aufträge, fragt die 🔔 Glocke, welcher (der zuerst fällige ist vorgeschlagen),
  oder *kein Auftrag* für Vorrat und Eigenbedarf. Eine Freitext-Position übernimmt das Modell, sobald ihr erster Druck eins hat.
  Hast du mehr gedruckt als bestellt (Aufträge mit einer Position), bietet **Zur Abrechnung** an, den Rest in den Vorrat zu legen:
  Der Kunde bekommt einen Anteil mit der bestellten Stückzahl. Einstellungen → Automatik → *Aufträge: Druck zuordnen* schaltet
  zwischen *Automatisch, bei Zweifel fragen*, *Immer fragen* und *Aus*; zugeordnet werden nur Drucke ab dem Einschalten.
  **Platten pro Satz:** Projekte mit mehreren Druckplatten (z. B. von MakerWorld) verfolgt printlog pro Platte. Die Platten
  eines Modells lernt es aus der Plattennummer der Druckdatei, bei etwas noch nie Gedrucktem trägst du die Anzahl Platten
  ein. Die Position zählt dann Sätze, und eine Tabelle *Platte × Satz* zeigt jedes Feld als fertig, läuft, offen, *aus
  Vorrat* oder *nicht nötig* – ein Tipp auf ein Feld öffnet ein kleines Menü: drucken, aus Vorrat nehmen oder nicht nötig.
  Platten einer **Auswahlgruppe** (z. B. „Design“ A oder B) stehen zur Wahl: eine pro Satz, die andere wählst du mit
  *Für Satz n wählen*. Neue Drucke werden der Platte
  zugeordnet, zu der sie gehören, und nur solange diese Platte noch gebraucht wird. Ohne Plattennummer (z. B. reines
  .gcode aus dem Slicer) erkennt printlog die Platte an ihrem Namen im Drucknamen („…_Antler tips“ → Platte „Antler tips“). Felder *aus Vorrat* bucht **Zur
  Abrechnung** für den Kunden aus dem Vorrat aus (zu 0 €, wenn ein Preis vereinbart ist). Plattennamen und Gruppen stellst
  du unter *Teile bearbeiten* ein, sie gelten für alle Aufträge mit diesem Modell. Jede Zeile zeigt ihren **Drucker** als
  farbige Pille (gleiche Farbe wie in der Statistik): den, auf dem sie läuft oder gedruckt wurde, sonst den aus der
  Schätzung. Bei mehreren Druckern steht über der Tabelle eine Leiste mit offenen Platten und Restzeit pro Drucker; ein
  Tipp darauf hebt nur dessen Platten hervor.
  **Teile statt Plattennummern:** Die Zeilen der Tabelle sind eigentlich *Teile* eines Satzes (z. B. „Arme + Hände“,
  „Beine“). Standardmäßig ist Teil n die Platte n der Datei, mit der das Modell zuerst gedruckt wurde. Druckst du dieselbe
  Figur anders aufgeteilt – alles auf einer Platte oder feiner auf einem kleineren Drucker –, hakt jeder Druck einfach die
  Teile ab, die er enthält, egal auf welchem Drucker (die Kosten rechnet printlog immer pro echtem Druck und Drucker).
  Kommt ein Druck für einen Auftrag aus einer neuen Druckdatei oder passt sein Gewicht nicht zum Teil, fragt die Glocke
  **„Was ist auf dieser Platte?“**: Teile anhaken, ein neues Teil anlegen oder eins aufteilen (✂, z. B. „Arme + Beine“ →
  „Arme“, „Beine“; ältere Drucke zählen dann für beide). Die Antwort merkt sich printlog für diese Datei und Platte. Im
  Auftrag hat jeder zugeordnete Druck einen ▦-Chip, um seine Teile nachträglich zu korrigieren. Unter *Teile bearbeiten*
  kannst du Teile auch aufteilen oder zusammenlegen. Drucke mit mehreren Teilen verfälschen die Durchschnittswerte pro
  Teil (Zeit, Gramm, Kosten) nicht. Ein Druck, dessen Dateiname einen Zusatz hat (Modell nur vermutet), wird jetzt in der
  Glocke nachgefragt, statt ohne Auftrag zu bleiben.
  **Gemeinsame Teile:** Eine Platte lässt sich als *gemeinsames Teil* markieren – ein eigenes Modell wie „Kopf + Hände“, das
  mehrere Figuren nutzen. Der Vorrat dieses Teils ist dann gemeinsam: Braucht ein Auftrag es und liegen Teile im Vorrat
  (aufgeteilte Drucke des Teils oder einer Platte, die als dasselbe Teil markiert ist), schlägt die Auftragsseite *aus Vorrat
  nehmen* für die offenen Sätze vor. Die Farben werden mit denen des letzten Drucks der Platte verglichen; Vorrat in anderer
  Farbe steht extra da und lässt sich trotzdem nehmen. Für eine andere Farbe trägst du unter *Platten bearbeiten* optional
  eine *Farbe* pro Platte ein (nur für diesen Auftrag, aus deinen Filamentfarben oder als Hex-Wert); sie bestimmt dann den
  Farbpunkt und den Vorrat-Abgleich. Welche Teile auf einer Platte liegen, kann printlog nicht selbst erkennen
  (Bambu meldet nur Projektname und Plattennummer), deshalb markierst du das gemeinsame Teil einmal unter *Platten
  bearbeiten*; das Teil braucht eine eigene Platte.
- **Kosten vorab kalkulieren** – bevor etwas gedruckt ist: **MakerWorld-Link** einfügen (Aufträge → 🧮 *Kalkulieren*),
  printlog liest die Druckprofile der Modellseite: pro Platte Druckzeit, Gramm pro Filament und Farbe, den Drucker des
  Profils und die kompatiblen Drucker. Ein Login ist nicht nötig; blockt MakerWorld den Abruf mal, fügst du stattdessen
  einen **Screenshot** ein (Strg+V, hineinziehen oder 📋 *Screenshot*): das *Slicing Result* aus Bambu Studio (Gramm pro
  Filament samt Farbe, Gesamtzeit, Drucker; ein verlorenes Komma wird mit der Gesamtmenge korrigiert) oder den Profil-Kasten
  einer MakerWorld-Modellseite (Platten, Zeit, Gramm, Filament-Chips, kompatible Drucker). Die Texterkennung läuft im
  Container (Tesseract) und ist eine Abtipp-Hilfe – Werte kurz prüfen. Oder du trägst sie **von Hand** ein (Zeit pro
  Platte, Gramm pro Filament). Alle Werte bleiben änderbar, Platten lassen sich abwählen.
  Dann vergleicht printlog **alle deine Drucker**: Filament nach deinen Preisen, Drucker aus Abschreibung + Wartung,
  Strom aus dem Ø-Verbrauch des Druckers in deinen bisherigen Drucken (sonst feste Leistung) × Strompreis
  (*Einstellungen → Strom*, sonst Ø deiner bisherigen Drucke). Der Drucker aus dem Profil ist vorausgewählt (*erkannt*), für andere gilt dieselbe Zeit als Näherung
  (~); Drucker, die MakerWorld nicht als kompatibel nennt, sind ausgegraut. Jede Platte hat außerdem eine eigene
  **Drucker**-Auswahl (z. B. Beine auf dem A1 mini, Mehrfarbiges auf dem H2C): Sobald eine Platte auf einem anderen Drucker
  liegt, zeigt die Tabelle oben **Deine Aufteilung** (jede Platte mit ihrem Drucker, ≈ Kosten pro Platte an der Platte) und
  der Preis rechnet damit; ein Tipp auf einen Drucker darunter setzt alle Platten wieder auf ihn. Unter den Kosten stehen auch die *Rohkosten* (Filament + Strom), mit Zubehör als
  *Rohkosten + Zubehör = Summe*, und der Rohpreis pro Satz bzw. Stück. Nach *Übernehmen*
  behält die Position die Kalkulation **pro Platte** statt Durchschnittswerten: eine Tabelle mit jeder Platte (Vorschau,
  Teile, Drucker, Zeit, Gramm, Kosten), der Summe pro Satz und dem Preis; *🧮 Ändern* öffnet die Kalkulation wieder,
  *✕ Entfernen* holt die einfachen Felder zurück. Auf der Auftragsseite zeigt jedes Teil seine Schätzung (≈ Kosten,
  Drucker), bis es gedruckt ist, und *Noch zu drucken* rechnet mit den Zeiten der einzelnen Platten. Das ist nur die erste
  Schätzung – die echten Kosten kommen weiter aus den tatsächlichen Drucken. **Wie viele komplette Sätze?** (ein Satz = jede
  Platte einmal gedruckt, z. B. eine fertige Figur) setzt alle Platten auf einmal; *Wie oft* an einer Platte druckt nur
  diese Platte öfter oder seltener (z. B. eine Ersatzfahne). Der Auftrag zeigt dann *+1 extra* an diesem Teil und rechnet es
  bei *Noch zu drucken* mit; seltener gedruckte Platten sind in den letzten Sätzen *nicht nötig*. **＋ Vorrat** an einer Platte deckt ab, dass du mehr druckst, als
  der Auftrag braucht: *Sätze je Druck* (z. B. 3 Köpfe auf einer Platte) und *davon Vorrat* – diese Sätze werden nicht
  berechnet (Vorrat-Kosten stehen getrennt). Bei *Zur Abrechnung* teilt printlog die neuesten Drucke dieser Platte auf:
  der Vorrat-Anteil kommt in den Vorrat, der Rest in den Auftrag (auch bei nur einer Platte). Ein Auftrag
  ohne Kunde, der ganz in den Vorrat geht, wird ein Eintrag im *Lager* (bei einer Platte in Stück), landet gleich im Archiv
  und zeigt *📦 Vorrat* statt eines Kunden. Bei einer Platte trägst du
  stattdessen die *Stück auf der Platte* ein. Arbeit und Zubehör pro Satz und die Marge (allgemein oder die eines Kunden)
  ergeben den Gesamtpreis und den Preis pro Satz; jedes Feld hat eine kurze Erklärung. **Als neuen Auftrag anlegen** oder
  **Hinzufügen** zu einem offenen Auftrag legt eine Freitext-Position mit Platten, Druckzeit und Kosten pro Platte an
  (samt Plattennamen), der Auftrag zeigt also gleich einen geschätzten Preis. Im Formular „Neuer Auftrag“ und auf der
  Auftragsseite öffnet sich derselbe Rechner als Dialog und füllt die Position aus (und den vereinbarten Preis, wenn leer).
  Noch schneller beim Anlegen oder **Bearbeiten einer Freitext-Position**: unter *Schätzung und Kosten* direkt einen
  Screenshot einfügen (Strg+V, hineinziehen oder 📋 *Screenshot einfügen*) oder Zeit, Gramm und Drucker selbst eintragen; die
  Kosten je Platte rechnen sich mit und lassen sich überschreiben.
- **Ideen** – eine Merkliste für Modelle, die du vielleicht mal druckst: auf der Seite *Aufträge* auf **💡 Ideen**
  umschalten und einen Link einfügen (MakerWorld, Printables, Thingiverse, …). printlog holt Titel, Bild und – bei
  MakerWorld – Zeit und Gramm; jede Karte zeigt **Rohkosten → volle Kosten → Preis** (Preis mit der Marge des Kunden,
  sonst Marge 1; ausgeblendet bei Kunden mit *Keine Abrechnung* oder per *Preis ausblenden*). Optional Kunden
  verknüpfen, die mit einer Idee **liebäugeln**, dazu Tags und Notiz; filtern nach Tag oder Kunde, nach Kunde
  sortieren, suchen. **→ Auftrag** macht aus der Idee einen Auftrag mit Schätzung, erledigte Ideen bleiben im Archiv.
  Auf der Kundenseite steht ein Kasten *👀 Liebäugelt mit*. Von unterwegs: unter Android, mit printlog als App
  installiert (Chrome-Menü → *App installieren*, nicht nur *Zum Startbildschirm*; echte Apps installiert Chrome nur über
  HTTPS – bei http im Heimnetz die printlog-Adresse unter `chrome://flags` → *Insecure origins treated as secure*
  eintragen), **Teilen → printlog** aus der MakerWorld-App oder dem Browser; am PC den Lesezeichen-Knopf
  *💡 → printlog* (im Merken-Dialog) in die Lesezeichenleiste ziehen; er schickt Titel, Bild und Druckdaten direkt
  aus der geöffneten Seite mit und klappt deshalb auch, wenn MakerWorld den Abruf durch printlog blockiert (nochmal
  auf demselben Modell anklicken ergänzt, was einer Idee fehlt). Am bequemsten unter Android: die kleine **Teilen-App**
  in [`android/`](android/README.md) – Modellseite mit *printlog Idee* teilen, sie kommt mit Bild und Druckdaten an.
- **Slicer-Datei** – die genaueste Quelle für eine Schätzung: im Rechner (und unter *Schätzung und Kosten* einer Position)
  📄 *Slicer-Datei* wählen oder die Datei hineinziehen. Am besten die geslicte Datei aus Bambu Studio oder OrcaSlicer
  (**.gcode.3mf**, *Datei → Exportieren*): pro Platte liest printlog Druckzeit, Filamente (Typ, Farbe, Gramm pro Fach), den
  Plattennamen, die Objekte auf der Platte (als *Teile* angezeigt, ohne Plattennamen auch als Name) und ein kleines
  Vorschaubild; der Drucker aus dem Projekt ist vorausgewählt. Bei nur einer Platte wird die Anzahl der Objekte zu
  *Stück pro Satz*. Reiner **.gcode** (Bambu Studio, OrcaSlicer, PrusaSlicer …) zählt als eine Platte; gelesen werden nur
  Anfang und Ende. Ein ungeslictes Projekt-3MF hat keine Zeiten – printlog sagt das. Die Datei wird nur eingelesen und
  **sofort gelöscht**. Mit dem Häkchen **Datei behalten** vor dem Hochladen bleibt sie: Sie hängt dann an der Position
  (📄-Link zum Herunterladen) und wird mit der Position bzw. dem Auftrag gelöscht; behaltene Dateien, die nie in einen
  Auftrag übernommen werden, verschwinden nach einem Tag. Sie liegen unter `/data/slicer` und sind nicht Teil der
  ZIP-Sicherung. Die Position merkt sich den Dateinamen, Drucke dieser Datei werden ihr also auch dann zugeordnet, wenn der
  Druckauftrag anders heißt.
  Solange so ein Druck **läuft**, zeigt seine Seite statt leerer Kacheln die Schätzung für seine Platte: Gesamtkosten,
  Strom, Filament und Drucker sowie die Verkaufspreise, jeweils mit **≈** und gestricheltem Rahmen, gerechnet mit dem
  Drucker, auf dem er wirklich läuft. Am Druckende stehen dort die echten Kosten.
- **Zu erledigen** – ein Ort für alles, was printlog von dir wissen will. Die 🔔 Glocke oben und die Leiste über der Druckliste
  (*N zu erledigen · neue Drucke · weitere Fragen*) zeigen dieselbe Zahl und öffnen dieselbe Seite: oben pro neuem Druck eine
  Karte **Neu gedruckt** mit *allen* Fragen zu ihm (auch *Nachdruck?* und *Was ist auf dieser Platte?*), darunter **Weitere
  Fragen** zu Drucken, die schon durchgesehen sind oder gerade laufen, und Zubehör zum Nachkaufen. Eine Frage zu einem Druck,
  der noch als Karte wartet, zählt nicht doppelt.
- **Neu gedruckt** – pro fertigem Druck eine Karte
  mit allem, was noch offen ist, vorbelegt: Modell (erkannt oder der Vorschlag der Glocke), Auftrag (offen oder schon abgerechnet), Kunde (vom
  Auftrag oder der, für den das Modell meist gedruckt wird), Stückzahl, Arbeit & Zubehör wie beim letzten Mal und Lagerort.
  Mit **⏱ Arbeit**, **🔗 Zubehör** und **✎ Posten** lassen sich Vorbereitung/Nachbearbeitung, Zubehör aus dem Inventar oder ein
  einmaliger Posten direkt auf der Karte eintragen; **✓ Passt, alles übernehmen** speichert sie mit. Die
  Stückzahl kommt aus dem Gewicht pro Stück der letzten Drucke des Modells, so fällt dieselbe Platte mit 23 statt 6 Objekten
  auf; Unsicheres ist orange markiert, mit Begründung. **✓ Passt, alles übernehmen** speichert die Karte, **Später** geht zur
  nächsten, **✕ Nicht nötig** fragt nicht mehr. Bei einem abgebrochenen Druck fragt die Karte nach der Ursache, ob er bleibt oder in den
  Papierkorb geht und (bei Kunde) ob er berechnet wird. Sieht der Druck nach dem Nachdruck eines Fehldrucks aus, fragt die
  Karte gleich dort, ob er es ist und was aus dem Fehldruck wird; bei einem Auftragsdruck aus einer neuen Datei, welche Teile
  auf der Platte sind; bei einem unsicheren Modell zeigt sie das Bild des Vorschlags mit farbigen Chips. Gefragt wird nur für
  Drucke, die nach dem Update fertig werden.
- **Weitere Fragen** – Fragen zu Drucken, die nicht mehr als Karte warten (durchgesehen, ✕ *Nicht nötig* oder noch am
  Drucken): zu welchem Auftrag ein Druck gehört, ob er der Nachdruck
  eines Fehldrucks ist, was die Ursache eines Fehldrucks war und ob er dasselbe Design wie ein bekanntes Modell ist. Jede dieser Karten zeigt links den Druck und rechts den Vorschlag,
  jeweils mit Vorschaubild; die Wörter, in denen sich die Namen unterscheiden, sind markiert, und farbige Chips sagen, ob Name,
  Bild und Gewicht pro Stück passen (grün), unsicher sind (orange) oder abweichen (rot). Ein Tipp beantwortet sie (*Ja, gleiches
  Modell* / *Anderes Modell …*); **✕ Passt so, eigenes Modell** behält den Druck als eigenes Modell und schlägt dieses Paar nie
  wieder vor. Namen mit gleichem Anfang, aber anderem Zusatz (z. B. `…Figur_hat` und `…Figur_Korpus`) gelten als verschiedene
  Teile, nicht als dasselbe Modell. **Zu Auftrag?** – printlog schlägt auch vor, einen fertigen Druck zu einem schon abgerechneten Auftrag dazuzunehmen, wenn er
  innerhalb einer Woche gedruckt wurde und dasselbe Modell ist, schon einmal mit einem seiner Modelle im selben Auftrag lag
  oder gleich anfängt: *＋ Zu Auftrag* oder *✕ Gehört nicht dazu*. In der Karte *Neu gedruckt* ist das keine eigene Frage
  mehr: Der abgerechnete Auftrag steht vorausgewählt in derselben Auftragsauswahl wie die offenen.
  **Nachdruck?** – ist ein fertiger Druck dasselbe Modell (bzw. heißt gleich) wie ein Fehldruck aus der Woche davor und nicht
  für einen anderen Kunden, fragt die Glocke *Ist das der Nachdruck von PL-XXXX?* und bei einem Kunden mit Abrechnung gleich,
  was aus dem Fehldruck wird: *Nicht berechnen*, *Anteilig* (in %) oder *Voll berechnen*; *✕ Kein Nachdruck* verwirft die
  Frage. Ein Ja verknüpft den Nachdruck, übernimmt den Kunden und legt ihn in den Auftrag des Fehldrucks. **Fehldruck: Ursache
  fehlt** – Fehldrucke ohne Ursache stehen mit den Ursachen als Knöpfe in der Glocke (*Sonstiges* springt zur Notiz), dazu
  *Kein Fehldruck* und *✕ Weiß nicht*; ältere sind mit der Druckliste verlinkt. Beides gilt für Drucke ab dem Update.
  Auf der Seite **Modelle** stehen Modelle, die zusammen in einem Auftrag gedruckt wurden, gebündelt unter einer
  **Auftragskarte** (Bilder, Teile, Drucke, Kunde). Aufgeklappt zeigt sie die einzelnen Teile, **↻ Nochmal drucken** öffnet
  denselben Dialog wie am Auftrag. Bei Suche oder Filter klappt die Karte auf und zeigt nur die passenden Teile. Zubehör zum Nachkaufen
  steht weiter auf der Seite, zählt aber nicht in der Glocke mit. Die Liste zeigt bei Drucken mit offener Modellfrage einen
  farbigen Punkt, die Druckseite ein Banner. Optional schickt printlog zusätzlich eine Home-Assistant-Nachricht
  (*Einstellungen → Automatik*).
- **Papierkorb** mit Wiederherstellen; endgültig gelöscht wird erst nach einstellbaren Tagen.
- **Robust** – nach einem Neustart oder Verbindungsabbruch holt printlog verpasste Drucke aus dem Verlauf von Home Assistant nach (bis 7 Tage).

**Auswertung**

- **Statistik** nach Tag, Woche oder Monat, in vier Tabs mit gemeinsamem Zeitraum: **Übersicht** (Kennzahlen,
  Druckstunden pro Drucker, Filament nach Material, Jahres-Heatmap der Druckstunden), **Drucker** (Tabelle pro Drucker mit
  Erfolgsquote, Energie und Kosten, dazu die Ø Leistung), **Fehldrucke** und **Geld** (Umsatz, Gewinn, Kostenanteile,
  Kunden). **Wo das Geld bleibt** (Übersicht) zerlegt die Kosten als Treppe: Rohkosten (Filament + Strom) → + Drucker
  (Abschreibung + Wartung) → + Zubehör & Arbeit → Selbstkosten → Einnahmen → Gewinn. Umschaltbar zwischen *Kunden*
  (dieselben Zahlen wie unter Geld), *Eigenbedarf* (Kunden mit **Keine Abrechnung**: Druckerkosten und eigene Zeit nur
  durchgestrichen, Hauptzahl ist, was du wirklich ausgegeben hast) und *Alle*. **Wofür gedruckt** zeigt vier Kästen:
  Kunden (Gewinn), Eigenbedarf (Rohkosten), Verschenkt und Drucke ohne Kunde (mit Link zum Zuordnen). Intern wird immer
  voll gerechnet. **Drucker abbezahlt** (Tab Drucker, gesamte Laufzeit): pro Drucker ein Balken *Abschreibung erreicht*
  (Stunden vor printlog + erfasste Stunden, alle Drucke, gegen dein Ziel *Abschreiben über*; läuft über 100 % weiter) und
  einer *Von Kunden bezahlt* (Abschreibungsanteil bezahlter Kundendrucke ohne Wartung, plus optional ein Betrag von vor
  printlog), dazu eine Schätzung, wann das Ziel erreicht ist. Unter Geld: **Gewinn pro Druckstunde** und eine
  **Kunden-Rangliste**, sortierbar nach Gewinn pro Druckstunde, Gewinn oder Umsatz. **Ø Leistung nach Drucker und Material**
  (oder nach Druckplatte): Watt pro Drucker aus dem Zähler der Steckdose (Start bis Ende, inkl. Aufheizen), mit Anzahl
  Drucke und Stunden; Fehldrucke und Drucke unter 10 Minuten zählen nicht, mehrfarbige Drucke zählen beim Material mit den
  meisten Gramm. Druckplatte (z. B. Textured PEI, Cool Plate) und Betttemperatur kommen aus den Sensoren `print_bed_type`
  und `bed_target_temperature` der Bambu-Integration und stehen auch auf der Detailseite. **Einnahmen und Gewinn**: Umsatz, bezahlt,
  offen, Selbstkosten, Gewinn und Verschenktes, ein Diagramm Umsatz = Selbstkosten + Gewinn und eine Tabelle pro Kunde.
  **Zeitraum:** Schnellwahl (30 Tage, dieser Monat, letzter Monat, dieses Jahr, 12 Monate, alles), **eigener Zeitraum**
  mit zwei Datumsfeldern (am Handy der normale Datumswähler), Pfeile ‹ › zum Blättern um einen gleich langen Zeitraum,
  Säulen pro Tag, Woche oder Monat (automatisch nach Länge) und optional der **Vergleich mit dem Vorjahr** unter den
  Kennzahlen sowie bei Umsatz und Gewinn. Der Zeitraum steht in der Adresse, bleibt also beim Neuladen und lässt sich merken.
- **Kalender** mit Drucken, Stunden, Kosten und Vorschaubildern pro Tag – eine Ansicht der Druckliste neben *Tabelle* und
  *Galerie* (kein eigener Menüpunkt mehr).
- **Drucker-Zeitstrahl** – *Kalender → Drucker* zeigt eine Zeile pro Drucker auf einer gemeinsamen Zeitachse (Tag, Woche
  oder Monat). So siehst du auf einen Blick, welche Drucker laufen, wann sie fertig sind und wo Lücken sind. Gedruckte
  Drucke sind volle Balken (abgebrochene schraffiert, Fehldrucke mit rotem Strich), ein laufender Druck zeigt seinen
  Fortschritt und „fertig ~15:35“ (Ende aus `…_end_time`/`…_remaining_time` der Bambu-Lab-Integration, sonst aus früheren
  Drucken desselben Modells oder der Auftragsschätzung), eine rote Linie markiert „jetzt“. Oben zeigt „Alle Drucker“, wie
  viele gleichzeitig liefen, und jeder Drucker bekommt seine Auslastung in Prozent. Offene Platten offener Aufträge
  erscheinen gestrichelt und reihen sich hinter den laufenden Druck ihres Druckers (aus der Schätzung, sonst der, auf dem
  die Platte zuletzt lief, sonst der zuerst freie). Gespeichert wird dabei nichts: Druckst du eine Platte auf einem anderen
  Drucker, wandert sie dorthin und der Rest rückt nach. Reihenfolge: 🔥 Eilig zuerst, dann nach Termin, dann ohne Termin
  (Kunden vor Privatem), 💤 zuletzt; wartende Aufträge beginnen an ihrem Datum *ab*. Steht ein Drucker still, obwohl Platten warten, steht dort
  „frei · 2 Platten warten“; wird eine Platte erst nach dem Abholdatum fertig, bekommt sie einen roten Rand. „Geplantes“
  blendet sie aus. Die Woche reicht von fünf Tagen zurück bis morgen, der Monat zeigt die Stunden pro Tag als Kacheln.
  Solange etwas druckt, lädt die Seite jede Minute neu.
- **Daten & Backup** in den Einstellungen: Komplettsicherung als ein **ZIP** (Datenbank, Fotos, Logo, alle Einstellungen) zum
  Herunterladen und Wiedereinspielen, **CSV-Export** (Excel-tauglich), geplantes **Backup** in einen eingehängten Ordner und
  abgesichertes **Zurücksetzen**.

**Kosten und Kunden**

- **Echte Kosten pro Druck**
  - *Strom* aus dem kWh-Zähler einer Steckdose (Start bis Ende der Abkühlphase) oder geschätzt über eine feste Leistung, wenn keine Steckdose da ist.
  - *Filament* pro AMS-Fach (Gramm × €/kg), Preis nach Typ (PLA, PETG …) oder nach Sorte (z. B. „Bambu PLA Matte“).
  - *Drucker*: Abschreibung und Wartung pro 1000 Druckstunden.
  - *Rohkosten* – nur Filament + Strom, ohne Drucker, Zubehör, Arbeit und Margen – stehen als kleine graue Zeile unter den
    Kosten in Druckliste, Detailseite, Statistik und auf der Kundenseite (praktisch für Drucke nur für dich selbst).
    Hat der Druck Zubehör, steht es gleich dahinter (*Rohkosten 0,84 € + Zubehör 3,30 € = 4,14 €*), bei mehr als einem Stück
    folgt der Rohpreis pro Stück (*0,41 €/Stk.*); das Kosten-Popup in der Liste zeigt dieselben Schritte.
    Nie auf Bon oder PDF; abschalten unter *Einstellungen → Ansicht → Rohkosten*.
- **Arbeit & Zubehör** – ein Kasten **Arbeit & Zubehör** in der Übersicht eines Drucks rechnet ein, was über den Drucker hinaus anfällt:
  - *Arbeitszeit* mit − / + Steppern: Vorbereitung pro Platte (Slicen, Platte, Druck starten), Nachbearbeitung pro Stück
    (oder einmalig pro Druck) und Designzeit, jeweils mit eigenem Stundensatz (*Einstellungen → Arbeitszeit*).
    Die Designzeit gehört zum **Modell**: Sie wird einmal beim ersten berechneten Druck des Modells berechnet (eigene Drucke,
    Geschenke und Kunden mit „Keine Abrechnung“ zählen nicht) oder auf die ersten N berechneten Drucke verteilt.
  - *Zubehör* aus einem **Inventar** (Schlüsselringe, Ketten, Magnete, Beutel …) mit Packungspreis, Stückpreis, Bestand,
    Warnung bei wenig Bestand und Kauflink. **＋ Aus Inventar** antippen, Kacheln wählen, fertig; Mengen gelten pro Stück und
    werden mit der Stückzahl multipliziert. Einmalige Posten (z. B. eine besondere Schachtel) gehen als Freitext mit Preis.
    Eine neue Packung wird als *Zugang* gebucht, der Stückpreis wird gemittelt. Das Inventar hat eine eigene Seite **Lager** im Menü oben.
    Jedes Feld speichert, sobald du es verlässt (kein eigener Bearbeiten-Modus mehr); ein
    *Zugang* wird gebucht, wenn Menge und Preis eingetragen sind, Löschen fragt vorher nach, neues Zubehör hat einen eigenen Knopf **＋ Anlegen**. Reicht der Bestand nicht für das Reservierte oder liegt er unter null, steht in der
    Zeile, wie viele Stück fehlen.
  - Zugeordnetes Zubehör ist **reserviert**; vom Bestand geht es ab, wenn Stück als **🔧 Montiert** gezählt werden
    (Teilmengen gehen) oder wenn die Stücke übergeben werden.
  - **Übernehmen** kopiert Arbeit und Zubehör vom letzten Druck mit gleichem Namen.
  - Preis = (Druck + Zubehör + Arbeit) × (1 + Marge). Ob die Marge auch auf die Arbeit kommt, stellst du einmal unter
    Einstellungen → Margen ein (*Standard: Marge auch auf Arbeitszeit*, an, solange du es nicht ausschaltest). Abweichend:
    Häkchen pro Marge und Einstellung pro Kunde (Standard / ja / nein). Ist es aus, kommt die Arbeit nach der Marge dazu.
  - Der Preiskasten zeigt den **Gewinn über Selbstkosten** und den **effektiven Stundenlohn** des Endpreises
    ((Endpreis − Druck − Zubehör) ÷ Stunden Arbeit und Design).
  - Mehr bezahlt als der Preis (aufgerundet, Trinkgeld)? Dann gilt der gezahlte Betrag als tatsächlicher Preis: in der Liste,
    in der Abrechnung und im Preiskasten, und der Gewinn wird daraus berechnet. Ein Klick macht ihn zum Endpreis.
  - Der Kunden-Bon kann auflisten, was enthalten ist (Zubehör, Arbeitsminuten), ohne Preise; Häkchen beim Teilen.
- **Lager** – eigene Seite im Menü oben mit drei Tabs:
  - *Zubehör*: das Inventar (Suche, Filter nach Gruppe oder Lagerort, Lagerwert, was bald nachgekauft werden muss). Ein
    Artikel kann ein **Foto** bekommen (mit der Handykamera oder hochgeladen, auf der Seite des Artikels); es ersetzt dann
    das Emoji im Inventar, auf der Seite des Lagerorts und in der Auswahl auf der Druckseite. Fotos sind in jeder Sicherung.
  - *Drucke & Vorrat*: die Heimat deines **Vorrats** und von allem Eingelagerten – Drucke mit Lagerort und alles, was beim
    Aufteilen übrig blieb (z. B. auf Vorrat gedruckte Schlüsselanhänger ohne Kunde). Kacheln zeigen, wie viel im Vorrat
    ist, seinen Wert zu Selbstkosten, wie oft in den letzten 90 Tagen etwas abgegeben wurde und das älteste Stück. Suche
    nach Name, PL-ID, Kunde oder Lagerort, Filter **Verfügbar / Für Kunden / Übergeben** und nach Lagerort. Jede Zeile
    zeigt, wie viel **verfügbar** ist (frei, nicht reserviert: nach dem Aufteilen der Rest im Vorrat, ohne Kunde oder mit
    „Keine Abrechnung“ die ganze Stückzahl) und wie viel noch für Kunden wartet; **Abgeben …** gibt Vorrat an einen Kunden,
    in einen Auftrag oder bucht ihn aus – auch bei Drucken ohne Kunde, die nie aufgeteilt wurden (dann wird beim Abgeben
    still aufgeteilt). Beim Abgeben an einen Kunden lässt es sich mit 🎁 *als Geschenk* verschenken (wird nicht berechnet). Drucke für Kunden tragen dieselben Pillen **💶 Zahlung / 📦 Übergabe** wie in der Druckliste (antippen öffnet das Menü; aufgeteilte Drucke zeigen eine Zusammenfassung, die zur Aufteilung führt, Auftragsdrucke verweisen auf den Auftrag). Der Knopf **Vorrat ↗** in der Druckliste öffnet diesen Tab, gleich gefiltert auf *Verfügbar*.
  - *Lagerorte* (Kiste, Regal, Schublade …) funktionieren wie Kunden: im Auswahlfenster neu eintippen, später wieder auswählen.
    In einem Lagerort liegen Zubehör und fertige Drucke, z. B. übrige Stücke aus dem Vorrat. Zuweisen über den Chip
    **📦 Lagerort** im Inventar, auf der Detailseite eines Drucks, unter *Drucke & Vorrat* oder für mehrere Drucke über
    **Auswählen → 📦 Lagerort**. Die Druckliste hat einen Filter **Lagerort**, die Suche findet den Namen des Lagerorts.
  - **Lagerorte sind überall anklickbar**: Der Name im Chip 📦 (Druckseite, *Drucke & Vorrat*, Zubehör-Inventar
    und Zubehörseite – überall derselbe Chip) öffnet den Lagerort, das kleine **▾** daneben verschiebt den Druck oder das Zubehör. Wer in den Lager-Tabs nach einem Lagerort filtert, bekommt *Alles an diesem
    Ort ansehen →*. Die Seite eines Lagerorts listet **alles, was dort liegt** – Drucke mit verfügbarer oder für Kunden
    reservierter Stückzahl (mit **Abgeben …** für Vorrat) und Zubehör mit Foto, Bestand und Reservierungen – mit
    **⇄ Verschieben** pro Eintrag.
  - Jeder Lagerort und jedes Zubehör hat eine **feste Kennung** (L-XXXX, A-XXXX) und eine eigene Seite unter fester Adresse
    (`loc?c=XXXX`, `item?c=XXXX`), die beim Umbenennen gleich bleibt. Die Seite eines Zubehörs zeigt Foto, Bestand,
    reserviert und frei, bucht eine neue Packung oder eine Entnahme und listet die Drucke, die es verwenden. Die Kennungen
    gehen auch in `go?q=L-XXXX`.
  - **QR-Code am Lagerort – per Scan entnehmen**: Jeder Lagerort hat ein **🏷 Etikett** (QR-Code, Name, L-Kennung; groß für
    62-mm-Band oder schmal für 24 mm, als PNG oder A4-PDF; *Lager → Lagerorte → Alle Etiketten (PDF)* druckt alle auf einmal).
    Mit dem Handy gescannt, öffnet er den Lagerort im Modus **Was nimmst du raus?** (auch über **▣ Entnehmen** auf der Seite
    des Lagerorts). Drei Abschnitte: **Liegt für Kunden bereit** (pro Kunde gebündelt; **Abholung …** trägt die Übergabe ein
    und auf Wunsch die Zahlung – oder verschenkt noch nicht Bezahltes), **Vorrat** und **Zubehör**, jeweils mit −/+.
    **Weiter →** fragt *An wen?* (zuletzt genutzte Kunden, Suche oder *Niemand · nur ausbuchen*), *Wie?* (**Bezahlt**,
    **Offen** oder **Geschenk**) und den Preis pro Posten (Vorschlag wie bei *Abgeben …*, änderbar), *Gleich übergeben* ist
    angehakt. Bezahlt ohne Betrag heißt genau der Preis; mehr zählt als Trinkgeld, weniger bleibt offen (wie *Zahlung für
    alle*). Zubehör wird nur aus dem Bestand gebucht (Verbrauch), nicht verkauft. Ein Hinweis unten bestätigt die Buchung mit
    **Rückgängig**. Der QR-Code nutzt die *Adresse für QR-Codes* (Einstellungen → Bon & PDF), öffnet also nur dort, wo
    printlog erreichbar ist.
- **Verkaufspreise** – zwei benannte Margen, optional eine Marge pro Kunde und ein fester Endpreis pro Druck.
- **Übergabe mit Datum und Uhrzeit** – wer einen Druck als übergeben markiert, speichert dabei, wann (Schnellmenü: jetzt; Tab „Abrechnung“: beliebiges Datum mit Uhrzeit). Das Badge zeigt z. B. „übergeben 4.12.“, Menü und Abrechnung die genaue Uhrzeit, mit ✎ lassen sich Datum, Uhrzeit und Notiz nachträglich ändern. Das Datum steht auch im Verlauf der Kundenseite, auf dem Bon und als „Übergeben am“ im CSV.
- **Kunden** – Teilzahlungen und Teilübergaben, Verschenktes, offene Beträge pro Kunde. Mit dem Häkchen **Keine Abrechnung**
  wird ein Kunde zum reinen Sammelplatz für Eigenbedarf (z. B. Modelle für eigene Uploads): Kosten und Statistik zählen
  weiter, aber es gibt nie Offenes, keine Badges „nicht bezahlt/nicht übergeben“, keinen Tab „Abrechnung“ und keinen Zahlungsstand auf Bon und PDF.
  Solche Kunden tragen in der Kundenliste und auf ihrer Seite die Pille **Eigenbedarf** (🏠), im Kunden-Chip ein 🏠; die Statistik fasst sie als Eigenbedarf zusammen.
  Ein Klick auf den Namen öffnet die **Kundenseite**: Drucke, Umsatz, bezahlt/offen, Selbstkosten, Gewinn und Verschenktes
  (gesamt, dieses Jahr oder letzte 12 Monate), Umsatz pro Monat, Druckstunden, Filament, Ø Tage bis Zahlung, ältester offener
  Betrag, Fehldrucke, Übergaben, einen **Verlauf** aus Drucken und Zahlungen, verwendetes Filament, die **Aufträge** des Kunden und was er **oft bestellt**
  (mit **Nochmal drucken** zum Nachbestellen). Der **Verlauf** zeigt Drucke und Zahlungen in einer Zeitleiste, neueste oben: ein Druck
  mit Preis, **Gewinn**, Selbstkosten (inkl. Arbeit), ggf. Trinkgeld und Status samt *bezahlt am …* (noch Offenes mit den antippbaren Pillen 💶 Zahlung / 📦 Übergabe wie in der Druckliste); eine Zahlung mit Betrag,
  Notiz, für welche Drucke sie war (*gedruckt am …, nach n Tagen*) und Bon. Der Gewinn bleibt beim Druck, nie an der Zahlung.
  Bei breitem Fenster laufen Drucke und Zahlungen in zwei Spuren links und rechts einer Datumsachse, bei schmalem Fenster und
  auf dem Handy wird daraus eine kompakte Liste. *Alles / Drucke / Zahlungen* filtert (merkt sich der Browser). Bei
  aufgeteilten Drucken zählt nur der Anteil dieses Kunden. Im Diskret-Modus werden Kosten wie überall verschwommen.
  Die Kundenliste bleibt kompakt: **Bearbeiten** klappt die Felder direkt in der Zeile auf, **+ Neuer Kunde** steht oben rechts. Ein Klick auf den offenen Betrag eines Kunden öffnet direkt **Zahlung für alle**.
- **Teilen** – ein PNG im Kassenbon-Stil für Kunden (WhatsApp usw.), eine interne Variante mit voller Kalkulation und
  den **📄 Bericht** als A4-PDF (Fotos, Drucke, Kosten, Preise mit Margen, Zahlungen und Übergaben; vier Varianten als
  Pillen wie am Auftrag), jeweils in der Sprache der Oberfläche. Der interne Bon endet mit einem echten **QR-Code**:
  Scannen öffnet den Druck in printlog (über `go?q=PL-XXXX`, also nur dort, wo printlog erreichbar ist). **Etikett** exportiert
  nur Name, QR-Code und PL-Nummer als kompaktes Schwarz-Weiß-PNG für kleine Etiketten, zum Beilegen oder Aufkleben aufs Tütchen.
- **Diskret-Modus** – ein Klick verwischt alle internen Werte, wenn ein Kunde mitschaut.
- **Handy-Menü** – am Handy zeigt das Menü oben Drucke, Aufträge, Kunden und Lager; Statistik und Modelle liegen unter **Mehr**. Die Einstellungen liegen auf jeder Bildschirmgröße hinter dem **⚙** neben Glocke und Auge. Die Kacheln der Druckliste stehen dort in einer Zeile zum Wischen, so sind die ersten Drucke gleich auf dem ersten Bildschirm.
- **Überall gleicher Aufbau** – jede Listen-Seite beginnt mit derselben Titelzeile (Titel links, Hauptknopf rechts); Detailseiten (Druck, Auftrag, Kunde) haben *← zurück* links und kleine Knöpfe rechts.
- **Demo-Modus** – *Einstellungen → Ansicht → Demo öffnen* zeigt die ganze App mit einem Jahr erfundener Drucke (drei
  Bambu-Drucker, Kunden mit Teilzahlungen und offenen Übergaben, Verschenktes, Fehldrucke, laufende Drucke, Fotos). Praktisch
  für Screenshots und zum Ausprobieren. Die Demo hat eine eigene Datenbank; deine echten Drucke, Home Assistant und das Backup bleiben unberührt.

### Bilder

| | |
|---|---|
| <a href="docs/screenshots/de/prints-filtered.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/prints-filtered.png"><img src="docs/screenshots/de/prints-filtered.png" alt="Suche und Filter-Chips"></picture></a><br>**Suche und Filter-Chips** | <a href="docs/screenshots/de/gallery.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/gallery.png"><img src="docs/screenshots/de/gallery.png" alt="Galerie mit Vorschaubildern"></picture></a><br>**Galerie mit Vorschaubildern** |
| <a href="docs/screenshots/de/open-items.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/open-items.png"><img src="docs/screenshots/de/open-items.png" alt="Offen: noch zu bezahlen oder zu übergeben"></picture></a><br>**Offen: noch zu bezahlen oder zu übergeben** | <a href="docs/screenshots/de/print-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/print-detail.png"><img src="docs/screenshots/de/print-detail.png" alt="Druckdetails mit Kosten und Verkaufspreisen"></picture></a><br>**Druckdetails mit Kosten und Verkaufspreisen** |
| <a href="docs/screenshots/de/print-billing.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/print-billing.png"><img src="docs/screenshots/de/print-billing.png" alt="Abrechnung: Endpreis, Zahlungen, Übergaben"></picture></a><br>**Abrechnung: Endpreis, Zahlungen, Übergaben** | <a href="docs/screenshots/de/statistics.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/statistics.png"><img src="docs/screenshots/de/statistics.png" alt="Statistik"></picture></a><br>**Statistik** |
| <a href="docs/screenshots/de/calendar.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/calendar.png"><img src="docs/screenshots/de/calendar.png" alt="Kalender"></picture></a><br>**Kalender** | <a href="docs/screenshots/de/customers.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/customers.png"><img src="docs/screenshots/de/customers.png" alt="Kunden"></picture></a><br>**Kunden** |
| <a href="docs/screenshots/de/failed-print.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/failed-print.png"><img src="docs/screenshots/de/failed-print.png" alt="Fehldruck: Ursache, Berechnung und Nachdruck"></picture></a><br>**Fehldruck: Ursache, Berechnung und Nachdruck** | <a href="docs/screenshots/de/failed-print-stats.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/failed-print-stats.png"><img src="docs/screenshots/de/failed-print-stats.png" alt="Fehldrucke nach Ursache und was sie kosten"></picture></a><br>**Fehldrucke nach Ursache und was sie kosten** |
| <a href="docs/screenshots/de/project-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/project-list.png"><img src="docs/screenshots/de/project-list.png" alt="Auftrag: eine Zeile, Drucke aufgeklappt"></picture></a><br>**Auftrag: eine Zeile, Drucke aufgeklappt** | <a href="docs/screenshots/de/project-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/project-detail.png"><img src="docs/screenshots/de/project-detail.png" alt="Drucke des Auftrags mit Zeitleiste"></picture></a><br>**Drucke des Auftrags mit Zeitleiste** |
| <a href="docs/screenshots/de/assign-customer.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/assign-customer.png"><img src="docs/screenshots/de/assign-customer.png" alt="Kunde zuordnen: Chip in der Liste mit Vorschlag"></picture></a><br>**Kunde zuordnen: Chip in der Liste mit Vorschlag** | <a href="docs/screenshots/de/split-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/split-list.png"><img src="docs/screenshots/de/split-list.png" alt="Aufgeteilter Druck: eine Zeile, ein Chip pro Kunde und Vorrat"></picture></a><br>**Aufgeteilter Druck: eine Zeile, ein Chip pro Kunde und Vorrat** |
| <a href="docs/screenshots/de/split-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/split-detail.png"><img src="docs/screenshots/de/split-detail.png" alt="Aufteilung: jeder Kunde mit Preis, Zahlung und Übergabe, Rest im Vorrat"></picture></a><br>**Aufteilung: jeder Kunde mit Preis, Zahlung und Übergabe, Rest im Vorrat** | <a href="docs/screenshots/de/split-dialog.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/split-dialog.png"><img src="docs/screenshots/de/split-dialog.png" alt="Fenster Aufteilen: Stück pro Kunde, der Vorrat rechnet sich aus"></picture></a><br>**Fenster „Aufteilen“: Stück pro Kunde, der Vorrat rechnet sich aus** |
| <a href="docs/screenshots/de/stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/stock.png"><img src="docs/screenshots/de/stock.png" alt="Lager: Drucke & Vorrat mit Wert und Abgeben"></picture></a><br>**Lager: Drucke & Vorrat mit Wert und Abgeben** | <a href="docs/screenshots/de/work-accessories.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/work-accessories.png"><img src="docs/screenshots/de/work-accessories.png" alt="Arbeit &amp; Zubehör in der Übersicht"></picture></a><br>**Arbeit & Zubehör in der Übersicht** |
| <a href="docs/screenshots/de/accessory-picker.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/accessory-picker.png"><img src="docs/screenshots/de/accessory-picker.png" alt="Zubehör aus dem Inventar wählen"></picture></a><br>**Zubehör aus dem Inventar wählen** | <a href="docs/screenshots/de/accessory-inventory.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/accessory-inventory.png"><img src="docs/screenshots/de/accessory-inventory.png" alt="Lager: Zubehör-Inventar mit Lagerort und Kauflink"></picture></a><br>**Lager: Zubehör-Inventar mit Lagerort und Kauflink** |
| <a href="docs/screenshots/de/orders.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/orders.png"><img src="docs/screenshots/de/orders.png" alt="Aufträge: offen, in Arbeit, fertig"></picture></a><br>**Aufträge: offen, in Arbeit, fertig** | <a href="docs/screenshots/de/order-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/order-detail.png"><img src="docs/screenshots/de/order-detail.png" alt="Ein Auftrag: Positionen, Drucke, Abrechnung"></picture></a><br>**Ein Auftrag: Positionen, Drucke, Abrechnung** |
| <a href="docs/screenshots/de/order-plates.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/order-plates.png"><img src="docs/screenshots/de/order-plates.png" alt="Platten pro Satz: Auswahl, aus Vorrat"></picture></a><br>**Platten pro Satz: Auswahl, aus Vorrat** | <a href="docs/screenshots/de/order-shared.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/order-shared.png"><img src="docs/screenshots/de/order-shared.png" alt="Gemeinsames Teil: Vorschlag aus Vorrat mit Farbabgleich"></picture></a><br>**Gemeinsames Teil: Vorschlag aus Vorrat mit Farbabgleich** |
| <a href="docs/screenshots/de/hints.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/hints.png"><img src="docs/screenshots/de/hints.png" alt="Zu erledigen: jeder neue Druck mit allen Fragen auf einer Karte"></picture></a><br>**Zu erledigen: jeder neue Druck mit allen Fragen auf einer Karte** | <a href="docs/screenshots/de/models.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/models.png"><img src="docs/screenshots/de/models.png" alt="Modelle: Auftragskarte mit Teilen, Favoriten, Designzeit"></picture></a><br>**Modelle: Auftragskarte mit Teilen, Favoriten, Designzeit** |
| <a href="docs/screenshots/de/locations.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/locations.png"><img src="docs/screenshots/de/locations.png" alt="Lager: Lagerorte für Zubehör und Drucke"></picture></a><br>**Lager: Lagerorte für Zubehör und Drucke** | <a href="docs/screenshots/de/location.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/location.png"><img src="docs/screenshots/de/location.png" alt="Ein Lagerort: alles, was dort liegt"></picture></a><br>**Ein Lagerort: alles, was dort liegt** |
| <a href="docs/screenshots/de/accessory-item.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/accessory-item.png"><img src="docs/screenshots/de/accessory-item.png" alt="Ein Zubehör mit Foto, Bestand und fester Kennung"></picture></a><br>**Ein Zubehör mit Foto, Bestand und fester Kennung** | |
| <a href="docs/screenshots/de/pay-all.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/pay-all.png"><img src="docs/screenshots/de/pay-all.png" alt="Zahlung für alle: ein Betrag für mehrere offene Posten"></picture></a><br>**Zahlung für alle: ein Betrag für mehrere offene Posten** | <a href="docs/screenshots/de/calc.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/calc.png"><img src="docs/screenshots/de/calc.png" alt="Kosten vorab kalkulieren: MakerWorld-Link, Druckervergleich"></picture></a><br>**Kosten vorab kalkulieren: MakerWorld-Link, Druckervergleich** |
| <a href="docs/screenshots/de/ideas.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/ideas.png"><img src="docs/screenshots/de/ideas.png" alt="Ideen: Merkliste mit Rohkosten, Kosten und Preis"></picture></a><br>**Ideen: Merkliste mit Rohkosten, Kosten und Preis** | <a href="docs/screenshots/de/idea-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/idea-detail.png"><img src="docs/screenshots/de/idea-detail.png" alt="Idee im Detail: wer liebäugelt, Tags, → Auftrag"></picture></a><br>**Idee im Detail: wer liebäugelt, Tags, → Auftrag** |

| Handy: Drucke | Handy: Druckdetails | Handy: Offen | Handy: Vorrat |
|---|---|---|---|
| <a href="docs/screenshots/de/phone-list.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-list.png"><img src="docs/screenshots/de/phone-list.png" alt="Handy: Drucke"></picture></a> | <a href="docs/screenshots/de/phone-detail.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-detail.png"><img src="docs/screenshots/de/phone-detail.png" alt="Handy: Druckdetails"></picture></a> | <a href="docs/screenshots/de/phone-open.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-open.png"><img src="docs/screenshots/de/phone-open.png" alt="Handy: Offen"></picture></a> | <a href="docs/screenshots/de/phone-stock.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/de-dark/phone-stock.png"><img src="docs/screenshots/de/phone-stock.png" alt="Handy: Vorrat"></picture></a> |

| Bon für Kunden | Bon intern mit Kalkulation | PDF-Bericht |
|---|---|---|
| <a href="docs/screenshots/de/receipt-customer.png"><img src="docs/screenshots/de/receipt-customer.png" alt="Bon für Kunden"></a> | <a href="docs/screenshots/de/receipt-internal.png"><img src="docs/screenshots/de/receipt-internal.png" alt="Bon intern mit Kalkulation"></a> | <a href="docs/screenshots/de/cost-sheet.png"><img src="docs/screenshots/de/cost-sheet.png" alt="PDF-Bericht"></a> |

*Alle Bilder zeigen erfundene Beispieldaten aus dem eingebauten Demo-Modus (siehe [Funktionen](#funktionen)). Helle oder dunkle Bilder richten sich nach deinem GitHub-Design. Ein Klick vergrößert das Bild. Neu erstellen: [`docs/screenshots/capture.js`](docs/screenshots/capture.js).*

### Ablauf

1. Die **Bambu-Lab-Integration** in Home Assistant liefert Druckstatus, Auftragsname, Gewicht pro AMS-Fach und das Vorschaubild.
2. Eine **Automation pro Drucker** (aus dem mitgelieferten Blueprint) schickt ein Event `printlog` beim Druckstart,
   beim Druckende und nach der Abkühlphase noch einmal mit dem endgültigen Zählerstand.
3. Der **printlog-Container** hört über die WebSocket-API von Home Assistant zu, speichert jeden Druck und rechnet die Kosten aus.

Home Assistant bleibt schlank und schickt nur Events. Logik und Auswertung passieren im Container.

### Voraussetzungen

| Was | Hinweise |
|---|---|
| Home Assistant | Aktuelle Version (der Blueprint braucht 2024.10 oder neuer). |
| [Bambu-Lab-Integration](https://github.com/greghesp/ha-bambulab) | Über HACS. Liefert `…_print_status`, `…_print_weight`, `…_task_name`, die AMS-Fach-Sensoren und `image.…_cover_image`. |
| Steckdose pro Drucker *(optional)* | Braucht einen **Energie**-Sensor (kWh, Gesamtzähler) und am besten einen **Leistungs**-Sensor (W). Shelly, Tasmota, Zigbee usw. Ohne Steckdose trägst du in printlog eine feste Leistung pro Drucker ein. |
| Strompreis | In printlog eintragen (*Einstellungen → Strom*) oder *(optional)* eine Entität mit €/kWh, z. B. ein Zahlenwert-Helfer `input_number.strompreis`. |
| Docker | Docker Compose oder Portainer auf einem Rechner, der Home Assistant erreicht. |

### Installation

#### 1. Home Assistant vorbereiten

1. Die **Bambu-Lab**-Integration über HACS installieren und die Drucker hinzufügen.
2. *(Optional)* Pro Drucker eine Steckdose mit Strommessung einbinden.
3. *(Optional, falls du den Preis nicht in printlog unter Einstellungen → Strom einträgst)* Strompreis-Helfer anlegen: *Einstellungen → Geräte & Dienste → Helfer → Helfer erstellen → Zahlenwert*,
   Name z. B. „Strompreis“ (Entität `input_number.strompreis`), Einheit €/kWh, Schrittweite 0,001, Preis eintragen.
4. Ein **langlebiges Zugriffstoken** erstellen: Benutzerprofil → *Sicherheit* → *Langlebige Zugriffstokens* → *Token erstellen*,
   Name `printlog`, Token kopieren.

#### 2. Container starten

**Docker Compose**

```bash
git clone https://github.com/relax81/printlog.git
cd printlog
cp .env.example .env      # HA_URL und HA_TOKEN eintragen
docker compose up -d --build
```

Dann `http://<docker-host>:8095` öffnen. `http://<docker-host>:8095/health` liefert `200`, sobald printlog mit Home Assistant verbunden ist.

**Portainer (Git-Stack)**

*Stacks → Add stack → Repository*: Adresse dieses Repos, Branch `main`, Compose-Pfad `docker-compose.yml`.
Unter *Environment variables* mindestens `HA_URL` und `HA_TOKEN` eintragen und deployen. Updates später mit
*Pull and redeploy* (oder GitOps-Polling einschalten).

#### 3. Blueprint installieren

Den Blueprint gibt es in zwei Sprachen mit gleicher Funktion:

- Deutsch: [`blueprints/automation/printlog/printlog_drucker.yaml`](blueprints/automation/printlog/printlog_drucker.yaml)
- Englisch: [`blueprints/automation/printlog/printlog_printer.yaml`](blueprints/automation/printlog/printlog_printer.yaml)

Unter *Einstellungen → Automationen & Szenen → Blueprints → Blueprint importieren* mit der GitHub-Adresse der Datei
importieren, oder die Datei nach `/config/blueprints/automation/printlog/` kopieren und die Automationen neu laden.

#### 4. Eine Automation pro Drucker anlegen

*Einstellungen → Automationen & Szenen → Blueprints → „printlog: Druck erfassen (Bambu Lab)“ → Automation erstellen*:

| Eingabe | Was auswählen |
|---|---|
| **Kurzname** | Kurz und eindeutig, Kleinbuchstaben, z. B. `x1c`. Darunter speichert printlog die Drucke, also später nicht ändern. |
| **Druckstatus** | `sensor.…_print_status` des Druckers. Die übrigen Entitäten findet die Automation über denselben Namensanfang. |
| **AMS-Einheiten** | Pro AMS der Sensor von Fach 1 (`sensor.…_tray_1`), in der Reihenfolge AMS 1, AMS 2 … Ohne AMS leer lassen. |
| **Externe Spule** | `sensor.…_external_spool` *(optional)* |
| **Energiezähler** | kWh-Sensor der Steckdose *(optional)* |
| **Leistung** | W-Sensor der Steckdose *(optional, erkennt das Ende der Abkühlphase)* |
| **Strompreis** | z. B. `input_number.strompreis` *(optional, sonst fragt printlog `PRICE_ENTITY` selbst ab)* |
| *Feinheiten* | Standby-Leistung (30 W), Abkühlphase höchstens (5 min), Nachlauf für den Zähler (70 s). Die Standardwerte passen zu Shelly. |

Für jeden Drucker wiederholen. Beim nächsten Druck erscheint er nach spätestens einer Minute in printlog, das Vorschaubild kurz danach.
Wichtig beim Umstieg von einer alten Sammel-Automation: für bestehende Drucker denselben Kurznamen nehmen und die alte
Automation erst danach ausschalten, sonst kommen Events doppelt.

#### 5. Einrichtung in printlog abschließen

Unter **Einstellungen**:

- **Drucker** – oben die Kosten je Drucker: Anschaffungspreis, **Abschreiben über** (dein Ziel in Druckstunden, bis der Kaufpreis wieder drin sein soll, keine Lebensdauer), Wartung pro 1000 Druckstunden (alles, was mit der Laufzeit verschleißt: Düse, Riemen, Fett, Filter, Druckplatte). Darunter **Abschreibung verfolgen**: pro Drucker, ob er unter *Drucker abbezahlt* erscheint, die **Druckstunden laut Drucker**, wie das Druckermenü sie jetzt zeigt (printlog rechnet die Stunden vor seinem Start selbst heraus), und optional, was Kunden vor printlog schon bezahlt haben. Der Schalter **Ist das Ziel erreicht, nur noch Wartung** (Standard aus) lässt die Abschreibung für Drucke ab dem Einschalten weg, ab der Stunde, in der das Ziel erreicht ist; ältere Drucke behalten Kosten und Preise. Ältere Werte (Wartung pro Jahr, Verschleiß pro Stunde) werden automatisch so umgerechnet, dass der Stundensatz gleich bleibt.
  Darunter die Entitäten aus Home Assistant: printlog füllt sie mit dem ersten Event jeder Automation selbst aus. ✓ zeigt den aktuellen Wert aus Home Assistant,
  ⚠ eine Entität, die es nicht gibt. Für Drucker ohne Steckdose **Feste Leistung (W)** eintragen. Drucker lassen sich auch von Hand anlegen.
- **Strom** – dein Preis pro kWh. Er wird beim Druckende im Druck gespeichert, eine Änderung gilt also nur für neue Drucke; optional rückwirkend ab einem Datum (z. B. nach einem Tarifwechsel) oder für Drucke, die noch keinen Preis haben. Leer = Preis kommt wie bisher aus Home Assistant. Der Verbrauch (kWh) kommt weiter von der Steckdose über Home Assistant.
- **Filament** – €/kg pro Filamenttyp, optional pro Sorte. Unter **Eigene Filamente** legst du deine Filamente mit Hersteller,
  Sorte und Typ an (z. B. Sunlu · PLA Silk · PLA), denn die Drucker melden meist nur „Generic“ oder „Bambu“. Ohne eigenen
  Preis gilt der Typpreis. Auswählen kannst du sie unter *Bearbeiten* eines Drucks.
- **Margen** – bis zu zwei benannte Margen (z. B. Privat / Gewerbe). Jede lässt sich mit dem Häkchen vor dem Namen abschalten: Ihre Verkaufspreis-Spalte verschwindet dann überall (Liste, Detailseite, Bon, PDF, CSV), Name und Prozent bleiben gespeichert. Kundenmargen bleiben unberührt. Hat ein Druck einen Kunden mit Marge, zeigen Liste und Detailseite nur diesen Preis; die allgemeinen Margen gibt es per Hover oder Antippen („+ 2 weitere Margen“).
- **Bon & PDF** – eigenes Logo für Bon-Bild und PDF. *QR-Code auf dem Bon*: nur intern (Standard), auf beiden oder aus (wie bisher Strichmuster als Zierde); *Adresse für QR-Codes*: die Adresse, die das Handy öffnet (leer = die Adresse, unter der printlog gerade aufgerufen wird).
- **Ansicht** – Sprache, Farbschema (automatisch / hell / dunkel), Start-Tab der Detailseite, Aufbewahrung im Papierkorb.
- **Automatik** – ob printlog neue Drucke selbst einem Auftrag zuordnet, und optional eine Nachricht an Home Assistant bei Hinweisen.
- **Daten & Backup** – ZIP-Sicherung und Einspielen, CSV-Export, Backup-Zeitplan (braucht `BACKUP_DIR`, siehe unten), Zurücksetzen.

#### 6. Optional

- **Reverse Proxy** (Nginx Proxy Manager, Traefik, Caddy …): einen Hostnamen auf `<docker-host>:8095` zeigen lassen, WebSocket-Unterstützung an.
- **Home-Assistant-Dashboard**: printlog mit einer *Webseite*-Karte (`type: iframe`) einbetten; läuft HA über HTTPS, auch printlog über HTTPS aufrufen.
- **Ordner-Links unter Windows**: Pro Druck lässt sich ein lokaler Ordner oder eine Datei hinterlegen. Unter *Einstellungen → Windows*
  gibt es eine Einrichtung per Doppelklick (`printlog-einrichten.cmd`), die den Link-Typ `printlog-open:` für den eigenen Benutzer einträgt.
  Ordner öffnen sich im Explorer. 3D-Dateien (3MF, STL, STEP, OBJ) öffnen sich im Standardprogramm, aber nur innerhalb des
  Projektordners, den man bei der Einrichtung am PC wählt; alles andere wird nur im Explorer markiert. Programme oder Skripte startet ein Link nie.
- **Android-Teilen-App** für Ideen: siehe [`android/README.md`](android/README.md).

### Konfiguration

Umgebungsvariablen (in `.env` oder im Portainer-Stack); alles andere stellst du in der Oberfläche ein.

| Variable | Standard | Zweck |
|---|---|---|
| `HA_URL` | `http://homeassistant.local:8123` | Adresse von Home Assistant, wie der Container sie erreicht. |
| `HA_TOKEN` | – (Pflicht) | Langlebiges Zugriffstoken. |
| `PRICE_ENTITY` | `input_number.strompreis` | Preis pro kWh, falls ein Event keinen Preis mitbringt. Unwichtig, sobald unter *Einstellungen → Strom* ein Preis steht. |
| `TZ` | `Europe/Berlin` | Zeitzone für Datum, Statistik und Backup. |
| `PRINTLOG_PORT` | `8095` | Port auf dem Docker-Host. |
| `BACKUP_DIR` | leer (aus) | Backup-Ziel im Container, z. B. `/backup` (dort in `docker-compose.yml` einen Ordner einhängen). |
| `BACKUP_HOUR` | `3` | Standard-Uhrzeit für den Backup-Zeitplan. |
| `IMPORT_MAX_MB` | `4096` | Größtes ZIP, das sich einspielen lässt. Ein Reverse Proxy braucht evtl. auch ein höheres Upload-Limit. |
| `SAFETY_KEEP` | `5` | So viele automatische Sicherungen vor Einspielen/Zurücksetzen bleiben. |
| `IMAGE_DELAY_S` | `60` | Sekunden bis zum Abruf des Vorschaubilds nach dem Start. |
| `ENERGY_ENTITY` | leer | Nur für Updates von sehr alten Ständen: Muster der Energie-Entität mit Platzhalter `{printer}`. |
| `LOG_LEVEL` | `INFO` | Log-Level. |

**Sprache:** *Einstellungen → Ansicht → Sprache* wechselt zwischen *Automatisch* (Sprache des Browsers, Englisch, wenn
weder Deutsch noch Englisch bevorzugt ist), *Deutsch* und *English*. Das gilt für Oberfläche, Bon-Bilder, PDF und
CSV-Export (deutsches CSV mit Semikolon und Dezimalkomma, englisches mit Komma und Dezimalpunkt). Installationen, die es
schon vor der Sprachwahl gab, bleiben deutsch, bis du es änderst.

**Daten** liegen im Docker-Volume `printlog-data`: `printlog.db` (SQLite) und `images/` (Vorschaubilder, Fotos, Logo).
Der Demo-Modus hat seine eigene Kopie in `demo/` (rund 30 MB, kann jederzeit gelöscht werden).
**Backup** mit gesetztem `BACKUP_DIR`: pro Lauf eine Datenbank-Kopie in `db/printlog-JJJJ-MM-TT.db` (die letzten 14 bleiben)
und ein Spiegel aller Bilder in `images/`. Täglich oder wöchentlich (Standard: sonntags 3 Uhr), Änderungen greifen ohne Neustart;
„Jetzt sichern“ steht in den Einstellungen.

**Komplettsicherung als ZIP** (*Einstellungen → Daten & Backup*): *ZIP herunterladen* packt `printlog.db` (Drucke, Kunden,
Zahlungen, Papierkorb und alle Einstellungen inkl. Drucker-Zuordnung und Preise), `images/` (Vorschaubilder, Fotos,
Bon-Logo), `manifest.json` und eine lesbare `einstellungen.json`. *Sicherung einspielen* nimmt so ein ZIP zurück. printlog
akzeptiert nur die genannten Dateien (keine Pfade außerhalb des Datenordners, keine Links, Größenlimits, gültige
printlog-Datenbank ohne Trigger), zeigt eine Vorschau (jetzt vs. nach dem Einspielen) und ersetzt erst nach deiner
Bestätigung. Vor jedem Einspielen oder Zurücksetzen sichert printlog den bisherigen Stand automatisch als ZIP in
`sicherungen/` im Daten-Volume; die letzten stehen im selben Tab zum Herunterladen oder Einspielen. Die Sprache bleibt.

**Demo-Modus** (*Einstellungen → Ansicht → Demo öffnen* oder direkt `/demo/`): dieselbe Oberfläche mit erfundenen
Beispieldaten, z. B. für Screenshots, ohne eigene Drucke zu zeigen, oder zum Ausprobieren ohne Drucker. Ein Hinweisbalken
und ein Schild „Demo“ am Logo zeigen, wo du bist; den Balken kannst du für Screenshots ausblenden (das Schild bleibt).
In der Demo darfst du alles ändern: Sie nutzt eine eigene Datenbank und eigene Bilder in `demo/`, bekommt keine Events
von Home Assistant, fragt dort nichts ab und schreibt nie ins Backup-Ziel. Die Beispieldaten reichen ein Jahr bis heute
zurück und werden nach 12 Stunden, nach einem Neustart, beim Sprachwechsel in der Demo oder mit *Neu erzeugen* im Balken
frisch angelegt. Alle Namen und Kontakte sind erfunden (Adressen mit `example.com`).

**Zurücksetzen** (*Einstellungen → Daten & Backup → Zurücksetzen …*): *Nur Drucke und Verlauf* (Drucke, Fotos, Zahlungen,
Übergaben, Papierkorb; Kunden und Einstellungen bleiben) oder *Alles* (wie eine frische Installation, nur die Sprache
bleibt) wählen und den angezeigten Code eintippen. Vorher entsteht automatisch eine Sicherung.

### Aktualisieren

Neue Version holen und neu bauen: `git pull && docker compose up -d --build` (Portainer: *Pull and redeploy*).
Die Datenbank wird beim Start automatisch angepasst. Hat sich der Blueprint geändert, ihn neu importieren (oder die Datei
erneut kopieren) und die Automationen neu laden; bestehende Automationen behalten ihre Eingaben. Seit dem Update mit den
Modellen schickt der Blueprint auch Plattennummer und Druckdatei; mit einem älteren Blueprint erkennt printlog Modelle nur
an Name und Bild. Seit dem Update mit der Leistungs-Statistik schickt er auch Druckplatte und Betttemperatur; für Drucke der
letzten 10 Tage holt printlog sie einmal aus dem Verlauf von Home Assistant.

**Welche Version läuft?** Die kleine Zeile unten auf jeder Seite zeigt den laufenden Stand, z. B.
`printlog v53 · 1a2b3c4 · Build 28.11.26 06:31`. Die Zahl ist der Pull Request des letzten Merges auf `main` und steigt
damit bei jedem Merge von selbst; von Hand gepflegt wird nichts. Der Build liest sie aus `.git`, wenn der Build-Kontext
eins hat (`docker compose` in einem Klon). Portainer baut ohne `.git`, deshalb schreibt eine GitHub Action
(`.github/workflows/version.yml`) nach jedem Merge auf `main` dieselben Angaben in `app/release.json` und committet sie
(`Version v53 [skip ci]`). Im Fork der Action das Pushen erlauben: *Settings → Actions → General → Workflow permissions →
Read and write*. Fragt Portainer genau zwischen Merge und diesem Commit ab, steht dort für einen Abfrage-Zyklus noch die
vorige Nummer. Die Build-Zeit steht immer dabei. Auch abrufbar unter `GET /api/version`.

### Ablauf pro Druck im Detail

| Event-Phase | Wann | Was passiert |
|---|---|---|
| `start` | Status wechselt auf `running` (auch nach Pause, nicht aus Offline) | Zeile anlegen, Zählerstand merken, Vorschaubild holen |
| `stop`  | Status wechselt von `running`/`pause`/`prepare` auf `finish`/`failed` | Status fertig/abgebrochen, Zählerstand und Fortschritt merken |
| `final` | Leistung unter Standby (Abkühlen vorbei, max. 5 min) + 70 s | kWh = Ende − Start, Kosten = kWh × Strompreis |

Sonderfälle:

- Container aus (Redeploy, Neustart) oder Verbindung zu HA weg: Nach jedem Verbinden liest printlog den Verlauf der
  Druckstatus- und Zähler-Sensoren (seit der letzten Verbindung, max. 7 Tage) und holt verpasste `start`/`stop` nach denselben
  Regeln wie die Automation nach. Bereits erfasste Events werden nicht doppelt angelegt, Drucke aus dem Papierkorb nicht neu.
- Kein `final` innerhalb von 20 min: Abschluss mit dem Zählerstand vom `stop`.
- Pausen (Magnete einsetzen, Platte prüfen, kurzer Fehler beim Vorbereiten, egal wie lange): Beim Weiterdrucken schickt der
  Blueprint wieder `start`. printlog erkennt an der Startzeit des Druckers (`printer_start_time`), dass es derselbe Druck
  ist, und legt keine neue Zeile an. Fehlte der erste Start, wird er so nachgeholt.
- Neuer Start ohne Ende davor (andere Startzeit): die alte Zeile wird „unvollständig“.
- Ende ohne Start: printlog legt die Zeile beim Ende an und holt den Zählerstand zur Startzeit des Druckers aus dem
  HA-Verlauf („Startwert aus HA-Verlauf ergänzt“). Nur wenn auch das nicht geht, bleibt sie „unvollständig“ ohne kWh.
  Solche Zeilen der letzten 7 Tage repariert printlog beim nächsten Verbinden mit HA automatisch.
- Steckdose offline oder Zähler zurückgesetzt: keine kWh, Hinweis in der Zeile; mit fester Leistung wird geschätzt.
- Fehldrucke bekommen eine eigene Zeile „abgebrochen“, Filament nur anteilig bis zum Abbruch.

### Oberfläche im Detail

- **Drucke**: große Live-Suche (Teilwörter, mehrere Wörter, Umlaute egal), darunter die Filter als Chips; Ansichten Tabelle,
  Galerie, Offen (mit Zähler) und Vorrat. Die Icons rechts gruppieren „Nach Tagen“ und starten „Auswählen“ (Mehrfachauswahl, Löschen mit „Rückgängig“).
  Ein Farbbalken zeigt die Kostenanteile, Antippen öffnet die Aufschlüsselung.
- **Druckdetails**: Tabs Übersicht, Abrechnung (nur mit Kunde, nicht bei „Keine Abrechnung“), Bearbeiten und Fotos. Der Start-Tab ist einstellbar.
- **Endpreis, Zahlung, Übergabe** (nur mit Kunde, nicht bei Fehldrucken ohne Berechnung): optionaler Endpreis, sonst Kosten + Kundenmarge.
  Zahlungen und Übergaben sind einzelne Einträge, damit Teilzahlungen und Teilabholungen gehen. Badges in der Liste öffnen ein
  Menü (z. B. „Alles bezahlt“).
- **Arbeit & Zubehör**: Kasten in der Übersicht unter dem Preis. Ohne Einträge nur eine schmale Zeile mit „＋ Arbeit & Zubehör“
  und ggf. dem Vorschlag „Übernehmen“. Die Kacheln oben zeigen Zubehör und Arbeit, der Kostenbalken hat eigene Farben dafür.
  Arbeit zählt nicht zu den Druckkosten (Statistik), sondern kommt als Arbeitslohn zum Preis; Zubehör zählt zu den Kosten.
  Bei Projekten und aufgeteilten Drucken wird beides wie die Druckkosten mitgerechnet bzw. anteilig verteilt. Die CSV hat
  Spalten für Zubehör, Arbeit, Design und montierte Stück.
- **Fehldruck**: Kasten oben in der Übersicht mit Ursache als Kacheln, Umschalter Nichts / Anteilig / Voll (anteilig in %
  oder €), Notiz (direkt im Kasten bearbeitbar, bei „Sonstiges“ ohne Notiz gleich offen), Fotos und Nachdruck. „Kundenwunsch geändert“ zählt nicht gegen die Erfolgsquote. In der Liste filtert
  „Status“ nach Fehldrucken und nach Ursache.
- **Abrechnungszeile (intern „Projekt“, in der Oberfläche „Auftrag“)**: in der Mehrfachauswahl „📦 Auftrag bilden“ (neuer
  Auftrag oder zu einem bestehenden hinzufügen; ausgewählte werden zusammengelegt). Ein Projekt hat genau einen Kunden, der für alle seine Drucke gilt. Kosten sind die Summe
  der Drucke; der Preisvorschlag lässt unberechnete Fehldrucke weg, anteilig berechnete zählen anteilig. Zahlungen der Drucke
  wandern beim Zusammenfassen ins Projekt, beim Auflösen an den ersten Druck. Ein Nachdruck zu einem Fehldruck im Projekt
  kommt automatisch mit hinein. Die Druckseite zeigt den Anteil am Projekt, Kunde und Abrechnung ändert man am Projekt.
  Statistik, Kalender und Kundenzählung zählen nur die Drucke, nie das Projekt; die CSV hat eine Spalte „Gehört zu Auftrag“.
  „＋ Druck hinzufügen“ auf der Projektseite ist eine Suchliste (bis 300 Drucke, Suche findet auch „Fehldruck“ und die
  Ursache), Fehldrucke mit roter Pille. Auch die Nachdruck-Auswahl im Fehldruck-Kasten markiert spätere Fehldrucke mit „⚠“.
- **Aufteilen & Vorrat**: „✂ Aufteilen“ im Kopf eines Drucks mit mehr als einem Stück (bei Projekten immer). Im Fenster pro Kunde
  die Stückzahl (−/+), „＋ Kunde hinzufügen“ nutzt die Schnellauswahl, der Vorrat rechnet sich live aus. Jeder Anteil ist ein
  eigener Eintrag mit anteiligen Kosten, eigener PL-Nummer, Preis, Zahlungen, Übergaben und Bon; „Abrechnung →“ öffnet ihn.
  Beim ersten Aufteilen bekommt der Anteil des bisherigen Kunden dessen Zahlungen, Übergaben und Endpreis (anteilig).
  „Aufteilung aufheben“ macht alles rückgängig. Ausbuchungen ohne Kunde lassen sich mit × zurück in den Vorrat legen.
  Bei Projekten zählt ein Satz alle Drucke einmal (Stück des Drucks ÷ Sätze); wird ein Einzelteil abgegeben, zeigt der Vorrat
  die ganzen Sätze und die losen Teile. Statistik und Kalender zählen weiter den Druck; die CSV hat eine Spalte „Aufteilung“.
  „📦 ＋ Projekt hinzufügen“ teilt Stück einem Projekt zu: Der Anteil erscheint in „Drucke im Projekt“ mit anteiligen Kosten,
  Strom und Filament; Preis, Zahlung und Übergabe laufen über das Projekt. Löst man ihn dort mit × heraus, gehen die Stück
  zurück in den Vorrat; ein neu angelegtes Projekt, das dabei leer wird, verschwindet wieder.
- **Verschenkt**: zählt weiter in Kosten und Statistik, braucht aber keine Zahlung; unter „Kunden“ mit Anzahl und Wert pro Zeitraum.
- **Keine Abrechnung** (Häkchen beim Kunden): gilt für alle Drucke dieses Kunden, nicht pro Druck. Anders als „Verschenkt“
  taucht nichts unter „Verschenkt“ auf; der Kunde steht unter „Kunden“ mit dem Schild „Keine Abrechnung“ statt offener Beträge.
- **Teilen** („📤 Teilen“): Bild für Kunden, Bild intern, PDF, Etikett. Am Handy über das Teilen-Menü des Systems, am PC als Download.
  Das Häkchen „Bezahlt/Übergeben mit drauf“ lässt den Zahlungsstand weg. Im Diskret-Modus nur das Kundenbild.
- **PL-Nummer** wie `PL-7K3Q` auf Liste, Detailseite, Bon, PDF und im Dateinamen; Enter auf einer ID in der Suche öffnet den Druck.
- **Diskret-Modus** (Auge oben rechts): verwischt Kosten, Margen und Statistik; Endpreis bzw. Kundenpreis und Zahlungsstatus bleiben sichtbar.
- **Eigene Fotos** werden gedreht (EXIF) und auf höchstens 2560 px verkleinert.
- **Layout**: Seiten höchstens 1440 px breit, Formulare (Einstellungen, Bearbeiten, Papierkorb) 960 px. Eingabefelder sind
  überall gleich hoch, am PC 38 px, auf Handy und Tablet 44 px mit 16 px Schrift (iOS zoomt dann nicht ins Feld).
  Am Handy wandert die Navigation in eine eigene Zeile mit Drucke, Aufträge, Kunden und Lager; Statistik und Modelle liegen dort
  unter **Mehr**, die Einstellungen hinter dem ⚙. Der Kalender zeigt am Handy nur die Anzahl der Drucke pro Tag.

### Fehlersuche

- **`/health` liefert 503** – keine Verbindung. `HA_URL` (vom Container erreichbar?) und `HA_TOKEN` prüfen, `docker logs printlog` ansehen.
- **Drucke erscheinen nicht** – Ablaufverfolgung der Automation in Home Assistant prüfen und ob der Kurzname gesetzt ist.
- **Keine kWh / „Zählerstand fehlte“** – Steckdose war offline oder der Energie-Sensor stimmt nicht; *Einstellungen → Drucker* prüfen, als Ersatz eine feste Leistung eintragen.
- **Drucke doppelt** – zwei Automationen melden denselben Drucker. Pro Drucker nur eine behalten.
- **Kein Vorschaubild** – die Integration lädt es erst kurz nach dem Start; printlog holt es am Druckende noch einmal.

### API

Wie im [englischen Teil](#api). Die Export-Adressen heißen unabhängig von der Sprache `export/<id>/bon-kunde.png`,
`bon-intern.png` und `etikett.png`, der Bericht `export/job/<id>.pdf` (das frühere `kosten.pdf` leitet dorthin um).

printlog hat selbst keine Anmeldung. Nur im Heimnetz betreiben oder hinter einen Reverse Proxy mit Zugangsschutz stellen.
