/* Renders the math and highlights the code of a saved note: the notes link to
 * it, it is copied into <notes-dir>/assets/ by the app. Do not edit the copy
 * there.
 *
 * KaTeX and highlight.js are loaded from a CDN, and only if the note needs
 * them: math if the text has a "$", highlighting if it has code with a
 * language. Code without one is shown as it is, not guessed. Their versions
 * are set here, once, not in every note.
 *
 * It also makes the table of contents, from the headings. */
(function () {
  var NPM = "https://cdn.jsdelivr.net/npm/";
  var GH = "https://cdn.jsdelivr.net/gh/";
  var KATEX = NPM + "katex@0.16.11/dist/";
  var HLJS = GH + "highlightjs/cdn-release@11.9.0/build/";

  var main = document.querySelector("main");
  if (!main) { return; }

  /* The table of contents: a link for each heading, in a box at the top right
   * of wide pages (see page.css). The headings get an id from their text. */
  var headings = Array.prototype.filter.call(
      main.querySelectorAll("h1, h2, h3"),
      function (h) { return h.textContent.trim() !== ""; });
  if (headings.length) {
    var nav = document.createElement("nav");
    nav.className = "toc";
    var title = document.createElement("div");
    title.className = "toc-title";
    title.textContent = "Contents";
    nav.appendChild(title);
    headings.forEach(function (h) {
      var slug = h.textContent.toLowerCase().replace(/[^a-z0-9]+/g, "-")
                              .replace(/^-|-$/g, "") || "section";
      var id = slug;
      for (var n = 2; document.getElementById(id); n++) { id = slug + "-" + n; }
      h.id = id;
      var link = document.createElement("a");
      link.href = "#" + id;
      link.className = "toc-" + h.tagName.toLowerCase();
      link.textContent = h.textContent.trim();
      nav.appendChild(link);
    });
    document.body.appendChild(nav);
  }

  function style(href, media) {
    var link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    if (media) { link.media = media; }
    document.head.appendChild(link);
  }

  /* Resolves when the script is loaded, or has failed (e.g. offline) */
  function script(src) {
    return new Promise(function (resolve) {
      var el = document.createElement("script");
      el.src = src;
      el.onload = resolve;
      el.onerror = resolve;
      document.head.appendChild(el);
    });
  }

  if (/\$/.test(main.textContent)) {
    style(KATEX + "katex.min.css");
    script(KATEX + "katex.min.js").then(function () {
      return script(KATEX + "contrib/auto-render.min.js");
    }).then(function () {
      if (!window.renderMathInElement) { return; }
      renderMathInElement(main, {
        delimiters: [
          {left: "$$", right: "$$", display: true},
          {left: "$", right: "$", display: false}
        ],
        ignoredTags: ["script", "style", "textarea", "pre", "code"]
      });
    });
  }

  var code = 'pre code[class*="language-"]';
  if (main.querySelector(code)) {
    style(HLJS + "styles/github.min.css", "(prefers-color-scheme: light)");
    style(HLJS + "styles/github-dark.min.css", "(prefers-color-scheme: dark)");
    script(HLJS + "highlight.min.js").then(function () {
      if (!window.hljs) { return; }
      main.querySelectorAll(code).forEach(function (el) {
        hljs.highlightElement(el);
      });
    });
  }
})();
