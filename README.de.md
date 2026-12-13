# Reat's Video Studio

[English](README.md)

Eine lokale Web-App für KI-Videos und Bilder unter Windows, gebaut auf ComfyUI und LTX 2.3.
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
| System | Windows 10 oder 11, 64 Bit | Windows 11 |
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

1. Studio besorgen:
   - **ZIP:** `reats-video-studio-<version>.zip` bei den
     [Releases](https://github.com/trontronicent/reats-video-studio/releases) herunterladen und
     entpacken, zum Beispiel nach `C:\AI\reats-video-studio`. Ordner, die Adminrechte brauchen
     (etwa `C:\Program Files`), besser meiden.
   - **Git:** `git clone https://github.com/trontronicent/reats-video-studio.git`
2. **`install.bat`** doppelklicken. Der Installer öffnet sich im Browser
   (`http://127.0.0.1:8199`). Findet er kein passendes Python, holt er sich eine eigene Kopie
   nach `.installer_runtime\`, ohne dein System anzufassen.
3. Den Schritten folgen: Systemprüfung, Python-Umgebung, ComfyUI, Modelle, Ausgabeordner und Ports.
   Der Installer kann ein vorhandenes ComfyUI nutzen und findet Modelle, die schon auf deiner
   Platte liegen. Für jedes Modell zeigt er Herkunft und Lizenz.
4. Zum Schluss das Studio mit dem Starter öffnen, den der Installer angelegt hat. Es läuft unter
   `http://127.0.0.1:8190`. ComfyUI läuft im Hintergrund auf Port 8189.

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

Danach `install.bat` erneut starten und **Venv prüfen & reparieren** wählen. Das installiert neue
Abhängigkeiten und erneuert den Starter. Was sich geändert hat, steht in [CHANGELOG.md](CHANGELOG.md).

## Fehler melden

1. Im Studio: **Einstellungen**, Abschnitt **Fehlerbericht & Info**, Knopf **Diagnose speichern**.
   Im Installer: der Link **Diagnose speichern** unten links (erscheint auch neben Fehlermeldungen).
2. Das ZIP bleibt auf deinem Rechner. Es enthält Protokolle, Versionen und Systeminfos, aber kein
   HuggingFace-Token, keine Prompts, keine Bilder oder Videos, und dein Windows-Benutzername wird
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
