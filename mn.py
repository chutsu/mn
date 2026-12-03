#!/usr/bin/env python3
"""mn: a block based note taking web app that stores every note as a
plain, standalone HTML file, so the notes can be version controlled.

  ./mn.py                               # Notes in ./notes, on 127.0.0.1:8000
  ./mn.py --notes-dir ~/notes           # Notes somewhere else, e.g. a git repo

Only the standard library is used.

STORAGE

A note is `<notes-dir>/<id>.html`, an HTML document that browsers can open on
its own. Each block is one element of `<main>`, tagged with `data-block`:

  paragraph  <p data-block="paragraph">inline html</p>
  h1, h2, h3 <h1 data-block="h1">inline html</h1>
  bullet     <ul><li data-block="bullet">inline html</li></ul>
  number     <ol><li data-block="number">inline html</li></ol>
  todo       <ul class="todo"><li data-block="todo" data-checked="1">...</li></ul>
  quote      <blockquote data-block="quote">inline html</blockquote>
  code       <pre data-block="code" data-lang="python"><code>source</code></pre>
             (data-lang is left out if the code has no language)
  math       <div data-block="math" class="math">$$ latex $$</div>
  image      <figure data-block="image"><img src="images/x.png"><figcaption>
             inline html</figcaption></figure>
  divider    <hr data-block="divider">

Consecutive list blocks of the same type share one `<ul>` or `<ol>`. Images are
files in `<notes-dir>/images/`, the style and script of the pages are in
`<notes-dir>/assets/`. The title is the `<title>`.

The html is indented with two spaces and wrapped at 80 columns, except for code
(its whitespace counts) and urls. Text is wrapped at the spaces between words,
which does not change the page, and is joined again when a note is read. The
images that have a caption are numbered "Figure 1:", "Figure 2:" and so on in
the page, with css counters, so the caption in the file is only its text.
"""
import argparse
import hashlib
import html
import json
import mimetypes
import os
import re
import sys
import tempfile
import time
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

APP_DIR = Path(__file__).resolve().parent
UMASK = os.umask(0)  # There is no way to read the umask without setting it
os.umask(UMASK)
STATIC_DIR = APP_DIR / "static"
PAGE_DIR = APP_DIR / "page"   # The style and script that the saved notes link to
PAGE_FILES = ("page.css", "page.js")
MAX_UPLOAD = 25 * 1024 * 1024
MAX_JSON = 20 * 1024 * 1024
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,100}$")
BLOCK_TYPES = ("paragraph", "h1", "h2", "h3", "bullet", "number", "todo",
               "quote", "code", "math", "image", "divider")
LIST_TAGS = {"bullet": "ul", "number": "ol", "todo": "ul"}

################################################################################
# INLINE HTML
################################################################################

VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr"}
INLINE_TAGS = {
    "b": "b", "strong": "b", "i": "i", "em": "i", "u": "u", "s": "s",
    "strike": "s", "del": "s", "code": "code", "mark": "mark", "sub": "sub",
    "sup": "sup", "a": "a", "br": "br",
}
DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "template"}
SAFE_URL = re.compile(r"^(https?://|mailto:|#|/|\./|\.\./|[a-z0-9_.~-]+(/|#|$))",
                      re.IGNORECASE)


class InlineSanitizer(HTMLParser):
  """Keep the inline formatting that the editor produces, drop everything else.

  Only the tags in `INLINE_TAGS` survive, without attributes except the `href`
  of links, so a note cannot carry scripts, event handlers or styles.
  """

  def __init__(self) -> None:
    super().__init__(convert_charrefs=True)
    self.out: List[str] = []
    self.open: List[str] = []
    self.skip = 0

  def handle_starttag(self, tag: str, attrs) -> None:
    if tag in DROP_CONTENT_TAGS:
      self.skip += 1
      return
    name = INLINE_TAGS.get(tag)
    if self.skip or name is None:
      return
    if name == "br":
      self.out.append("<br>")
      return
    if name == "a":
      href = dict(attrs).get("href") or ""
      if not SAFE_URL.match(href.strip()):
        self.open.append("")
        return
      self.out.append('<a href="%s" rel="noopener noreferrer">' %
                      html.escape(href.strip(), quote=True))
    else:
      self.out.append("<%s>" % name)
    self.open.append(name)

  def handle_startendtag(self, tag: str, attrs) -> None:
    if tag == "br":
      self.handle_starttag(tag, attrs)

  def handle_endtag(self, tag: str) -> None:
    if tag in DROP_CONTENT_TAGS:
      self.skip = max(0, self.skip - 1)
      return
    name = INLINE_TAGS.get(tag)
    if self.skip or name is None or name == "br":
      return
    # Close up to the matching open tag, the tags nest properly in the output
    if name in self.open:
      while self.open:
        top = self.open.pop()
        if top:
          self.out.append("</%s>" % top)
        if top == name:
          break

  def handle_data(self, data: str) -> None:
    if not self.skip:
      self.out.append(html.escape(data, quote=False))

  def result(self) -> str:
    while self.open:
      top = self.open.pop()
      if top:
        self.out.append("</%s>" % top)
    return "".join(self.out)


