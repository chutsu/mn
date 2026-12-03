"use strict";

/* mn: the editor. Every block is a row in #editor, the DOM is the
 * source of truth while editing and `collect()` reads it back into blocks. */

var TEXT_TYPES = ["paragraph", "h1", "h2", "h3", "bullet", "number", "todo", "quote"];
var MENU_ITEMS = [
  {type: "paragraph", label: "Text", icon: "T", keys: "text paragraph plain"},
  {type: "h1", label: "Heading 1", icon: "H1", keys: "heading title h1 #"},
  {type: "h2", label: "Heading 2", icon: "H2", keys: "heading h2 ##"},
  {type: "h3", label: "Heading 3", icon: "H3", keys: "heading h3 ###"},
  {type: "bullet", label: "Bulleted list", icon: "•", keys: "bullet list ul -"},
  {type: "number", label: "Numbered list", icon: "1.", keys: "number list ol"},
  {type: "todo", label: "To-do list", icon: "☐", keys: "todo task checkbox"},
  {type: "quote", label: "Quote", icon: "“", keys: "quote blockquote"},
  {type: "code", label: "Code", icon: "</>", keys: "code snippet"},
  {type: "math", label: "Math (LaTeX)", icon: "Σ", keys: "math latex equation formula"},
  {type: "image", label: "Image", icon: "▣", keys: "image picture photo"},
  {type: "divider", label: "Divider", icon: "—", keys: "divider line hr ---"},
  {type: "pagelink", action: true, label: "Link to page", icon: "[[",
   keys: "link page note reference wiki"}
];
var SHORTCUTS = {
  "#": "h1", "##": "h2", "###": "h3", "-": "bullet", "*": "bullet",
  "1.": "number", "[]": "todo", ">": "quote"
};
var SAVE_DELAY = 700;

var $ = function (sel) { return document.querySelector(sel); };
var editor = $("#editor");
var titleInput = $("#title");
var statusEl = $("#status");
var toolbar = $("#toolbar");
var menuEl = $("#menu");
var fileInput = $("#file-input");
var toc = $("#toc");

var current = null;      // id of the open note
var dirty = false;
var titleChanged = false;   // The title was edited since it was last saved
var titleEditing = false;   // The title field has the focus
var committedTitle = "";    // The title the last time it was done: the links to
                            // the page have it, the server updates their text
var renamed = {};           // Old id -> new id, for the saves that are queued
var saveTimer = null;
var saving = Promise.resolve();
var menuState = null;    // {row, sel, items, insert}
var dragRow = null;

/*****************************************************************************
 * API
 ****************************************************************************/

function api(method, url, body) {
  var opts = {method: method, headers: {}};
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  return fetch(url, opts).then(function (res) {
    return res.json().then(function (data) {
      if (!res.ok) { throw new Error(data.error || res.statusText); }
      return data;
    });
  });
}

function uploadImage(file) {
  var name = file.name || "image.png";
  if (!/\.[A-Za-z0-9]+$/.test(name)) {
    name += "." + (file.type.split("/")[1] || "png").replace("jpeg", "jpg");
  }
  return fetch("/api/upload", {
    method: "POST",
    headers: {"X-Filename": encodeURIComponent(name)},
    body: file
  }).then(function (res) {
    return res.json().then(function (data) {
      if (!res.ok) { throw new Error(data.error || res.statusText); }
      return data.src;
    });
  });
}

/*****************************************************************************
 * Rows
 ****************************************************************************/

function el(tag, cls, attrs) {
  var node = document.createElement(tag);
  if (cls) { node.className = cls; }
  for (var key in (attrs || {})) { node.setAttribute(key, attrs[key]); }
  return node;
}

function editable(html, placeholder) {
  var node = el("div", "editable", {contenteditable: "true", spellcheck: "true"});
  if (placeholder) { node.setAttribute("data-placeholder", placeholder); }
  node.innerHTML = html || "";
  return node;
}

function autosize(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = textarea.scrollHeight + "px";
}

function renderMath(row) {
  var src = row.querySelector("textarea").value.trim();
  var out = row.querySelector(".math-preview");
  out.textContent = "";
  if (!src) { return; }
  if (!window.katex) { return; }
  try {
    window.katex.render(src, out, {displayMode: true, throwOnError: true});
  } catch (err) {
    var msg = el("div", "err");
    msg.textContent = String(err.message || err).replace(/^KaTeX parse error: /, "");
    out.textContent = "";
    out.appendChild(msg);
  }
}

function buildContent(block) {
  var content = el("div", "content");
  var type = block.type;

  if (TEXT_TYPES.indexOf(type) >= 0) {
    if (type === "bullet" || type === "number") {
      content.appendChild(el("span", "marker"));
    } else if (type === "todo") {
      var marker = el("span", "marker");
      var box = el("input", "", {type: "checkbox"});
      box.checked = !!block.checked;
      marker.appendChild(box);
      content.appendChild(marker);
    }
    var placeholders = {h1: "Heading 1", h2: "Heading 2", h3: "Heading 3",
                        bullet: "List", number: "List", todo: "To-do", quote: "Quote"};
    content.appendChild(editable(block.html, placeholders[type] || ""));
  } else if (type === "code") {
    var lang = el("input", "lang", {placeholder: "language (optional)",
                                    spellcheck: "false", list: "code-languages"});
    lang.value = block.lang || "";
    var code = el("textarea", "code", {spellcheck: "false", rows: "1"});
    code.value = block.text || "";
    content.appendChild(lang);
    content.appendChild(code);
  } else if (type === "math") {
    var tex = el("textarea", "tex", {spellcheck: "false", rows: "1",
                                     placeholder: "LaTeX, e.g. e^{i\\pi} + 1 = 0"});
    tex.value = block.text || "";
    content.appendChild(tex);
    content.appendChild(el("div", "math-preview"));
  } else if (type === "image") {
    var fig = el("figure");
    fig.setAttribute("data-src", block.src || "");
    fillImage(fig, block.src || "");
    var cap = el("figcaption");
    // "Figure 1:", set by renumber(). Not part of the caption, it is not saved
    var label = el("span", "fig-label", {contenteditable: "false"});
    cap.appendChild(label);
    cap.appendChild(editable(block.html, "Add a caption\u2026"));
    fig.appendChild(cap);
    content.appendChild(fig);
  } else if (type === "divider") {
    content.appendChild(el("hr"));
  }
  return content;
}

function fillImage(fig, src) {
  var old = fig.querySelector("img, .image-empty");
  if (old) { old.remove(); }
  fig.setAttribute("data-src", src);
  var node;
  if (src) {
    node = el("img");
    // The notes are served under /n/, the saved src is relative to the note
    node.src = /^(images|assets)\//.test(src) ? "/n/" + src : src;
    node.alt = "";
  } else {
    node = el("div", "image-empty");
    node.textContent = "▣  Add an image: click, paste or drop one";
    node.addEventListener("click", function () { pickImage(fig.closest(".block")); });
  }
  fig.insertBefore(node, fig.firstChild);
}

