import http.client
import json
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mn as bn  # noqa: E402  # type: ignore

ALL_BLOCKS = [
    {"type": "h1", "html": "Title <b>bold</b>"},
    {"type": "paragraph", "html": "Some <i>text</i> with <code>code</code> and $x^2$"},
    {"type": "h2", "html": "Sub"},
    {"type": "h3", "html": "Subsub"},
    {"type": "bullet", "html": "one"},
    {"type": "bullet", "html": "two"},
    {"type": "number", "html": "first"},
    {"type": "number", "html": "second"},
    {"type": "todo", "html": "done", "checked": True},
    {"type": "todo", "html": "not yet", "checked": False},
    {"type": "quote", "html": "quoted <u>text</u>"},
    {"type": "code", "lang": "python", "text": "if a < b and c > d:\n    print('x & y')\n"},
    {"type": "math", "text": "\\int_0^1 x^2 \\, dx = \\frac{1}{3}"},
    {"type": "image", "src": "assets/0123456789abcdef.png", "html": "A <i>caption</i>"},
    {"type": "divider"},
    {"type": "paragraph", "html": ""},
]


class TestRoundTrip(unittest.TestCase):

  def test_all_blocks_survive_a_round_trip(self):
    markup = bn.render_note("My note", ALL_BLOCKS)
    note = bn.parse_note(markup)
    self.assertEqual(note["title"], "My note")
    self.assertEqual(note["blocks"], ALL_BLOCKS)

  def test_render_is_stable(self):
    first = bn.render_note("T", ALL_BLOCKS)
    again = bn.render_note("T", bn.parse_note(first)["blocks"])
    self.assertEqual(first, again)

  def test_consecutive_list_items_share_a_list(self):
    markup = bn.render_blocks([
        {"type": "number", "html": "a"}, {"type": "number", "html": "b"},
        {"type": "paragraph", "html": "x"},
        {"type": "number", "html": "c"},
    ])
    self.assertEqual(markup.count("<ol>"), 2)
    self.assertEqual(markup.count("<li"), 3)

  def test_title_is_escaped(self):
    markup = bn.render_note("<script>alert(1)</script> & co", [])
    self.assertNotIn("<script>alert", markup)
    self.assertEqual(bn.parse_note(markup)["title"], "<script>alert(1)</script> & co")

  def test_code_keeps_special_characters(self):
    text = "<div class=\"a\">&amp; \"quotes\" 'x'</div>\n\tindent"
    note = bn.parse_note(bn.render_note("t", [{"type": "code", "lang": "html", "text": text}]))
    self.assertEqual(note["blocks"][0]["text"], text)

  def test_math_keeps_latex(self):
    tex = "a < b \\\\ c & d > e"
    note = bn.parse_note(bn.render_note("t", [{"type": "math", "text": tex}]))
    self.assertEqual(note["blocks"][0]["text"], tex)

  def test_unknown_block_type_is_rejected(self):
    with self.assertRaises(ValueError):
      bn.render_blocks([{"type": "iframe"}])

  def test_note_is_a_standalone_page(self):
    markup = bn.render_note("t", ALL_BLOCKS)
    self.assertTrue(markup.startswith("<!DOCTYPE html>"))
    self.assertIn("<main>", markup)
    self.assertIn('href="assets/page.css"', markup)
    self.assertIn('src="assets/page.js"', markup)


class TestSanitize(unittest.TestCase):

  def test_keeps_inline_formatting(self):
    html = "a <b>b</b> <i>i</i> <u>u</u> <s>s</s> <code>c</code> <mark>m</mark>"
    self.assertEqual(bn.sanitize_inline(html), html)

  def test_maps_equivalent_tags(self):
    self.assertEqual(bn.sanitize_inline("<strong>a</strong><em>b</em><strike>c</strike>"),
                     "<b>a</b><i>b</i><s>c</s>")

  def test_drops_scripts_and_their_content(self):
    self.assertEqual(bn.sanitize_inline("a<script>alert(1)</script>b"), "ab")
    self.assertEqual(bn.sanitize_inline("a<style>p{}</style>b"), "ab")
    self.assertEqual(bn.sanitize_inline("a<iframe src=x>hi</iframe>b"), "ab")

  def test_drops_attributes(self):
    out = bn.sanitize_inline('<b onclick="x()" style="color:red">a</b>')
    self.assertEqual(out, "<b>a</b>")

  def test_drops_unknown_tags_but_keeps_text(self):
    self.assertEqual(bn.sanitize_inline("<div>a<img src=x onerror=y>b</div>"), "ab")

  def test_links_to_other_pages(self):
    for href in ("other-page.html", "./other-page.html", "other-page.html#part", "../x.html"):
      out = bn.sanitize_inline('<a href="%s">t</a>' % href)
      self.assertIn('href="%s"' % href, out)
    # Not a name of a note: it has spaces, or it is a scheme
    self.assertEqual(bn.sanitize_inline('<a href="my page.html">t</a>'), "t")
    self.assertEqual(bn.sanitize_inline('<a href="javascript:alert(1)#x">t</a>'), "t")

  def test_links(self):
    out = bn.sanitize_inline('<a href="https://x.org/a?b=1&c=2" target="_blank" onclick="x">l</a>')
    self.assertEqual(out, '<a href="https://x.org/a?b=1&amp;c=2" rel="noopener noreferrer">l</a>')
    self.assertEqual(bn.sanitize_inline('<a href="javascript:alert(1)">l</a>'), "l")
    self.assertEqual(bn.sanitize_inline('<a href="JaVaScRiPt:alert(1)">l</a>'), "l")
    self.assertEqual(bn.sanitize_inline('<a href="data:text/html,x">l</a>'), "l")
    self.assertIn("mailto:a@b.c", bn.sanitize_inline('<a href="mailto:a@b.c">l</a>'))

  def test_escapes_text(self):
    self.assertEqual(bn.sanitize_inline("a &lt;b&gt; &amp; c"), "a &lt;b&gt; &amp; c")
    self.assertEqual(bn.sanitize_inline("1 < 2"), "1 &lt; 2")

  def test_closes_open_tags(self):
    self.assertEqual(bn.sanitize_inline("<b>a<i>b"), "<b>a<i>b</i></b>")

  def test_image_src_is_restricted(self):
    for src in ("javascript:alert(1)", "../../etc/passwd", "assets/../x.png", "file:///etc/passwd"):
      markup = bn.render_blocks([{"type": "image", "src": src, "html": ""}])
      self.assertIn('src=""', markup)
    markup = bn.render_blocks([{"type": "image", "src": "assets/ab12.png", "html": ""}])
    self.assertIn('src="assets/ab12.png"', markup)