def sanitize_inline(markup: str) -> str:
  """Sanitize the inline html of a block, see `InlineSanitizer`."""
  parser = InlineSanitizer()
  parser.feed(markup or "")
  parser.close()
  return parser.result()


################################################################################
# NOTE <-> HTML
################################################################################


class Node:
  """An element of the parsed note, or a piece of text if `tag` is None."""

  def __init__(self, tag: Optional[str], attrs: Optional[Dict[str, str]] = None,
               text: str = "") -> None:
    self.tag = tag
    self.attrs = attrs or {}
    self.text = text
    self.children: List["Node"] = []

  def inner_html(self) -> str:
    """The content as html, only the inline tags are kept by the sanitizer."""
    return "".join(child.to_html() for child in self.children)

  def to_html(self) -> str:
    if self.tag is None:
      return html.escape(self.text, quote=False)
    attrs = "".join(' %s="%s"' % (k, html.escape(v, quote=True))
                    for k, v in self.attrs.items())
    if self.tag in VOID_TAGS:
      return "<%s%s>" % (self.tag, attrs)
    return "<%s%s>%s</%s>" % (self.tag, attrs, self.inner_html(), self.tag)

  def text_content(self) -> str:
    if self.tag is None:
      return self.text
    return "".join(child.text_content() for child in self.children)

  def find(self, tag: str) -> Optional["Node"]:
    for child in self.children:
      if child.tag == tag:
        return child
      found = child.find(tag)
      if found:
        return found
    return None


class TreeBuilder(HTMLParser):
  """Parse html into a tree of `Node`s."""

  def __init__(self) -> None:
    super().__init__(convert_charrefs=True)
    self.root = Node("root")
    self.stack = [self.root]

  def handle_starttag(self, tag: str, attrs) -> None:
    node = Node(tag, {k: (v or "") for k, v in attrs})
    self.stack[-1].children.append(node)
    if tag not in VOID_TAGS:
      self.stack.append(node)

  def handle_startendtag(self, tag: str, attrs) -> None:
    self.stack[-1].children.append(Node(tag, {k: (v or "") for k, v in attrs}))

  def handle_endtag(self, tag: str) -> None:
    for i in range(len(self.stack) - 1, 0, -1):
      if self.stack[i].tag == tag:
        del self.stack[i:]
        return

  def handle_data(self, data: str) -> None:
    self.stack[-1].children.append(Node(None, text=data))


def parse_tree(markup: str) -> Node:
  builder = TreeBuilder()
  builder.feed(markup)
  builder.close()
  return builder.root


WIDTH = 80          # Columns of the saved html
INDENT = 2          # Spaces per level of indentation


def unwrap(markup: str) -> str:
  """Undo `wrap_inline()`: a line break and its indentation is a space between
  two words, and nothing at the start and the end of the text."""
  markup = re.sub(r"^[ \t]*\n[ \t]*|[ \t]*\n[ \t]*$", "", markup)
  return re.sub(r"[ \t]*\n[ \t]*", " ", markup)


def math_source(raw: str) -> str:
  """The LaTeX of a math block: the lines between the `$$` lines, without the
  indentation that the `$$` lines have."""
  lines = raw.split("\n")
  while lines and not lines[0].strip():
    lines.pop(0)
  while lines and not lines[-1].strip():
    lines.pop()
  if len(lines) >= 2 and lines[0].strip() == "$$" and lines[-1].strip() == "$$":
    lead = len(lines[0]) - len(lines[0].lstrip(" "))
    return "\n".join(re.sub("^ {0,%d}" % lead, "", line) for line in lines[1:-1])
  text = "\n".join(lines).strip()
  if text.startswith("$$") and text.endswith("$$") and len(text) >= 4:
    text = text[2:-2]
  return text.strip("\n")