function createRow(block) {
  var row = el("div", "block");
  row.setAttribute("data-type", block.type);
  var gutter = el("div", "gutter");
  var add = el("span", "add");
  add.textContent = "+";
  add.title = "Add a block below";
  var handle = el("span", "handle", {draggable: "true"});
  handle.textContent = "⋮⋮";
  handle.title = "Drag to move, click for options";
  gutter.appendChild(add);
  gutter.appendChild(handle);
  row.appendChild(gutter);
  row.appendChild(buildContent(block));
  if (block.type === "todo" && block.checked) { row.classList.add("checked"); }
  return row;
}

function readBlock(row) {
  var type = row.getAttribute("data-type");
  var block = {type: type};
  if (TEXT_TYPES.indexOf(type) >= 0) {
    var ed = row.querySelector(".editable");
    block.html = cleanHtml(ed);
    if (type === "todo") { block.checked = row.querySelector("input").checked; }
  } else if (type === "code") {
    block.lang = row.querySelector(".lang").value.trim();
    block.text = row.querySelector("textarea").value;
  } else if (type === "math") {
    block.text = row.querySelector("textarea").value;
  } else if (type === "image") {
    block.src = row.querySelector("figure").getAttribute("data-src") || "";
    block.html = cleanHtml(row.querySelector(".editable"));
  }
  return block;
}

/* The html of an editable, empty if it only has the <br> that browsers leave */
function cleanHtml(node) {
  if (node.textContent === "" && !node.querySelector("img")) { return ""; }
  return node.innerHTML.replace(/(<br>)+$/, "");
}

function collect() {
  return Array.prototype.map.call(editor.querySelectorAll(".block"), readBlock);
}

function rows() { return Array.prototype.slice.call(editor.querySelectorAll(".block")); }

/* Number the list items, and the figures: the images that have a caption are
 * "Figure 1:", "Figure 2:" and so on, in the order of the page. The saved page
 * numbers them the same way (css counters), see `PAGE_TEMPLATE`. */
function renumber() {
  var n = 0;
  var figure = 0;
  rows().forEach(function (row) {
    var type = row.getAttribute("data-type");
    if (type === "number") {
      n += 1;
      row.querySelector(".marker").setAttribute("data-index", String(n));
    } else {
      n = 0;
    }
    if (type === "image") { figure = labelFigure(row, figure); }
  });
}

/* Set the label of an image, `figure` images have a caption before it. Returns
 * the number of figures including this one. An empty caption has no number,
 * but it takes the next one while it is being typed in, so that the figures
 * after it do not have the same number. */
function labelFigure(row, figure) {
  var caption = row.querySelector("figcaption .editable");
  var label = row.querySelector(".fig-label");
  if (!caption || !label) { return figure; }
  var numbered = caption.textContent !== "" || document.activeElement === caption;
  if (numbered) { figure += 1; }
  label.textContent = numbered ? "Figure " + figure + ":" : "";
  return figure;
}

function setBlocks(blocks) {
  editor.textContent = "";
  (blocks.length ? blocks : [{type: "paragraph", html: ""}]).forEach(function (b) {
    editor.appendChild(createRow(b));
  });
  afterStructureChange();
  rows().forEach(function (row) { initRow(row); });
  markBrokenLinks();
}

function initRow(row) {
  row.querySelectorAll("textarea").forEach(autosize);
  if (row.getAttribute("data-type") === "math") {
    renderMath(row);
    collapseMath(row);
  }
}

/* A math block shows only the equation once it is done: the LaTeX is hidden
 * until the block is clicked. It stays open while it is empty, has an error,
 * or could not be rendered, since there would be nothing to see or fix it by. */
function collapseMath(row) {
  var rendered = !!row.querySelector(".math-preview .katex");
  var empty = row.querySelector("textarea").value.trim() === "";
  row.classList.toggle("collapsed", rendered && !empty);
}

function expandMath(row) {
  row.classList.remove("collapsed");
  var area = row.querySelector("textarea");
  autosize(area);
  area.focus();
  area.setSelectionRange(area.value.length, area.value.length);
}

function afterStructureChange() {
  renumber();
  renderToc();
}

function insertRowAfter(ref, block, focus) {
  var row = createRow(block);
  if (ref) { ref.after(row); } else { editor.appendChild(row); }
  initRow(row);
  afterStructureChange();
  if (focus !== false) { focusRow(row, false); }
  markDirty();
  return row;
}

function removeRow(row, focusPrev) {
  var prev = row.previousElementSibling;
  var next = row.nextElementSibling;
  row.remove();
  if (!editor.querySelector(".block")) {
    insertRowAfter(null, {type: "paragraph", html: ""});
    return;
  }
  afterStructureChange();
  var target = focusPrev ? (prev || next) : (next || prev);
  if (target) { focusRow(target, focusPrev && !!prev); }
  markDirty();
}

/* Turn a row into another type, keeping its text if it has some */
function htmlToPlain(html) {
  // An inert document: nothing in the html is run
  return new DOMParser().parseFromString(html || "", "text/html").body.textContent;
}

/* The text of a block as inline html and as plain text, whatever its type */
function blockText(block) {
  if (block.type === "code" || block.type === "math") {
    return {html: escapeHtml(block.text || ""), plain: block.text || ""};
  }
  return {html: block.html || "", plain: htmlToPlain(block.html)};
}

/* Turn a row into another type, keeping its text: the code of a code block
 * becomes the text of a paragraph, the text of a paragraph becomes code, and
 * the caption of an image is kept. */
function convertRow(row, type, extra) {
  var old = readBlock(row);
  if (old.type === type && !extra) { return row; }
  var text = blockText(old);
  var block = {type: type};
  if (TEXT_TYPES.indexOf(type) >= 0) {
    block.html = text.html;
    if (type === "todo") { block.checked = !!old.checked; }
  } else if (type === "code") {
    block.text = text.plain;
    block.lang = old.lang || "";
  } else if (type === "math") {
    block.text = text.plain;
  } else if (type === "image") {
    block.html = text.html;
  }
  for (var key in (extra || {})) { block[key] = extra[key]; }
  var fresh = createRow(block);
  row.replaceWith(fresh);
  initRow(fresh);
  afterStructureChange();
  markDirty();
  if (type === "image" && !block.src) { pickImage(fresh); }
  else { focusRow(fresh, false); }
  return fresh;
}

/*****************************************************************************
 * Focus and caret
 ****************************************************************************/

function focusTarget(row) {
  return row.querySelector(".editable, textarea, .lang");
}

function focusRow(row, atEnd) {
  row.classList.remove("collapsed");   // A hidden textarea cannot take the focus
  var target = row.querySelector(".editable") || row.querySelector("textarea");
  if (!target) {
    // A divider or an image without caption: focus the next one
    var next = atEnd ? row.previousElementSibling : row.nextElementSibling;
    if (next) { focusRow(next, atEnd); }
    return;
  }
  target.focus();
  if (target.tagName === "TEXTAREA") {
    var pos = atEnd ? target.value.length : 0;
    target.setSelectionRange(pos, pos);
  } else {
    placeCaret(target, atEnd);
  }
}

function placeCaret(node, atEnd) {
  var range = document.createRange();
  range.selectNodeContents(node);
  range.collapse(!atEnd);
  var sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
}

function caretRange(node) {
  var sel = window.getSelection();
  if (!sel.rangeCount || !node.contains(sel.anchorNode)) { return null; }
  return sel.getRangeAt(0);
}

