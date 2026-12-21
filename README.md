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
- **Your own details** – photos from the phone camera (or pasted with Ctrl+V on a computer), notes, MakerWorld / Printables links (also as a pill at the top of the print page), a local folder link, a short
  PL number per print (`PL-7K3Q`). Your own photo becomes the main image instead of the slicer view (for a set of several
  models it stays with the order, the parts keep their slicer view). Wrong filament or 0 g reported? Correct it under *Edit*.
- **Models** – prints of the same design are grouped automatically (name, cover image, print file, plate, weight);
  unsure matches are asked, not guessed. Rename (✏️), merge, favourite, hide; design time per model. Click a model's
  name for its own page with photos, plates, all prints, orders and links.
- **Failed prints** – cause, what the customer pays (nothing / a share / full), reprint link, and partial failures when
  only one part of a plate went wrong.
- **To do** (🔔) – one page with a *Just printed* card per new print (model, order, customer, quantity, labour and
  location pre-filled, one tap to apply) and the open questions (reprint? – with the original
  failed print shown as a tile –, which order? cause missing?).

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
- **Printer timeline** (*Calendar → Printers*) – which printer runs when, when it is done, open plates queued behind it,
  idle printers and plates that would miss the due date.
- **Ideas** – a wish list of models with picture, raw cost, cost and price, linked customers and one tap to make an order.
  Add ideas with the bookmark button or the [Android share app](android/README.md).
