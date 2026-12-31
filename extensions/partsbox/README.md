# printlog label button for PartsBox (optional)

Optional browser extension (Chrome / Edge, Manifest V3). printlog works without it.

It adds three buttons, **B1 40 × 30**, **B1 30 × 20** and **57 × 32**, to the *ID Anything* window of a part or storage location in
PartsBox. A click opens `<printlog>/partsbox/label` with name, description, package, storage location and the QR code
of the ID Anything link. You can still edit the fields, pick the number of copies and print on a Niimbot B1 from there
(same Bluetooth printing as the other labels in printlog).

## Install
1. `chrome://extensions` → enable *Developer mode* → *Load unpacked* → select this folder.
2. Open the extension's options: enter the address of your printlog (https, or localhost) and, optionally, a PartsBox API
   key. The key is stored only in this browser and is sent only to `api.partsbox.com`.

Without an API key the label page opens with the ID only; fill in the text fields by hand.

## Notes
- **57 × 32** (for example a USB label printer set up as a normal printer) uses the browser print dialog at the exact size, no margins. Set the same paper size in the printer driver. More sizes: add them to `SIZES` in `app/partslabel.py` and to `SIZES` in `content.js`.
- The 30 × 20 mm size and the 40 × 30 mm size must match the roll loaded in the printer.
- Not affiliated with PartsBox. Please respect PartsBox's terms of use for API access.

---

# Deutsch
Optionale Browser-Erweiterung (Chrome / Edge). printlog läuft auch ohne sie. Sie setzt im Fenster *ID Anything* von PartsBox
drei Knöpfe, **B1 40 × 30**, **B1 30 × 20** und **57 × 32** (Druckdialog des Browsers, z. B. für einen USB-Etikettendrucker). Ein Klick öffnet in printlog (`/partsbox/label`) das Etikett mit Name,
Beschreibung, Bauform, Lagerort und QR-Code; dort lassen sich die Felder ändern und die Etiketten auf dem Niimbot B1 drucken.
Installation: `chrome://extensions` → Entwicklermodus → *Entpackte Erweiterung laden* → diesen Ordner wählen, dann in den
Optionen die printlog-Adresse (und optional den PartsBox-API-Schlüssel) eintragen.