function caretAtStart(node) {
  var sel = window.getSelection();
  var r = caretRange(node);
  if (!r || !sel.isCollapsed) { return false; }
  var probe = document.createRange();
  probe.selectNodeContents(node);
  probe.setEnd(r.startContainer, r.startOffset);
  return probe.toString().length === 0;
}

function caretAtEnd(node) {
  var sel = window.getSelection();
  var r = caretRange(node);
  if (!r || !sel.isCollapsed) { return false; }
  var probe = document.createRange();
  probe.selectNodeContents(node);
  probe.setStart(r.endContainer, r.endOffset);
  return probe.toString().length === 0;
}

/* Is the caret on the first (up) or last (down) line of the editable */
function caretOnEdgeLine(node, up) {
  var r = caretRange(node);
  if (!r) { return true; }
  var probe = r.cloneRange();
  probe.collapse(true);
  var rect = probe.getClientRects()[0];
  if (!rect) { return true; }
  var box = node.getBoundingClientRect();
  var lh = parseFloat(getComputedStyle(node).lineHeight) || 24;
  return up ? (rect.top - box.top) < lh * 0.9 : (box.bottom - rect.bottom) < lh * 0.9;
}

/* Cut everything after the caret out of the editable, returns it as html */
function cutAfterCaret(node) {
  var r = caretRange(node);
  if (!r) { return ""; }
  if (!r.collapsed) { r.deleteContents(); }
  var tail = document.createRange();
  tail.setStart(r.endContainer, r.endOffset);
  tail.setEnd(node, node.childNodes.length);
  var holder = document.createElement("div");
  holder.appendChild(tail.extractContents());
  return holder.innerHTML;
}

/*****************************************************************************
 * Keyboard
 ****************************************************************************/

function isTextBlock(row) {
  return !!row && TEXT_TYPES.indexOf(row.getAttribute("data-type")) >= 0;
}

editor.addEventListener("keydown", function (ev) {
  var target = ev.target;
  var row = target.closest(".block");
  if (!row) { return; }

  if (menuState && handleMenuKey(ev)) { return; }
  if (pageMenu && handlePageMenuKey(ev)) { return; }

  if (target.classList.contains("editable")) { return textKeydown(ev, row, target); }
  if (target.tagName === "TEXTAREA") { return areaKeydown(ev, row, target); }
});

function textKeydown(ev, row, ed) {
  var type = row.getAttribute("data-type");
  var mod = ev.ctrlKey || ev.metaKey;

  if (mod && !ev.shiftKey && !ev.altKey) {
    var key = ev.key.toLowerCase();
    if (key === "b") { ev.preventDefault(); return document.execCommand("bold"); }
    if (key === "i") { ev.preventDefault(); return document.execCommand("italic"); }
    if (key === "u") { ev.preventDefault(); return document.execCommand("underline"); }
    if (key === "e") { ev.preventDefault(); return toggleCode(); }
    if (key === "k") { ev.preventDefault(); return openLinkInput(); }
  }

  // The caption of an image has its own rules, it is not a text block
  if (type === "image") { return captionKeydown(ev, row, ed); }

  // Markdown shortcuts: "# " "- " "1. " "[] " "> "
  if (ev.key === " " && type === "paragraph") {
    var text = ed.textContent;
    if (SHORTCUTS[text] && caretAtEnd(ed)) {
      ev.preventDefault();
      ed.textContent = "";
      return void convertRow(row, SHORTCUTS[text]);
    }
  }

  if (ev.key === "Enter" && !ev.isComposing) {
    if (ev.shiftKey) {
      ev.preventDefault();
      return void document.execCommand("insertLineBreak");
    }
    ev.preventDefault();
    var raw = ed.textContent;
    if (type === "paragraph" && raw === "```") {
      ed.textContent = "";
      return void convertRow(row, "code");
    }
    if (type === "paragraph" && raw === "$$") {
      ed.textContent = "";
      return void convertRow(row, "math");
    }
    if (type === "paragraph" && raw === "---") {
      ed.textContent = "";
      var div = convertRow(row, "divider");
      return void insertRowAfter(div, {type: "paragraph", html: ""});
    }
    // An empty list item or quote ends the list
    if (type !== "paragraph" && raw === "" && type !== "h1" && type !== "h2" && type !== "h3") {
      return void convertRow(row, "paragraph");
    }
    var rest = cutAfterCaret(ed);
    var keep = (type === "bullet" || type === "number" || type === "todo") ? type : "paragraph";
    var fresh = insertRowAfter(row, {type: keep, html: rest, checked: false}, false);
    markDirty();
    return focusRow(fresh, false);
  }

  if (ev.key === "Backspace" && caretAtStart(ed)) {
    if (type !== "paragraph") {
      ev.preventDefault();
      return void convertRow(row, "paragraph");
    }
    var prev = row.previousElementSibling;
    if (!prev) { return; }
    ev.preventDefault();
    if (ed.textContent === "") { return removeRow(row, true); }
    if (isTextBlock(prev)) {
      var prevEd = prev.querySelector(".editable");
      var length = prevEd.textContent.length;
      prevEd.insertAdjacentHTML("beforeend", cleanHtml(ed));
      row.remove();
      afterStructureChange();
      markDirty();
      prevEd.focus();
      return setCaretOffset(prevEd, length);
    }
    return focusRow(prev, true);
  }

  if (ev.key === "Delete" && ed.textContent === "" && row.nextElementSibling) {
    ev.preventDefault();
    return removeRow(row, false);
  }

  if (ev.key === "ArrowUp" && !ev.shiftKey && caretOnEdgeLine(ed, true)) {
    var above = row.previousElementSibling;
    if (above) { ev.preventDefault(); focusRow(above, true); }
  }
  if (ev.key === "ArrowDown" && !ev.shiftKey && caretOnEdgeLine(ed, false)) {
    var below = row.nextElementSibling;
    if (below) { ev.preventDefault(); focusRow(below, false); }
  }
}

/* Keys in the caption of an image: Enter goes on to the next block, and the
 * keys that would turn the block into text or remove it do nothing, since the
 * image would be lost. The handle menu deletes an image. */
function captionKeydown(ev, row, ed) {
  if (ev.key === "Enter" && !ev.isComposing) {
    ev.preventDefault();
    if (ev.shiftKey) { return void document.execCommand("insertLineBreak"); }
    var next = row.nextElementSibling;
    if (next && isTextBlock(next)) { return focusRow(next, false); }
    return void insertRowAfter(row, {type: "paragraph", html: ""});
  }
  if ((ev.key === "Backspace" && caretAtStart(ed)) || (ev.key === "Delete" && caretAtEnd(ed))) {
    ev.preventDefault();
    return;
  }
  if (ev.key === "ArrowUp" && !ev.shiftKey && caretOnEdgeLine(ed, true) && row.previousElementSibling) {
    ev.preventDefault();
    focusRow(row.previousElementSibling, true);
  }
  if (ev.key === "ArrowDown" && !ev.shiftKey && caretOnEdgeLine(ed, false) && row.nextElementSibling) {
    ev.preventDefault();
    focusRow(row.nextElementSibling, false);
  }
}

/* Put the caret in the caption of an image block, to type one */
function focusCaption(row) {
  var cap = row.querySelector("figcaption .editable");
  if (cap) {
    cap.focus();
    placeCaret(cap, true);
  }
}