class TestStore(unittest.TestCase):

  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.store = bn.NoteStore(Path(self.tmp.name))

  def tearDown(self):
    self.tmp.cleanup()

  def test_create_read_write_delete(self):
    note_id = self.store.create("Hello World!")
    self.assertEqual(note_id, "hello-world")
    self.assertTrue((Path(self.tmp.name) / "hello-world.html").is_file())
    self.assertEqual(self.store.read(note_id)["title"], "Hello World!")

    self.store.write(note_id, "Renamed", [{"type": "paragraph", "html": "hi"}])
    note = self.store.read(note_id)
    self.assertEqual(note["title"], "Renamed")
    self.assertEqual(note["id"], "hello-world")
    self.assertEqual(note["blocks"], [{"type": "paragraph", "html": "hi"}])

    self.store.delete(note_id)
    with self.assertRaises(KeyError):
      self.store.read(note_id)

  def test_ids_are_unique(self):
    ids = {self.store.create("Same") for _ in range(3)}
    self.assertEqual(ids, {"same", "same-2", "same-3"})
    self.assertEqual(self.store.create(""), "untitled")

  def test_rename_follows_the_title(self):
    note_id = self.store.create("Old title")
    self.store.write(note_id, "New title", [{"type": "paragraph", "html": "keep"}])
    new_id = self.store.rename(note_id, "New title")
    self.assertEqual(new_id, "new-title")
    self.assertFalse(self.store.exists("old-title"))
    self.assertEqual(self.store.read("new-title")["blocks"][0]["html"], "keep")

  def test_rename_keeps_the_id_when_it_already_matches(self):
    a = self.store.create("Same")
    b = self.store.create("Same")
    self.assertEqual((a, b), ("same", "same-2"))
    self.assertEqual(self.store.rename(a, "Same"), "same")
    self.assertEqual(self.store.rename(b, "Same"), "same-2")
    self.assertEqual(self.store.rename(a, "  Same!  "), "same")

  def test_rename_never_overwrites_another_note(self):
    a = self.store.create("Alpha")
    self.store.write(a, "Alpha", [{"type": "paragraph", "html": "alpha"}])
    b = self.store.create("Beta")
    self.assertEqual(self.store.rename(b, "Alpha"), "alpha-2")
    self.assertEqual(self.store.read("alpha")["blocks"][0]["html"], "alpha")
    self.assertTrue(self.store.exists("alpha-2"))
    self.assertFalse(self.store.exists("beta"))

  def test_rename_with_an_empty_title_keeps_the_id(self):
    note_id = self.store.create("Keep")
    self.assertEqual(self.store.rename(note_id, ""), "keep")
    self.assertEqual(self.store.rename(note_id, "   "), "keep")
    with self.assertRaises(KeyError):
      self.store.rename("missing", "x")

  def test_rename_is_safe_for_odd_titles(self):
    note_id = self.store.create("x")
    new_id = self.store.rename(note_id, "../../etc/passwd & <b>html</b>")
    self.assertEqual(new_id, "etc-passwd-b-html-b")
    self.assertEqual(sorted(p.name for p in Path(self.tmp.name).glob("*.html")), [new_id + ".html"])
    self.assertEqual(self.store.rename(new_id, "日本語"), "untitled")

  def test_page_files_are_installed_next_to_the_notes(self):
    assets = Path(self.tmp.name) / "assets"
    for name in bn.PAGE_FILES:
      self.assertEqual((assets / name).read_bytes(), (bn.PAGE_DIR / name).read_bytes())

  def test_a_changed_or_missing_page_file_is_replaced(self):
    assets = Path(self.tmp.name) / "assets"
    (assets / "page.css").write_text("body { color: red; }")
    (assets / "page.js").unlink()
    note_id = self.store.create("x")   # Writing a note installs them again
    for name in bn.PAGE_FILES:
      self.assertEqual((assets / name).read_bytes(), (bn.PAGE_DIR / name).read_bytes())
    # Also if the whole folder is gone
    import shutil
    shutil.rmtree(assets)
    self.store.write(note_id, "x", [{"type": "paragraph", "html": "a"}])
    self.assertTrue((assets / "page.css").is_file() and (assets / "page.js").is_file())

  def test_an_unchanged_page_file_is_not_rewritten(self):
    import os
    path = Path(self.tmp.name) / "assets" / "page.css"
    os.utime(path, (1000000, 1000000))
    self.store.create("x")
    self.assertEqual(path.stat().st_mtime, 1000000)

  def test_renaming_a_note_updates_the_links_to_it(self):
    import os
    target = self.store.create("Target page")
    other = self.store.create("Other")
    a = '<a href="target-page.html" rel="noopener noreferrer">the target</a>'
    b = '<a href="target-page.html#part" rel="noopener noreferrer">a part</a>'
    keep = '<a href="target-page-two.html" rel="noopener noreferrer">another</a>'
    web = '<a href="https://example.org/target-page.html" rel="noopener noreferrer">web</a>'
    blocks = [{"type": "paragraph", "html": "see %s and %s" % (a, b)},
              {"type": "bullet", "html": keep}, {"type": "paragraph", "html": web},
              {"type": "code", "lang": "html", "text": '<a href="target-page.html">x</a>'},
              {"type": "image", "src": "assets/ab.png", "html": a}]
    self.store.write(other, "Other", blocks)
    unrelated = self.store.create("Unrelated")
    os.utime(Path(self.tmp.name) / (other + ".html"), (1000000, 1000000))
    unrelated_before = (Path(self.tmp.name) / "unrelated.html").read_text()

    self.store.write(target, "Renamed target", [{"type": "paragraph", "html": "x"}])
    self.assertEqual(self.store.rename(target, "Renamed target"), "renamed-target")

    got = self.store.read(other)["blocks"]
    new_a = a.replace("target-page.html", "renamed-target.html")
    new_b = b.replace("target-page.html", "renamed-target.html")
    self.assertEqual(got[0]["html"], "see %s and %s" % (new_a, new_b))
    self.assertEqual(got[1]["html"], keep)             # Another page, only a prefix
    self.assertEqual(got[2]["html"], web)              # Another site
    self.assertEqual(got[3]["text"], '<a href="target-page.html">x</a>')   # Code
    self.assertEqual(got[4]["html"], new_a)            # A caption
    self.assertEqual((Path(self.tmp.name) / (other + ".html")).stat().st_mtime, 1000000)
    self.assertEqual((Path(self.tmp.name) / "unrelated.html").read_text(), unrelated_before)
    self.assertTrue(self.store.exists(unrelated))

  def test_link_text_follows_the_title_if_it_was_the_old_title(self):
    target = self.store.create("Old title")
    other = self.store.create("Other")
    mark = ' rel="noopener noreferrer">'
    same = '<a href="old-title.html"%s%s</a>' % (mark, "Old title")
    custom = '<a href="old-title.html"%s%s</a>' % (mark, "see my notes")
    bold = '<a href="old-title.html"%s<b>Old title</b></a>' % mark
    part = '<a href="old-title.html#part"%s%s</a>' % (mark, "Old title")
    elsewhere = '<a href="https://example.org/"%s%s</a>' % (mark, "Old title")
    blocks = [{"type": "paragraph", "html": "%s | %s | %s | %s | %s" % (same, custom, bold, part, elsewhere)},
              {"type": "bullet", "html": same}]
    self.store.write(other, "Other", blocks)

    self.store.write(target, "New & <title>", [{"type": "paragraph", "html": "x"}])
    new_id = self.store.rename(target, "New & <title>")
    self.assertEqual(new_id, "new-title")
    self.assertEqual(self.store.relink(new_id, new_id, "Old title", "New & <title>"), 1)

    got = self.store.read(other)["blocks"]
    new = "New &amp; &lt;title&gt;"
    self.assertEqual(got[0]["html"], " | ".join([
        '<a href="new-title.html"%s%s</a>' % (mark, new),                 # The old title
        '<a href="new-title.html"%s%s</a>' % (mark, "see my notes"),      # Edited: kept
        '<a href="new-title.html"%s<b>Old title</b></a>' % mark,          # Formatted: kept
        '<a href="new-title.html#part"%s%s</a>' % (mark, new),
        elsewhere]))
    self.assertEqual(got[1]["html"], '<a href="new-title.html"%s%s</a>' % (mark, new))

  def test_link_text_follows_a_new_title_with_the_same_name(self):
    # "Same name" and "SAME NAME" are the same file, the links only change text
    target = self.store.create("Same name")
    other = self.store.create("Other")
    link = '<a href="same-name.html" rel="noopener noreferrer">%s</a>'
    self.store.write(other, "Other", [{"type": "paragraph", "html": link % "Same name"}])
    self.store.write(target, "SAME NAME", [{"type": "paragraph", "html": "x"}])
    self.assertEqual(self.store.rename(target, "SAME NAME"), "same-name")
    self.assertEqual(self.store.relink("same-name", "same-name", "Same name", "SAME NAME"), 1)
    self.assertEqual(self.store.read(other)["blocks"][0]["html"], link % "SAME NAME")

  def test_the_note_itself_is_not_changed_by_relinking(self):
    target = self.store.create("Self link")
    link = '<a href="self-link.html" rel="noopener noreferrer">%s</a>'
    self.store.write(target, "Self link", [{"type": "paragraph", "html": link % "Self link"}])
    self.assertEqual(self.store.relink("self-link", "self-link", "Self link", "Other"), 0)
    self.assertEqual(self.store.read(target)["blocks"][0]["html"], link % "Self link")

  def test_relink_does_nothing_without_links(self):
    self.store.create("A")
    self.assertEqual(self.store.relink("a", "b"), 0)

  def test_bad_ids_are_rejected(self):
    for bad in ("../x", "a/b", "", ".hidden", "A", "x" * 200, "a.b"):
      with self.assertRaises(KeyError):
        self.store.path(bad)
      self.assertFalse(self.store.exists(bad))

  def test_list_is_newest_first(self):
    a = self.store.create("A")
    b = self.store.create("B")
    import os
    os.utime(Path(self.tmp.name) / (a + ".html"), (1, 1))
    self.assertEqual([n["id"] for n in self.store.list()], [b, a])

  def test_notes_get_the_permissions_of_the_umask(self):
    import os
    note_id = self.store.create("perm")
    mode = (Path(self.tmp.name) / (note_id + ".html")).stat().st_mode & 0o777
    self.assertEqual(mode, 0o666 & ~bn.UMASK)
    self.store.write(note_id, "perm", [{"type": "paragraph", "html": "x"}])
    again = (Path(self.tmp.name) / (note_id + ".html")).stat().st_mode & 0o777
    self.assertEqual(again, mode)
    self.assertIsNotNone(os)

  def test_a_note_is_written_without_a_temp_file_in_the_notes_folder(self):
    import os
    root = Path(self.tmp.name)
    note_id = self.store.create("x")
    seen = []
    replace = os.replace

    def spy(src, dst, *args, **kwargs):
      seen.append(sorted(p.name for p in root.iterdir()))   # The folder, during the save
      return replace(src, dst, *args, **kwargs)

    bn.os.replace = spy
    try:
      self.store.write(note_id, "x", [{"type": "paragraph", "html": "a"}])
    finally:
      bn.os.replace = replace
    self.assertEqual(len(seen), 1)
    self.assertFalse([n for n in seen[0] if n.endswith(".tmp")], seen)
    self.assertEqual(seen[0], ["assets", "x.html"])
    self.assertEqual(sorted(p.name for p in root.iterdir()), ["assets", "x.html"])

  def test_a_note_is_written_in_place_on_another_filesystem(self):
    root = Path(self.tmp.name)
    note_id = self.store.create("x")
    self.store.same_filesystem = lambda directory: False   # type: ignore
    self.store.write(note_id, "Other title", [{"type": "paragraph", "html": "in place"}])
    self.assertEqual(self.store.read(note_id)["blocks"][0]["html"], "in place")
    self.assertEqual(sorted(p.name for p in root.iterdir()), ["assets", "x.html"])
    self.assertEqual((root / "x.html").stat().st_mode & 0o777, 0o666 & ~bn.UMASK)

  def test_a_failed_write_leaves_no_temp_file_anywhere(self):
    import glob, os, tempfile
    note_id = self.store.create("x")
    before = set(glob.glob(os.path.join(tempfile.gettempdir(), "mn-*.tmp")))
    replace = bn.os.replace

    def fail(*args, **kwargs):
      raise OSError("disk full")

    bn.os.replace = fail
    try:
      with self.assertRaises(OSError):
        self.store.write(note_id, "x", [{"type": "paragraph", "html": "a"}])
    finally:
      bn.os.replace = replace
    after = set(glob.glob(os.path.join(tempfile.gettempdir(), "mn-*.tmp")))
    self.assertEqual(after, before)
    self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), ["assets", "x.html"])

  def test_images_move_from_assets_to_images(self):
    root = Path(self.tmp.name)
    (root / "assets" / "aaaa0000aaaa0000.png").write_bytes(b"one")
    (root / "assets" / "bbbb1111bbbb1111.JPG").write_bytes(b"two")
    (root / "assets" / "notes.txt").write_text("not an image")
    (root / "images").mkdir()
    (root / "images" / "cccc2222cccc2222.png").write_bytes(b"same")
    (root / "assets" / "cccc2222cccc2222.png").write_bytes(b"same")        # Already moved
    (root / "images" / "dddd3333dddd3333.png").write_bytes(b"images copy")
    (root / "assets" / "dddd3333dddd3333.png").write_bytes(b"other copy")   # A different file
    note = self.store.create("With images")
    blocks = [{"type": "image", "src": "assets/aaaa0000aaaa0000.png", "html": "one"},
              {"type": "image", "src": "assets/bbbb1111bbbb1111.JPG", "html": ""},
              {"type": "image", "src": "assets/missing000000000.png", "html": "gone"},
              {"type": "image", "src": "images/cccc2222cccc2222.png", "html": "new"},
              {"type": "image", "src": "https://example.org/x.png", "html": "web"}]
    self.store.write(note, "With images", blocks)

    self.assertEqual(self.store.migrate_images(), 2)
    self.assertEqual((root / "images" / "aaaa0000aaaa0000.png").read_bytes(), b"one")
    self.assertEqual((root / "images" / "bbbb1111bbbb1111.JPG").read_bytes(), b"two")
    self.assertFalse((root / "assets" / "aaaa0000aaaa0000.png").exists())
    self.assertFalse((root / "assets" / "cccc2222cccc2222.png").exists())    # A copy of the same
    self.assertEqual((root / "assets" / "dddd3333dddd3333.png").read_bytes(), b"other copy")
    self.assertTrue((root / "assets" / "notes.txt").exists())
    self.assertTrue((root / "assets" / "page.css").exists())                 # The app's
    self.assertEqual(self.store.migrate_images(), 0)

    self.assertEqual(self.store.reformat(), 1)
    srcs = [b["src"] for b in self.store.read(note)["blocks"]]
    self.assertEqual(srcs, ["images/aaaa0000aaaa0000.png", "images/bbbb1111bbbb1111.JPG",
                            "assets/missing000000000.png",      # Not moved: left as it is
                            "images/cccc2222cccc2222.png", "https://example.org/x.png"])

  def test_both_image_folders_are_read(self):
    for src in ("images/ab12.png", "assets/ab12.png"):
      self.assertEqual(bn.clean_src(src), src)
    for src in ("images/../x.png", "images/a/b.png", "other/ab.png", "javascript:x", "/images/a.png"):
      self.assertEqual(bn.clean_src(src), "")

  def test_write_leaves_no_temp_files(self):
    note_id = self.store.create("x")
    self.store.write(note_id, "x", [{"type": "paragraph", "html": "a"}])
    self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()),
                     ["assets", "x.html"])

  def test_failed_write_keeps_the_old_note(self):
    note_id = self.store.create("x")
    self.store.write(note_id, "x", [{"type": "paragraph", "html": "keep"}])
    with self.assertRaises(ValueError):
      self.store.write(note_id, "x", [{"type": "nope"}])
    self.assertEqual(self.store.read(note_id)["blocks"][0]["html"], "keep")

  def test_images(self):
    src = self.store.save_image("photo.PNG", b"data")
    self.assertRegex(src, r"^images/[0-9a-f]{16}\.png$")
    self.assertEqual((Path(self.tmp.name) / src).read_bytes(), b"data")
    self.assertEqual(self.store.save_image("other.png", b"data"), src)
    with self.assertRaises(ValueError):
      self.store.save_image("evil.html", b"<script>")
    with self.assertRaises(ValueError):
      self.store.save_image("noext", b"x")


