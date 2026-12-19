# printlog share app (Android)

[English](#english) · [Deutsch](#deutsch)

## English

A tiny Android app that puts **printlog idea** into the Android share menu. Share a model page (MakerWorld app or
any browser) and it lands in printlog's ideas with title, picture and – for MakerWorld – print time and grams.

Why an app: MakerWorld blocks requests from servers, so printlog alone often only gets the title. The app opens the
page invisibly in Android's own browser engine (WebView), reads it there and sends the result to printlog. It does not
pretend to be anything else; it is a normal browser view with the normal user agent.

**Install**

1. Download `printlog-share.apk` from the release
   [android-app](https://github.com/relax81/printlog/releases/download/android-app/printlog-share.apk) (built by GitHub Actions from this folder).
2. Open it on the phone and allow installing from that source (sideload).
3. Open *printlog share* from the app drawer (the web app is called just *printlog*), enter your printlog address (as you open it in the browser, `http://` or
   `https://`, home network is fine) and tap *Save and test*.

**Use:** on a model page tap *Share → printlog idea*. After a few seconds printlog opens with the idea. If the page
can't be read in 25 seconds (or you tap *Send link only*), just the link is sent and printlog tries on its own.

**Designed not to need updates.** The app only knows three addresses of printlog (`/api/share/v1`, see the API section
of the main README): it downloads the page-reading script from printlog at every share, sends what the script returns,
and opens whatever page printlog answers with. Changes to MakerWorld, to the ideas page or to the workflow are made in
printlog only; the bookmark button uses the same script.

**Troubleshooting:** open `<printlog address>/api/share/v1/last` in a browser right after sharing; it shows what
arrived (picture size, error from the page, whether a picture was saved).

**Build yourself:** `gradle -p android assembleRelease` (Gradle 8.11, JDK 17, Android SDK 35). Signing in CI uses the
optional secrets `ANDROID_KEYSTORE_BASE64` and `ANDROID_KEYSTORE_PASSWORD` (alias `printlog`); without them every build
is signed with a new debug key, so uninstall the old app before installing a new build.

## Deutsch

Eine Mini-App, die **printlog Idee** ins Android-Teilen-Menü bringt. Eine Modellseite (MakerWorld-App oder beliebiger
Browser) teilen – sie landet in den printlog-Ideen mit Titel, Bild und bei MakerWorld mit Druckzeit und Gramm.

Warum eine App: MakerWorld sperrt Abrufe von Servern, printlog allein bekommt dann oft nur den Titel. Die App öffnet die
Seite unsichtbar in Androids eigener Browser-Engine (WebView), liest sie dort aus und schickt das Ergebnis an printlog.
Sie tarnt sich nicht; es ist eine normale Browser-Ansicht mit normaler Kennung.

**Installieren**

1. `printlog-share.apk` aus dem Release
   [android-app](https://github.com/relax81/printlog/releases/download/android-app/printlog-share.apk) laden (baut GitHub Actions aus diesem Ordner).
2. Auf dem Handy öffnen und Installieren aus dieser Quelle erlauben (Sideload).
3. *printlog Teilen* aus der App-Übersicht öffnen (die Web-App heißt nur *printlog*), die printlog-Adresse eintragen (wie im Browser, `http://` oder `https://`,
   Heimnetz reicht) und *Speichern und testen* tippen.

**Benutzen:** Auf einer Modellseite *Teilen → printlog Idee*. Nach ein paar Sekunden öffnet sich printlog mit der Idee.
Lässt sich die Seite in 25 Sekunden nicht lesen (oder *Nur Link senden*), geht nur der Link raus und printlog versucht es
selbst.

**Gebaut, um keine Updates zu brauchen.** Die App kennt nur drei Adressen von printlog (`/api/share/v1`, siehe API im
Haupt-README): Sie lädt bei jedem Teilen das Ausleseskript von printlog, schickt dessen Ergebnis zurück und öffnet die
Seite, die printlog nennt. Änderungen an MakerWorld, an der Ideen-Seite oder am Ablauf passieren nur in printlog; der
Lesezeichen-Knopf nutzt dasselbe Skript.

**Fehlersuche:** Direkt nach dem Teilen `<printlog-Adresse>/api/share/v1/last` im Browser öffnen; dort steht, was
ankam (Bildgröße, Fehler aus der Seite, ob ein Bild gespeichert wurde).

**Selbst bauen:** `gradle -p android assembleRelease` (Gradle 8.11, JDK 17, Android SDK 35). Signiert wird in der Action
mit den optionalen Secrets `ANDROID_KEYSTORE_BASE64` und `ANDROID_KEYSTORE_PASSWORD` (Alias `printlog`); ohne sie bekommt
jeder Build einen neuen Debug-Schlüssel, dann vor dem Installieren eines neuen Builds die alte App deinstallieren.
