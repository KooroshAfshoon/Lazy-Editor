# HTML Visual Editor

A lightweight, no-code tool for editing HTML/CSS pages directly in your browser.

Give it a single file — HTML, PHP, or several other backend template formats
— or a whole project folder (templates + CSS + images), and the page opens
in your browser, where you can:

- **Edit text** — click any text on the page and type to change it
- **Replace images** — click any image to upload a new one from disk or paste a URL
- **Change colors** — click any element and pick a new text/background color
- **Reorder items** — drag and drop sibling elements (list items, cards, menu entries) to reorder them

Switch between these four modes using the buttons in the toolbar — only one
mode is active at a time, so you can't accidentally break the page while
working on something else.

Once you're happy with the result, click **Save Changes** and the original
HTML file is rewritten with your edits. The layout and CSS are left
completely untouched — only text, images, colors, and element order change.

## Works with PHP and other backend languages — no database required

You do **not** need to configure a database, run PHP, or set up any backend
server to use this tool. It never executes your code — it only reads and
rewrites the file as text. Any backend code it finds is locked and left
completely untouched; only the surrounding HTML stays editable.

Supported file types out of the box: `.html`/`.htm`, `.php`/`.phtml`, JSP
(`.jsp`), classic/`.NET` ASP (`.asp`/`.aspx`), Ruby ERB (`.erb`), EJS
(`.ejs`), Twig (`.twig`), Vue single-file components (`.vue`), Handlebars/
Mustache (`.hbs`/`.mustache`), and Laravel Blade (`.blade.php`).

Recognized code delimiters that get locked automatically:
- `<?php ... ?>` and `<?= ... ?>` (PHP)
- `<% ... %>` (ERB / JSP / classic ASP)
- `{% ... %}` and `{{ ... }}` (Twig, Jinja, Blade, Mustache, Handlebars, Vue)
- `@if`, `@foreach`, `@endif`, etc. (Laravel Blade directives)

In the editor, any locked code shows up as a small 🔒 badge and can't be
typed into. Everything else on the page — regular text, images, colors, and
element order — is fully editable as usual.

**Good to know:**
- Since the file isn't executed, an `include`/`require` of another template
  (like a shared header or footer) won't be rendered inline — open that
  file separately if you need to edit it.
- Dynamic output such as `<?php echo $username; ?>` is shown as a locked
  badge rather than the real value, since there's no running app or
  database to pull that value from.

## Features

| Feature | Description |
|---|---|
| Text editing | Click any text and type directly, no code involved |
| Image editing | Replace images via file upload or URL, plus editable alt text |
| Color editing | Change text and background color with a graphical color picker |
| Reordering | Drag and drop to reorder sibling elements (lists, cards, menus) |
| Automatic backup | A `.bak` copy of the original file is created before the first save |
| Full project support | CSS files, images, and multiple pages are served correctly |
| PHP & other backends | Edit `.php`, `.jsp`, `.asp`, `.erb`, `.twig`, `.blade.php`, and more — no server or database setup needed |
| Minimal dependencies | Just Flask and BeautifulSoup4 |

## Installation

```bash
git clone https://github.com/KooroshAfshoon/html-visual-editor.git
cd html-visual-editor
pip install -r requirements.txt
```

Requires Python 3.8+.

## Usage

### Edit a single file

```bash
python main.py path/to/page.html
python main.py path/to/page.php
```

### Edit a whole project folder (multiple pages, CSS, images)

```bash
python main.py path/to/project_folder
```

If you point it at a folder, you'll first see a list of the supported
template files found inside it so you can pick which one to edit.

The browser opens automatically. To disable that:

```bash
python main.py path/to/page.html --no-browser
```

To run on a different port (default is `5050`):

```bash
python main.py path/to/page.html --port 8080
```

## How to use it in the browser

1. Pick a mode from the toolbar at the top: **Text**, **Image**, **Color**, or **Reorder**.
2. **Text mode:** click any piece of text and type to edit it in place.
3. **Image mode:** click any image; a panel opens to upload a new file or paste an image URL.
4. **Color mode:** click any element; pick a new text color and/or background color.
5. **Reorder mode:** press and drag an item above or below another item at the same level to change the order.
6. When you're done, click **Save Changes**.

## Security notes

- This tool is meant for **local use on your own machine** only
  (the server binds to `127.0.0.1`, not to a public network interface).
- A `<filename>.bak` backup of the original file is created before the first save.
- Uploaded images are stored inside an `uploads/` folder within the project.

## Tech stack

- [Flask](https://flask.palletsprojects.com/) for the local server
- [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) to inject the editor into the HTML
- Plain JavaScript (no framework) for browser interactions (contenteditable, drag & drop, image upload)

## Author

Made by [KooroshAfshoon](https://github.com/KooroshAfshoon).

## License

MIT — free to use, modify, and distribute.