/* Put the caret after `offset` characters of the editable's text */
function setCaretOffset(node, offset) {
  var walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
  var left = offset;
  var text;
  while ((text = walker.nextNode())) {
    if (left <= text.length) {
      var r = document.createRange();
      r.setStart(text, left);
      r.collapse(true);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(r);
      return;
    }
    left -= text.length;
  }
  placeCaret(node, true);
}

function areaKeydown(ev, row, area) {
  var type = row.getAttribute("data-type");
  if (ev.key === "Tab" && type === "code") {
    ev.preventDefault();
    document.execCommand("insertText", false, "  ");
    return;
  }
  if (ev.key === "Enter" && (ev.shiftKey || ev.ctrlKey || ev.metaKey)) {
    // Leave the block: go to the next one, or add a paragraph after it
    ev.preventDefault();
    var next = row.nextElementSibling;
    if (next && isTextBlock(next)) { return focusRow(next, false); }
    return void insertRowAfter(row, {type: "paragraph", html: ""});
  }
  if (ev.key === "Escape") {
    ev.preventDefault();
    var after = row.nextElementSibling;
    return after ? focusRow(after, false) : void insertRowAfter(row, {type: "paragraph", html: ""});
  }
  if (ev.key === "Backspace" && area.value === "") {
    ev.preventDefault();
    return removeRow(row, true);
  }
  var atStart = area.selectionStart === 0 && area.selectionEnd === 0;
  var atEnd = area.selectionStart === area.value.length && area.selectionEnd === area.value.length;
  if (ev.key === "ArrowUp" && atStart && row.previousElementSibling) {
    ev.preventDefault();
    focusRow(row.previousElementSibling, true);
  }
  if (ev.key === "ArrowDown" && atEnd && row.nextElementSibling) {
    ev.preventDefault();
    focusRow(row.nextElementSibling, false);
  }
}

/*****************************************************************************
 * Input, slash menu
 ****************************************************************************/

editor.addEventListener("input", function (ev) {
  var target = ev.target;
  var row = target.closest(".block");
  if (!row) { return; }
  if (target.tagName === "TEXTAREA") {
    autosize(target);
    if (row.getAttribute("data-type") === "math") { renderMath(row); }
  }
  if (target.classList.contains("editable")) {
    updateSlashMenu(row, target);
    updatePageMenu(row, target);
    if (/^h[123]$/.test(row.getAttribute("data-type"))) { renderToc(); }
  }
  if (target.closest("figcaption")) { renumber(); }
  markDirty();
});

/* A caption gets its number once it has a text, and shows it when it is focused */
editor.addEventListener("focusin", function (ev) {
  if (ev.target.closest && ev.target.closest("figcaption")) { renumber(); }
});

editor.addEventListener("focusout", function (ev) {
  if (ev.target.closest && ev.target.closest("figcaption")) { renumber(); }
  var row = ev.target.closest ? ev.target.closest(".block") : null;
  if (row && row.getAttribute("data-type") === "math" && ev.target.tagName === "TEXTAREA") {
    renderMath(row);
    collapseMath(row);
  }
});

editor.addEventListener("change", function (ev) {
  var target = ev.target;
  if (target.type === "checkbox") {
    target.closest(".block").classList.toggle("checked", target.checked);
    markDirty();
  }
});