class TestServer(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    cls.server = bn.make_server(Path(cls.tmp.name), "127.0.0.1", 0)
    cls.port = cls.server.server_port
    cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
    cls.thread.start()

  @classmethod
  def tearDownClass(cls):
    cls.server.shutdown()
    cls.server.server_close()
    cls.tmp.cleanup()

  def request(self, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
    hdrs = dict(headers or {})
    if host is not None:
      hdrs["Host"] = host
    if isinstance(body, (dict, list)):
      body = json.dumps(body).encode()
      hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=body, headers=hdrs)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res.status, res.getheader("Content-Type"), data

  def json(self, method, path, body=None, **kwargs):
    status, _, data = self.request(method, path, body, **kwargs)
    return status, json.loads(data)

  def test_note_lifecycle(self):
    status, res = self.json("POST", "/api/notes", {"title": "Server note"})
    self.assertEqual(status, 201)
    note_id = res["id"]

    status, note = self.json("GET", "/api/notes/" + note_id)
    self.assertEqual(status, 200)
    self.assertEqual(note["title"], "Server note")

    blocks = [{"type": "h1", "html": "Hi"},
              {"type": "code", "lang": "c", "text": "int main() {}"}]
    status, _ = self.json("PUT", "/api/notes/" + note_id, {"title": "New title", "blocks": blocks})
    self.assertEqual(status, 200)
    status, note = self.json("GET", "/api/notes/" + note_id)
    self.assertEqual(note["blocks"], blocks)
    self.assertIn(note_id, [n["id"] for n in self.json("GET", "/api/notes")[1]])

    # The saved file is served as a page
    status, ctype, page = self.request("GET", "/n/%s.html" % note_id)
    self.assertEqual(status, 200)
    self.assertIn("text/html", ctype or "")
    self.assertIn(b"int main() {}", page)

    status, _ = self.json("DELETE", "/api/notes/" + note_id)
    self.assertEqual(status, 200)
    self.assertEqual(self.json("GET", "/api/notes/" + note_id)[0], 404)
    self.assertEqual(self.json("DELETE", "/api/notes/" + note_id)[0], 404)

  def test_put_renames_the_file_only_when_asked(self):
    note_id = self.json("POST", "/api/notes", {"title": "First name"})[1]["id"]
    blocks = [{"type": "paragraph", "html": "text"}]

    # Not asked: the title changes, the file stays
    status, res = self.json("PUT", "/api/notes/" + note_id, {"title": "Second name", "blocks": blocks})
    self.assertEqual((status, res["id"]), (200, note_id))
    self.assertEqual(self.json("GET", "/api/notes/" + note_id)[1]["title"], "Second name")

    # Asked: the file follows the title and the response says where it is now
    status, res = self.json("PUT", "/api/notes/" + note_id,
                            {"title": "Second name", "blocks": blocks, "rename": True})
    self.assertEqual((status, res["id"]), (200, "second-name"))
    self.assertEqual(self.json("GET", "/api/notes/" + note_id)[0], 404)
    status, note = self.json("GET", "/api/notes/second-name")
    self.assertEqual((status, note["title"], note["blocks"]), (200, "Second name", blocks))
    self.assertEqual(self.request("GET", "/n/second-name.html")[0], 200)
    self.assertEqual(self.request("GET", "/n/%s.html" % note_id)[0], 404)

    # Renaming again does nothing
    res = self.json("PUT", "/api/notes/second-name", {"title": "Second name", "blocks": blocks, "rename": True})[1]
    self.assertEqual(res["id"], "second-name")

  def test_renaming_a_page_over_http_updates_the_links_to_it(self):
    target = self.json("POST", "/api/notes", {"title": "Link target"})[1]["id"]
    source = self.json("POST", "/api/notes", {"title": "Link source"})[1]["id"]
    html = '<a href="%s.html">the target</a>' % target
    self.json("PUT", "/api/notes/" + source, {"title": "Link source", "blocks": [{"type": "paragraph", "html": html}]})

    status, res = self.json("PUT", "/api/notes/" + target, {
        "title": "New target name", "rename": True, "blocks": [{"type": "paragraph", "html": "x"}]})
    self.assertEqual((status, res["id"]), (200, "new-target-name"))
    got = self.json("GET", "/api/notes/" + source)[1]["blocks"][0]["html"]
    self.assertIn('href="new-target-name.html"', got)
    self.assertNotIn(target + ".html", got)
    # The link in the saved page leads to the saved page of the new name
    status, _, page = self.request("GET", "/n/%s.html" % source)
    self.assertIn(b'href="new-target-name.html"', page)
    self.assertEqual(self.request("GET", "/n/new-target-name.html")[0], 200)

  def test_the_text_of_links_follows_the_title_over_http(self):
    target = self.json("POST", "/api/notes", {"title": "Text target"})[1]["id"]
    source = self.json("POST", "/api/notes", {"title": "Text source"})[1]["id"]
    link = '<a href="%s.html" rel="noopener noreferrer">%%s</a>' % target
    self.json("PUT", "/api/notes/" + source, {"title": "Text source",
              "blocks": [{"type": "paragraph", "html": "a " + link % "Text target" + " b " + link % "my words"}]})
    blocks = [{"type": "paragraph", "html": "x"}]

    # While the title is typed nothing is changed in the other notes, but the
    # note keeps the half typed title, it is saved on the way
    self.json("PUT", "/api/notes/" + target, {"title": "Typing", "blocks": blocks})
    self.assertIn("Text target", self.json("GET", "/api/notes/" + source)[1]["blocks"][0]["html"])
    self.assertEqual(self.json("GET", "/api/notes/" + target)[1]["title"], "Typing")

    # When it is done, the text that was the title follows it, the edited one
    # stays. The editor says what the title was, the file has "Typing" by now
    status, res = self.json("PUT", "/api/notes/" + target, {
        "title": "Final title", "blocks": blocks, "rename": True, "old_title": "Text target"})
    self.assertEqual(res["id"], "final-title")
    got = self.json("GET", "/api/notes/" + source)[1]["blocks"][0]["html"]
    self.assertIn('href="final-title.html" rel="noopener noreferrer">Final title</a>', got)
    self.assertIn(">my words</a>", got)

    # Without it the title in the file is the old one. The same, with a title
    # that gives the same file name
    self.json("PUT", "/api/notes/final-title", {"title": "FINAL TITLE", "blocks": blocks, "rename": True})
    got = self.json("GET", "/api/notes/" + source)[1]["blocks"][0]["html"]
    self.assertIn('href="final-title.html" rel="noopener noreferrer">FINAL TITLE</a>', got)
    self.assertIn(">my words</a>", got)

  def test_put_validation(self):
    note_id = self.json("POST", "/api/notes", {"title": "v"})[1]["id"]
    self.assertEqual(self.json("PUT", "/api/notes/" + note_id, {"blocks": "x"})[0], 400)
    self.assertEqual(self.json("PUT", "/api/notes/" + note_id, {"blocks": [{"type": "x"}]})[0], 400)
    self.assertEqual(self.json("PUT", "/api/notes/" + note_id, {"title": "t"})[0], 400)
    status, _, _ = self.request("PUT", "/api/notes/" + note_id, b"not json")
    self.assertEqual(status, 400)
    self.assertEqual(self.json("PUT", "/api/notes/missing", {"blocks": []})[0], 404)

  def test_upload_and_serve_image(self):
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 20
    status, res = self.json("POST", "/api/upload", png, headers={"X-Filename": "a%20b.png"})
    self.assertEqual(status, 201)
    status, ctype, data = self.request("GET", "/n/" + res["src"])
    self.assertEqual((status, ctype, data), (200, "image/png", png))

    status, res = self.json("POST", "/api/upload", b"<script>", headers={"X-Filename": "x.html"})
    self.assertEqual(status, 400)

  def test_upload_recreates_a_missing_images_dir(self):
    import shutil
    shutil.rmtree(Path(self.tmp.name) / "images", ignore_errors=True)
    status, res = self.json("POST", "/api/upload", b"png", headers={"X-Filename": "a.png"})
    self.assertEqual(status, 201)
    self.assertTrue(res["src"].startswith("images/"), res)
    self.assertEqual(self.request("GET", "/n/" + res["src"])[0], 200)
    # An image that an older version put in assets/ is still shown
    (Path(self.tmp.name) / "assets" / "0011223344556677.png").write_bytes(b"old")
    self.assertEqual(self.request("GET", "/n/assets/0011223344556677.png")[0], 200)

  def test_unexpected_errors_are_answered_with_500(self):
    original = bn.NoteStore.list
    bn.NoteStore.list = lambda self: 1 / 0  # type: ignore
    try:
      status, res = self.json("GET", "/api/notes")
    finally:
      bn.NoteStore.list = original  # type: ignore
    self.assertEqual((status, res), (500, {"error": "Server error"}))
    self.assertEqual(self.json("GET", "/api/notes")[0], 200)

  def test_upload_too_large(self):
    conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
    conn.putrequest("POST", "/api/upload")
    conn.putheader("Content-Length", str(bn.MAX_UPLOAD + 1))
    conn.putheader("X-Filename", "big.png")
    conn.endheaders()
    self.assertEqual(conn.getresponse().status, 413)
    conn.close()

  def test_foreign_host_and_origin_are_rejected(self):
    # DNS rebinding: the host is not this server
    self.assertEqual(self.request("GET", "/api/notes", host="evil.example:%d" % self.port)[0], 403)
    # A page of another site writing to the server
    status, _, _ = self.request("POST", "/api/notes", {"title": "x"},
                                headers={"Origin": "http://evil.example"})
    self.assertEqual(status, 403)
    # The page of the app itself
    status, _, _ = self.request("POST", "/api/notes", {"title": "x"},
                                headers={"Origin": "http://127.0.0.1:%d" % self.port})
    self.assertEqual(status, 201)

  def test_paths_cannot_escape(self):
    secret = Path(self.tmp.name).parent / "secret.html"
    secret.write_text("secret")
    try:
      for path in ("/n/../secret.html", "/n/%2e%2e/secret.html", "/n/..%2fsecret.html",
                   "/../mn.py", "/%2e%2e/mn.py", "/api/notes/..%2fx"):
        status, _, data = self.request("GET", path)
        self.assertEqual(status, 404, path)
        self.assertNotIn(b"secret", data)
    finally:
      secret.unlink()

  def test_only_pages_images_and_their_style_and_script_are_served(self):
    (Path(self.tmp.name) / "notes.txt").write_text("private")
    self.assertEqual(self.request("GET", "/n/notes.txt")[0], 404)
    (Path(self.tmp.name) / "assets" / "secret.txt").write_text("private")
    self.assertEqual(self.request("GET", "/n/assets/secret.txt")[0], 404)
    # A style or a script is only served from assets/
    (Path(self.tmp.name) / "evil.js").write_text("alert(1)")
    (Path(self.tmp.name) / "evil.css").write_text("a {}")
    self.assertEqual(self.request("GET", "/n/evil.js")[0], 404)
    self.assertEqual(self.request("GET", "/n/evil.css")[0], 404)

  def test_a_saved_page_gets_its_style_and_script(self):
    note_id = self.json("POST", "/api/notes", {"title": "Styled"})[1]["id"]
    status, ctype, page = self.request("GET", "/n/%s.html" % note_id)
    self.assertEqual(status, 200)
    self.assertIn(b'href="assets/page.css"', page)
    status, ctype, css = self.request("GET", "/n/assets/page.css")
    self.assertEqual(status, 200)
    self.assertIn("text/css", ctype or "")
    self.assertEqual(css, (bn.PAGE_DIR / "page.css").read_bytes())
    status, ctype, js = self.request("GET", "/n/assets/page.js")
    self.assertEqual(status, 200)
    self.assertRegex(ctype or "", r"javascript")
    self.assertEqual(js, (bn.PAGE_DIR / "page.js").read_bytes())

  def test_static_app(self):
    status, ctype, data = self.request("GET", "/")
    self.assertEqual(status, 200)
    self.assertIn("text/html", ctype or "")
    self.assertIn(b"<title>mn</title>", data)
    self.assertEqual(self.request("GET", "/app.js")[0], 200)
    self.assertEqual(self.request("GET", "/app.css")[0], 200)
    self.assertEqual(self.request("GET", "/nope.js")[0], 404)


OLD_FORMAT_NOTE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Old note</title>
</head>
<body>
<main>
<h1 data-block="h1">Heading</h1>
<p data-block="paragraph">Text with <b>bold</b></p>
<ol>
  <li data-block="number">first</li>
</ol>
<pre data-block="code" data-lang="c"><code class="language-c">int x;</code></pre>
<div data-block="math" class="math">$$
a + b
$$</div>
<figure data-block="image"><img src="assets/ab.png" alt=""><figcaption>cap</figcaption></figure>
<hr data-block="divider">
</main>
</body>
</html>
"""

LONG = ("A sentence that is long enough to be wrapped, with <b>bold text</b>, "
        "<i>italic text</i>, <code>code</code> and a "
        '<a href="https://example.org/a/long/path/to/a/page" '
        'rel="noopener noreferrer">link text</a> in '
        "it, so that it goes past the eighty columns more than once.")


def main_lines(markup):
  lines = markup.split("\n")
  return lines[lines.index("    <main>") + 1:lines.index("    </main>")]


class TestFormat(unittest.TestCase):

  def test_exact_output_of_a_small_note(self):
    markup = bn.render_note("T", [
        {"type": "paragraph", "html": "Hi"},
        {"type": "bullet", "html": "a"}, {"type": "bullet", "html": "b"},
        {"type": "image", "src": "assets/ab.png", "html": "cap"},
        {"type": "divider"},
    ])
    self.assertEqual("\n".join(main_lines(markup)), "\n".join([
        '      <p data-block="paragraph">Hi</p>',
        "      <ul>",
        '        <li data-block="bullet">a</li>',
        '        <li data-block="bullet">b</li>',
        "      </ul>",
        '      <figure data-block="image">',
        '        <img src="assets/ab.png" alt="">',
        "        <figcaption>cap</figcaption>",
        "      </figure>",
        '      <hr data-block="divider">']))
    self.assertIn("\n    <title>T</title>\n", markup)
    self.assertTrue(markup.endswith("  </body>\n</html>\n"))

  def test_wrapped_at_80_columns(self):
    blocks = [{"type": kind, "html": LONG} for kind in
              ("paragraph", "h1", "h2", "h3", "quote", "bullet", "number", "todo")]
    blocks.append({"type": "image", "src": "assets/ab.png", "html": LONG})
    markup = bn.render_note("A title " * 12, blocks)
    inside = main_lines(markup)
    for line in markup.split("\n"):
      if line in inside:
        # In the text a word is not broken, nor is a url
        ok = len(line) <= 80 or " " not in line.strip()
      else:
        ok = len(line) <= 80   # The page around it, the title included
      self.assertTrue(ok, "%d columns: %s" % (len(line), line))

  def test_the_page_around_the_blocks_is_80_columns(self):
    markup = bn.render_note("t", [])
    self.assertEqual([l for l in markup.split("\n") if len(l) > 80], [])

  def test_the_linked_files_are_80_columns(self):
    for name in bn.PAGE_FILES:
      for number, line in enumerate((bn.PAGE_DIR / name).read_text().split("\n"), 1):
        self.assertLessEqual(len(line), 80, "%s:%d: %s" % (name, number, line))

  def test_indentation(self):
    blocks = [{"type": "bullet", "html": LONG}, {"type": "image", "src": "assets/ab.png", "html": LONG},
              {"type": "math", "text": "a\n  b"}, {"type": "paragraph", "html": LONG}]
    lines = main_lines(bn.render_note("t", blocks))
    for line in lines:
      if line.strip():
        indent = len(line) - len(line.lstrip(" "))
        self.assertEqual(indent % 2, 0, line)   # Two spaces a level
        self.assertGreaterEqual(indent, 6, line)  # Inside html, body and main

    # A block is at the level of main's content, its text one level deeper
    start = lines.index('      <p data-block="paragraph">')
    for line in lines[start + 1:]:
      if line.strip() == "</p>":
        self.assertEqual(line, "      </p>")
        break
      self.assertEqual(len(line) - len(line.lstrip(" ")), 8, line)
    self.assertIn("      <ul>", lines)
    self.assertIn('        <li data-block="bullet">', lines)
    self.assertIn("        <figcaption>", lines)

  def test_the_language_of_code_is_optional(self):
    plain = bn.render_note("t", [{"type": "code", "lang": "", "text": "a < b\n"}])
    self.assertIn('<pre data-block="code"><code>a &lt; b\n</code></pre>', plain)
    self.assertNotIn("data-lang", plain)
    self.assertNotIn("language-", plain.split("<main>")[1])
    self.assertEqual(bn.parse_note(plain)["blocks"], [{"type": "code", "lang": "", "text": "a < b\n"}])
    # No lang at all, and only spaces
    for block in ({"type": "code", "text": "x"}, {"type": "code", "lang": "  ", "text": "x"}):
      self.assertNotIn("data-lang", bn.render_note("t", [block]))
    # With one it is as before
    with_lang = bn.render_note("t", [{"type": "code", "lang": "python", "text": "x"}])
    self.assertIn('<pre data-block="code" data-lang="python"><code class="language-python">x', with_lang)
    self.assertEqual(bn.parse_note(with_lang)["blocks"][0]["lang"], "python")

  def test_code_is_not_indented_or_wrapped(self):
    code = "def f():\n    return 'a very long line ' + 'x' * 100 + 'y' * 100 + 'z' * 100\n"
    markup = bn.render_note("t", [{"type": "code", "lang": "python", "text": code}])
    self.assertIn("<code class=\"language-python\">def f():\n    return 'a very long", markup)
    self.assertEqual(bn.parse_note(markup)["blocks"][0]["text"], code)

  def test_wrapped_text_round_trips(self):
    cases = [
        LONG,
        "double  space and a long run of words " * 6,
        "entities &lt;b&gt; &amp; \"quotes\" " * 6 + "end",
        "line one<br>line two that is a bit longer than the line limit allows for " * 3,
        "a" * 120,                                                  # One long word
        "word " * 40 + '<a href="https://example.org/" rel="noopener noreferrer">' + "link " * 30 + "</a>",
        "nbsp\xa0between and\xa0more " * 8,
        "",
    ]
    for html in cases:
      for kind in ("paragraph", "h2", "quote", "bullet"):
        note = bn.parse_note(bn.render_note("t", [{"type": kind, "html": html}]))
        self.assertEqual(note["blocks"], [{"type": kind, "html": html.strip()}], (kind, html))

  def test_long_caption_and_title_round_trip(self):
    title = "A very long title " * 8
    note = bn.parse_note(bn.render_note(title, [{"type": "image", "src": "assets/ab.png", "html": LONG}]))
    self.assertEqual(note["title"], title.strip())
    self.assertEqual(note["blocks"][0]["html"], LONG)

  def test_math_is_indented_but_not_reflowed(self):
    tex = "a = b \\\\\n  c = d % a comment\n\n  e = f " + "+ g " * 40
    markup = bn.render_note("t", [{"type": "math", "text": tex}])
    lines = main_lines(markup)
    self.assertEqual(lines[0], '      <div data-block="math" class="math">')
    self.assertEqual(lines[1], "        $$")
    self.assertEqual(lines[2], "        a = b \\\\")
    self.assertEqual(lines[3], "          c = d % a comment")
    self.assertEqual(lines[4], "")
    self.assertEqual(bn.parse_note(markup)["blocks"][0]["text"], tex)

  def test_math_with_no_text(self):
    markup = bn.render_note("t", [{"type": "math", "text": ""}])
    self.assertEqual(bn.parse_note(markup)["blocks"], [{"type": "math", "text": ""}])

  def test_empty_note(self):
    markup = bn.render_note("t", [])
    self.assertNotIn("@BLOCKS@", markup)
    self.assertEqual(bn.parse_note(markup)["blocks"], [])

  def test_old_format_is_still_read(self):
    note = bn.parse_note(OLD_FORMAT_NOTE)
    self.assertEqual(note["title"], "Old note")
    self.assertEqual(note["blocks"], [
        {"type": "h1", "html": "Heading"},
        {"type": "paragraph", "html": "Text with <b>bold</b>"},
        {"type": "number", "html": "first"},
        {"type": "code", "lang": "c", "text": "int x;"},
        {"type": "math", "text": "a + b"},
        {"type": "image", "src": "assets/ab.png", "html": "cap"},
        {"type": "divider"},
    ])

  def test_the_page_numbers_the_figures(self):
    markup = bn.render_note("t", [{"type": "image", "src": "assets/ab.png", "html": "cap"}])
    css = (bn.PAGE_DIR / "page.css").read_text(encoding="utf-8")
    self.assertIn("counter-reset: figure;", css)
    self.assertIn('content: "Figure " counter(figure) ": ";', css)
    # The number is not in the caption, it is generated
    self.assertIn("<figcaption>cap</figcaption>", markup)
    self.assertNotIn("Figure 1", markup)

  def test_style_and_script_are_linked_not_embedded(self):
    markup = bn.render_note("t", ALL_BLOCKS)
    self.assertNotIn("<style", markup)
    self.assertNotIn("</style>", markup)
    # Every script has a src, none has code
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", markup, re.S)
    self.assertGreaterEqual(len(scripts), 1)
    for attrs, code in scripts:
      self.assertIn("src=", attrs)
      self.assertEqual(code.strip(), "")
    self.assertIn('<link rel="stylesheet" href="assets/page.css">', markup)
    self.assertIn('<script defer src="assets/page.js"></script>', markup)
    # The libraries are loaded by the script, no url of a cdn is in the note
    self.assertNotIn("cdn.jsdelivr", markup)
    self.assertNotIn("https://", markup.split("<main>")[0])

  def test_the_linked_files_have_what_was_embedded(self):
    css = (bn.PAGE_DIR / "page.css").read_text(encoding="utf-8")
    for rule in ("figcaption:empty", "main > :first-child", "ul.todo",
                 "prefers-color-scheme: dark", "main pre code.hljs"):
      self.assertIn(rule, css)
    js = (bn.PAGE_DIR / "page.js").read_text(encoding="utf-8")
    for call in ("renderMathInElement", "hljs.highlightElement"):
      self.assertIn(call, js)
    # They are loaded from a cdn only if the note needs them
    for what in ("katex@", "highlightjs/cdn-release@", "/\\$/.test("):
      self.assertIn(what, js)
    # Only code that has a language is highlighted, the rest is not guessed
    self.assertIn('pre code[class*="language-"]', js)
    self.assertNotIn('"pre code")', js)

  def test_the_linked_files_make_a_table_of_contents(self):
    js = (bn.PAGE_DIR / "page.js").read_text(encoding="utf-8")
    for what in ('querySelectorAll("h1, h2, h3")', '"toc"', 'link.href = "#" + id'):
      self.assertIn(what, js)
    css = (bn.PAGE_DIR / "page.css").read_text(encoding="utf-8")
    for what in (".toc {", "position: fixed;", "right: 1.5rem;", ".toc .toc-h2", ".toc .toc-h3",
                 "min-width: 1250px"):
      self.assertIn(what, css)
    # Not in the note itself: it is made when the page is shown
    self.assertNotIn("toc", bn.render_note("t", [{"type": "h1", "html": "A"}]))


class TestReformat(unittest.TestCase):

  def test_old_notes_are_rewritten_once_and_keep_their_time(self):
    import os
    with tempfile.TemporaryDirectory() as tmp:
      store = bn.NoteStore(Path(tmp))
      path = Path(tmp) / "old.html"
      path.write_text(OLD_FORMAT_NOTE, encoding="utf-8")
      os.utime(path, (1000000, 1000000))
      current = store.create("Current")

      self.assertEqual(store.reformat(), 1)
      self.assertEqual(path.stat().st_mtime, 1000000)
      self.assertIn('\n      <h1 data-block="h1">Heading</h1>\n', path.read_text(encoding="utf-8"))
      self.assertEqual(store.read("old")["blocks"], bn.parse_note(OLD_FORMAT_NOTE)["blocks"])
      self.assertEqual(store.read("old")["title"], "Old note")
      self.assertTrue(store.exists(current))
      self.assertEqual(store.reformat(), 0)


if __name__ == "__main__":
  unittest.main()
