#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTML Visual Editor
--------------------
GitHub: https://github.com/KooroshAfshoon

Give this tool a single HTML/PHP/... file or a whole project folder
(templates + CSS + images) and it opens the page in your browser so you can,
directly on the rendered page:

  Text    - click any text and type to change it
  Image   - click any image to replace it (upload from disk or paste a URL)
  Color   - click any element to change its text/background color
  Reorder - drag and drop sibling elements to reorder them

No code editing required, and no backend server or database needs to be set
up: the tool never executes PHP/JSP/ASP/etc. It only edits the file as text.
Any backend code found in the file (PHP, ERB/JSP/classic ASP, Twig/Jinja,
Laravel Blade, Mustache/Handlebars, ...) is locked and left completely
untouched; only the surrounding HTML is editable.

When you're happy with the result, click "Save Changes" and the original
file is rewritten with your edits (a ".bak" backup of the original is kept
automatically before the first save).

Install:
    pip install -r requirements.txt

Run:
    python html_editor.py path/to/file.html
    python html_editor.py path/to/page.php
    python html_editor.py path/to/project_folder
"""

import sys
import os
import re
import shutil
import base64
import argparse
import webbrowser
import threading
import uuid
from html import escape as html_escape
from pathlib import Path

from flask import Flask, request, jsonify, abort, redirect, send_from_directory
from werkzeug.utils import secure_filename
from bs4 import BeautifulSoup

app = Flask(__name__, static_folder=None)

ROOT: Path = None
TARGET_FILE: Path = None

EDITOR_MARKER_ID = "__pyhtmleditor_toolbar__"
SCRIPT_MARKER_ID = "__pyhtmleditor_script__"
STYLE_MARKER_ID = "__pyhtmleditor_style__"
CODE_BLOCK_CLASS = "__code_block__"

ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp"}

# File extensions this tool will open. Plain HTML is edited as-is; every
# other extension is treated as a server-side template: any backend code
# inside it is locked (see protect_code_blocks below) while the surrounding
# HTML stays fully editable. No PHP/Ruby/Java runtime and no database is
# ever required, because the file is only ever read and written as text.
TEMPLATE_EXTENSIONS = {
    ".html", ".htm",                                   # plain HTML
    ".php", ".phtml", ".php3", ".php4", ".php5", ".php7",  # PHP
    ".jsp", ".jspx",                                    # Java Server Pages
    ".asp", ".aspx",                                    # classic / .NET ASP
    ".erb",                                             # Ruby (Rails views)
    ".ejs",                                             # Node/Express
    ".twig",                                            # Symfony / Twig
    ".vue",                                             # Vue single-file components
    ".hbs", ".mustache",                                # Handlebars / Mustache
    ".blade.php",                                       # Laravel Blade
}


# --------------------------------------------------------------------------
# Backend / template code protection
#
# We never execute the file and never need database credentials - we only
# ever read and write it as plain text. Any code block matching one of the
# patterns below is replaced with a small locked placeholder <span> before
# the file is parsed as HTML. The original source is stored base64-encoded
# inside the placeholder itself, so it can be restored byte-for-byte on
# save without the browser or the HTML parser ever touching (and possibly
# mangling) the real code.
# --------------------------------------------------------------------------

_BLADE_KEYWORDS = (
    r"if|elseif|else|endif|unless|endunless|foreach|endforeach|for|endfor|"
    r"while|endwhile|switch|case|break|default|endswitch|isset|endisset|"
    r"empty|endempty|include|extends|section|endsection|yield|show|"
    r"php|endphp|csrf|method|component|endcomponent|slot|endslot|props|"
    r"json|auth|endauth|guest|endguest|push|endpush|stack|once|endonce"
)

# Each pattern matches one backend/template code block. They are applied in
# order over the whole file, so a PHP file only ever matches the PHP
# patterns, a Blade/Twig file matches the curly-brace patterns, and so on -
# a file that happens to mix several styles is still handled correctly.
CODE_BLOCK_PATTERNS = [
    re.compile(r"<\?php.*?\?>", re.DOTALL | re.IGNORECASE),           # PHP
    re.compile(r"<\?=.*?\?>", re.DOTALL),                              # PHP short echo
    re.compile(r"<\?(?!xml).*?\?>", re.DOTALL),                        # PHP generic short tag
    re.compile(r"<%.*?%>", re.DOTALL),                                 # ERB / JSP / classic ASP
    re.compile(r"\{%.*?%\}", re.DOTALL),                               # Twig / Jinja / Nunjucks
    re.compile(r"\{\{.*?\}\}", re.DOTALL),                             # Mustache / Handlebars / Twig / Blade / Vue
    re.compile(r"@(?:" + _BLADE_KEYWORDS + r")\b(?:\([^)]*\))?"),      # Laravel Blade directives
]


# Plain alphanumeric/underscore token: safe to drop anywhere in the source -
# inside a tag's attribute value ( class="__CBLK0__" ), inside a text node,
# or between tags - without ever breaking HTML syntax, unlike a full <span>
# placeholder would if it landed inside an attribute value.
TOKEN_RE = re.compile(r"__CBLK(\d+)__")


def _token(idx: int) -> str:
    return f"__CBLK{idx}__"


def protect_code_blocks(raw: str):
    """Replace every backend/template code block with a plain-text token.
    Returns (protected_text, blocks) where blocks[i] is the original source
    of token __CBLK{i}__, in the exact order the tokens appear in the
    protected text."""
    blocks = []

    def make_repl():
        def repl(m):
            idx = len(blocks)
            blocks.append(m.group(0))
            return _token(idx)
        return repl

    protected = raw
    for pattern in CODE_BLOCK_PATTERNS:
        protected = pattern.sub(make_repl(), protected)

    # Handle a dangling, unterminated "<?php"/"<?=" with no closing "?>"
    # (PHP allows omitting the closing tag at end-of-file).
    leftover = re.search(r"<\?php|<\?=", protected)
    if leftover:
        tail = protected[leftover.start():]
        idx = len(blocks)
        blocks.append(tail)
        protected = protected[:leftover.start()] + _token(idx)

    return protected, blocks


def restore_code_blocks(text: str, blocks: list) -> str:
    """Reverse of protect_code_blocks: put the original code back, given the
    same ordered list of blocks that was produced for this file."""

    def repl(m):
        idx = int(m.group(1))
        return blocks[idx] if 0 <= idx < len(blocks) else m.group(0)

    return TOKEN_RE.sub(repl, text)


def decorate_placeholder_text(soup: BeautifulSoup) -> None:
    """Turn plain __CBLKn__ tokens that ended up inside *text nodes* into a
    small, clearly-marked, non-editable badge, purely for a nicer look in
    the editor. Tokens that landed inside attribute values (e.g.
    class="__CBLK0__") are left untouched since they aren't visible/editable
    in this tool anyway, and must not be turned into markup there."""
    for text_node in list(soup.find_all(string=TOKEN_RE)):
        parent = text_node.parent
        if parent is None:
            continue
        pieces = TOKEN_RE.split(str(text_node))
        # re.split with one capturing group -> [text, idx, text, idx, ..., text]
        new_nodes = []
        for i, piece in enumerate(pieces):
            if i % 2 == 1:
                span = soup.new_tag("span")
                span["class"] = CODE_BLOCK_CLASS
                span["contenteditable"] = "false"
                span["data-cb-id"] = piece
                span["title"] = "Protected backend code - not editable here"
                span.string = "\U0001F512 code"
                new_nodes.append(span)
            elif piece:
                new_nodes.append(soup.new_string(piece))
        prev = text_node
        for node in new_nodes:
            prev.insert_after(node)
            prev = node
        text_node.extract()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _matches_template_ext(p: Path) -> bool:
    name = p.name.lower()
    return any(name.endswith(ext) for ext in TEMPLATE_EXTENSIONS)


def resolve_root_and_target(input_path: str):
    p = Path(input_path).expanduser().resolve()
    if not p.exists():
        sys.exit(f"Path not found: {p}")

    if p.is_file():
        if not _matches_template_ext(p):
            allowed = ", ".join(sorted(TEMPLATE_EXTENSIONS))
            sys.exit(f"The input file's extension isn't supported. Allowed: {allowed}")
        return p.parent, p

    if p.is_dir():
        template_files = [f for f in p.rglob("*") if f.is_file() and _matches_template_ext(f)]
        if not template_files:
            sys.exit("No editable template files were found inside this folder.")
        return p, None

    sys.exit("Invalid path.")


def is_safe_path(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def inject_editor(html_content: str, relpath: str) -> str:
    protected_content, _blocks = protect_code_blocks(html_content)
    soup = BeautifulSoup(protected_content, "html.parser")

    if soup.html is None:
        soup = BeautifulSoup(
            f"<html><head><meta charset='utf-8'></head><body>{protected_content}</body></html>",
            "html.parser",
        )

    if soup.head is None:
        head = soup.new_tag("head")
        soup.html.insert(0, head)

    decorate_placeholder_text(soup)

    base_dir = os.path.dirname(relpath)
    base_href = f"/{base_dir}/" if base_dir else "/"
    base_tag = soup.new_tag("base", href=base_href)
    soup.head.insert(0, base_tag)

    style_tag = soup.new_tag("style")
    style_tag["id"] = STYLE_MARKER_ID
    style_tag.string = f"""
    body[data-editor-mode="text"] [data-py-text-target]:hover {{ outline:2px dashed #4caf50; cursor:text; }}
    body[data-editor-mode="image"] img:hover {{ outline:3px solid #2196f3; cursor:pointer; }}
    body[data-editor-mode="color"] [data-py-color-target]:hover {{ outline:2px dashed #ff9800; cursor:pointer; }}
    body[data-editor-mode="reorder"] [data-py-drag-target]:hover {{ outline:2px dashed #9c27b0; cursor:grab; }}
    #{EDITOR_MARKER_ID} * {{ outline:none !important; }}
    .__mode_btn__ {{ background:#33334d;color:#fff;border:0;padding:7px 12px;border-radius:6px;cursor:pointer;font-size:13px; }}
    .__mode_btn__:hover {{ background:#45456a; }}
    #__editor_panel__ input[type=text] {{ direction:ltr; text-align:left; }}
    .{CODE_BLOCK_CLASS} {{
      display:inline-block; background:#fff3cd; color:#7a5b00; border:1px dashed #d4a72c;
      border-radius:4px; padding:0 4px; font-family:monospace; font-size:12px;
      cursor:not-allowed; user-select:none;
    }}
    """
    soup.head.append(style_tag)

    toolbar_html = f"""
    <div id="{EDITOR_MARKER_ID}">
      <div style="position:fixed;top:0;left:0;right:0;z-index:2147483647;
          background:#1e1e2f;color:#fff;padding:10px 16px;display:flex;gap:10px;flex-wrap:wrap;
          align-items:center;font-family:Arial,Helvetica,sans-serif;direction:ltr;
          box-shadow:0 2px 10px rgba(0,0,0,.35);font-size:13px;">
        <strong>HTML Editor</strong>
        <button class="__mode_btn__" data-mode="text">Text</button>
        <button class="__mode_btn__" data-mode="image">Image</button>
        <button class="__mode_btn__" data-mode="color">Color</button>
        <button class="__mode_btn__" data-mode="reorder">Reorder</button>
        <span id="__editor_status__" style="opacity:.85;margin-inline-start:8px;"></span>
        <button id="__editor_save_btn__" style="margin-inline-start:auto;background:#4caf50;color:#fff;border:0;
            padding:8px 20px;border-radius:6px;cursor:pointer;font-size:14px;font-weight:bold;">
            Save Changes
        </button>
      </div>
      <div style="height:56px;"></div>
    </div>
    """

    script_html = f"""
    <script id="{SCRIPT_MARKER_ID}">
    (function () {{
      var currentMode = 'text';
      var dragSrcEl = null;
      var BLOCK_TAGS = ['SCRIPT','STYLE','BASE','LINK','META','TITLE','HEAD','HTML','BODY'];

      function isBlocked(el) {{
        return !el.tagName || BLOCK_TAGS.includes(el.tagName) ||
          !!el.closest('#{EDITOR_MARKER_ID}') || el.id === '__editor_panel__' ||
          !!el.closest('#__editor_panel__') || el.classList.contains('{CODE_BLOCK_CLASS}') ||
          !!el.closest('.{CODE_BLOCK_CLASS}');
      }}

      function markElements(root) {{
        root.querySelectorAll('*').forEach(function (el) {{
          if (isBlocked(el)) return;
          var hasDirectText = Array.prototype.some.call(el.childNodes, function (n) {{
            return n.nodeType === 3 && n.textContent.trim().length > 0;
          }});
          if (hasDirectText) el.setAttribute('data-py-text-target', '1');
          el.setAttribute('data-py-color-target', '1');
          if (el.parentElement) {{
            var count = Array.prototype.filter.call(el.parentElement.children, function (c) {{
              return c.id !== '{EDITOR_MARKER_ID}';
            }}).length;
            if (count > 1) el.setAttribute('data-py-drag-target', '1');
          }}
        }});
      }}

      function setStatus(msg) {{
        var st = document.getElementById('__editor_status__');
        if (st) st.textContent = msg;
      }}

      function removeAnyPanel() {{
        var p = document.getElementById('__editor_panel__');
        if (p) p.remove();
      }}

      function rgbToHex(rgb) {{
        if (!rgb || rgb.indexOf('rgb') === -1) return '#ffffff';
        var m = rgb.match(/\\d+/g);
        if (!m) return '#ffffff';
        function h(n) {{ n = parseInt(n, 10).toString(16); return n.length === 1 ? '0' + n : n; }}
        return '#' + h(m[0]) + h(m[1]) + h(m[2]);
      }}

      function openImagePanel(img) {{
        removeAnyPanel();
        var panel = document.createElement('div');
        panel.id = '__editor_panel__';
        panel.style = 'position:fixed;top:70px;right:20px;z-index:2147483647;background:#fff;color:#111;padding:16px;border-radius:10px;box-shadow:0 4px 20px rgba(0,0,0,.3);font-family:Arial,Helvetica,sans-serif;width:260px;';
        panel.innerHTML =
          '<div style="font-weight:bold;margin-bottom:10px;">Replace Image</div>' +
          '<input type="file" id="__img_file_input__" accept="image/*" style="margin-bottom:10px;width:100%;">' +
          '<div style="font-size:12px;color:#666;margin:8px 0;">or paste an image URL:</div>' +
          '<input type="text" id="__img_url_input__" placeholder="https://..." style="width:100%;padding:6px;margin-bottom:10px;box-sizing:border-box;">' +
          '<div style="display:flex;gap:8px;margin-bottom:10px;">' +
          '<button id="__img_apply_url__" style="flex:1;background:#2196f3;color:#fff;border:0;padding:8px;border-radius:6px;cursor:pointer;">Apply URL</button>' +
          '<button id="__img_close__" style="flex:1;background:#999;color:#fff;border:0;padding:8px;border-radius:6px;cursor:pointer;">Close</button>' +
          '</div>' +
          '<div style="font-size:12px;color:#666;">Alt text:</div>' +
          '<input type="text" id="__img_alt_input__" style="width:100%;padding:6px;box-sizing:border-box;margin-bottom:8px;" value="' + (img.getAttribute('alt') || '').replace(/"/g, '&quot;') + '">' +
          '<button id="__img_apply_alt__" style="width:100%;background:#4caf50;color:#fff;border:0;padding:8px;border-radius:6px;cursor:pointer;">Save Alt Text</button>';
        document.body.appendChild(panel);

        document.getElementById('__img_file_input__').addEventListener('change', function (e) {{
          var file = e.target.files[0];
          if (!file) return;
          var formData = new FormData();
          formData.append('image', file);
          setStatus('Uploading image...');
          fetch('/upload_image', {{ method: 'POST', body: formData }})
            .then(function (r) {{ return r.json(); }})
            .then(function (res) {{
              if (res.ok) {{
                img.setAttribute('src', res.path);
                setStatus('Image replaced (remember to save)');
                removeAnyPanel();
              }} else {{
                setStatus('Upload error: ' + (res.error || ''));
              }}
            }})
            .catch(function () {{ setStatus('Server connection error'); }});
        }});

        document.getElementById('__img_apply_url__').addEventListener('click', function () {{
          var url = document.getElementById('__img_url_input__').value.trim();
          if (url) {{ img.setAttribute('src', url); setStatus('Image changed (unsaved)'); removeAnyPanel(); }}
        }});
        document.getElementById('__img_apply_alt__').addEventListener('click', function () {{
          img.setAttribute('alt', document.getElementById('__img_alt_input__').value);
          setStatus('Alt text updated (unsaved)');
        }});
        document.getElementById('__img_close__').addEventListener('click', removeAnyPanel);
      }}

      function openColorPanel(el) {{
        removeAnyPanel();
        var computed = window.getComputedStyle(el);
        var panel = document.createElement('div');
        panel.id = '__editor_panel__';
        panel.style = 'position:fixed;top:70px;right:20px;z-index:2147483647;background:#fff;color:#111;padding:16px;border-radius:10px;box-shadow:0 4px 20px rgba(0,0,0,.3);font-family:Arial,Helvetica,sans-serif;width:240px;';
        panel.innerHTML =
          '<div style="font-weight:bold;margin-bottom:10px;">Change Color</div>' +
          '<label style="font-size:13px;">Text color:</label><br>' +
          '<input type="color" id="__color_text__" value="' + rgbToHex(computed.color) + '" style="width:100%;height:34px;margin-bottom:10px;">' +
          '<label style="font-size:13px;">Background color:</label><br>' +
          '<input type="color" id="__color_bg__" value="' + rgbToHex(computed.backgroundColor) + '" style="width:100%;height:34px;margin-bottom:10px;">' +
          '<div style="display:flex;gap:8px;">' +
          '<button id="__color_reset__" style="flex:1;background:#999;color:#fff;border:0;padding:8px;border-radius:6px;cursor:pointer;">Reset</button>' +
          '<button id="__color_close__" style="flex:1;background:#4caf50;color:#fff;border:0;padding:8px;border-radius:6px;cursor:pointer;">Done</button>' +
          '</div>';
        document.body.appendChild(panel);
        document.getElementById('__color_text__').addEventListener('input', function (e) {{ el.style.color = e.target.value; setStatus('Color changed (unsaved)'); }});
        document.getElementById('__color_bg__').addEventListener('input', function (e) {{ el.style.backgroundColor = e.target.value; setStatus('Color changed (unsaved)'); }});
        document.getElementById('__color_reset__').addEventListener('click', function () {{ el.style.color = ''; el.style.backgroundColor = ''; }});
        document.getElementById('__color_close__').addEventListener('click', removeAnyPanel);
      }}

      function setMode(mode) {{
        currentMode = mode;
        document.body.setAttribute('data-editor-mode', mode);
        document.querySelectorAll('[data-py-text-target]').forEach(function (el) {{
          el.setAttribute('contenteditable', mode === 'text' ? 'true' : 'false');
        }});
        document.querySelectorAll('[data-py-drag-target]').forEach(function (el) {{
          el.setAttribute('draggable', mode === 'reorder' ? 'true' : 'false');
        }});
        document.querySelectorAll('.__mode_btn__').forEach(function (b) {{
          b.style.background = (b.dataset.mode === mode) ? '#4caf50' : '#33334d';
        }});
        removeAnyPanel();
      }}

      document.addEventListener('DOMContentLoaded', function () {{
        markElements(document.body);
        setMode('text');

        document.querySelectorAll('.__mode_btn__').forEach(function (b) {{
          b.addEventListener('click', function () {{ setMode(b.dataset.mode); }});
        }});

        document.addEventListener('click', function (e) {{
          if (e.target.closest('.{CODE_BLOCK_CLASS}')) {{ e.preventDefault(); return; }}
          if (isBlocked(e.target) && !e.target.closest('img')) return;
          if (currentMode === 'image') {{
            var img = e.target.closest('img');
            if (img && !isBlocked(img)) {{ e.preventDefault(); openImagePanel(img); }}
          }} else if (currentMode === 'color') {{
            var el = e.target.closest('[data-py-color-target]');
            if (el && !isBlocked(el)) {{ e.preventDefault(); openColorPanel(el); }}
          }}
        }}, true);

        document.querySelectorAll('[data-py-text-target]').forEach(function (el) {{
          el.addEventListener('input', function () {{ if (currentMode === 'text') setStatus('Unsaved changes...'); }});
        }});

        document.addEventListener('dragstart', function (e) {{
          if (currentMode !== 'reorder') return;
          var el = e.target.closest('[data-py-drag-target]');
          if (!el) return;
          dragSrcEl = el;
          e.dataTransfer.effectAllowed = 'move';
          el.style.opacity = '0.4';
        }});
        document.addEventListener('dragend', function () {{
          if (dragSrcEl) dragSrcEl.style.opacity = '';
          dragSrcEl = null;
        }});
        document.addEventListener('dragover', function (e) {{
          if (currentMode !== 'reorder' || !dragSrcEl) return;
          e.preventDefault();
        }});
        document.addEventListener('drop', function (e) {{
          if (currentMode !== 'reorder' || !dragSrcEl) return;
          var el = e.target.closest('[data-py-drag-target]');
          if (!el || el === dragSrcEl) return;
          e.preventDefault();
          if (el.parentNode !== dragSrcEl.parentNode) {{
            setStatus('You can only reorder items at the same level');
            return;
          }}
          var rect = el.getBoundingClientRect();
          var before = (e.clientY - rect.top) < rect.height / 2;
          if (before) {{ el.parentNode.insertBefore(dragSrcEl, el); }}
          else {{ el.parentNode.insertBefore(dragSrcEl, el.nextSibling); }}
          setStatus('Order changed (unsaved)');
        }});

        document.getElementById('__editor_save_btn__').addEventListener('click', function () {{
          removeAnyPanel();
          var clone = document.documentElement.cloneNode(true);
          var toolbar = clone.querySelector('#{EDITOR_MARKER_ID}');
          if (toolbar) toolbar.remove();
          var scriptTag = clone.querySelector('#{SCRIPT_MARKER_ID}');
          if (scriptTag) scriptTag.remove();
          var styleTag = clone.querySelector('#{STYLE_MARKER_ID}');
          if (styleTag) styleTag.remove();
          var baseTag = clone.querySelector('base[href]');
          if (baseTag) baseTag.remove();
          var body = clone.querySelector('body');
          if (body) body.removeAttribute('data-editor-mode');
          clone.querySelectorAll('.{CODE_BLOCK_CLASS}[data-cb-id]').forEach(function (el) {{
            var id = el.getAttribute('data-cb-id');
            el.replaceWith(document.createTextNode('__CBLK' + id + '__'));
          }});
          clone.querySelectorAll('[contenteditable]').forEach(function (el) {{ el.removeAttribute('contenteditable'); }});
          clone.querySelectorAll('[draggable]').forEach(function (el) {{ el.removeAttribute('draggable'); el.style.opacity = ''; }});
          clone.querySelectorAll('[data-py-text-target]').forEach(function (el) {{ el.removeAttribute('data-py-text-target'); }});
          clone.querySelectorAll('[data-py-color-target]').forEach(function (el) {{ el.removeAttribute('data-py-color-target'); }});
          clone.querySelectorAll('[data-py-drag-target]').forEach(function (el) {{ el.removeAttribute('data-py-drag-target'); }});
          var fullHtml = '<!DOCTYPE html>\\n' + clone.outerHTML;
          fetch(window.location.pathname.replace('/edit/', '/save/'), {{
            method: 'POST',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ html: fullHtml }})
          }}).then(function (r) {{ return r.json(); }}).then(function (res) {{
            setStatus(res.ok ? 'Saved' : 'Error: ' + (res.error || ''));
          }}).catch(function () {{ setStatus('Server connection error'); }});
        }});
      }});
    }})();
    </script>
    """

    toolbar_soup = BeautifulSoup(toolbar_html, "html.parser")
    script_soup = BeautifulSoup(script_html, "html.parser")

    if soup.body is None:
        body = soup.new_tag("body")
        soup.html.append(body)

    soup.body.insert(0, toolbar_soup)
    soup.body.append(script_soup)

    return str(soup)


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

@app.route("/")
def index():
    if TARGET_FILE is not None:
        relpath = TARGET_FILE.relative_to(ROOT).as_posix()
        return redirect(f"/edit/{relpath}")

    template_files = sorted(
        f for f in ROOT.rglob("*") if f.is_file() and _matches_template_ext(f)
    )
    items = "".join(
        f'<li><a href="/edit/{f.relative_to(ROOT).as_posix()}">{f.relative_to(ROOT).as_posix()}</a></li>'
        for f in template_files
    )
    return f"""
    <html lang="en">
    <head><meta charset="utf-8"><title>Select a file to edit</title></head>
    <body style="font-family:Arial,Helvetica,sans-serif;padding:36px;background:#f7f7fb;">
      <h2>Select one of the files in this project to edit:</h2>
      <ul style="line-height:2.2;font-size:16px;">{items}</ul>
    </body></html>
    """


@app.route("/<path:filename>")
def serve_static(filename):
    target = (ROOT / filename).resolve()
    if not is_safe_path(ROOT, target) or not target.is_file():
        abort(404)
    return send_from_directory(ROOT, filename)


@app.route("/edit/<path:relpath>")
def edit_file(relpath):
    target = (ROOT / relpath).resolve()
    if not is_safe_path(ROOT, target) or not target.exists() or not target.is_file():
        abort(404)
    raw_content = target.read_text(encoding="utf-8", errors="ignore")
    return inject_editor(raw_content, relpath)


@app.route("/save/<path:relpath>", methods=["POST"])
def save_file(relpath):
    target = (ROOT / relpath).resolve()
    if not is_safe_path(ROOT, target) or not target.exists():
        return jsonify(ok=False, error="Invalid path"), 403

    data = request.get_json(silent=True) or {}
    html_content = data.get("html")
    if not html_content:
        return jsonify(ok=False, error="No content received"), 400

    # Re-derive the token -> original-code map from the file currently on
    # disk (the same deterministic scan used when the edit page was built),
    # then put every locked backend code block (PHP, Blade, ERB, ...) back
    # exactly as it was before writing the file.
    original_raw = target.read_text(encoding="utf-8", errors="ignore")
    _, blocks = protect_code_blocks(original_raw)
    final_content = restore_code_blocks(html_content, blocks)

    backup = target.with_suffix(target.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(target, backup)

    target.write_text(final_content, encoding="utf-8")
    return jsonify(ok=True)


@app.route("/upload_image", methods=["POST"])
def upload_image():
    if "image" not in request.files:
        return jsonify(ok=False, error="No file was sent"), 400
    file = request.files["image"]
    if not file or file.filename == "":
        return jsonify(ok=False, error="Empty filename"), 400

    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_IMAGE_EXT:
        return jsonify(ok=False, error="Unsupported image format"), 400

    uploads_dir = ROOT / "uploads"
    uploads_dir.mkdir(exist_ok=True)
    safe_name = secure_filename(file.filename) or f"image.{ext}"
    unique_name = f"{uuid.uuid4().hex[:8]}_{safe_name}"
    dest = uploads_dir / unique_name
    file.save(dest)
    return jsonify(ok=True, path=f"/uploads/{unique_name}")


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main():
    global ROOT, TARGET_FILE

    parser = argparse.ArgumentParser(
        description="Visual, no-code editor for HTML/PHP/JSP/ASP/ERB/Twig/Blade templates: "
                     "text, images, colors and layout order"
    )
    parser.add_argument("path", help="Path to a template file or a project folder")
    parser.add_argument("--port", type=int, default=5050, help="Port to run on (default 5050)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically")
    args = parser.parse_args()

    ROOT, TARGET_FILE = resolve_root_and_target(args.path)

    url = f"http://127.0.0.1:{args.port}/"
    print("=" * 60)
    print("HTML Visual Editor is running")
    print(f"Root folder: {ROOT}")
    if TARGET_FILE:
        print(f"Target file: {TARGET_FILE.name}")
    print(f"URL: {url}")
    print("Press Ctrl+C to stop")
    print("=" * 60)

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    app.run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