- **Filament** (own menu item) – *Needed*: rough estimate of the filament needed per colour for the next days (open
  orders as planned on the printer timeline, ideas separately), including how many spools you need when several printers
  print the same colour at once. Similar shades (e.g. two whites) share a row and open up per shade. *Stock*: with
  [Filametrics](https://myfilametrics.com) connected (optional, read-only) everything you have per material and colour with
  usage and range, plus a **Reorder** box for colours that are short for the planned orders, lack enough rolls for
  printing on several printers at once, or run out within your lead time. An open order warns when the stock does not
  cover its plates.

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
| `ENERGY_ENTITY` | empty | Only for upgrades from very old versions. |
| `LOG_LEVEL` | `INFO` | Python log level. |

- **Data** lives in the Docker volume `printlog-data`: `printlog.db` (SQLite), `images/` (covers, photos, logo), kept
  slicer files in `slicer/` and the demo's own copy in `demo/` (safe to delete).
- **Backups**: *Settings → Data & backup* downloads everything as one ZIP and restores it (with a preview, and an automatic
  safety copy in `sicherungen/` first). With `BACKUP_DIR` set, a scheduled backup keeps the last 14 database copies and a
  mirror of the images. *Reset* (only prints, or everything) asks for a code and makes a backup first.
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
- **Eigene Angaben** – Fotos von der Handykamera (am PC auch per Strg+V eingefügt), Notizen, MakerWorld-/Printables-Links (auch als Pille oben auf der Druckseite), ein lokaler Ordner-Link und eine
  kurze PL-Nummer pro Druck (`PL-7K3Q`). Ein eigenes Foto wird zum Hauptbild statt der Slicer-Ansicht (bei einem Set aus
  mehreren Modellen am Auftrag, die Teile behalten ihre Slicer-Ansicht). Falsches Filament oder 0 g gemeldet? Unter *Bearbeiten* korrigieren.
- **Modelle** – Drucke desselben Designs werden automatisch zusammengefasst (Name, Vorschaubild, Druckdatei, Platte,
  Gewicht); bei Unsicherheit fragt printlog nach, statt zu raten. Umbenennen (✏️), zusammenlegen, Favoriten, ausblenden;
  Designzeit pro Modell. Klick auf den Namen öffnet die Modellseite mit Fotos, Platten, allen Drucken, Aufträgen und Links.
- **Fehldrucke** – Ursache, was der Kunde zahlt (nichts / anteilig / voll), Nachdruck verknüpfen, und Teil-Fehldrucke,
  wenn nur ein Teil auf der Platte misslungen ist.
- **Zu erledigen** (🔔) – eine Seite mit einer Karte *Neu gedruckt* pro neuem Druck (Modell, Auftrag, Kunde, Stückzahl,
  Arbeit und Lagerort vorausgefüllt, ein Tipp übernimmt alles) und den offenen Fragen (Nachdruck? – mit dem
  ursprünglichen Fehldruck als Kachel –, Welcher Auftrag? Ursache fehlt?).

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
- **Drucker-Zeitstrahl** (*Kalender → Drucker*) – welcher Drucker wann läuft, wann er fertig ist, offene Platten in der
  Warteschlange dahinter, freie Drucker und Platten, die den Termin reißen würden.
- **Ideen** – eine Merkliste von Modellen mit Bild, Rohkosten, Kosten und Preis, verknüpften Kunden und einem Tipp zum
  Auftrag. Ideen kommen per Lesezeichen-Knopf oder [Android-Teilen-App](android/README.md) dazu.
- **Filament** (eigener Menüpunkt) – *Bedarf*: grobe Schätzung, wie viel Filament pro Farbe in den nächsten Tagen gebraucht
  wird (offene Aufträge so eingeplant wie im Drucker-Zeitstrahl, Ideen getrennt), inklusive wie viele Spulen nötig sind,
  wenn mehrere Drucker gleichzeitig dieselbe Farbe drucken. Ähnliche Töne (z. B. zwei Weiß) teilen sich eine Zeile und
  lassen sich pro Ton aufklappen. *Bestand*: mit angebundenem [Filametrics](https://myfilametrics.com) (optional, nur
  lesend) alles, was du hast, pro Material und Farbe mit Verbrauch und Reichweite, dazu ein Kasten **Nachbestellen** für
  Farben, die für die geplanten Aufträge fehlen, für gleichzeitiges Drucken auf mehreren Druckern zu wenige Rollen haben
  oder innerhalb deiner Vorwarnzeit leer sind. Ein offener Auftrag warnt, wenn der Bestand für seine Platten nicht reicht.

**Kosten, Kunden und Geld**

- **Echte Kosten pro Druck** – Strom (Steckdose oder feste Leistung), Filament pro Fach (€/kg nach Typ oder Sorte),
  Drucker-Abschreibung + Wartung pro 1000 Druckstunden. Die *Rohkosten* (Filament + Strom) stehen klein darunter.
- **Arbeit & Zubehör** – Vorbereitung, Nachbearbeitung und Designzeit mit eigenen Stundensätzen; Zubehör
  (Schlüsselringe, Magnete …) aus einem Inventar, reserviert und bei der Übergabe ausgebucht.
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
- **QR-Etiketten** – pro Lagerort ein Etikett drucken; der Scan öffnet *Was nimmst du raus?*, um Vorrat abzugeben, eine
  Abholung zu verbuchen (bezahlt, offen oder Geschenk) oder Zubehör zu entnehmen.

**Auswertung**

- **Statistik** in vier Tabs (*Übersicht, Drucker, Fehldrucke, Geld*) für jeden Zeitraum, wahlweise mit Vorjahr:
  Druckstunden, Filament, Erfolgsquote, *wohin das Geld geht* von den Rohkosten bis zum Gewinn, *Drucker abbezahlt*,
  Ø Leistung pro Drucker, Material und Druckplatte, Gewinn pro Druckstunde und eine Kundenrangliste.
- **Kalender** mit Drucken, Stunden und Kosten pro Tag.

**Sonst noch**

- **Daten & Backup** – Komplettsicherung als ZIP mit Einspielen, CSV-Export, geplante Backups in einen Ordner,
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
  Mindestbestand für die Nachbestell-Warnung. printlog liest nur deine Rollen und merkt sie sich in seiner Datenbank,
  Seiten warten also nie auf die API. Standardmäßig fragt es nur bei Bedarf nach, was sich geändert hat: beim Öffnen
  der Filament-Seite (höchstens alle 5 Minuten, im Hintergrund, mit Statuspunkt), ein paar Minuten nach Druckende und
  einmal am Tag; die Rollen holt es nur nach einer Änderung neu. Alternativ regelmäßig (15 min Pro, stündlich Free)
  oder nur von Hand. Der
  Schlüssel liegt in einer eigenen Datei im Datenordner, nie in der Datenbank oder einem Backup. Alternativ
  `FILAMETRICS_API_KEY` im Stack setzen.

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
| `ENERGY_ENTITY` | leer | Nur für Updates von sehr alten Ständen. |
| `LOG_LEVEL` | `INFO` | Log-Level. |

- **Daten** liegen im Docker-Volume `printlog-data`: `printlog.db` (SQLite), `images/` (Vorschaubilder, Fotos, Logo),
  behaltene Slicer-Dateien in `slicer/` und die eigene Kopie der Demo in `demo/` (kann jederzeit weg).
- **Backups**: *Einstellungen → Daten & Backup* lädt alles als ein ZIP herunter und spielt es wieder ein (mit Vorschau und
  vorher einer automatischen Sicherung in `sicherungen/`). Mit `BACKUP_DIR` hält ein geplantes Backup die letzten 14
  Datenbank-Kopien und einen Spiegel der Bilder. *Zurücksetzen* (nur Drucke oder alles) fragt einen Code ab und sichert vorher.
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