def block_from_node(node: Node) -> Optional[Dict[str, Any]]:
  """The block that an element of `<main>` is, None if it is not a block."""
  kind = node.attrs.get("data-block", "")

  def inline(of: Node) -> str:
    return unwrap(sanitize_inline(of.inner_html()))

  if kind in ("paragraph", "h1", "h2", "h3", "bullet", "number", "quote"):
    return {"type": kind, "html": inline(node)}
  if kind == "todo":
    return {"type": "todo", "html": inline(node),
            "checked": node.attrs.get("data-checked") == "1"}
  if kind == "code":
    code = node.find("code")
    return {"type": "code", "lang": node.attrs.get("data-lang", ""),
            "text": (code or node).text_content()}
  if kind == "math":
    return {"type": "math", "text": math_source(node.text_content())}
  if kind == "image":
    img = node.find("img")
    caption = node.find("figcaption")
    return {"type": "image", "src": (img.attrs.get("src", "") if img else ""),
            "html": inline(caption) if caption else ""}
  if kind == "divider":
    return {"type": "divider"}
  return None


def parse_note(markup: str) -> Dict[str, Any]:
  """Parse the html of a note into its title and blocks."""
  root = parse_tree(markup)
  title_node = root.find("title")
  title = unwrap(title_node.text_content()).strip() if title_node else ""

  blocks: List[Dict[str, Any]] = []
  main = root.find("main")
  for node in (main.children if main else []):
    if node.tag in ("ul", "ol"):
      for item in node.children:
        block = block_from_node(item) if item.tag == "li" else None
        if block:
          blocks.append(block)
    elif node.tag:
      block = block_from_node(node)
      if block:
        blocks.append(block)
  return {"title": title, "blocks": blocks}


def clean_src(src: str) -> str:
  """Only allow images from the images folder, from assets/ where older
  versions put them, or http(s) urls."""
  src = (src or "").strip()
  if re.match(r"^(images|assets)/[A-Za-z0-9_.-]+$", src) or \
      re.match(r"^https?://", src):
    return src
  return ""


################################################################################
# NOTE -> HTML
################################################################################
#
# The html is indented with `INDENT` spaces per level and wrapped at `WIDTH`
# columns, so it reads well and a change to a note is a small diff. Text is
# wrapped at the single spaces between words (outside the tags), which does not
# change how the page looks, and `unwrap()` undoes it when the note is read.
# The content of `<pre>` is whitespace, so code is written as it is.


def wrap_inline(markup: str, indent: int) -> List[str]:
  """Break inline html into lines of at most `WIDTH` columns, `indent` included.

  A line break replaces a single space between two words, or between the
  attributes of a tag (reading a note builds the tags again, with one space).
  A word, the value of an attribute and a space that is next to another space
  are never split, so a long word (a url) stays on a line of its own, even if it
  is too long.
  """
  words: List[str] = []
  word = ""
  in_tag = False
  quote = ""
  for i, ch in enumerate(markup):
    if in_tag and ch in "\"'":
      quote = "" if quote == ch else (quote or ch)
    elif ch == "<" and not in_tag:
      in_tag = True
    elif ch == ">" and in_tag and not quote:
      in_tag = False
    breakable = (ch == " " and not quote and 0 < i < len(markup) - 1 and
                 markup[i - 1] != " " and markup[i + 1] != " ")
    if breakable:
      words.append(word)
      word = ""
    else:
      word += ch
  words.append(word)

  limit = WIDTH - indent
  lines: List[str] = []
  line = ""
  for word in words:
    if line and len(line) + 1 + len(word) > limit:
      lines.append(line)
      line = word
    else:
      line = line + " " + word if line else word
  lines.append(line)
  return [" " * indent + line for line in lines]


def element(open_tag: str, inner: str, close_tag: str, indent: int) -> List[str]:
  """`<p>text</p>` on one line if it fits, else the wrapped text between the
  tags, one level deeper."""
  pad = " " * indent
  if not inner:
    return [pad + open_tag + close_tag]
  one_line = pad + open_tag + inner + close_tag
  if len(one_line) <= WIDTH:
    return [one_line]
  return [pad + open_tag] + wrap_inline(inner, indent + INDENT) + [pad + close_tag]


