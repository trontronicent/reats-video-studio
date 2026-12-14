# Reat's Video Studio

[Deutsch](README.de.md)

A local web app for AI video and images on Windows (Linux is new, see [Linux](#linux)), built on ComfyUI and LTX 2.3.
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
| System | Windows 10 or 11, 64 bit, or Linux x86_64 (see [Linux](#linux)) | Windows 11 |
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

1. Get the studio. There are two ways, see also [Which download?](#which-download):
   - **ZIP (without tests, right for most people):** download `reats-video-studio-<version>.zip`
     from the [releases](https://github.com/trontronicent/reats-video-studio/releases) and unpack it,
     for example to `C:\AI\reats-video-studio`. Avoid folders that need admin rights
     (such as `C:\Program Files`).
   - **Git (with tests):** `git clone https://github.com/trontronicent/reats-video-studio.git`
2. Double click **`install.bat`**. It opens the installer in your browser
   (`http://127.0.0.1:8199`). If no suitable Python is found, it fetches its own copy into
   `.installer_runtime\` without touching your system.
3. Follow the steps: system check, Python environment, ComfyUI, models, output folder and ports.
   The installer can use an existing ComfyUI and finds models that are already on your disk.
   For every model it shows where it comes from and under which license it stands.
4. At the end, start the studio with the launcher the installer created. It opens at
   `http://127.0.0.1:8190`. ComfyUI runs in the background on port 8189.

### Linux

Linux support is new. So far it has been tested on Ubuntu 24.04 under WSL2 with an RTX 4090: the
installer, video generation with LTX 2.3, the editor with export, the media library, cleanup and the
tests run there. The Image Studio, face swap and SeedVR2 have not been tried on Linux yet. The steps
are the same, only the scripts differ:

1. Get the studio as **`reats-video-studio-<version>.tar.gz`** (keeps the executable bit) or with
   `git clone`.
2. Install the system tools once: `sudo apt install git ffmpeg curl build-essential python3-dev`
   (Fedora: `sudo dnf install git ffmpeg curl gcc python3-devel`). The compiler and the Python headers
   are needed because PyTorch on Linux builds a small module on the first GPU run; without them every
   generation stops with "Failed to find C compiler". The NVIDIA driver must already be working (`nvidia-smi`).
3. Run **`./install.sh`** in the studio folder. Like `install.bat` it fetches its own Python into
   `.installer_runtime/` when needed and never uses `sudo`. Without a desktop (SSH) it only prints
   the address, open it in a browser on the same machine or through an SSH tunnel.
4. Start the studio with **`./start_video_studio.sh`**, which the installer creates.

Good to know:

- **Folder picker:** the installer's **Browse** button uses `zenity` (GNOME and most desktops) or
  `kdialog` (KDE). Without them, or without a desktop, type the path into the field.
- **FFmpeg** from the distribution is fine, version 6 (Ubuntu 24.04) works as well as newer ones.
- **WSL2:** run the studio inside WSL and open `http://127.0.0.1:8190` in your Windows browser.
  Keep the studio, the venv and ComfyUI in the Linux file system (`~`), not under `/mnt/c`. Models
  that already live on a Windows drive can be added as a model search path (for example
  `/mnt/d/AI/models`), then nothing is downloaded twice, but the first job after a ComfyUI start reads
  the weights through that slow bridge and takes several minutes; later jobs run at full speed. WSL only
  gets half of the RAM by default, raise `memory=` in `%UserProfile%\.wslconfig` if jobs run out of memory.
- **Updating and repairing** works as on Windows, with `./install.sh` in place of `install.bat`.

The CUDA Toolkit download in the installer is Windows only. On Linux the studio relies on the
CUDA libraries that come with the PyTorch wheels; whether that is enough everywhere is still
part of the pending GPU test.

## Which download?

| | ZIP from the releases | Git clone |
|---|---|---|
| For whom | everyone who simply wants to **use** the studio | everyone who wants to **develop** or **run the tests** |
| Contains | the studio and the installer | all of that, plus the `tests\` folder and the helper scripts in `tools\` |
| Needs | nothing extra | [Git for Windows](https://git-scm.com/download/win), on Linux `git` from the package manager |
| Linux | take the `.tar.gz` | as on Windows |
| Updating | unpack the new ZIP over it | `git pull` |

The green **Code → Download ZIP** button on GitHub also gives you the version **without** tests.
You only get the tests through `git clone`.

How to clone the project with tests:

1. Install [Git for Windows](https://git-scm.com/download/win) (just keep clicking "Next").
2. Open the folder where the studio should live, for example `C:\AI`. Type `powershell` into the
   Explorer address bar and press Enter. A blue window opens in that folder.
3. Type this and press Enter:
   ```powershell
   git clone https://github.com/trontronicent/reats-video-studio.git
   ```
4. Continue with the [installation](#installation) from step 2 (`install.bat`).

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

Then start `install.bat` (Linux: `./install.sh`) again and choose **Check & Repair Venv**. That installs new
requirements and refreshes the launcher. Read [CHANGELOG.md](CHANGELOG.md) to see what changed.

## Running the tests (optional)

The tests check automatically that the studio still works, for example after a change of your own
or an update. You do not need them for normal use. They are only part of the
[Git clone](#which-download), not of the ZIP.

**Your data is safe.** The tests work in their own temporary folders, and the browser tests start a
separate copy of the studio on a free port. Your library, drafts, settings and your running studio
are not touched, and nothing is generated.

**Once, before the first run:**

1. The studio must have been set up once with `install.bat` or `./install.sh` (the tests use its Python).
2. For the JavaScript and browser tests: install [Node.js](https://nodejs.org)
   (the "LTS" version, just keep clicking "Next").

**Starting the tests:** in the studio folder, type `powershell` into the Explorer address bar,
press Enter and type one of these commands:

- **Basic tests** (Python, JavaScript, translations, takes about 1 to 2 minutes):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1
  ```
- **Basic tests and browser tests** (about 1 minute more):
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -Ui
  ```
- **Only the browser tests:**
  ```powershell
  powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -OnlyUi
  ```

**On Linux** the same in a terminal in the studio folder:
```bash
bash tests/run_tests.sh            # basic tests
bash tests/run_tests.sh --ui       # plus the browser tests
bash tests/run_tests.sh --only-ui
```
The browser tests use Playwright's own Chromium there, which the script downloads once
(about 150 MB). If Chromium cannot start because system libraries are missing, install them once
with `sudo npx playwright install-deps chromium` in the `tests/ui` folder.

At the end it says **All tests passed.** in green, or in red which part failed.

**What the browser tests do:** they open the studio invisibly in Microsoft Edge (on Linux in Chromium), click through
every part, in English and German and at three window sizes, and check for example that nothing
sticks out of the window, that every text is translated and that filters, settings, the editor
and the export work. Sound always stays muted. The first time, the script downloads the test tool
Playwright (about 20 MB, only into the `tests\ui` folder).

**When a browser test fails:** a screenshot and a recording are saved for every failure.
Open an overview with:
```powershell
cd tests\ui
npx playwright show-report
```
More options (watching along, single tests, a run against a copy of your real library) are in
[tests/ui/README.md](tests/ui/README.md).

## Reporting a problem

1. In the studio: **Settings**, section **Bug report & info**, button **Save diagnostics**.
   In the installer: the **Save diagnostics** link at the bottom left (also shown next to errors).
2. The ZIP stays on your computer. It contains logs, versions and system info, but no
   HuggingFace token, no prompts, no pictures or videos, and your user name is replaced.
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
