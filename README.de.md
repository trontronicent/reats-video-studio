# Reat's Video Studio

[English](README.md)

Eine lokale Web-App für KI-Videos und Bilder unter Windows und Linux, gebaut auf ComfyUI und LTX 2.3.
Alles läuft auf deinem eigenen Rechner: kein Konto, keine Cloud, kein Upload. Die tägliche Suche nach neuen Versionen lässt sich abschalten.

**Status: Beta (0.9.4).** Es kann noch etwas kaputtgehen. Bitte melde, worauf du stößt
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
| System | Windows 10 oder 11, 64 Bit, oder Linux x86_64 | Windows 11 oder Ubuntu 24.04 |
| GPU | NVIDIA mit 12 GB VRAM (8 GB geht, aber knapp) | 24 GB VRAM (16 GB ist gut) |
| Treiber | NVIDIA 550 oder neuer | 580 oder neuer |
| RAM | 32 GB | 64 GB (RAM ist bei langen Videos die eigentliche Grenze) |
| Speicher | etwa 60 GB (Pflichtmodelle, ComfyUI, Python) | etwa 104 GB mehr für alle optionalen Modelle |

Außerdem brauchst du eine Internetverbindung für die Installation (Modelle kommen von HuggingFace)
und ein paar Systemwerkzeuge:

