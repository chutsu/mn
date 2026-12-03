# mn

A small, [Notion](https://www.notion.so) style note taking web app. Everything
is a block: paragraphs, headings, lists, to-dos, quotes, code, LaTeX math and
images. Every note is saved as a plain, standalone HTML file, so the notes are
easy to version control, diff and open without the app.

![mn: the list of pages, a page with headings, math, code, an image and a link, and the saved HTML](docs/demo.gif)

Python 3.8+, standard library only. Nothing to install.

    ./mn.py                        # Notes in ./notes, http://127.0.0.1:8000
    ./mn.py --notes-dir ~/notes    # Keep the notes somewhere else
    ./mn.py --port 9000

The first page is the list of your notes, with a search box and a New page
button, newest first. Click a note to open it, "All notes" (or the Notes title
in the sidebar) to come back. An address that ends in `#name-of-a-page` opens
that page. A page that has headings shows a table of contents at the top right
(on wide windows): the headings, indented by level, the one you are at is
marked, and a click goes to it. Pages that are saved have one too.

The page loads [KaTeX](https://katex.org) and [highlight.js](https://highlightjs.org)
from a CDN, so math and highlighted code need internet access.

## Editing

| Do this                              | To get                                    |
| ------------------------------------ | ----------------------------------------- |
| `/` in an empty block                | the block menu, type to filter, Enter     |
| `# `, `## `, `### ` + space          | heading 1, 2, 3                           |
| `- ` or `* ` + space                 | bulleted list                             |
| `1. ` + space                        | numbered list                             |
| `[] ` + space                        | to-do                                     |
| `> ` + space                         | quote                                     |
| ```` ``` ```` + Enter                | code block, the language is an optional field (code without one is not highlighted) |
| `$$` + Enter                         | math block, LaTeX with a live preview     |
| `---` + Enter                        | divider                                   |
| Enter / Shift+Enter                  | new block (splits at the caret) / new line |
| Backspace at the start of a block    | turn into text, then merge with the above |
| Select text                          | toolbar: bold, italic, underline, strike, code, link |
| `[[` and a name                      | link to another page (a list of your pages, Enter to pick one; a name that is not there offers to make the page) |
| Ctrl+K, then a page name             | link the selected text to a page (arrows pick one from the list) |
| Ctrl+click (Cmd on a Mac) a link     | open it, a page in the editor, a website in a new tab |
| Ctrl+B / I / U / E / K               | bold, italic, underline, code, link       |
| `$x^2$` inside text                  | inline math, rendered in the saved page   |
| Paste or drop an image               | image block, saved in `images/`, with the cursor in its caption |
| Click an image                       | type its caption, shown as "Figure 1: ..." (Enter goes on to the next block) |
| Drag the `⋮⋮` handle                 | move a block |
| Click the `⋮⋮` handle                | turn the block into another type (its text is kept), duplicate or delete it |
| Shift+Enter or Esc in code or math   | leave the block                           |
| Ctrl+S                               | save now (it saves 0.7 s after a change)  |

## Files

    notes/
      kalman-filter-notes.html     one file per note, named after its title
      images/
        3f9a1c0b7d2e4a55.png       images, named by the hash of their content
      assets/
        page.css                   the style that the notes link to
        page.js                    math, highlighting and the table of contents

A note is a normal HTML page (open it in a browser, math and code included),
with one element per block in `<main>`, tagged with `data-block`. The page links
to its style and script (`assets/page.css` and `assets/page.js`, next to the
notes, so they are in the repository too) and to KaTeX and highlight.js on a
CDN, nothing is embedded in it:

```html
<main>
  <h1 data-block="h1">Kalman filter notes</h1>
  <p data-block="paragraph">
    The filter keeps a <b>mean</b> and a covariance, and a long text is
    wrapped at 80 columns.
  </p>
  <div data-block="math" class="math">
    $$
    \hat{x}_{k|k-1} = F \hat{x}_{k-1}
    $$
  </div>
  <ul>
    <li data-block="bullet">Predict</li>
    <li data-block="bullet">Update</li>
  </ul>
  <pre data-block="code" data-lang="python"><code class="language-python">x = F @ x</code></pre>
  <pre data-block="code"><code>code without a language has no data-lang</code></pre>
  <figure data-block="image">
    <img src="images/3f9a1c0b7d2e4a55.png" alt="">
    <figcaption>A caption</figcaption>
  </figure>
</main>
```

The block types are `paragraph`, `h1`, `h2`, `h3`, `bullet`, `number`, `todo`,
`quote`, `code`, `math`, `image` and `divider`, see the top of `mn.py`.
The file is written the same way every time, indented with two spaces and
wrapped at 80 columns, so a change to a note is a small diff. Text is wrapped at
the spaces between words, which does not change the page, and is joined again
when the note is read. The exceptions are code (its whitespace counts, so it is
written as it is), math (indented, but the lines are yours since LaTeX can have
comments) and urls, which cannot be broken. The app only edits what is inside
`<main>`, and the page around it is regenerated on save.

The captions of images are numbered "Figure 1:", "Figure 2:" and so on, in the
order of the page: only images that have a caption count, and the numbers change
when you add, delete or move an image. The number is not in the file, the caption
is only your text, the page numbers them with CSS counters.

`assets/page.css` and `assets/page.js` belong to the app: it copies them from
its `page/` folder when it starts and before it saves a note, and replaces a
copy that is missing or different. To change the look of the notes, edit
`page/page.css` and restart.

A note that was written by an older version is read as it is and rewritten in
the current format when it is next saved. Older versions kept the images in
`assets/`, those still show. To rewrite all the notes at once and move the
images to `images/`, for one tidy commit (the modification times are kept), stop
the app and run:

    ./mn.py --notes-dir ~/notes --reformat

A note is saved in one step, so that a crash cannot leave half a note: the text
is written to a temporary file in the system temp folder (`/tmp`), and replaces
the note. Nothing temporary is ever in the notes folder, where it would show up
in git. That needs the temp folder to be on the same filesystem as the notes, on
another one the note is written in place.

The file is renamed after the title when you finish editing it (click away or
press Enter), not on every key. A title that is already taken gets a `-2`, and
an empty title keeps the name. The renamed file is a normal rename in git.

To version control the notes, make the notes directory a git repository:

    git -C ~/notes init
    ./mn.py --notes-dir ~/notes

## Links between pages

A link to another page is a normal relative link to its file, `<a
href="other-page.html">`, so it works in the saved pages and when the files are
opened from disk. Type `[[` in a block to pick a page from a list of your pages
(it shows what matches what you type), or choose "Link to page" from the `/`
menu. If no page has the name you typed, the last choice makes the page and
links to it. The link shows the title of the page, and you can change the text
as you like.

When a page is renamed (you finish editing its title: click away or press
Enter), the links to it in the other pages follow: they point at the new file
name, and a link whose text is the old title gets the new title. A link whose
text you changed, or formatted, keeps it. This also holds when the new title
gives the same file name, e.g. "Notes" and "NOTES". The other pages are changed
in their links only, and keep their modification time. The page itself is not
touched this way, if it links to itself, as you are editing it. A link to a page that is gone, because it was deleted, is
shown in red with a dotted line in the editor. Clicking a link edits its text,
Ctrl+click follows it.

## Security

The server listens on `127.0.0.1` only and refuses requests for another host
name or from a page of another site, since it can write files. Do not expose it
on a network with `--host 0.0.0.0`: there is no login. The inline text of a
note is sanitized when it is saved (only bold, italic, underline, strike, code,
mark, sub, sup, links and line breaks stay) and images must be from `images/`
(or `assets/` of an older version) or `http(s)`.

## The demo

`docs/demo.gif` is made by `docs/make_demo.py`: it starts mn on a temporary
folder of notes, types into it with real key events in a headless Chrome, and
records the screen (it needs `google-chrome` and `ffmpeg`, nothing else). Run it
again after changing how mn looks.

## Tests

    python3 -m unittest discover -s tests
