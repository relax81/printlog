# Privacy / Datenschutz

## English

printlog is self-hosted software. You run it on your own server; the developer does not run a service, has no
access to your instance and receives no data from it (no telemetry, no analytics, no accounts).

**Optional Google Drive backup.** If you switch it on under *Settings → Data & backup*, printlog connects to your
own Google account with credentials (OAuth client) that you created yourself in your own Google Cloud project.

- It requests only the scope `https://www.googleapis.com/auth/drive.file`. With it printlog can only see and
  change files that printlog itself created in your Drive (the folder `printlog-backup` and the backup files in it).
  It cannot read any other file in your Drive.
- printlog uploads the backup ZIP (database, photos, settings) directly from your server to Google Drive, on the
  schedule you set. Optionally the file is encrypted with your password before upload. Nothing goes through
  the developer or any third-party server.
- After each upload printlog deletes the oldest backups in that folder so that only the number you chose remains.
- The client secret, the refresh token and the encryption password are stored in a file in your data folder
  (`gdrive.json`), not in the database and not in any backup. "Disconnect" in the settings deletes the token and
  revokes it at Google. You can also revoke access at https://myaccount.google.com/permissions.

Google's handling of the data you store in your Drive is governed by Google's own terms and privacy policy.
Questions: open an issue at https://github.com/relax81/printlog/issues.

## Deutsch

printlog ist selbst gehostete Software. Du betreibst sie auf deinem eigenen Server. Der Entwickler betreibt keinen
Dienst, hat keinen Zugriff auf deine Installation und erhält keine Daten (keine Telemetrie, keine Statistik, keine Konten).

**Optionales Backup nach Google Drive.** Wenn du es unter *Einstellungen → Daten & Backup* einschaltest, verbindet
sich printlog mit deinem eigenen Google-Konto, mit Zugangsdaten (OAuth-Client), die du selbst in deinem eigenen
Google-Cloud-Projekt angelegt hast.

- Angefragt wird nur der Bereich `https://www.googleapis.com/auth/drive.file`. Damit sieht und ändert printlog nur
  Dateien, die es selbst in deinem Drive angelegt hat (den Ordner `printlog-backup` und die Sicherungen darin).
  Andere Dateien in deinem Drive kann es nicht lesen.
- printlog lädt die Sicherungs-ZIP (Datenbank, Fotos, Einstellungen) nach deinem Zeitplan direkt von deinem Server zu
  Google Drive hoch. Wahlweise wird die Datei vorher mit deinem Passwort verschlüsselt. Es läuft nichts über den
  Entwickler oder einen anderen fremden Server.
- Nach jedem Hochladen löscht printlog die ältesten Sicherungen in diesem Ordner, sodass nur die gewählte Anzahl bleibt.
- Client-Schlüssel, Refresh-Token und Verschlüsselungspasswort liegen in einer Datei im Datenordner (`gdrive.json`),
  nicht in der Datenbank und in keiner Sicherung. „Trennen“ in den Einstellungen löscht den Token und widerruft ihn bei
  Google. Du kannst den Zugriff auch unter https://myaccount.google.com/permissions entziehen.

Für die Daten, die du in deinem Drive ablegst, gelten die Bedingungen und die Datenschutzerklärung von Google.
Fragen: Issue auf https://github.com/relax81/printlog/issues.
