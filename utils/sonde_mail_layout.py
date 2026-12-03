"""Dependency-free layout primitives from Sonde's native email renderer.

Source: https://github.com/danhon/sonde/blob/417aeb9ea9963da5489ed7b1f88ce566e62b4755/sonde/notify/email_html.py
The Sonde license follows.
"""

# MIT License
#
# Copyright (c) 2026 Dan Hon
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

from html import escape


INK = "#0f172a"
MUTED = "#475569"
FAINT = "#94a3b8"
RULE = "#e2e8f0"
CARD = "#ffffff"
PAGE = "#f8fafc"
RED = "#dc2626"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"


def link(href: str, text: str, *, color: str = RED) -> str:
    return (f'<a href="{escape(href, quote=True)}" '
            f'style="color:{color};text-decoration:none;">{escape(text)}</a>')


def kicker(text: str) -> str:
    return (f'<div style="font:600 13px/1.3 {MONO};letter-spacing:0.06em;'
            f'text-transform:uppercase;color:{INK};padding:0 0 4px;">'
            f"{escape(text)}</div>")


def card_open(title_html: str, href: str) -> str:
    """A post of yours: what it says, and the way to it.

    `title_html` is already escaped — or our own markup for a post with no
    preview — because the caller knows which of the two it has.
    """
    view = (f'<div style="padding-top:4px;font:11px/1.4 {SANS};">'
            f'{link(href, "view on Bluesky")}</div>') if href else ""
    return (f'<tr><td><table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" border="0" style="background:{CARD};border:1px solid '
            f'{RULE};border-radius:8px;margin:0 0 14px;">'
            f'<tr><td colspan="2" style="padding:14px 14px 0;">'
            f'<div style="font:15px/1.4 {SANS};color:{INK};word-break:break-word;'
            f'overflow-wrap:anywhere;">{title_html}</div>'
            f"{view}</td></tr>")


def page(title: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title></head>
<body style="margin:0;padding:0;background:{PAGE};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background:{PAGE};padding:18px 12px;">
  <tr><td align="center">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
         style="max-width:600px;background:{PAGE};">"""


def close(href: str) -> str:
    """Footer link, then shut the two wrapper tables and the page."""
    return (f'<tr><td align="center" style="padding:6px 0 18px;">'
            f'<div style="font:11px/1.6 {SANS};color:{FAINT};">'
            f'{link(href, href.replace("https://", ""), color=FAINT)}</div>'
            f"</td></tr></table></td></tr></table></body></html>")


def headline(title: str, sub: str | None = None) -> str:
    """The one big line at the top of an email, with an optional quiet sub."""
    sub_html = (f'<div style="font:12px/1.5 {SANS};color:{MUTED};'
                f'padding-top:3px;">{escape(sub)}</div>') if sub else ""
    return (f'<tr><td style="padding:0 2px 12px;">'
            f'<div style="font:600 19px/1.3 {SANS};color:{INK};">{escape(title)}</div>'
            f"{sub_html}</td></tr>")
