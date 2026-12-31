# printlog label button for PartsBox (optional)

Optional browser extension (Chrome / Edge, Manifest V3). printlog works without it.

It adds two buttons, **B1 40 × 30** and **B1 30 × 20**, to the *ID Anything* window of a part or storage location in
PartsBox. A click opens `<printlog>/partsbox/label` with name, description, package, storage location and the QR code
of the ID Anything link. You can still edit the fields, pick the number of copies and print on a Niimbot B1 from there
(same Bluetooth printing as the other labels in printlog).

## Install
1. `chrome://extensions` → enable *Developer mode* → *Load unpacked* → select this folder.
2. Open the extension's options: enter the address of your printlog (https, or localhost) and, optionally, a PartsBox API
   key. The key is stored only in this browser and is sent only to `api.partsbox.com`.

Without an API key the label page opens with the ID only; fill in the text fields by hand.

## Notes
- The 30 × 20 mm size and the 40 × 30 mm size must match the roll loaded in the printer.
- Not affiliated with PartsBox. Please respect PartsBox's terms of use for API access.

---

# Deutsch
Optionale Browser-Erweiterung (Chrome / Edge). printlog läuft auch ohne sie. Sie setzt im Fenster *ID Anything* von PartsBox
zwei Knöpfe, **B1 40 × 30** und **B1 30 × 20**. Ein Klick öffnet in printlog (`/partsbox/label`) das Etikett mit Name,
Beschreibung, Bauform, Lagerort und QR-Code; dort lassen sich die Felder ändern und die Etiketten auf dem Niimbot B1 drucken.
Installation: `chrome://extensions` → Entwicklermodus → *Entpackte Erweiterung laden* → diesen Ordner wählen, dann in den
Optionen die printlog-Adresse (und optional den PartsBox-API-Schlüssel) eintragen.
