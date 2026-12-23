/* In-site bilingual manual (de / en): searchable chapters, context-aware opening by active tab. */
const Manual = (() => {
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[c]));

  const DATA = {
    de: {
      ui: {
        toc: "Kapitel",
        all: "Alle Suchtreffer",
        go_tab: "Bereich öffnen",
        hits: n => `${n} ${n === 1 ? "Treffer" : "Treffer"}`,
        no_hits: "Keine passenden Abschnitte gefunden.",
        shortcut_hint: "Tipp: Mit F1 öffnest du das Handbuch jederzeit, mit Esc schließt du es."
      },
      chapters: [
        {
          id: "start",
          icon: "✦",
          title: "Erste Schritte",
          lead: "Reat's Video Studio läuft lokal auf deinem Rechner (standardmäßig 127.0.0.1:8190) und steuert ComfyUI im Hintergrund (standardmäßig Port 8189). Beide Ports kannst du unter Einstellungen ändern.",
          sections: [
            {
              h: "ComfyUI & Ressourcen-Anzeige",
              p: "Oben rechts siehst du den Server-Status sowie die Live-Auslastung von VRAM und RAM. ComfyUI startet automatisch beim ersten Job, oder manuell über den Start-Knopf. Mit 'VRAM freigeben' entlädst du geladene Modelle, wenn kein Job läuft."
            },
            {
              h: "Empfohlener Einstieg",
              ul: [
                "Starte mit einem kurzen Testclip (5 Sekunden, 768x448), um die Geschwindigkeit deines Rechners zu prüfen.",
                "Lasse einmal den Limit Tester laufen, um die maximale Cliplänge und Auflösung für dein System zu ermitteln.",
                "Über das Pfeil-Symbol im rechten Panel schaltest du in die breite Mehrspalten-Ansicht (weniger Scrollen).",
                "Formulareingaben werden automatisch als Entwurf gespeichert; über 'Entwürfe' kannst du Versionen benennen oder wiederherstellen."
              ]
            },
            {
              h: "Navigation & Kürzel",
              p: "Mit Alt+1 bis Alt+6 wechselst du direkt zwischen den sechs Bereichen. Ein Klick auf das Tastatur-Symbol (oder ?) zeigt alle Kürzel des aktuellen Bereichs; über das Pin-Symbol bleibt die Übersicht schwebend sichtbar."
            }
          ]
        },
        {
          id: "create",
          icon: "▶",
          title: "Video Studio",
          tab: "create",
          lead: "Generiere Videos mit LTX 2.3 in fünf spezialisierten Modi, inklusive Audio-Synchronisation, Posensteuerung und Upscaling.",
          sections: [
            {
              h: "Die fünf Modi",
              cards: [
                { k: "T2V (Text zu Video)", v: "Erzeugt einen Clip rein aus deinem Text-Prompt." },
                { k: "I2V (Bild zu Video)", v: "Animiert ein Startbild. Ideal in Kombination mit Bildern aus dem Bild-Studio." },
                { k: "FLF (Erstes & letztes Bild)", v: "Verbindet Startbild und Zielbild flüssig zu einer Bewegung." },
                { k: "Fortsetzen (Continue)", v: "Verlängert einen bestehenden Clip nahtlos ab seinem letzten Frame." },
                { k: "A2V (Audio zu Video)", v: "Generiert Video passend zu einem ausgewählten Audio-Ausschnitt oder Beat." }
              ]
            },
            {
              h: "Audio zu Video (A2V) & Wellenform",
              p: "Im A2V-Modus kannst du in der Wellenform einen exakten Startpunkt und die Dauer wählen, Loops vorhören oder direkt aus dem Editor heraus an den Playhead- oder Beat-Grenzen generieren. Bei Sekunden-Modus trimmt das Studio den Output exakt auf die gewählte Audio-Länge für saubere Loops."
            },
            {
              h: "Keyframes & Posensteuerung",
              p: "Für gezielte Bildkomposition lassen sich bis zu 12 Keyframes mit Frame-Position hinterlegen. Über die Posensteuerung (OpenPose) kannst du Körper-, Hand- und Gesichtsskelette als Referenz für Videos nutzen oder direkt aus vorhandenen Bildern/Videos erkennen lassen."
            },
            {
              h: "Warteschlange & A/B-Vergleich",
              p: "Jobs laufen nacheinander in der Warteschlange, damit VRAM und RAM stabil bleiben. Über das Vergleichs-Tray in der Mitte kannst du mehrere Takes desselben Prompts synchron abspielen und Parameter direkt gegenüberstellen."
            }
          ]
        },
        {
          id: "images",
          icon: "◈",
          title: "Bild-Studio",
          tab: "images",
          lead: "Erstelle und bearbeite Bilder mit FLUX.2 Klein, nutze Referenzbilder, Posensteuerung, Face Swap und Upscaler.",
          sections: [
            {
              h: "Generierung & Referenzbilder",
              p: "Wähle das FLUX-Modell, Auflösung, Schritte und optional einen Seed. Über Referenzbilder übernimmst du Stil, Komposition oder Motive aus bestehenden Bildern deiner Bibliothek oder Uploads."
            },
            {
              h: "Face Swap & Gesichtsrestaurierung",
              p: "Mit Face Swap tauscht du Gesichter auf Basis eines oder mehrerer Quellbilder aus. Danach lassen sich Details mit GFPGAN oder CodeFormer restaurieren, farblich angleichen und hochskalieren."
            },
            {
              h: "Bildbibliothek & Weiterverwendung",
              p: "Alle generierten und hochgeladenen Bilder lassen sich in Kategorien sortieren, taggen, bewerten und mit einem Klick als Start-, End- oder Referenzbild ins Video Studio oder in den Editor senden."
            }
          ]
        },
        {
          id: "media",
          icon: "▤",
          title: "Mediathek & Herkunft",
          tab: "media",
          lead: "Zentrale Übersicht über alle Videos, Bilder und Audio-Dateien inklusive Filter, Bewertungen und Herkunftsbaum.",
          sections: [
            {
              h: "Suchen, Filtern & Stapel",
              p: "In der linken Seitenleiste und in der Mediathek filterst du nach Modus, Seitenverhältnis, Bewertung (Favoriten, Unbewertet, Ausgeblendet) und Textsuche. Gleiche Prompts mit identischen Eingaben werden optional als Take-Stapel gruppiert."
            },
            {
              h: "Herkunftsbaum (Lineage)",
              p: "Das Kettensymbol oder der Herkunfts-Dialog zeigt visuell, aus welchen Bildern, Audio-Schnipseln, Vorgänger-Clips oder Editor-Projekten ein Medium entstanden ist, und welche Folgeclips darauf aufbauen."
            },
            {
              h: "Musik-Import",
              p: "Über den Musik-Import übernimmst du Songs der Musikmodelle in ComfyUI (MiniMax, YuE2) in deine Audio-Bibliothek und analysierst bei Bedarf sofort BPM und Beat-Raster."
            }
          ]
        },
        {
          id: "editor",
          icon: "✂",
          title: "Editor",
          tab: "editor",
          lead: "Mehrspur-Zeitleiste mit Beat-Raster, Kachel-Layouts, Keyframe-Kurven, Übergängen und MP4-Export.",
          sections: [
            {
              h: "Zeitleiste & Beat-Raster",
              p: "Ziehe Videos, Bilder, Audio-Clips oder Titel-Clips auf die Video- und Audio-Spuren. Aktiviere das Beat-Raster (Takt, 1/2, 1/4, 1/8, 1/16, Triolen), um Schnitte und Clip-Längen magnetisch am Rhythmus auszurichten."
            },
            {
              h: "Audio-Sync & Playhead-Generierung",
              p: "Aus dem Editor heraus kannst du Audio-Bereiche direkt als A2V-Quelle ins Video Studio schicken. Fertige A2V-Clips erkennt der Editor anhand ihrer Audio-Herkunft und bietet beim Einfügen automatisch an, sie framegenau synchron auf der Spur zu platzieren."
            },
            {
              h: "Inspektor, Kurven & Kacheln",
              ul: [
                "Im Inspektor steuerst du Position, Skalierung, Zuschnitt (Crop), Drehung, Deckkraft sowie Rahmen, Schatten und abgerundete Ecken.",
                "Über die Kurven-Ansicht animierst du Parameter mit Keyframes und Easing-Kurven (Linear, Bezier, Hold).",
                "Mehrere Clips auf übereinanderliegenden Spuren lassen sich per Kachel-Layout (Grid) sauber nebeneinander anordnen.",
                "Zwischen zwei Clips derselben Spur kannst du Video-Überblendungen (Crossfade, Wipe, Slide, Zoom) und Audio-Blenden setzen."
              ]
            },
            {
              h: "Proxys & Export",
              p: "Für flüssige Vorschau bei hohen Auflösungen erzeugt der Editor auf Wunsch leichte Proxy-Videos. Der Export rendert alle Spuren, Kurven und die abgemischte 48-kHz-Audiospur per FFmpeg als MP4 (optional auch als schneller Vorschau-Render oder Teilbereich) und legt das Ergebnis in der Video-Bibliothek ab."
            }
          ]
        },
        {
          id: "tester",
          icon: "◔",
          title: "Limit Tester",
          tab: "tester",
          lead: "Ermittelt systematisch, welche Auflösungen und Cliplängen auf deiner GPU und deinem RAM stabil laufen.",
          sections: [
            {
              h: "Testlauf planen & starten",
              p: "Wähle die gewünschten Auflösungen und Längen (Frames) sowie die Abbruch-Strategie. Der Tester protokolliert Laufzeit, VRAM-Spitze, RAM-Spitze und Swap-Nutzung für jede Kombination."
            },
            {
              h: "RAM-Guard & Advisor",
              p: "Sinkt der freie Arbeitsspeicher unter das konfigurierte Limit, greift der RAM-Guard und bricht den Lauf rechtzeitig ab, bevor das System einfriert. Die gemessenen Werte fließen direkt in die Risiko-Einschätzung (Advisor) im Video Studio ein."
            },
            {
              h: "Export",
              p: "Ergebnisse lassen sich als CSV oder JSON exportieren und bei Bedarf über die Historie früherer Läufe vergleichen."
            }
          ]
        },
        {
          id: "settings",
          icon: "⚙",
          title: "Einstellungen & Diagnose",
          tab: "settings",
          lead: "Aufräumregeln, Papierkorb, Konfiguration (.env) und datensparsamer Diagnose-Export.",
          sections: [
            {
              h: "Aufräumregeln & Papierkorb",
              p: "Lege fest, nach wie vielen Tagen (1 bis 365) ungenutzte Uploads, Hilfsdateien in ComfyUI/input, Editor-Proxys und der Studio-Papierkorb bereinigt werden und wie viele Verlaufseinträge bleiben. Mit „Nicht automatisch löschen“ bzw. „Alle behalten“ schaltest du eine Regel ganz ab. Gelöschte Medien landen je nach Einstellung zunächst im Papierkorb und können wiederhergestellt oder endgültig entfernt werden."
            },
            {
              h: "Umgebung (.env) bearbeiten",
              p: "Pfade (ComfyUI, Python, FFmpeg, Modell-Suchpfade) und Ports lassen sich direkt in der Oberfläche anpassen. Echte System-Umgebungsvariablen haben Vorrang und werden entsprechend markiert."
            },
            {
              h: "Installer öffnen (Windows & Linux)",
              p: "„Installer öffnen“ startet install.bat (Windows) bzw. install.sh (Linux) in einem neuen Fenster, etwa um die Venv zu reparieren, Modelle nachzuladen oder Pfade zu ändern. Für Änderungen an Python das Studio vorher schließen, der Installer verweigert sonst die Neuanlage der Venv. Unter Linux braucht der Knopf einen Desktop mit Terminal; ohne Desktop (SSH, WSL ohne Fenster) startest du ./install.sh selbst im Studio-Ordner und öffnest die angezeigte Adresse im Browser."
            },
            {
              h: "Studio aktualisieren",
              p: "Ein Punkt an der Versionsnummer links unten zeigt eine neue Version, ein Klick darauf die Neuerungen und die Schritte. Beende das Studio immer vor dem Aktualisieren. Passen Seite und Studio nicht zusammen, erscheint oben ein Hinweis, und der Editor sichert deine Änderungen im Browser, bis du neu gestartet hast. Vor dem ersten Start einer neuen Version werden Bibliotheken und Projekte nach backups kopiert."
            },
            {
              h: "Diagnose speichern",
              p: "Erzeugt ein lokales ZIP-Archiv mit Studio- und ComfyUI-Logs, Paketversionen, Systeminfos und Einstellungen. HuggingFace-Tokens, Prompts, Bilder und Videos sind nicht enthalten, und dein Benutzername wird anonymisiert."
            }
          ]
        }
      ]
    },
    en: {
      ui: {
        toc: "Chapters",
        all: "All search matches",
        go_tab: "Open tab",
        hits: n => `${n} ${n === 1 ? "match" : "matches"}`,
        no_hits: "No matching sections found.",
        shortcut_hint: "Tip: Press F1 anytime to open the manual, and Esc to close it."
      },
      chapters: [
        {
          id: "start",
          icon: "✦",
          title: "Getting Started",
          lead: "Reat's Video Studio runs locally on your machine (127.0.0.1:8190 by default) and manages ComfyUI in the background (port 8189 by default). You can change both ports in Settings.",
          sections: [
            {
              h: "ComfyUI & Resource Meters",
              p: "The top right shows the ComfyUI server status along with live VRAM and RAM usage. ComfyUI starts automatically on the first job, or manually via the Start button. Use 'Free VRAM' to unload models when idle."
            },
            {
              h: "Recommended First Steps",
              ul: [
                "Start with a short test clip (5 seconds, 768x448) to see how fast your machine renders.",
                "Run the Limit Tester once to find the longest clip and highest resolution your hardware handles reliably.",
                "Use the expand arrow in the right panel to switch to a multi-column layout with less scrolling.",
                "Form inputs are auto-saved as drafts; open 'Drafts' to name or restore snapshots."
              ]
            },
            {
              h: "Navigation & Shortcuts",
              p: "Press Alt+1 through Alt+6 to switch between the six tabs. Click the keyboard icon (or press ?) to view shortcuts for the current view; use the pin icon to keep the cheat sheet floating."
            }
          ]
        },
        {
          id: "create",
          icon: "▶",
          title: "Video Studio",
          tab: "create",
          lead: "Generate videos with LTX 2.3 across five modes, including audio sync, pose control, and upscaling.",
          sections: [
            {
              h: "The Five Modes",
              cards: [
                { k: "T2V (Text to Video)", v: "Creates a video clip purely from your text prompt." },
                { k: "I2V (Image to Video)", v: "Animates a start image. Works great with images from the Image Studio." },
                { k: "FLF (First & Last Frame)", v: "Transitions smoothly from a start frame to a target end frame." },
                { k: "Continue", v: "Extends an existing clip seamlessly from its last frame." },
                { k: "A2V (Audio to Video)", v: "Generates video driven by a selected audio segment or beat." }
              ]
            },
            {
              h: "Audio to Video (A2V) & Waveform",
              p: "In A2V mode, select an exact start time and duration on the waveform, preview loops, or send an audio range straight from the Editor playhead or beat grid. In seconds mode, the studio trims the output to match the exact audio duration for seamless looping."
            },
            {
              h: "Keyframes & Pose Control",
              p: "Attach up to 12 keyframes at specific frame indices for precise composition. With OpenPose pose control, you can guide body, hand, and face poses or detect poses directly from existing images and videos."
            },
            {
              h: "Queue & A/B Compare",
              p: "Jobs run sequentially in the queue to keep VRAM and RAM predictable. Use the compare tray in the center pane to play multiple takes of the same prompt side by side and inspect parameter differences."
            }
          ]
        },
        {
          id: "images",
          icon: "◈",
          title: "Image Studio",
          tab: "images",
          lead: "Generate and edit images with FLUX.2 Klein, reference images, pose control, Face Swap, and upscalers.",
          sections: [
            {
              h: "Generation & Reference Images",
              p: "Pick a FLUX model, resolution, step count, and optional seed. Reference images let you carry over style, composition, or subjects from library items or uploads."
            },
            {
              h: "Face Swap & Restoration",
              p: "Replace faces using one or more source images, then restore fine details with GFPGAN or CodeFormer, apply color matching, and optionally upscale."
            },
            {
              h: "Image Library & Reuse",
              p: "Organize generated and uploaded images into categories, add tags and ratings, and send any image with one click to Video Studio or the Editor."
            }
          ]
        },
        {
          id: "media",
          icon: "▤",
          title: "Media Library & Lineage",
          tab: "media",
          lead: "Central hub for all videos, images, and audio clips with filters, ratings, and full origin tracking.",
          sections: [
            {
              h: "Search, Filters & Stacks",
              p: "Filter by mode, orientation, rating (favorites, unrated, hidden), and text search in the sidebar or Media Library. Takes sharing the same prompt and inputs can be grouped into stacks."
            },
            {
              h: "Lineage Tree",
              p: "The chain icon or lineage view visualizes how every clip or image was created, showing source images, audio slices, parent clips, and editor projects."
            },
            {
              h: "Music Import",
              p: "Import songs from the music models in ComfyUI (MiniMax, YuE2) into your audio library and analyze BPM and beat grids."
            }
          ]
        },
        {
          id: "editor",
          icon: "✂",
          title: "Editor",
          tab: "editor",
          lead: "Multi-track timeline with beat grid snapping, multi-clip tiles, keyframe curves, transitions, and MP4 export.",
          sections: [
            {
              h: "Timeline & Beat Grid",
              p: "Drag videos, images, audio clips, or title clips onto video and audio tracks. Enable the beat grid (bar, 1/2, 1/4, 1/8, 1/16, triplets) to snap cuts and clip edges to the rhythm."
            },
            {
              h: "Audio Sync & Playhead Generation",
              p: "Send any timeline range or playhead position to Video Studio as an A2V audio source. When inserting finished A2V clips, the Editor recognizes their audio origin and offers to place them in frame-accurate sync."
            },
            {
              h: "Inspector, Curves & Tiles",
              ul: [
                "Adjust position, scale, crop, rotation, opacity, border, shadow, and corner radius in the inspector.",
                "Animate parameters over time with keyframe curves (linear, bezier, hold).",
                "Arrange clips on stacked tracks into clean multi-clip tile layouts.",
                "Add video transitions (fade, dissolve, wipe, slide, zoom) and audio crossfades between adjacent clips."
              ]
            },
            {
              h: "Proxies & Export",
              p: "Generate lightweight proxy clips for smooth playback on heavy timelines. Export renders all tracks, curves, and the 48 kHz audio mix via FFmpeg to MP4 (or a fast preview / range render) and adds it to your video library."
            }
          ]
        },
        {
          id: "tester",
          icon: "◔",
          title: "Limit Tester",
          tab: "tester",
          lead: "Benchmarks which resolutions and clip lengths run safely on your GPU and system RAM.",
          sections: [
            {
              h: "Planning & Running Sweeps",
              p: "Choose target resolutions, frame counts, and failure handling. The tester logs wall time, peak VRAM, peak RAM, and swap usage for each run."
            },
            {
              h: "RAM Guard & Advisor",
              p: "If free system RAM drops below the configured threshold, the RAM guard interrupts the job before the system locks up. Measured limits feed directly into the Video Studio Advisor risk assessment."
            },
            {
              h: "Export",
              p: "Export results as CSV or JSON and compare historical benchmark runs."
            }
          ]
        },
        {
          id: "settings",
          icon: "⚙",
          title: "Settings & Diagnostics",
          tab: "settings",
          lead: "Cleanup rules, trash recovery, .env configuration, and privacy-safe diagnostics export.",
          sections: [
            {
              h: "Cleanup Rules & Trash",
              p: "Set after how many days (1 to 365) unused uploads, helper files in ComfyUI/input, editor proxies and the studio trash are cleaned up, and how many history entries are kept. \"Don't delete automatically\" or \"Keep all\" switches a rule off completely. Deleted media can go to the trash first so you can restore or purge items later."
            },
            {
              h: "Environment (.env) Editor",
              p: "Adjust paths (ComfyUI, Python, FFmpeg, model search paths) and ports directly in the UI. Active OS environment variables take precedence and are clearly marked."
            },
            {
              h: "Open the Installer (Windows & Linux)",
              p: "\"Open installer\" starts install.bat (Windows) or install.sh (Linux) in a new window, for example to repair the venv, add models or change paths. Close the studio first when you change Python, otherwise the installer refuses to rebuild the venv. On Linux the button needs a desktop with a terminal; without one (SSH, WSL without windows) run ./install.sh yourself in the studio folder and open the address it prints in your browser."
            },
            {
              h: "Update the Studio",
              p: "A dot at the version number at the bottom left shows a new version; click it for the notes and the steps. Always close the studio before you update. If the page and the studio do not match, a note appears at the top and the editor keeps your changes in the browser until you have restarted. Before a new version starts for the first time, libraries and projects are copied to backups."
            },
            {
              h: "Save Diagnostics",
              p: "Creates a local ZIP with studio and ComfyUI logs, package versions, system info, and settings. HuggingFace tokens, prompts, images, and videos are excluded, and your username is anonymized."
            }
          ]
        }
      ]
    }
  };

  let curId = "start";
  let query = "";
  const $ = id => document.getElementById(id);

  function data() {
    const lang = typeof I18N !== "undefined" && I18N.lang ? I18N.lang() : "en";
    return DATA[lang] || DATA.en;
  }

  function chapterForTab(tab) {
    const map = { create: "create", images: "images", media: "media", editor: "editor", tester: "tester", settings: "settings" };
    return map[tab] || "start";
  }

  function renderSection(s) {
    let html = `<section class="man-sec"><h4>${esc(s.h)}</h4>`;
    if (s.p) html += `<p>${esc(s.p)}</p>`;
    if (s.ul) html += `<ul>${s.ul.map(li => `<li>${esc(li)}</li>`).join("")}</ul>`;
    if (s.cards) {
      html += `<div class="man-cards">${s.cards.map(c => `<div class="man-card"><b>${esc(c.k)}</b><span>${esc(c.v)}</span></div>`).join("")}</div>`;
    }
    return html + `</section>`;
  }

  function matches(sec, q) {
    const hay = [sec.h, sec.p || "", ...(sec.ul || []), ...((sec.cards || []).flatMap(c => [c.k, c.v]))].join(" ").toLowerCase();
    return hay.includes(q);
  }

  function render() {
    const d = data();
    const q = query.trim().toLowerCase();
    const nav = $("man_nav");
    const body = $("man_body");
    if (!nav || !body) return;

    nav.innerHTML = `<div class="lbl">${esc(d.ui.toc)}</div>` + d.chapters.map(ch =>
      `<button type="button" class="man-nav-btn${!q && ch.id === curId ? " on" : ""}" data-ch="${esc(ch.id)}"><span>${esc(ch.icon)}</span><b>${esc(ch.title)}</b></button>`
    ).join("");
    nav.querySelectorAll(".man-nav-btn").forEach(btn => {
      btn.onclick = () => {
        curId = btn.dataset.ch;
        if (query) { query = ""; if ($("man_q")) $("man_q").value = ""; }
        render();
        body.scrollTop = 0;
      };
    });

    if (q) {
      const hits = [];
      for (const ch of d.chapters) {
        const secs = ch.sections.filter(s => matches(s, q) || ch.title.toLowerCase().includes(q) || ch.lead.toLowerCase().includes(q));
        if (secs.length) hits.push({ ch, secs });
      }
      const total = hits.reduce((n, g) => n + g.secs.length, 0);
      if (!total) {
        body.innerHTML = `<div class="empty">${esc(d.ui.no_hits)}</div>`;
        return;
      }
      body.innerHTML = `<div class="man-search-meta">${esc(d.ui.all)} · <b>${esc(d.ui.hits(total))}</b></div>` +
        hits.map(({ ch, secs }) =>
          `<div class="man-group"><div class="man-head"><h3>${esc(ch.icon)} ${esc(ch.title)}</h3>${ch.tab ? `<button type="button" class="btn sm ghost man-go" data-tab="${esc(ch.tab)}">${esc(d.ui.go_tab)} →</button>` : ""}</div>${secs.map(renderSection).join("")}</div>`
        ).join("");
    } else {
      const ch = d.chapters.find(c => c.id === curId) || d.chapters[0];
      curId = ch.id;
      body.innerHTML = `<div class="man-head"><h3>${esc(ch.icon)} ${esc(ch.title)}</h3>${ch.tab ? `<button type="button" class="btn sm ghost man-go" data-tab="${esc(ch.tab)}">${esc(d.ui.go_tab)} →</button>` : ""}</div>`
        + `<p class="man-lead">${esc(ch.lead)}</p>`
        + ch.sections.map(renderSection).join("")
        + `<div class="man-foot-tip">${esc(d.ui.shortcut_hint)}</div>`;
    }

    body.querySelectorAll(".man-go").forEach(btn => {
      btn.onclick = () => {
        const tab = btn.dataset.tab;
        const m = $("m_manual");
        if (m) m.hidden = true;
        if (tab && typeof App !== "undefined" && App.setTab) App.setTab(tab);
      };
    });
  }

  function open(tabOrChapter) {
    const m = $("m_manual");
    if (!m) return;
    if (tabOrChapter) curId = chapterForTab(tabOrChapter);
    else if (typeof App !== "undefined" && App.tab) curId = chapterForTab(App.tab());
    render();
    m.hidden = false;
    const inp = $("man_q");
    if (inp) setTimeout(() => inp.focus(), 20);
  }

  function init() {
    const inp = $("man_q");
    const clr = $("man_q_clr");
    if (inp) {
      inp.oninput = () => {
        query = inp.value;
        if (clr) clr.hidden = !query;
        render();
      };
    }
    if (clr) {
      clr.onclick = () => {
        query = "";
        if (inp) { inp.value = ""; inp.focus(); }
        clr.hidden = true;
        render();
      };
    }
    window.addEventListener("vs:lang", () => {
      const m = $("m_manual");
      if (m && !m.hidden) render();
    });
  }

  return { init, open, render };
})();