- **Windows:** [Git für Windows](https://git-scm.com/download/win), wenn der Installer ComfyUI oder
  Custom Nodes für dich einrichtet. **FFmpeg** wird empfohlen (`winget install Gyan.FFmpeg`); ohne nutzt
  das Studio ein mitgeliefertes FFmpeg, das bei manchen Exporten langsamer ist.
- **Linux:** einmal mit der Paketverwaltung installieren, der NVIDIA-Treiber muss schon laufen (`nvidia-smi`):
  ```bash
  sudo apt install git ffmpeg curl build-essential python3-dev      # Ubuntu, Debian
  sudo dnf install git ffmpeg curl gcc python3-devel                # Fedora
  ```
  Compiler und Python-Header braucht es, weil PyTorch unter Linux beim ersten GPU-Lauf ein kleines
  Modul baut. Ohne sie bricht jede Generierung mit „Failed to find C compiler“ ab.

Gemessen auf einer RTX 4090 (24 GB) mit 64 GB RAM: 1280x704 bis 16 Sekunden pro Clip,
768x448 und 960x544 bis 20 Sekunden.

Die Linux-Unterstützung ist neu. Getestet ist sie auf Ubuntu 24.04 unter WSL2 mit einer RTX 4090:
Installer, Videoerzeugung, Bild-Studio, Editor mit Export, Medienbibliothek, Aufräumen und die Tests.
Face Swap und SeedVR2 sind unter Linux noch nicht ausprobiert.

## Installation

1. **Studio besorgen** (siehe auch [Welcher Download?](#welcher-download)):
   - **Empfohlen (`git clone`, einfach über `git pull` aktualisierbar):**
     `git clone https://github.com/trontronicent/reats-video-studio.git`
     (unter Windows z. B. nach `C:\AI\reats-video-studio`; Ordner mit Adminrechten wie `C:\Program Files` meiden).
   - **Ohne Git:** auf GitHub **Code -> Download ZIP** nutzen und entpacken. Unter Linux ist `git clone` empfohlen, da ZIP-Downloads die Ausführrechte von `install.sh` nicht erhalten (sonst mit `bash install.sh` starten).
2. **Installer starten:**
   - **Windows:** **`install.bat`** doppelklicken.
   - **Linux:** im Studio-Ordner ein Terminal öffnen und **`./install.sh`** ausführen.

   Der Installer öffnet sich im Browser (`http://127.0.0.1:8199`). Findet er kein passendes Python,
   holt er sich eine eigene Kopie nach `.installer_runtime`, ohne dein System anzufassen und ohne `sudo`.
   Ohne Desktop (SSH) zeigt er nur die Adresse an; die öffnest du im Browser auf demselben Rechner oder
   über einen SSH-Tunnel.
3. **Den Schritten folgen:** Systemprüfung, Python-Umgebung, ComfyUI, Modelle, Ausgabeordner und Ports.
   Der Installer kann ein vorhandenes ComfyUI nutzen und findet Modelle, die schon auf deiner
   Platte liegen. Für jedes Modell zeigt er Herkunft und Lizenz.
4. **Studio starten** mit dem Starter, den der Installer angelegt hat: **`start_video_studio.bat`** unter
   Windows, **`./start_video_studio.sh`** unter Linux. Es läuft unter `http://127.0.0.1:8190`.
   ComfyUI läuft im Hintergrund auf Port 8189.

### Hinweise für Linux

- **Ordnerauswahl:** Der Knopf **Durchsuchen** im Installer nutzt `zenity` (GNOME und die meisten
  Desktops) oder `kdialog` (KDE). Fehlen beide oder gibt es keinen Desktop, tippst du den Pfad ins Feld.
- **FFmpeg** aus der Distribution reicht, Version 6 (Ubuntu 24.04) geht genauso wie neuere.
- **CUDA:** Den CUDA-Toolkit-Download im Installer gibt es nur unter Windows. Unter Linux nutzt das
  Studio die CUDA-Bibliotheken, die mit den PyTorch-Wheels kommen; im Test hat das gereicht.
- **WSL2:** Das Studio in WSL starten und `http://127.0.0.1:8190` im Windows-Browser öffnen.
  Studio, Venv und ComfyUI gehören ins Linux-Dateisystem (`~`), nicht nach `/mnt/c`. Modelle, die
  schon auf einem Windows-Laufwerk liegen, lassen sich als Modell-Suchpfad einbinden (zum Beispiel
  `/mnt/d/AI/models`), dann wird nichts doppelt geladen. Der erste Job nach einem ComfyUI-Start liest
  die Gewichte aber über diese langsame Brücke und braucht einige Minuten, danach läuft es in voller
  Geschwindigkeit. WSL bekommt standardmäßig nur die Hälfte des RAM, bei Speichermangel `memory=` in
  `%UserProfile%\.wslconfig` erhöhen.
- **Google Colab:** Das Studio lässt sich auch in einer Colab-GPU-Laufzeit über
  [tools/colab.ipynb](https://colab.research.google.com/github/trontronicent/reats-video-studio/blob/main/tools/colab.ipynb)
  installieren und starten. Für echte LTX-2.3-Videogenerierung empfiehlt sich **L4**, **A100** oder **G4**
  mit erweitertem RAM; die kostenlose T4 (~12,7 GB RAM) reicht nur zum Testen von Installer und Modell-Downloads.
  Am Ende des Installers **nicht** auf **Reat's Video Studio starten** klicken (`127.0.0.1:8190` funktioniert
  in Colab nicht), sondern stattdessen die Studio-Zelle im Notebook ausführen. Um den Browser-Installer
  bei späteren Sitzungen zu überspringen, am Ende auf **Colab- / CLI-Profil kopieren** klicken und den
  `vs1:...`-Token in Zelle 2 unter `INSTALL_PROFILE` eintragen (oder unter Linux direkt
  `./install.sh --apply-profile <token|datei>` starten; `HF_TOKEN` wird aus Colab Secrets bzw. der
  Umgebung gelesen und nie im Profil gespeichert).

## Welcher Download?

| | Code -> Download ZIP | Git-Klon |
|---|---|---|
| Für wen | schneller Test ohne Git | alle, die einfach per `git pull` aktualisieren, **mitentwickeln** oder **testen** wollen |
| Enthält | den aktuellen Stand (ohne `.git`) | das komplette Repository inkl. Git-Historie |
| Braucht | nichts extra | Git ([Git für Windows](https://git-scm.com/download/win), unter Linux aus der Paketverwaltung) |
| Aktualisieren | Inhalt des neuen ZIPs über den Ordner kopieren | `git pull` |

Meldet `./install.sh` unter Linux „Permission denied“ (etwa nach einem ZIP-Download), startest du es mit `bash install.sh`.

So klonst du das Projekt mit Tests:

- **Windows:** [Git für Windows](https://git-scm.com/download/win) installieren (einfach immer „Next“ klicken).
  Den Ordner öffnen, in dem das Studio liegen soll, zum Beispiel `C:\AI`, in die Adresszeile des
  Explorers `powershell` tippen und Enter drücken. Im blauen Fenster eingeben:
  ```powershell
  git clone https://github.com/trontronicent/reats-video-studio.git
  ```
- **Linux:** im Terminal, im Ordner, in dem das Studio liegen soll:
  ```bash
  git clone https://github.com/trontronicent/reats-video-studio.git
  ```

Danach weiter wie bei der [Installation](#installation) ab Schritt 2.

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

1. **Studio beenden** (Fenster oder Terminal schließen). Ein laufendes Studio arbeitet mit den alten Programmdateien weiter.
2. Neue Version holen:
   - **Git:** im Studio-Ordner `git pull` ausführen.
   - **ZIP oder tar.gz:** von der [Release-Seite](https://github.com/trontronicent/reats-video-studio/releases) herunterladen.
     Das Archiv enthält einen Ordner. Kopiere den **Inhalt** dieses Ordners über deinen Studio-Ordner und erlaube das
     Überschreiben. Liegt danach ein Studio-Ordner in deinem Studio-Ordner, war es eine Ebene zu tief.
3. `install.bat` oder `./install.sh` erneut starten und **Venv prüfen & reparieren** wählen. Das installiert neue
   Abhängigkeiten und erneuert den Starter.
4. Studio starten. Was sich geändert hat, steht in [CHANGELOG.md](CHANGELOG.md).

**Neue Versionen:** Das Studio fragt höchstens einmal am Tag bei GitHub nach einem neueren Release und zeigt dann einen
Punkt an der Versionsnummer. Es werden keine Daten aus dem Studio gesendet, GitHub sieht wie bei jedem Aufruf deine
IP-Adresse. In den Einstellungen lässt sich das abschalten.

**Zurück zur alten Version:** Der erste Start einer neuen Version kopiert Bibliotheken, Projekte und Entwürfe (keine
Medien) nach `backups/<alte Version>_<Datum>`, die letzten fünf Kopien bleiben. Zum Zurückgehen das Studio beenden, die
alten Programmdateien wiederherstellen und den Inhalt dieses Ordners über den Studio-Ordner kopieren. Spätere Änderungen
gehen dabei verloren.

## Tests ausführen (optional)

Die Tests prüfen automatisch, ob das Studio noch richtig funktioniert, zum Beispiel nach einer
eigenen Änderung oder einem Update. Für die normale Nutzung brauchst du sie nicht.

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
und weitergeben, auch kommerziell, solange die Datei [NOTICE](NOTICE) erhalten bleibt und die
Original-Credits, der Herkunftshinweis sowie der Projekt-Link auch im Frontend sichtbar bleiben.

Ausnahme: `codeformer_clean.py` ist eine Portierung von CodeFormer und bleibt unter der
S-Lab License 1.0 (nur nicht kommerziell). Portierter Code aus anderen Projekten steht in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

KI-Modelle sind nicht Teil des Studios. Jedes steht unter seiner eigenen Lizenz, die dir der
Installer zeigt. Einige erlauben nur nicht kommerzielle Nutzung, zum Beispiel FLUX.2 Klein 9B,
InsightFace (Face Swap) und CodeFormer. Prüfe die Lizenz, bevor du Ergebnisse kommerziell nutzt.

Copyright 2026 Reat Kay (TronTronicEnt)
