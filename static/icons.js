/* Line icons for the places where the system would draw a coloured emoji: same weight and colour as the text around them.
   Icon("trash") -> SVG markup; static markup uses <span data-ic="trash"></span>; menu items use icon: "svg:trash". */
const Icon = (() => {
  const P = {
    trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5",
    link: "M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1",
    magnet: "M5 4h5v8a2 2 0 0 0 4 0V4h5v8a7 7 0 0 1-14 0zM5 8h5M14 8h5",
    lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
    eye: "M2 12s3.5-6 10-6 10 6 10 6-3.500 6-10 6-10-6-10-6zM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
    search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM16 16l5 5",
    follow: "M12 3v18M2 12h6M5.5 9.5 8 12l-2.5 2.5M22 12h-6M18.5 9.5 16 12l2.5 2.5",
    repeat: "M17 3l3 3-3 3M4 11V9a3 3 0 0 1 3-3h13M7 21l-3-3 3-3M20 13v2a3 3 0 0 1-3 3H4",
    save: "M5 4h11l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6",
    sound: "M4 9h4l5-4v14l-5-4H4zM16.5 8.5a5 5 0 0 1 0 7",
    mute: "M4 9h4l5-4v14l-5-4H4zM16 9.5l5 5M21 9.5l-5 5",
    pin: "M9 3h6l-1 6 3 3v2H7v-2l3-3zM12 14v7",
    mic: "M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v3",
    paste: "M9 5H6v16h12V5h-3M9 3h6v4H9z",
  };
  const svg = n => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${P[n] || ""}"/></svg>`;
  document.querySelectorAll("[data-ic]").forEach(el => { el.innerHTML = svg(el.dataset.ic); });
  svg.path = n => new Path2D(P[n] || "");        // for canvases (24 x 24 grid)
  return svg;
})();