def void_tag(name: str, attrs: List[str], indent: int) -> List[str]:
  """`<img src="..." alt="">`, an attribute per line if it does not fit."""
  pad = " " * indent
  one_line = "%s<%s>" % (pad, " ".join([name] + attrs))
  if len(one_line) <= WIDTH:
    return [one_line]
  inner = " " * (indent + INDENT)
  lines = [pad + "<" + name] + [inner + attr for attr in attrs]
  lines[-1] += ">"
  return lines


def render_block(block: Dict[str, Any], indent: int = 0) -> List[str]:
  """The lines of a block that is not a list item."""
  kind = block.get("type")
  pad = " " * indent
  inline = sanitize_inline(str(block.get("html", "")))
  if kind == "paragraph":
    return element('<p data-block="paragraph">', inline, "</p>", indent)
  if kind in ("h1", "h2", "h3"):
    return element('<%s data-block="%s">' % (kind, kind), inline,
                   "</%s>" % kind, indent)
  if kind == "quote":
    return element('<blockquote data-block="quote">', inline, "</blockquote>",
                   indent)
  if kind == "code":
    lang = re.sub(r"[^A-Za-z0-9_+#-]", "", str(block.get("lang", "")))[:30]
    text = html.escape(str(block.get("text", "")), quote=False)
    # Without a language there is no attribute and no class, the code is shown
    # as it is, and is not highlighted
    attr = ' data-lang="%s"' % lang if lang else ""
    cls = ' class="language-%s"' % lang if lang else ""
    # The code is not indented or wrapped, whitespace counts in <pre>
    return [pad + '<pre data-block="code"%s><code%s>%s</code></pre>'
            % (attr, cls, text)]
  if kind == "math":
    # Indented, but the lines are the author's: LaTeX can have comments
    inner = " " * (indent + INDENT)
    text = str(block.get("text", "")).strip("\n")
    lines = [pad + '<div data-block="math" class="math">', inner + "$$"]
    for line in (text.split("\n") if text else []):
      line = html.escape(line, quote=False)
      lines.append(inner + line if line.strip() else line)
    return lines + [inner + "$$", pad + "</div>"]
  if kind == "image":
    src = clean_src(str(block.get("src", "")))
    lines = [pad + '<figure data-block="image">']
    lines += void_tag("img", ['src="%s"' % html.escape(src, quote=True), 'alt=""'],
                      indent + INDENT)
    lines += element("<figcaption>", inline, "</figcaption>", indent + INDENT)
    return lines + [pad + "</figure>"]
  if kind == "divider":
    return [pad + '<hr data-block="divider">']
  raise ValueError("Unknown block type [%s]" % kind)


def render_blocks(blocks: List[Dict[str, Any]], indent: int = 0) -> str:
  """Render the blocks as the content of `<main>`."""
  lines: List[str] = []
  i = 0
  while i < len(blocks):
    block = blocks[i]
    kind = block.get("type")
    if kind not in BLOCK_TYPES:
      raise ValueError("Unknown block type [%s]" % kind)

    if kind in LIST_TAGS:
      # Consecutive blocks of the same type are the items of one list
      tag = LIST_TAGS[kind]
      pad = " " * indent
      lines.append("%s<%s%s>" % (pad, tag, ' class="todo"' if kind == "todo" else ""))
      while i < len(blocks) and blocks[i].get("type") == kind:
        item = blocks[i]
        extra = ""
        if kind == "todo":
          extra = ' data-checked="%d"' % (1 if item.get("checked") else 0)
        lines += element('<li data-block="%s"%s>' % (kind, extra),
                         sanitize_inline(str(item.get("html", ""))), "</li>",
                         indent + INDENT)
        i += 1
      lines.append("%s</%s>" % (pad, tag))
      continue

    lines += render_block(block, indent)
    i += 1
  return "\n".join(lines)


PAGE_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
@TITLE@
    <link rel="stylesheet" href="assets/page.css">
  </head>
  <body>
    <main>
@BLOCKS@
    </main>
    <script defer src="assets/page.js"></script>
  </body>
