# Reat's Video Studio

[English](README.md)

Eine lokale Web-App für KI-Videos und Bilder unter Windows (Linux ist neu, siehe [Linux](#linux)), gebaut auf ComfyUI und LTX 2.3.
Alles läuft auf deinem eigenen Rechner: kein Konto, keine Cloud, kein Upload.

**Status: Beta (0.8.5).** Es kann noch etwas kaputtgehen. Bitte melde, worauf du stößt
(siehe [Fehler melden](#fehler-melden)).

## Was es kann

- **Video Studio:** Text zu Video, Bild zu Video, erstes und letztes Bild, Clip fortsetzen,
  Audio zu Video, Posensteuerung (OpenPose für Videos und Bilder) und Hochskalieren.
- **Bild-Studio:** Bilder und Bildbearbeitung mit FLUX.2 Klein, Face Swap mit Gesichtsrestaurierung,
  Hochskalieren.
- **Medienbibliothek:** jedes Video, Bild und jeder Ton mit Herkunft (Prompt, Einstellungen, Quellclips).
- **Editor:** Clips auf einer Zeitleiste mit Beat-Raster schneiden, Kacheln mit mehreren Clips, Export als MP4.
- **Limit Tester:** findet heraus, welche Länge und Größe dein Rechner schafft.
- **Einstellungen:** Aufräumregeln für alte Uploads, Verlauf und Papierkorb, dazu ein Diagnose-Export.

## Voraussetzungen

| | Minimum | Empfohlen |
|---|---|---|
| System | Windows 10 oder 11, 64 Bit, oder Linux x86_64 (siehe [Linux](#linux)) | Windows 11 |
| GPU | NVIDIA mit 12 GB VRAM (8 GB geht, aber knapp) | 24 GB VRAM (16 GB ist gut) |
| Treiber | NVIDIA 550 oder neuer | 580 oder neuer |
| RAM | 32 GB | 64 GB (RAM ist bei langen Videos die eigentliche Grenze) |
| Speicher | etwa 60 GB (Pflichtmodelle, ComfyUI, Python) | etwa 104 GB mehr für alle optionalen Modelle |

Außerdem brauchst du:

- eine Internetverbindung für die Installation (Modelle kommen von HuggingFace),
- **Git für Windows**, wenn der Installer ComfyUI oder Custom Nodes für dich einrichtet
  ([git-scm.com](https://git-scm.com/download/win)),
- **FFmpeg** wird empfohlen (`winget install Gyan.FFmpeg`). Ohne nutzt das Studio ein
  mitgeliefertes FFmpeg, das bei manchen Exporten langsamer ist.

Gemessen auf einer RTX 4090 (24 GB) mit 64 GB RAM: 1280x704 bis 16 Sekunden pro Clip,
768x448 und 960x544 bis 20 Sekunden.

## Installation

1. Studio besorgen. Es gibt zwei Wege, siehe auch [Welcher Download?](#welcher-download):
   - **ZIP (ohne Tests, für die meisten richtig):** `reats-video-studio-<version>.zip` bei den
     [Releases](https://github.com/trontronicent/reats-video-studio/releases) herunterladen und
     entpacken, zum Beispiel nach `C:\AI\reats-video-studio`. Ordner, die Adminrechte brauchen
     (etwa `C:\Program Files`), besser meiden.
   - **Git (mit Tests):** `git clone https://github.com/trontronicent/reats-video-studio.git`
2. **`install.bat`** doppelklicken. Der Installer öffnet sich im Browser
   (`http://127.0.0.1:8199`). Findet er kein passendes Python, holt er sich eine eigene Kopie
   nach `.installer_runtime\`, ohne dein System anzufassen.
3. Den Schritten folgen: Systemprüfung, Python-Umgebung, ComfyUI, Modelle, Ausgabeordner und Ports.
   Der Installer kann ein vorhandenes ComfyUI nutzen und findet Modelle, die schon auf deiner
   Platte liegen. Für jedes Modell zeigt er Herkunft und Lizenz.
4. Zum Schluss das Studio mit dem Starter öffnen, den der Installer angelegt hat. Es läuft unter
   `http://127.0.0.1:8190`. ComfyUI läuft im Hintergrund auf Port 8189.

### Linux

Die Linux-Unterstützung ist neu. Bisher ist sie auf Ubuntu 24.04 unter WSL2 mit einer RTX 4090
getestet: Installer, Videoerzeugung mit LTX 2.3, Editor mit Export, Medienbibliothek, Aufräumen und
die Tests laufen dort. Bild-Studio, Face Swap und SeedVR2 sind unter Linux noch nicht ausprobiert.
Die Schritte sind dieselben, nur die Skripte heißen anders:

1. Studio als **`reats-video-studio-<version>.tar.gz`** holen (behält das Ausführrecht) oder per
   `git clone`.
2. Einmal die Systemwerkzeuge installieren: `sudo apt install git ffmpeg curl build-essential python3-dev`
   (Fedora: `sudo dnf install git ffmpeg curl gcc python3-devel`). Compiler und Python-Header braucht es,
   weil PyTorch unter Linux beim ersten GPU-Lauf ein kleines Modul baut; ohne sie bricht jede Generierung
   mit „Failed to find C compiler“ ab. Der NVIDIA-Treiber muss schon laufen (`nvidia-smi`).
3. Im Studio-Ordner **`./install.sh`** starten. Wie `install.bat` holt es bei Bedarf ein eigenes
   Python nach `.installer_runtime/` und braucht nie `sudo`. Ohne Desktop (SSH) zeigt es nur die
   Adresse an, die du im Browser auf demselben Rechner oder über einen SSH-Tunnel öffnest.
4. Das Studio mit **`./start_video_studio.sh`** starten, das der Installer anlegt.

Gut zu wissen:

- **Ordnerauswahl:** Der Knopf **Durchsuchen** im Installer nutzt `zenity` (GNOME und die meisten
  Desktops) oder `kdialog` (KDE). Fehlen beide oder gibt es keinen Desktop, tippst du den Pfad ins Feld.
- **FFmpeg** aus der Distribution reicht, Version 6 (Ubuntu 24.04) geht genauso wie neuere.
- **WSL2:** Das Studio in WSL starten und `http://127.0.0.1:8190` im Windows-Browser öffnen.
  Studio, Venv und ComfyUI gehören ins Linux-Dateisystem (`~`), nicht nach `/mnt/c`. Modelle, die
  schon auf einem Windows-Laufwerk liegen, lassen sich als Modell-Suchpfad einbinden (zum Beispiel
  `/mnt/d/AI/models`), dann wird nichts doppelt geladen. Der erste Job nach einem ComfyUI-Start liest
  die Gewichte aber über diese langsame Brücke und braucht einige Minuten, danach läuft es in voller
  Geschwindigkeit. WSL bekommt standardmäßig nur die Hälfte des RAM, bei Speichermangel `memory=` in
  `%UserProfile%\.wslconfig` erhöhen.
- **Aktualisieren und Reparieren** geht wie unter Windows, mit `./install.sh` statt `install.bat`.

Den CUDA-Toolkit-Download im Installer gibt es nur unter Windows. Unter Linux verlässt sich das
Studio auf die CUDA-Bibliotheken, die mit den PyTorch-Wheels kommen; ob das überall reicht, klärt
der noch ausstehende GPU-Test.

## Welcher Download?

| | ZIP aus den Releases | Git-Klon |
|---|---|---|
| Für wen | alle, die das Studio einfach **benutzen** wollen | alle, die **mitentwickeln** oder selbst **testen** wollen |
| Enthält | das Studio und den Installer | alles davon, dazu den Ordner `tests\` und die Hilfsskripte in `tools\` |
| Braucht | nichts extra | [Git für Windows](https://git-scm.com/download/win), unter Linux `git` aus der Paketverwaltung |
| Linux | das `.tar.gz` nehmen | wie unter Windows |
| Aktualisieren | neues ZIP drüber entpacken | `git pull` |

Auch der grüne Knopf **Code → Download ZIP** auf GitHub liefert die Version **ohne** Tests.
Die Tests bekommst du nur über `git clone`.

So klonst du das Projekt mit Tests:

1. [Git für Windows](https://git-scm.com/download/win) installieren (einfach immer „Next“ klicken).
2. Den Ordner öffnen, in dem das Studio liegen soll, zum Beispiel `C:\AI`. In die Adresszeile des
   Explorers `powershell` tippen und Enter drücken. Es öffnet sich ein blaues Fenster in diesem Ordner.
3. Dort eingeben und Enter drücken:
   ```powershell
   git clone https://github.com/trontronicent/reats-video-studio.git
   ```
4. Weiter wie bei der [Installation](#installation) ab Schritt 2 (`install.bat`).

## Erste Schritte

1. **Video Studio** öffnen, einen Prompt schreiben und generieren. Am besten mit einem kurzen
   Clip anfangen (5 Sekunden, 768x448), um zu sehen, wie schnell dein Rechner ist.
2. Einmal den **Limit Tester** laufen lassen, um den längsten Clip für deine Hardware zu finden.
3. Fertige Clips landen in der **Medienbibliothek**, zusammen mit ihrer Entstehung.
4. Der Pfeil-Knopf im rechten Panel verbreitert das Formular auf mehrere Spalten,
   dann musst du weniger scrollen.

## Aktualisieren

Deine eigenen Dateien (Bibliothek, Entwürfe, `.env`, Einstellungen, Ausgabe, Modelle) sind nie
Teil eines Updates.

- **ZIP:** das neue ZIP über den bestehenden Ordner entpacken und Überschreiben erlauben.
- **Git:** im Studio-Ordner `git pull` ausführen.

Danach `install.bat` (Linux: `./install.sh`) erneut starten und **Venv prüfen & reparieren** wählen. Das installiert neue
Abhängigkeiten und erneuert den Starter. Was sich geändert hat, steht in [CHANGELOG.md](CHANGELOG.md).

## Tests ausführen (optional)

Die Tests prüfen automatisch, ob das Studio noch richtig funktioniert, zum Beispiel nach einer
eigenen Änderung oder einem Update. Für die normale Nutzung brauchst du sie nicht. Sie sind nur im
[Git-Klon](#welcher-download) dabei, nicht im ZIP.

**Deine Daten sind dabei sicher.** Die Tests arbeiten in eigenen, temporären Ordnern und starten für
die Browser-Tests eine eigene Kopie des Studios auf einem freien Port. Deine Bibliothek, Entwürfe,
Einstellungen und dein laufendes Studio werden nicht angefasst, und es wird nichts generiert.

**Einmalig vorbereiten:**

1. Das Studio muss einmal mit `install.bat` oder `./install.sh` eingerichtet sein (die Tests nutzen dessen Python).
2. Für die JavaScript- und Browser-Tests: [Node.js](https://nodejs.org) installieren
   (die „LTS“-Version, einfach immer „Next“ klicken).

**Tests starten:** Im Studio-Ordner in die Adresszeile des Explorers `powershell` tippen, Enter
drücken und dann einen dieser Befehle eingeben:

- **Grundtests** (Python, JavaScript, Übersetzungen, dauert etwa 1 bis 2 Minuten):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1
  ```
- **Grundtests und Browser-Tests** (dazu etwa 1 Minute mehr):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -Ui
  ```
- **Nur die Browser-Tests:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -OnlyUi
  ```

**Unter Linux** dasselbe im Terminal im Studio-Ordner:
```bash
bash tests/run_tests.sh            # Grundtests
bash tests/run_tests.sh --ui       # dazu die Browser-Tests
bash tests/run_tests.sh --only-ui
```
Die Browser-Tests nutzen dort das eigene Chromium von Playwright, das das Skript einmalig lädt
(etwa 150 MB). Startet Chromium nicht, weil Systembibliotheken fehlen, installierst du sie einmal
mit `sudo npx playwright install-deps chromium` im Ordner `tests/ui`.

Am Ende steht grün **All tests passed.** oder rot, welcher Teil fehlgeschlagen ist.

**Was die Browser-Tests machen:** Sie öffnen das Studio unsichtbar in Microsoft Edge (unter Linux in Chromium), klicken sich
durch alle Bereiche, auf Deutsch und Englisch und in drei Fenstergrößen, und prüfen zum Beispiel,
ob nichts aus dem Fenster ragt, ob alle Texte übersetzt sind und ob Filter, Einstellungen, Editor
und Export funktionieren. Ton bleibt dabei immer stumm. Beim ersten Mal lädt das Skript das
Testwerkzeug Playwright herunter (etwa 20 MB, nur in den Ordner `tests\ui`).

**Wenn ein Browser-Test fehlschlägt:** Zu jedem Fehler werden ein Bildschirmfoto und eine
Aufzeichnung gespeichert. Eine Übersicht öffnest du mit:
```powershell
cd tests\ui
npx playwright show-report
```
Mehr Möglichkeiten (zuschauen, einzelne Tests, Test gegen eine Kopie deiner echten Bibliothek)
stehen in [tests/ui/README.md](tests/ui/README.md).

## Fehler melden

1. Im Studio: **Einstellungen**, Abschnitt **Fehlerbericht & Info**, Knopf **Diagnose speichern**.
   Im Installer: der Link **Diagnose speichern** unten links (erscheint auch neben Fehlermeldungen).
2. Das ZIP bleibt auf deinem Rechner. Es enthält Protokolle, Versionen und Systeminfos, aber kein
   HuggingFace-Token, keine Prompts, keine Bilder oder Videos, und dein Benutzername wird
   ersetzt. Schau es dir vor dem Weitergeben an, wenn dir das wichtig ist.
3. Ein Issue unter
   [github.com/trontronicent/reats-video-studio/issues](https://github.com/trontronicent/reats-video-studio/issues)
   eröffnen, beschreiben, was du getan hast und was passiert ist, und das ZIP anhängen.

## Datenschutz

Studio und Installer laufen nur auf deinem Rechner (`127.0.0.1`). Es wird nichts gesendet, außer
den Modell-Downloads von HuggingFace während der Installation. Diagnosedaten gehen nur weiter,
wenn du die Datei selbst weitergibst.

## Lizenz

Reat's Video Studio steht unter der [Apache License 2.0](LICENSE). Du darfst es nutzen, verändern
und weitergeben, auch kommerziell, solange die Datei [NOTICE](NOTICE) mit den Original-Credits und
dem Link auf dieses Projekt dabei bleibt.

Ausnahme: `codeformer_clean.py` ist eine Portierung von CodeFormer und bleibt unter der
S-Lab License 1.0 (nur nicht kommerziell). Portierter Code aus anderen Projekten steht in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

KI-Modelle sind nicht Teil des Studios. Jedes steht unter seiner eigenen Lizenz, die dir der
Installer zeigt. Einige erlauben nur nicht kommerzielle Nutzung, zum Beispiel FLUX.2 Klein 9B,
InsightFace (Face Swap) und CodeFormer. Prüfe die Lizenz, bevor du Ergebnisse kommerziell nutzt.

Copyright 2026 Reat Kay (TronTronicEnt)