function updateSlashMenu(row, ed) {
  var match = /^\/([\w#-]*)$/.exec(ed.textContent);
  if (!match || row.getAttribute("data-type") !== "paragraph") {
    return closeMenu();
  }
  openMenu(row, match[1].toLowerCase(), false);
}

function menuItemsFor(query) {
  if (!query) { return MENU_ITEMS; }
  return MENU_ITEMS.filter(function (item) {
    return (item.label + " " + item.keys).toLowerCase().indexOf(query) >= 0;
  });
}

function openMenu(row, query, insert) {
  var items = menuItemsFor(query);
  var sel = menuState && menuState.row === row ? Math.min(menuState.sel, items.length - 1) : 0;
  menuState = {row: row, sel: Math.max(sel, 0), items: items, insert: insert};
  pageMenu = null;
  menuEl.textContent = "";
  if (!items.length) {
    var none = el("div", "none");
    none.textContent = "No results";
    menuEl.appendChild(none);
  }
  items.forEach(function (item, i) {
    var node = el("div", "item" + (i === menuState.sel ? " sel" : ""));
    var icon = el("span", "icon");
    icon.textContent = item.icon;
    var label = el("span");
    label.textContent = item.label;
    node.appendChild(icon);
    node.appendChild(label);
    node.addEventListener("mousedown", function (ev) {
      ev.preventDefault();
      chooseMenuItem(item);
    });
    menuEl.appendChild(node);
  });
  menuEl.hidden = false;
  var rect = row.getBoundingClientRect();
  var top = rect.bottom + 4;
  if (top + 340 > window.innerHeight) { top = Math.max(8, rect.top - 344); }
  menuEl.style.top = top + "px";
  menuEl.style.left = Math.min(rect.left + 40, window.innerWidth - 290) + "px";
}

function closeMenu() {
  menuState = null;
  pageMenu = null;
  menuEl.hidden = true;
}

function chooseMenuItem(item) {
  var row = menuState.row;
  closeMenu();
  var ed = row.querySelector(".editable");
  if (ed) { ed.textContent = ""; }
  if (item.type === "pagelink") {
    if (ed) {
      ed.textContent = "[[";
      placeCaret(ed, true);
      updatePageMenu(row, ed);
    }
    return;
  }
  if (item.type === "paragraph") { return focusRow(row, false); }
  convertRow(row, item.type);
}

/* Returns true if the key was used by the menu */
function handleMenuKey(ev) {
  var n = menuState.items.length;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    if (n) {
      menuState.sel = (menuState.sel + (ev.key === "ArrowDown" ? 1 : n - 1)) % n;
      openMenu(menuState.row, menuQuery(), menuState.insert);
    }
    return true;
  }
  if (ev.key === "Enter" || ev.key === "Tab") {
    ev.preventDefault();
    if (n) { chooseMenuItem(menuState.items[menuState.sel]); } else { closeMenu(); }
    return true;
  }
  if (ev.key === "Escape") {
    ev.preventDefault();
    closeMenu();
    return true;
  }
  return false;
}

function menuQuery() {
  var ed = menuState.row.querySelector(".editable");
  var match = ed ? /^\/([\w#-]*)$/.exec(ed.textContent) : null;
  return match ? match[1].toLowerCase() : "";
}

document.addEventListener("mousedown", function (ev) {
  if ((menuState || pageMenu || linkMenu) && !menuEl.contains(ev.target) &&
      ev.target !== $("#link-input")) {
    closeMenu();
    linkMenu = null;
  }
});

/*****************************************************************************
 * Gutter: add, drag, options
 ****************************************************************************/

editor.addEventListener("click", function (ev) {
  var row = ev.target.closest(".block");
  if (!row) { return; }
  var anchor = ev.target.closest("a");
  if (anchor) {
    // A click edits the text of a link, only Ctrl+click (Cmd on a Mac) follows it
    ev.preventDefault();
    if (ev.ctrlKey || ev.metaKey) { followLink(anchor.getAttribute("href")); }
    return;
  }
  if (row.classList.contains("collapsed") && ev.target.closest(".math-preview")) {
    return expandMath(row);
  }
  if (ev.target.tagName === "IMG") { return focusCaption(row); }
  if (ev.target.classList.contains("add")) {
    var fresh = insertRowAfter(row, {type: "paragraph", html: ""});
    fresh.querySelector(".editable").textContent = "/";
    placeCaret(fresh.querySelector(".editable"), true);
    openMenu(fresh, "", true);
  } else if (ev.target.classList.contains("handle")) {
    showRowMenu(row, ev.target);
  }
});

function showRowMenu(row, anchor) {
  var existing = document.getElementById("row-menu");
  if (existing) { existing.remove(); }
  var box = el("div", "", {id: "row-menu"});
  var type = row.getAttribute("data-type");

  function addItem(icon, label, action) {
    var item = el("div", "item");
    var ic = el("span", "icon");
    ic.textContent = icon;
    var text = el("span");
    text.textContent = label;
    item.appendChild(ic);
    item.appendChild(text);
    item.addEventListener("click", function () { box.remove(); action(); });
    box.appendChild(item);
  }

  var heading = el("div", "label");
  heading.textContent = "Turn into";
  box.appendChild(heading);
  MENU_ITEMS.forEach(function (item) {
    if (item.type === type || item.action) { return; }
    addItem(item.icon, item.label, function () { convertRow(row, item.type); });
  });
  box.appendChild(el("div", "sep"));
  addItem("\u29c9", "Duplicate", function () { insertRowAfter(row, readBlock(row)); });
  addItem("\u00d7", "Delete", function () { removeRow(row, true); });

  document.body.appendChild(box);
  var rect = anchor.getBoundingClientRect();
  var top = rect.bottom + 4;
  if (top + box.offsetHeight > window.innerHeight - 8) {
    top = Math.max(8, window.innerHeight - 8 - box.offsetHeight);
  }
  box.style.top = top + "px";
  box.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - box.offsetWidth - 8)) + "px";
  setTimeout(function () {
    document.addEventListener("mousedown", function off(ev) {
      if (!box.contains(ev.target)) { box.remove(); }
      document.removeEventListener("mousedown", off);
    });
  });
}

editor.addEventListener("dragstart", function (ev) {
  if (!ev.target.classList || !ev.target.classList.contains("handle")) { return; }
  dragRow = ev.target.closest(".block");
  dragRow.classList.add("dragging");
  ev.dataTransfer.effectAllowed = "move";
  ev.dataTransfer.setData("text/plain", "");
  ev.dataTransfer.setDragImage(dragRow, 0, 0);
});

editor.addEventListener("dragend", function () {
  if (dragRow) { dragRow.classList.remove("dragging"); }
  dragRow = null;
  clearDropMarks();
});

function clearDropMarks() {
  rows().forEach(function (r) { r.classList.remove("drop-before", "drop-after"); });
}

function dropTarget(ev) {
  var row = ev.target.closest ? ev.target.closest(".block") : null;
  if (!row) { return null; }
  var rect = row.getBoundingClientRect();
  return {row: row, after: ev.clientY > rect.top + rect.height / 2};
}

editor.addEventListener("dragover", function (ev) {
  var hasFiles = ev.dataTransfer && Array.prototype.indexOf.call(ev.dataTransfer.types, "Files") >= 0;
  if (!dragRow && !hasFiles) { return; }
  ev.preventDefault();
  clearDropMarks();
  var t = dropTarget(ev);
  if (t && t.row !== dragRow) { t.row.classList.add(t.after ? "drop-after" : "drop-before"); }
});

editor.addEventListener("drop", function (ev) {
  var t = dropTarget(ev);
  var files = ev.dataTransfer ? Array.prototype.slice.call(ev.dataTransfer.files) : [];
  clearDropMarks();
  if (dragRow) {
    ev.preventDefault();
    if (t && t.row !== dragRow) {
      if (t.after) { t.row.after(dragRow); } else { t.row.before(dragRow); }
      afterStructureChange();
      markDirty();
    }
    return;
  }
  var images = files.filter(function (f) { return f.type.indexOf("image/") === 0; });
  if (images.length) {
    ev.preventDefault();
    addImages(images, t ? (t.after ? t.row : t.row.previousElementSibling) : lastRow());
  }
});

function lastRow() { var all = rows(); return all[all.length - 1] || null; }

/*****************************************************************************
 * Images and paste
 ****************************************************************************/

function pickImage(row) {
  fileInput.value = "";
  fileInput.onchange = function () {
    if (fileInput.files.length) { setRowImage(row, fileInput.files[0]); }
  };
  fileInput.click();
}

function setRowImage(row, file) {
  setStatus("Uploading…");
  uploadImage(file).then(function (src) {
    fillImage(row.querySelector("figure"), src);
    markDirty();
    focusCaption(row);
  }).catch(function (err) { setStatus("Upload failed: " + err.message, true); });
}

/* Add each image as a block after `ref` */
function addImages(files, ref) {
  var chain = Promise.resolve(ref);
  files.forEach(function (file) {
    chain = chain.then(function (after) {
      setStatus("Uploading…");
      return uploadImage(file).then(function (src) {
        return insertRowAfter(after, {type: "image", src: src, html: ""}, false);
      });
    });
  });
  chain.then(function (last) {
    if (last && last.getAttribute && last.getAttribute("data-type") === "image") {
      focusCaption(last);
    }
  }).catch(function (err) { setStatus("Upload failed: " + err.message, true); });
}

editor.addEventListener("paste", function (ev) {
  var data = ev.clipboardData;
  if (!data) { return; }
  var row = ev.target.closest ? ev.target.closest(".block") : null;

  var images = Array.prototype.filter.call(data.files || [], function (f) {
    return f.type.indexOf("image/") === 0;
  });
  if (images.length) {
    ev.preventDefault();
    addImages(images, row);
    return;
  }

  // Text is pasted as plain text, a line per paragraph
  if (ev.target.classList && ev.target.classList.contains("editable")) {
    ev.preventDefault();
    var lines = data.getData("text/plain").replace(/\r\n?/g, "\n").split("\n");
    document.execCommand("insertText", false, lines[0]);
    var ref = row;
    for (var i = 1; i < lines.length; i++) {
      ref = insertRowAfter(ref, {type: "paragraph", html: escapeHtml(lines[i])}, i === lines.length - 1);
    }
  }
});

function escapeHtml(text) {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/*****************************************************************************
 * Floating toolbar
 ****************************************************************************/

var savedRange = null;

function selectionEditable() {
  var sel = window.getSelection();
  if (!sel.rangeCount || sel.isCollapsed) { return null; }
  var node = sel.anchorNode;
  node = node && node.nodeType === 3 ? node.parentNode : node;
  var ed = node && node.closest ? node.closest(".editable") : null;
  return ed && editor.contains(ed) ? ed : null;
}

document.addEventListener("selectionchange", function () {
  if (document.activeElement === $("#link-input")) { return; }
  var ed = selectionEditable();
  if (!ed) {
    toolbar.hidden = true;
    return;
  }
  var rect = window.getSelection().getRangeAt(0).getBoundingClientRect();
  toolbar.hidden = false;
  $("#link-input").hidden = true;
  toolbar.querySelectorAll("button").forEach(function (b) { b.hidden = false; });
  var width = toolbar.offsetWidth;
  toolbar.style.top = Math.max(8, rect.top - toolbar.offsetHeight - 8) + "px";
  toolbar.style.left = Math.max(8, Math.min(rect.left + rect.width / 2 - width / 2,
                                            window.innerWidth - width - 8)) + "px";
});

toolbar.addEventListener("mousedown", function (ev) {
  if (ev.target.tagName !== "INPUT") { ev.preventDefault(); }
});

toolbar.addEventListener("click", function (ev) {
  var btn = ev.target.closest("button");
  if (!btn) { return; }
  var cmd = btn.getAttribute("data-cmd");
  if (cmd === "code") { toggleCode(); }
  else if (cmd === "link") { openLinkInput(); }
  else { document.execCommand(cmd); }
  markDirty();
});

function toggleCode() {
  var sel = window.getSelection();
  if (!sel.rangeCount || sel.isCollapsed) { return; }
  var node = sel.anchorNode;
  node = node.nodeType === 3 ? node.parentNode : node;
  var existing = node.closest("code");
  if (existing && editor.contains(existing)) {
    var text = document.createTextNode(existing.textContent);
    existing.replaceWith(text);
    markDirty();
    return;
  }
  var html = "<code>" + escapeHtml(sel.toString()) + "</code>";
  document.execCommand("insertHTML", false, html);
  markDirty();
}

function openLinkInput() {
  var ed = selectionEditable();
  if (!ed) { return; }
  savedRange = window.getSelection().getRangeAt(0).cloneRange();
  toolbar.hidden = false;
  toolbar.querySelectorAll("button").forEach(function (b) { b.hidden = true; });
  var input = $("#link-input");
  input.hidden = false;
  input.value = "";
  input.focus();
  showLinkSuggestions();
}

$("#link-input").addEventListener("input", showLinkSuggestions);

$("#link-input").addEventListener("keydown", function (ev) {
  var count = linkMenu ? linkMenu.items.length : 0;
  if ((ev.key === "ArrowDown" || ev.key === "ArrowUp") && count) {
    ev.preventDefault();
    var sel = linkMenu.sel;
    linkMenu.sel = ev.key === "ArrowDown" ? (sel + 1) % count : (sel <= 0 ? count - 1 : sel - 1);
    showPageItems(linkMenu.items, linkMenu.sel, toolbar.getBoundingClientRect(), chooseLinkPage);
  } else if (ev.key === "Escape") {
    ev.preventDefault();
    if (linkMenu) { closeLinkMenu(); } else { finishLink(null); }   // Cancel
  } else if (ev.key === "Enter") {
    ev.preventDefault();
    if (linkMenu && linkMenu.sel >= 0) {
      chooseLinkPage(linkMenu.items[linkMenu.sel]);
    } else {
      finishLink(normalizeUrl(this.value));   // An empty link removes the link
    }
  }
});

/* Finish the link of the selected text: `url` is its address, "" removes the
 * link and null leaves it as it was */
function finishLink(url) {
  var input = $("#link-input");
  closeLinkMenu();
  input.hidden = true;
  toolbar.hidden = true;
  var range = savedRange;
  savedRange = null;
  if (!range) { return; }
  var sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  var node = range.startContainer;
  node = node.nodeType === 3 ? node.parentNode : node;
  var ed = node.closest(".editable");
  if (ed) { ed.focus(); }
  if (url === null) { return; }
  if (url) {
    document.execCommand("createLink", false, url);
  } else {
    document.execCommand("unlink");
  }
  markBrokenLinks();
  markDirty();
}

/*****************************************************************************
 * Links to pages
 ****************************************************************************/

/* A link to a page is the file of the note, "id.html" or "id.html#section", as
 * the notes are next to each other. It works in the saved pages too, and when
 * a page is renamed the server changes the links to it in the other pages. */
var PAGE_LINK = /^([a-z0-9][a-z0-9_-]*)\.html(#.*)?$/;
var pageMenu = null;   // The "[[" list: {node, start, query, items, sel, rect}
var linkMenu = null;   // The suggestions of the link field: {items, sel}

/* The id of the page that a link goes to, "" if it is not a link to a page */
function linkedId(href) {
  var match = PAGE_LINK.exec(href || "");
  return match ? match[1] : "";
}

function hasNote(id) {
  return noteList.some(function (note) { return note.id === id; });
}

/* The pages that match the text, not the open one, the newest first */
function pageMatches(query) {
  var q = query.trim().toLowerCase();
  return noteList.filter(function (note) {
    return note.id !== current &&
           (!q || (note.title + " " + note.id).toLowerCase().indexOf(q) >= 0);
  }).slice(0, 8);
}

/* The address that the text of the link field means: the name of a page is a
 * link to the page, a domain is a website */
function normalizeUrl(text) {
  var t = text.trim();
  if (!t || /^[a-z][a-z0-9+.-]*:|^[#/.]/i.test(t)) { return t; }
  var match = /^([a-z0-9][a-z0-9_-]*)(\.html)?(#.*)?$/i.exec(t);
  if (match && (match[2] || hasNote(match[1].toLowerCase()))) {
    return match[1].toLowerCase() + ".html" + (match[3] || "");
  }
  return "https://" + t;
}

/* Mark the links to pages that do not exist, the page was deleted or has
 * another name. The mark is only in the editor, it is not saved. */
function markBrokenLinks() {
  editor.querySelectorAll(".editable a").forEach(function (link) {
    var id = linkedId(link.getAttribute("href"));
    link.classList.toggle("broken", id !== "" && !hasNote(id));
  });
}

function followLink(href) {
  var id = linkedId(href);
  if (id) {
    if (hasNote(id)) { return openNote(id); }
    return setStatus("There is no page [" + id + "]", true);
  }
  if (/^https?:\/\//i.test(href || "")) { window.open(href, "_blank", "noopener"); }
}

editor.addEventListener("mouseover", function (ev) {
  var link = ev.target.closest ? ev.target.closest(".editable a") : null;
  if (link && !link.title) { link.title = "Ctrl+click to open"; }
});

/* Show a list of pages: `items` are notes, or {create: name} for a new page.
 * `choose(item)` is called with the one that is clicked. */
function showPageItems(items, sel, rect, choose) {
  menuEl.textContent = "";
  if (!items.length) {
    var none = el("div", "none");
    none.textContent = "No other pages";
    menuEl.appendChild(none);
  }
  items.forEach(function (item, i) {
    var node = el("div", "item" + (i === sel ? " sel" : ""));
    var icon = el("span", "icon");
    var label = el("span");
    if (item.create !== undefined) {
      icon.textContent = "+";
      label.textContent = "New page “" + item.create + "”";
    } else {
      icon.textContent = "↗";
      label.textContent = item.title || item.id;
    }
    node.appendChild(icon);
    node.appendChild(label);
    node.addEventListener("mousedown", function (ev) {
      ev.preventDefault();
      choose(item);
    });
    menuEl.appendChild(node);
  });
  menuEl.hidden = false;
  var top = rect.bottom + 4;
  if (top + menuEl.offsetHeight > window.innerHeight - 8) {
    top = Math.max(8, rect.top - menuEl.offsetHeight - 4);
  }
  menuEl.style.top = top + "px";
  menuEl.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - menuEl.offsetWidth - 8)) + "px";
}

/* "[[" and some letters before the caret open the list of pages */
function updatePageMenu(row, ed) {
  var range = caretRange(ed);
  var at = range && range.collapsed ? caretInText(range) : null;
  var match = at ? /\[\[([^\[\]]*)$/.exec(at.node.data.slice(0, at.offset)) : null;
  if (!match) { return closePageMenu(); }
  openPageMenu(at.node, at.offset - match[0].length, match[1], range);
}

/* The text node that the caret is in, and where. A caret that was put between
 * the children of an element, e.g. at the end of a block, is at the end of the
 * text before it. null if it is not next to a text. */
function caretInText(range) {
  var node = range.startContainer;
  var offset = range.startOffset;
  if (node.nodeType === 3) { return {node: node, offset: offset}; }
  var child = node.childNodes[offset - 1];
  while (child && child.nodeType !== 3) { child = child.lastChild; }
  return child ? {node: child, offset: child.data.length} : null;
}

function openPageMenu(node, start, query, range) {
  var items = pageMatches(query);
  var name = query.trim();
  var exists = noteList.some(function (note) {
    return note.title.toLowerCase() === name.toLowerCase();
  });
  if (name && !exists) { items.push({create: name}); }   // A page to write next
  var same = pageMenu && pageMenu.node === node && pageMenu.start === start;
  var sel = same ? Math.min(pageMenu.sel, items.length - 1) : 0;
  var rect = range.getBoundingClientRect();
  if (!rect.width && !rect.height) { rect = node.parentNode.getBoundingClientRect(); }
  menuState = null;
  pageMenu = {node: node, start: start, query: query, items: items,
              sel: Math.max(sel, 0), rect: rect};
  showPageItems(items, pageMenu.sel, rect, choosePage);
}

function closePageMenu() {
  if (!pageMenu) { return; }
  pageMenu = null;
  menuEl.hidden = true;
}

/* Returns true if the key was used by the list of pages */
function handlePageMenuKey(ev) {
  var count = pageMenu.items.length;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    if (count) {
      var sel = pageMenu.sel;
      pageMenu.sel = ev.key === "ArrowDown" ? (sel + 1) % count : (sel + count - 1) % count;
      showPageItems(pageMenu.items, pageMenu.sel, pageMenu.rect, choosePage);
    }
    return true;
  }
  if ((ev.key === "Enter" || ev.key === "Tab") && count) {
    ev.preventDefault();
    choosePage(pageMenu.items[pageMenu.sel]);
    return true;
  }
  if (ev.key === "Escape") {
    ev.preventDefault();
    closePageMenu();
    return true;
  }
  return false;
}

function choosePage(item) {
  var menu = pageMenu;
  closePageMenu();
  if (!menu) { return; }
  if (item.create === undefined) { return insertPageLink(menu, item.id, item.title); }

  // A page that does not exist yet is made, and linked
  api("POST", "/api/notes", {title: item.create}).then(function (res) {
    return refreshList().then(function () {
      insertPageLink(menu, res.id, item.create);
    });
  }).catch(function (err) {
    setStatus("Could not make the page: " + err.message, true);
  });
}

/* Replace the "[[" and the letters after it by the link */
function insertPageLink(menu, id, title) {
  var node = menu.node;
  var typed = "[[" + menu.query;
  if (!node.parentNode || node.data.substr(menu.start, typed.length) !== typed) {
    return setStatus("The text changed, the link was not added", true);
  }
  var range = document.createRange();
  range.setStart(node, menu.start);
  range.setEnd(node, menu.start + typed.length);
  range.deleteContents();
  var link = el("a");
  link.setAttribute("href", id + ".html");
  link.textContent = title || id;
  range.insertNode(link);

  // The caret goes after the link, in a text of its own, so that what is typed
  // next is not part of the link
  var next = link.nextSibling;
  var caret;
  if (next && next.nodeType === 3 && /^[\s.,;:!?)\]]/.test(next.data)) {
    caret = {node: next, offset: 0};
  } else {
    var space = document.createTextNode(" ");
    link.after(space);
    caret = {node: space, offset: 1};
  }
  var after = document.createRange();
  after.setStart(caret.node, caret.offset);
  after.collapse(true);
  var sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(after);
  markBrokenLinks();
  markDirty();
}

/* The link field of the toolbar suggests the pages, none is chosen until an
 * arrow key is used, so that Enter keeps what was typed */
function showLinkSuggestions() {
  var text = $("#link-input").value;
  var items = /[:\/#.]/.test(text) ? [] : pageMatches(text);   // Not an address
  if (!items.length) { return closeLinkMenu(); }
  linkMenu = {items: items, sel: -1};
  showPageItems(items, -1, toolbar.getBoundingClientRect(), chooseLinkPage);
}

function closeLinkMenu() {
  if (!linkMenu) { return; }
  linkMenu = null;
  menuEl.hidden = true;
}

function chooseLinkPage(item) {
  closeLinkMenu();
  finishLink(item.id + ".html");
}

/*****************************************************************************
 * Save, load
 ****************************************************************************/

function setStatus(text, isError) {
  statusEl.textContent = text;
  statusEl.className = isError ? "error" : "";
}

function markDirty() {
  if (!current) { return; }
  dirty = true;
  setStatus("Unsaved changes…");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveNow, SAVE_DELAY);
}

function saveNow(keepalive) {
  clearTimeout(saveTimer);
  if (!dirty || !current) { return saving; }
  var id = current;
  // The file is renamed after the title once the title is done, not per key
  var rename = titleChanged && !titleEditing;
  var body = {title: titleInput.value.trim(), blocks: collect(), rename: rename};
  if (rename) {
    titleChanged = false;
    body.old_title = committedTitle;
  }
  dirty = false;
  setStatus("Saving…");
  saving = saving.then(function () {
    var target = id;
    while (renamed[target]) { target = renamed[target]; }
    return fetch("/api/notes/" + target, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
      keepalive: keepalive === true && JSON.stringify(body).length < 60000
    }).then(function (res) {
      return res.json().then(function (data) {
        if (!res.ok) { throw new Error(data.error || res.statusText); }
        if (rename) { committedTitle = body.title; }
        if (data.id && data.id !== target) {
          renamed[target] = data.id;
          if (current === target) { showId(data.id); }
        }
        if (current === id || current === data.id) { setStatus("Saved"); }
        refreshList();
      });
    });
  }).catch(function (err) {
    dirty = true;
    if (rename) { titleChanged = true; }
    setStatus("Save failed: " + err.message, true);
  });
  return saving;
}

document.addEventListener("keydown", function (ev) {
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
    ev.preventDefault();
    saveNow();
  }
});

document.addEventListener("visibilitychange", function () {
  if (document.visibilityState === "hidden") {
    titleEditing = false;   // Done with the title, the page may not come back
    saveNow(true);
  }
});
window.addEventListener("beforeunload", function (ev) {
  if (dirty) { saveNow(true); ev.preventDefault(); ev.returnValue = ""; }
});

titleInput.addEventListener("input", function () {
  titleChanged = true;
  markDirty();
});
titleInput.addEventListener("focus", function () { titleEditing = true; });
titleInput.addEventListener("blur", function () {
  titleEditing = false;
  if (titleChanged && current) {
    dirty = true;   // Save to rename the file, even if nothing else changed
    saveNow();
  }
});
titleInput.addEventListener("keydown", function (ev) {
  if (ev.key === "Enter" || ev.key === "ArrowDown") {
    ev.preventDefault();
    var first = rows()[0];
    if (first) { focusRow(first, false); }
  }
});

/* The open note is now at `id`, its file was renamed */
function showId(id) {
  current = id;
  $("#view-html").href = "/n/" + id + ".html";
  location.hash = id;
  markActive();
}

function openNote(id) {
  return saveNow().then(function () {
    return api("GET", "/api/notes/" + id);
  }).then(function (note) {
    current = note.id;
    dirty = false;
    titleChanged = false;
    titleInput.value = note.title;
    committedTitle = note.title;
    // The page is shown first: a hidden one has no size, for the code blocks to
    // fit their text and for the table of contents to know the headings' places
    setView("note");
    setBlocks(note.blocks);
    $("#main").scrollTop = 0;
    $("#view-html").href = "/n/" + note.id + ".html";
    location.hash = note.id;
    setStatus("");
    markActive();
    document.title = (note.title || "Untitled") + " – mn";
  });
}

function createNote(title) {
  return saveNow().then(function () {
    return api("POST", "/api/notes", {title: title || ""});
  }).then(function (res) {
    return openNote(res.id).then(function () {
      refreshList();
      // A new page is "Untitled": select it, so that typing replaces it
      if (!title) {
        titleInput.focus();
        titleInput.select();
      }
    });
  });
}

/*****************************************************************************
 * The list of pages, and the table of contents
 ****************************************************************************/

/* The window shows the list of the pages or one page */
function setView(name) {
  document.body.classList.toggle("view-list", name === "list");
  document.body.classList.toggle("view-note", name === "note");
}

function showList() {
  return saveNow().then(function () {
    current = null;
    dirty = false;
    titleChanged = false;
    if (location.hash) {
      history.replaceState(null, "", location.pathname + location.search);
    }
    setView("list");
    setStatus("");
    document.title = "Notes – mn";
    markActive();
    return refreshList();
  });
}

function formatTime(seconds) {
  return new Date(seconds * 1000).toLocaleString([], {dateStyle: "medium",
                                                      timeStyle: "short"});
}

function shownNotes() {
  var query = $("#list-filter").value.trim().toLowerCase();
  return noteList.filter(function (note) {
    return !query || (note.title + " " + note.id).toLowerCase().indexOf(query) >= 0;
  });
}

function renderList() {
  var ul = $("#notes-list");
  ul.textContent = "";
  var shown = shownNotes();
  shown.forEach(function (note) {
    var li = el("li");
    li.setAttribute("data-id", note.id);
    var name = el("span", "name");
    name.textContent = note.title || "Untitled";
    var when = el("span", "when");
    when.textContent = formatTime(note.mtime);
    li.appendChild(name);
    li.appendChild(when);
    li.addEventListener("click", function () { openNote(note.id); });
    ul.appendChild(li);
  });
  var empty = $("#list-empty");
  empty.hidden = shown.length > 0;
  empty.textContent = noteList.length ? "No page matches."
                                      : "No pages yet. Make one with New page.";
}

$("#list-filter").addEventListener("input", renderList);
$("#list-filter").addEventListener("keydown", function (ev) {
  var shown = shownNotes();
  if (ev.key === "Enter" && shown.length) { openNote(shown[0].id); }
});
$("#list-new").addEventListener("click", function () { createNote(""); });
[$("#home"), $("#all-notes")].forEach(function (link) {
  link.addEventListener("click", function (ev) {
    ev.preventDefault();
    showList();
  });
});

/* The table of contents, at the top right: the headings of the page, one level
 * of indentation for each of h1, h2 and h3. A click goes to the heading, and
 * the heading that is at the top of the window is marked. It is not shown if
 * the page has no heading. */
var tocItems = [];   // {row, link} of each heading in it

function renderToc() {
  var heads = rows().filter(function (row) {
    return /^h[123]$/.test(row.getAttribute("data-type"));
  }).map(function (row) {
    return {row: row, text: row.querySelector(".editable").textContent.trim()};
  }).filter(function (head) { return head.text !== ""; });

  toc.textContent = "";
  tocItems = [];
  toc.hidden = heads.length === 0;
  $("#content").classList.toggle("has-toc", heads.length > 0);
  if (!heads.length) { return; }

  var title = el("div", "toc-title");
  title.textContent = "Contents";
  toc.appendChild(title);
  heads.forEach(function (head) {
    var link = el("a", "toc-" + head.row.getAttribute("data-type"), {href: "#"});
    link.textContent = head.text;
    link.addEventListener("click", function (ev) {
      ev.preventDefault();
      head.row.scrollIntoView({behavior: "smooth", block: "start"});
    });
    toc.appendChild(link);
    tocItems.push({row: head.row, link: link});
  });
  updateTocActive();
}

function updateTocActive() {
  var active = null;
  tocItems.forEach(function (item) {
    if (item.row.getBoundingClientRect().top <= 90) { active = item; }
  });
  tocItems.forEach(function (item) {
    item.link.classList.toggle("active", item === active);
  });
}

$("#main").addEventListener("scroll", updateTocActive);

/*****************************************************************************
 * Sidebar
 ****************************************************************************/

var noteList = [];

function refreshList() {
  return api("GET", "/api/notes").then(function (notes) {
    noteList = notes;
    markBrokenLinks();
    if (document.body.classList.contains("view-list")) { renderList(); }
    var ul = $("#note-list");
    ul.textContent = "";
    notes.forEach(function (note) {
      var li = el("li");
      li.setAttribute("data-id", note.id);
      var name = el("span", "name");
      name.textContent = note.title || "Untitled";
      var del = el("button", "del");
      del.textContent = "×";
      del.title = "Delete";
      li.appendChild(name);
      li.appendChild(del);
      li.addEventListener("click", function (ev) {
        if (ev.target === del) { return deleteNote(note); }
        openNote(note.id);
      });
      ul.appendChild(li);
    });
    markActive();
  });
}

function markActive() {
  document.querySelectorAll("#note-list li").forEach(function (li) {
    li.classList.toggle("active", li.getAttribute("data-id") === current);
  });
}

function deleteNote(note) {
  if (!window.confirm("Delete \"" + (note.title || "Untitled") + "\"? The file is removed.")) { return; }
  var wasCurrent = note.id === current;
  if (wasCurrent) { dirty = false; clearTimeout(saveTimer); current = null; }
  api("DELETE", "/api/notes/" + note.id).then(refreshList).then(function () {
    if (wasCurrent) { return showList(); }
  });
}

$("#new-note").addEventListener("click", function () { createNote(""); });
$("#toggle-sidebar").addEventListener("click", function () {
  document.body.classList.toggle("no-sidebar");
});

/*****************************************************************************
 * Start
 ****************************************************************************/

window.addEventListener("hashchange", function () {
  var id = location.hash.slice(1);
  if (!id) {
    if (current) { showList(); }
  } else if (id !== current) {
    openNote(id).catch(function () {});
  }
});

/* The page that opens first is the list of the pages, unless the address is
 * the one of a page */
refreshList().then(function () {
  var id = location.hash.slice(1);
  if (id && hasNote(id)) { return openNote(id); }
  return showList();
}).catch(function (err) { setStatus("Could not load notes: " + err.message, true); });