</html>
"""


def render_note(title: str, blocks: List[Dict[str, Any]]) -> str:
  """Render a note as a standalone html document."""
  title_lines = element("<title>", html.escape(title or "Untitled", quote=False),
                        "</title>", 4)
  markup = PAGE_TEMPLATE.replace("@TITLE@", "\n".join(title_lines))
  body = render_blocks(blocks, 6)
  if body:
    return markup.replace("@BLOCKS@", body)
  return markup.replace("@BLOCKS@\n", "")


################################################################################
# STORAGE
################################################################################


def slugify(title: str) -> str:
  slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-")
  return slug or "untitled"


class NoteStore:
  """The notes of a directory: `<id>.html` files, the images in `images/`, and
  the style and script that the notes link to in `assets/`."""

  def __init__(self, root: Path) -> None:
    self.root = Path(root).resolve()
    self.assets = self.root / "assets"
    self.images = self.root / "images"
    self.root.mkdir(parents=True, exist_ok=True)
    self.assets.mkdir(exist_ok=True)
    self.install_page_files()

  def install_page_files(self) -> None:
    """Copy the style sheet and the script that the notes link to into
    `assets/`, next to the notes, so that they are in the repository of the
    notes and a note works when it is opened from disk. They are the app's: a
    copy that is missing or different is replaced."""
    self.assets.mkdir(exist_ok=True)
    for name in PAGE_FILES:
      data = (PAGE_DIR / name).read_bytes()
      target = self.assets / name
      if not target.is_file() or target.read_bytes() != data:
        target.write_bytes(data)

  def path(self, note_id: str) -> Path:
    if not ID_RE.match(note_id):
      raise KeyError(note_id)
    return self.root / (note_id + ".html")

  def exists(self, note_id: str) -> bool:
    return ID_RE.match(note_id) is not None and self.path(note_id).is_file()

  def list(self) -> List[Dict[str, Any]]:
    notes = []
    for path in self.root.glob("*.html"):
      if not ID_RE.match(path.stem):
        continue
      try:
        title = parse_note(path.read_text(encoding="utf-8"))["title"]
      except OSError:
        continue
      notes.append({"id": path.stem, "title": title or path.stem,
                    "mtime": path.stat().st_mtime})
    notes.sort(key=lambda n: (n["mtime"], n["id"]), reverse=True)   # Same time: by name
    return notes

  def read(self, note_id: str) -> Dict[str, Any]:
    path = self.path(note_id)
    if not path.is_file():
      raise KeyError(note_id)
    note = parse_note(path.read_text(encoding="utf-8"))
    note["id"] = note_id
    return note

  def write(self, note_id: str, title: str, blocks: List[Dict[str, Any]]) -> None:
    """Write a note, atomically so a crash cannot leave a half written file."""
    markup = render_note(title, blocks)
    self.install_page_files()   # The note links to them, they may have been removed
    self.write_file(self.path(note_id), markup)

  def same_filesystem(self, directory: str) -> bool:
    """Is `directory` on the same filesystem as the notes?"""
    try:
      return os.stat(directory).st_dev == os.stat(self.root).st_dev
    except OSError:
      return False

  def write_file(self, path: Path, text: str) -> None:
    """Write `text` to `path` in one step, so that a crash cannot leave a half
    written note. The text goes to a temporary file in the system temp folder,
    not in the notes folder, where it would show up (e.g. in git) and be left
    behind by a crash, and replaces the note. That works on the same filesystem
    only, on another one the note is written in place."""
    tmp_dir = tempfile.gettempdir()
    if not self.same_filesystem(tmp_dir):
      path.write_text(text, encoding="utf-8")
      return
    fd, tmp = tempfile.mkstemp(dir=tmp_dir, prefix="mn-", suffix=".tmp")
    try:
      with os.fdopen(fd, "w", encoding="utf-8") as fp:
        fp.write(text)
      # mkstemp makes the file private (0600), notes get the usual permissions
      os.chmod(tmp, 0o666 & ~UMASK)
      os.replace(tmp, path)
    except BaseException:
      if os.path.exists(tmp):
        os.unlink(tmp)
      raise

  def create(self, title: str) -> str:
    base = slugify(title)
    note_id, n = base, 2
    while self.exists(note_id):
      note_id = "%s-%d" % (base, n)
      n += 1
    self.write(note_id, title or "Untitled", [{"type": "paragraph", "html": ""}])
    return note_id

  def reformat(self) -> int:
    """Rewrite the notes that are not in the current format, e.g. from an older
    version, the way they are written now. The modification times are kept so
    the order of the notes does not change. Returns the number of notes."""
    changed = 0
    for info in self.list():
      path = self.path(info["id"])
      note = parse_note(path.read_text(encoding="utf-8"))
      title = note["title"] or info["title"]
      for block in note["blocks"]:
        # An image that was moved by migrate_images() is in images/ now
        src = str(block.get("src", ""))
        if block["type"] == "image" and src.startswith("assets/") and \
            (self.images / src[len("assets/"):]).is_file():
          block["src"] = "images/" + src[len("assets/"):]
      if path.read_text(encoding="utf-8") == render_note(title, note["blocks"]):
        continue
      stat = path.stat()
      self.write(info["id"], title, note["blocks"])
      os.utime(path, (stat.st_atime, stat.st_mtime))
      changed += 1
    return changed

  def rename(self, note_id: str, title: str) -> str:
    """Rename the note after its title, returns its new id.

    The id is kept if the title is empty or already gives it: `a-title` and
    `a-title-2` are both the id of "A title", so they do not change.
    """
    path = self.path(note_id)
    if not path.is_file():
      raise KeyError(note_id)
    if not title.strip():
      return note_id
    base = slugify(title)
    if re.fullmatch(re.escape(base) + r"(-\d+)?", note_id):
      return note_id
    new_id, n = base, 2
    while self.exists(new_id):
      new_id = "%s-%d" % (base, n)
      n += 1
    os.rename(path, self.path(new_id))
    self.relink(note_id, new_id)
    return new_id

  def relink(self, old_id: str, new_id: str, old_title: str = "",
             new_title: str = "") -> int:
    """Update the links to a note that was renamed, in the other notes: the
    links `old.html` and `old.html#section` become `new.html`, and a link whose
    text is the old title of the note gets the new title. A link with another
    text, e.g. one that was edited, keeps it. Only the links in the text are
    changed, and the modification times of the notes are kept, so the order of
    the notes does not change. The note itself is not changed, its editor has
    it. Returns the number of notes that were changed."""
    link = re.compile(r'href="%s\.html(?=["#])' % re.escape(old_id))
    title = None
    if old_title and new_title and old_title != new_title:
      title = re.compile(r'(<a href="%s\.html(?:#[^"]*)?" rel="noopener noreferrer">)'
                         r'%s(</a>)' % (re.escape(new_id),
                                       re.escape(html.escape(old_title, quote=False))))
    new_text = html.escape(new_title, quote=False)
    changed = 0
    for path in sorted(self.root.glob("*.html")):
      if not ID_RE.match(path.stem) or path.stem == new_id:
        continue
      markup = path.read_text(encoding="utf-8")
      if not link.search(markup):
        continue
      note = parse_note(markup)
      found = False
      for block in note["blocks"]:
        before = block.get("html", "")
        fixed = link.sub('href="%s.html' % new_id, before)
        if title:
          fixed = title.sub(lambda m: m.group(1) + new_text + m.group(2), fixed)
        found = found or fixed != before
        if "html" in block:
          block["html"] = fixed
      if found:
        stat = path.stat()
        self.write(path.stem, note["title"] or path.stem, note["blocks"])
        os.utime(path, (stat.st_atime, stat.st_mtime))
        changed += 1
    return changed

  def delete(self, note_id: str) -> None:
    path = self.path(note_id)
    if not path.is_file():
      raise KeyError(note_id)
    path.unlink()

  def save_image(self, filename: str, data: bytes) -> str:
    """Store an image under a name made of its hash, returns its `src`."""
    ext = Path(filename).suffix.lower()
    if ext not in IMAGE_TYPES:
      raise ValueError("Unsupported image type [%s]" % ext)
    name = hashlib.sha256(data).hexdigest()[:16] + ext
    self.images.mkdir(exist_ok=True)  # It may be gone, e.g. after a git clean
    path = self.images / name
    if not path.exists():
      path.write_bytes(data)
    return "images/" + name

  def migrate_images(self) -> int:
    """Move the images that older versions kept in `assets/` to `images/`, the
    notes are changed to the new place by `reformat()`. An image that is already
    in `images/` with the same content is not kept twice. Returns the number of
    images that were moved."""
    moved = 0
    for path in sorted(self.assets.glob("*")):
      if not path.is_file() or path.suffix.lower() not in IMAGE_TYPES:
        continue
      target = self.images / path.name
      if target.exists():
        if target.read_bytes() == path.read_bytes():
          path.unlink()
        continue
      self.images.mkdir(exist_ok=True)
      os.replace(path, target)
      moved += 1
    return moved


################################################################################
# HTTP
################################################################################


def answer_errors(method):
  """Answer with a 500 instead of dropping the connection if a handler fails."""

  def wrapper(self):
    try:
      method(self)
    except (BrokenPipeError, ConnectionResetError):
      pass
    except Exception as error:  # pylint: disable=broad-except
      sys.stderr.write("Error in %s %s: %r\n" % (self.command, self.path, error))
      try:
        self.fail(500, "Server error")
      except OSError:
        pass

  wrapper.__name__ = method.__name__
  return wrapper


class Handler(BaseHTTPRequestHandler):
  store: NoteStore
  host_names: Tuple[str, ...] = ()
  server_version = "mn"

  # -- Utils ------------------------------------------------------------------

  def log_message(self, format: str, *args) -> None:
    sys.stderr.write("%s %s\n" % (self.command, format % args))

  def send_bytes(self, status: int, body: bytes, content_type: str,
                 extra: Optional[Dict[str, str]] = None) -> None:
    self.send_response(status)
    self.send_header("Content-Type", content_type)
    self.send_header("Content-Length", str(len(body)))
    self.send_header("X-Content-Type-Options", "nosniff")
    self.send_header("Cache-Control", "no-store")
    for key, value in (extra or {}).items():
      self.send_header(key, value)
    self.end_headers()
    if self.command != "HEAD":
      self.wfile.write(body)

  def send_json(self, data: Any, status: int = 200) -> None:
    self.send_bytes(status, json.dumps(data).encode(), "application/json")

  def fail(self, status: int, message: str) -> None:
    self.send_json({"error": message}, status)

  def trusted(self) -> bool:
    """Reject requests that are not for this server, from a page of another
    site or through a DNS rebinding, since the server can write files."""
    host = (self.headers.get("Host") or "").lower()
    if host not in self.host_names:
      return False
    origin = self.headers.get("Origin")
    if origin and urlparse(origin).netloc.lower() not in self.host_names:
      return False
    return True

  def read_body(self, limit: int) -> Optional[bytes]:
    try:
      length = int(self.headers.get("Content-Length") or 0)
    except ValueError:
      length = -1
    if length < 0 or length > limit:
      self.fail(413, "Request too large")
      return None
    return self.rfile.read(length)

  # -- Routes -----------------------------------------------------------------

  def do_HEAD(self) -> None:
    self.do_GET()

  @answer_errors
  def do_GET(self) -> None:
    if not self.trusted():
      return self.fail(403, "Forbidden")
    path = unquote(urlparse(self.path).path)

    if path == "/api/notes":
      return self.send_json(self.store.list())
    match = re.fullmatch(r"/api/notes/([^/]+)", path)
    if match:
      try:
        return self.send_json(self.store.read(match.group(1)))
      except KeyError:
        return self.fail(404, "No such note")

    # The notes and their assets as they are on disk, the saved html pages
    if path.startswith("/n/"):
      return self.send_file(self.store.root, path[3:])
    if path == "/":
      path = "/index.html"
    return self.send_file(STATIC_DIR, path[1:])

  def send_file(self, base: Path, rel: str) -> None:
    target = (base / rel).resolve()
    if base.resolve() not in target.parents or not target.is_file():
      return self.fail(404, "Not found")
    ext = target.suffix.lower()
    if base == self.store.root:
      # The pages, their images, and the style and script that they link to
      page_file = target.parent == self.store.assets and ext in (".css", ".js")
      if ext not in IMAGE_TYPES and ext != ".html" and not page_file:
        return self.fail(404, "Not found")
    ctype = IMAGE_TYPES.get(ext) or mimetypes.guess_type(str(target))[0]
    extra = {}
    if ext == ".svg":
      # An svg can carry scripts, do not run them
      extra["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    self.send_bytes(200, target.read_bytes(),
                    (ctype or "application/octet-stream") +
                    ("; charset=utf-8" if (ctype or "").startswith("text/") or
                     ctype == "application/javascript" else ""), extra)

  @answer_errors
  def do_POST(self) -> None:
    if not self.trusted():
      return self.fail(403, "Forbidden")
    path = urlparse(self.path).path

    if path == "/api/notes":
      body = self.read_body(MAX_JSON)
      if body is None:
        return
      try:
        title = str(json.loads(body or b"{}").get("title", "")).strip()
      except (ValueError, AttributeError):
        return self.fail(400, "Bad json")
      return self.send_json({"id": self.store.create(title)}, 201)

    if path == "/api/upload":
      body = self.read_body(MAX_UPLOAD)
      if body is None:
        return
      try:
        name = unquote(self.headers.get("X-Filename") or "image.png")
        return self.send_json({"src": self.store.save_image(name, body)}, 201)
      except ValueError as error:
        return self.fail(400, str(error))
    self.fail(404, "Not found")

  @answer_errors
  def do_PUT(self) -> None:
    if not self.trusted():
      return self.fail(403, "Forbidden")
    match = re.fullmatch(r"/api/notes/([^/]+)", urlparse(self.path).path)
    if not match:
      return self.fail(404, "Not found")
    note_id = match.group(1)
    if not self.store.exists(note_id):
      return self.fail(404, "No such note")

    body = self.read_body(MAX_JSON)
    if body is None:
      return
    try:
      data = json.loads(body)
      blocks = data["blocks"]
      if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        raise ValueError("blocks must be a list of objects")
      title = str(data.get("title", "")).strip()
      # The title is done, not being typed: the file is renamed after it, and
      # the links to the note in the other notes follow the new name and title
      done = data.get("rename") is True
      # The title as it was when it was last done, the links to the note have it.
      # The title in the file may be a half typed one that was saved on the way.
      old_title = ""
      if done:
        old_title = str(data.get("old_title") or "").strip()
        old_title = old_title or self.store.read(note_id)["title"]
      self.store.write(note_id, title, blocks)
      if done:
        note_id = self.store.rename(note_id, title)
        self.store.relink(note_id, note_id, old_title, title)
    except (ValueError, KeyError, TypeError) as error:
      return self.fail(400, str(error))
    self.send_json({"ok": True, "id": note_id, "mtime": time.time()})

  @answer_errors
  def do_DELETE(self) -> None:
    if not self.trusted():
      return self.fail(403, "Forbidden")
    match = re.fullmatch(r"/api/notes/([^/]+)", urlparse(self.path).path)
    if not match:
      return self.fail(404, "Not found")
    try:
      self.store.delete(match.group(1))
    except KeyError:
      return self.fail(404, "No such note")
    self.send_json({"ok": True})


def make_server(notes_dir: Path, host: str, port: int) -> ThreadingHTTPServer:
  """Create the server, `port` 0 picks a free one."""

  class BoundHandler(Handler):
    pass

  BoundHandler.store = NoteStore(notes_dir)
  server = ThreadingHTTPServer((host, port), BoundHandler)
  names = {"%s:%d" % (host, server.server_port)}
  if host in ("127.0.0.1", "localhost"):
    names |= {"127.0.0.1:%d" % server.server_port,
              "localhost:%d" % server.server_port}
  BoundHandler.host_names = tuple(sorted(names))
  return server


def main() -> None:
  parser = argparse.ArgumentParser(description="Block based note taking app")
  parser.add_argument("--notes-dir", default=str(APP_DIR / "notes"),
                      help="Directory of the notes (default: ./notes)")
  parser.add_argument("--host", default="127.0.0.1",
                      help="Address to listen on (default: 127.0.0.1)")
  parser.add_argument("--port", type=int, default=8000)
  parser.add_argument("--reformat", action="store_true",
                      help="Rewrite the notes in the current html format, move "
                           "the images to images/, and exit")
  args = parser.parse_args()

  if args.reformat:
    store = NoteStore(Path(args.notes_dir).expanduser())
    moved = store.migrate_images()
    count = store.reformat()
    print("Reformatted %d note%s, moved %d image%s to images/" %
          (count, "" if count == 1 else "s", moved, "" if moved == 1 else "s"))
    return

  server = make_server(Path(args.notes_dir).expanduser(), args.host, args.port)
  print("Notes in %s" % Path(args.notes_dir).expanduser().resolve())
  print("Open http://%s:%d" % (args.host, server.server_port))
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass


if __name__ == "__main__":
  main()
