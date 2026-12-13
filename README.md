# Reat's Video Studio

[Deutsch](README.de.md)

A local web app for AI video and images on Windows, built on ComfyUI and LTX 2.3.
Everything runs on your own computer: no account, no cloud, no upload.

**Status: beta (0.8.5).** Things can still break. Please report what you run into
(see [Reporting a problem](#reporting-a-problem)).

## What it does

- **Video Studio:** text to video, image to video, first and last frame, continuing a clip,
  audio to video, pose control (OpenPose for videos and images) and upscaling.
- **Image Studio:** images and image edits with FLUX.2 Klein, face swap with face restoration,
  upscaling.
- **Media library:** every video, image and sound with its origin (prompt, settings, source clips).
- **Editor:** cut clips on a timeline with a beat grid, tiles with several clips, export to MP4.
- **Limit tester:** finds out which length and size your computer can handle.
- **Settings:** cleanup rules for old uploads, history and trash, plus a diagnostics export.

## Requirements

| | Minimum | Recommended |
|---|---|---|
| System | Windows 10 or 11, 64 bit | Windows 11 |
| GPU | NVIDIA with 12 GB VRAM (8 GB works, but tight) | 24 GB VRAM (16 GB is good) |
| Driver | NVIDIA 550 or newer | 580 or newer |
| RAM | 32 GB | 64 GB (RAM is the real limit for long videos) |
| Disk | about 60 GB (required models, ComfyUI, Python) | about 104 GB more for all optional models |

You also need:

- an internet connection for the installation (models are downloaded from HuggingFace),
- **Git for Windows** if the installer sets up ComfyUI or custom nodes for you
  ([git-scm.com](https://git-scm.com/download/win)),
- **FFmpeg** is recommended (`winget install Gyan.FFmpeg`). Without it the studio falls back to
  a bundled FFmpeg, which is slower for some exports.

Measured on an RTX 4090 (24 GB) with 64 GB RAM: 1280x704 up to 16 seconds per clip,
768x448 and 960x544 up to 20 seconds.

## Installation

1. Get the studio:
   - **ZIP:** download `reats-video-studio-<version>.zip` from the
     [releases](https://github.com/trontronicent/reats-video-studio/releases) and unpack it,
     for example to `C:\AI\reats-video-studio`. Avoid folders that need admin rights
     (such as `C:\Program Files`).
   - **Git:** `git clone https://github.com/trontronicent/reats-video-studio.git`
2. Double click **`install.bat`**. It opens the installer in your browser
   (`http://127.0.0.1:8199`). If no suitable Python is found, it fetches its own copy into
   `.installer_runtime\` without touching your system.
3. Follow the steps: system check, Python environment, ComfyUI, models, output folder and ports.
   The installer can use an existing ComfyUI and finds models that are already on your disk.
   For every model it shows where it comes from and under which license it stands.
4. At the end, start the studio with the launcher the installer created. It opens at
   `http://127.0.0.1:8190`. ComfyUI runs in the background on port 8189.

## First steps

1. Open **Video Studio**, write a prompt and press generate. Start with a short clip
   (5 seconds, 768x448) to see how fast your computer is.
2. Use the **Limit tester** once to find the longest clip your hardware can handle.
3. Finished clips land in the **Media library**, together with how they were made.
4. The button with the arrows in the right panel widens the form into several columns,
   so you scroll less.

## Updating

Your own files (library, drafts, `.env`, settings, output, models) are never part of an update.

- **ZIP:** unpack the new ZIP over your existing folder and allow overwriting.
- **Git:** run `git pull` in the studio folder.

Then start `install.bat` again and choose **Check & Repair Venv**. That installs new
requirements and refreshes the launcher. Read [CHANGELOG.md](CHANGELOG.md) to see what changed.

## Reporting a problem

1. In the studio: **Settings**, section **Bug report & info**, button **Save diagnostics**.
   In the installer: the **Save diagnostics** link at the bottom left (also shown next to errors).
2. The ZIP stays on your computer. It contains logs, versions and system info, but no
   HuggingFace token, no prompts, no pictures or videos, and your Windows user name is replaced.
   Open it and check it before you share it if that matters to you.
3. Open an issue at
   [github.com/trontronicent/reats-video-studio/issues](https://github.com/trontronicent/reats-video-studio/issues),
   describe what you did and what happened, and attach the ZIP.

## Privacy

The studio and the installer run only on your computer (`127.0.0.1`). Nothing is sent anywhere,
apart from model downloads from HuggingFace during installation. Diagnostics are only shared if
you pass the file on yourself.

## License

Reat's Video Studio is licensed under the [Apache License 2.0](LICENSE). You may use, change and
pass it on, also commercially, as long as you keep the [NOTICE](NOTICE) file with the original
credits and the link to this project.

Exception: `codeformer_clean.py` is a port of CodeFormer and stays under the S-Lab License 1.0
(non-commercial only). Ported code from other projects is listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

AI models are not part of the studio. Each one stays under its own license, which the installer
shows you. Some of them allow non-commercial use only, for example FLUX.2 Klein 9B, InsightFace
(face swap) and CodeFormer. Check the license before you use results commercially.

Copyright 2026 Reat Kay (TronTronicEnt)
