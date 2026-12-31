# printlog label button for PartsBox (optional)

Optional browser extension (Chrome / Edge, Manifest V3). printlog works without it.

It adds four buttons, **B1 40 × 30**, **B1 30 × 20**, **57 × 32** and **QR 24 × 24**, to the *ID Anything* window of a part or storage location in
PartsBox. A click opens `<printlog>/partsbox/label` with name, description, package, storage location and the QR code
of the ID Anything link. You can still edit the fields, pick the number of copies and print on a Niimbot B1 from there
(same Bluetooth printing as the other labels in printlog).

## Install
1. `chrome://extensions` → enable *Developer mode* → *Load unpacked* → select this folder.
2. Open the extension's options: enter the address of your printlog (https, or localhost) and, optionally, a PartsBox API
   key. The key is stored only in this browser and is sent only to `api.partsbox.com`.

Without an API key the label page opens with the ID only; fill in the text fields by hand.

## Notes
- **QR 24 × 24** prints only the QR code, with a short editable text below it or without text (choose on the label page). Meant for 25 × 25 mm labels and 24 mm tape alike. If your tape printer prints less than 24 mm across (some print only about 18 mm on 24 mm tape), use *custom size* with that height. The page shows how large one QR dot is printed (about 0.5 mm or more is safe, below about 0.3 mm thermal printers struggle).
- **57 × 32** (for example a USB label printer set up as a normal printer) uses the browser print dialog at the exact size, no margins. Set the same paper size in the printer driver. More sizes: add them to `SIZES` in `app/partslabel.py` and to `SIZES` in `content.js`.
- The 30 × 20 mm size and the 40 × 30 mm size must match the roll loaded in the printer.
- Not affiliated with PartsBox. Please respect PartsBox's terms of use for API access.

---

# Deutsch
Optionale Browser-Erweiterung (Chrome / Edge). printlog läuft auch ohne sie. Sie setzt im Fenster *ID Anything* von PartsBox
vier Knöpfe, **B1 40 × 30**, **B1 30 × 20**, **57 × 32** und **QR 24 × 24** (nur QR-Code, auf Wunsch mit kurzem Text) (Druckdialog des Browsers, z. B. für einen USB-Etikettendrucker). Ein Klick öffnet in printlog (`/partsbox/label`) das Etikett mit Name,
Beschreibung, Bauform, Lagerort und QR-Code; dort lassen sich die Felder ändern und die Etiketten auf dem Niimbot B1 drucken.
Installation: `chrome://extensions` → Entwicklermodus → *Entpackte Erweiterung laden* → diesen Ordner wählen, dann in den
Optionen die printlog-Adresse (und optional den PartsBox-API-Schlüssel) eintragen.
