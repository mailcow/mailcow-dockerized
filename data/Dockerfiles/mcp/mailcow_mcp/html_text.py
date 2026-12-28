"""Untrusted HTML mail to text: only what a mail client shows its reader, without invisible characters."""

from __future__ import annotations

import html.parser
import re
import sys
import unicodedata
from collections import Counter
from typing import Any

# Characters that render as nothing or reorder text: every format character (category Cf: Unicode tags, bidi controls,
# zero-width characters) and the variation selectors. Text hidden in them reaches the agent but never the user.
_INVISIBLE = re.compile("[" + "".join(re.escape(chr(c)) for c in range(sys.maxunicode + 1)
                                      if unicodedata.category(chr(c)) == "Cf") + "\ufe00-\ufe0f\U000e0100-\U000e01ef]")
# Removed without counting: common in ordinary mail and hiding nothing (soft hyphen, byte order mark, joiners,
# emoji or text style)
_HARMLESS_INVISIBLE = "\u00ad\ufeff\u200c\u200d\ufe0e\ufe0f"


def strip_invisible(text: str) -> tuple[str, int]:
    """text without invisible characters, and how many were removed (harmless ones not counted)"""
    cleaned = _INVISIBLE.sub("", text)
    removed = len(text) - len(cleaned)
    if removed:
        removed -= sum(text.count(c) for c in _HARMLESS_INVISIBLE)
    return cleaned, removed


# Control characters but tab and line breaks (terminal escapes, NUL, C1 controls)
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")

# Hidden text in HTML mail. This is a coarse filter for the usual tricks, no CSS engine, and removes rather too much.
# It cannot catch everything: the text it returns is still untrusted. Numbers are bounded, so matching stays linear.
_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_HIDES = re.compile(r"""(?:^|;)(?:
    display:none | visibility:(?:hidden|collapse) | mso-hide:all | content-visibility:hidden
  | position:(?:absolute|fixed) | (?:clip|clip-path|transform|scale):(?!none|auto) | filter:[^;]*opacity
  | opacity:(?:0?\.[0-4]|0(?![.\d])|0\.0|[0-4]?\d(?:\.\d{0,9})?%)
  | (?:max-)?(?:height|width):[0-2](?:\.\d{0,9})?(?:px|pt)?(?![\w.%]) | line-height:0(?![\w.%])
  | (?:text-indent|margin(?:-\w{1,6})?|left|top):[^;]*-(?:[5-9]\d|\d{3})
  | color:(?:transparent|rgba\([^;]*[ ,/]0?(?:\.[0-4]\d{0,9})?\))
)""", re.X)
_FONT_SIZE = re.compile(r";font(?:-size)?:(?:[a-z]+ )*(\d{0,4}(?:\.\d{0,9})?)(px|pt|em|rem|%)?(?![\d.])")
_TEXT_COLOR = re.compile(r";color:([^;!]*)")
_BACKGROUND = re.compile(r";background(?:-color)?:(#\w+|(?:rgb|hsl)a?\([^;)]*\)|[a-z]+)")
_RGB = re.compile(r"rgba?\((\d{1,3})[ ,]+(\d{1,3})[ ,]+(\d{1,3})")
_HSL = re.compile(r"hsla?\([^;)%]*%[ ,]+(\d{1,3})")  # only the lightness
_LIGHT = frozenset("aliceblue azure beige cornsilk floralwhite gainsboro ghostwhite honeydew ivory lavender lavenderblush"
                   " lightcyan lightyellow linen mintcream oldlace seashell snow white whitesmoke".split())
_NO_COLOR = frozenset(("none", "transparent", "inherit", "initial", "unset", "url", "var", ""))
Color = tuple[int, int, int] | str


def _color(value: str) -> Color | None:
    """A colour as r, g, b; a name we do not know as itself; None if value sets none"""
    value = value.strip().lower()
    if value in _LIGHT:
        return (255, 255, 255)
    if value in ("black", "windowtext"):
        return (0, 0, 0)
    if m := re.fullmatch(r"#?([0-9a-f]{6})(?:[0-9a-f]{2})?|#([0-9a-f]{3})[0-9a-f]?", value):
        h = m[1] or "".join(c * 2 for c in m[2])
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    if m := _RGB.match(value):
        return (int(m[1]), int(m[2]), int(m[3]))
    if m := _HSL.match(value):
        return (int(m[1]) * 255 // 100,) * 3
    return value if value.isalpha() and value not in _NO_COLOR else None


def _same(a: Color, b: Color) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return max(abs(x - y) for x, y in zip(a, b)) < 48


# What a style attribute or rule says: hidden for good, tiny font, text colour, background (None: nothing)
Style = tuple[bool, bool | None, Color | None, Color | None]
_ROOT: Style = (False, False, (0, 0, 0), (255, 255, 255))


def _style(css: str) -> Style:
    css = " ".join(_COMMENT.sub("", css).lower().split())
    css = ";" + re.sub(r" ?([:;,!]) ?", r"\1", css)
    tiny = None
    for number, unit in _FONT_SIZE.findall(css):
        size = float(number) if number.strip(".") else 99.0
        # relative sizes only count when tiny themselves, else the parent decides
        tiny = (True if size < (30 if unit == "%" else 0.3) else tiny) if unit in ("em", "rem", "%") else size < 6
    colors = [c for value in _TEXT_COLOR.findall(css) if (c := _color(value))]
    grounds = [c for value in _BACKGROUND.findall(css) if (c := _color(value))]
    # nobody needs escapes to write a style by hand: they are used to get past filters
    hides = _HIDES.search(css) is not None or "\\" in re.sub(r'"[^"]*"', "", css)
    return hides, tiny, colors[-1] if colors else None, grounds[-1] if grounds else None


def _merge(a: Style, b: Style) -> Style:
    return (a[0] or b[0], *(x if y is None else y for x, y in zip(a[1:], b[1:])))  # type: ignore[return-value]


class _TextExtractor(html.parser.HTMLParser):
    """HTML to text. Text a mail client might not show is left out and counted in hidden_parts."""
    SKIP = {"script", "style", "title", "noscript", "template", "svg", "math", "iframe", "noframes", "noembed", "dialog",
            "datalist", "object", "audio", "video", "canvas"}
    BREAK = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "pre", "hr"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    MAX_CSS = 200_000

    def __init__(self, rules: dict[str, Style] | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_parts = 0
        self._stack: list[tuple[str, Style]] = [("", _ROOT)]  # open elements that are shown
        self._open: Counter[str] = Counter()  # their tags
        # Inside a hidden element only its own tag is counted, so no other end tag can end it
        self._hidden_tag, self._hidden_depth = "", 0
        self._css_left = self.MAX_CSS
        self._rules = rules or {}  # by ".class", "#id", tag or "*"
        self.rules: dict[str, Style] = {}  # what the <style> blocks of this document say

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.BREAK:
            self.parts.append("\n")
        if tag in self.VOID:
            return
        if self._hidden_depth:
            self._hidden_depth += tag == self._hidden_tag
            return
        values = {name: value or "" for name, value in reversed(attrs)}  # of an attribute given twice the first counts
        style = self._stack[-1][1]
        if self._rules:
            for key in ("*", tag, *("." + c for c in values.get("class", "").lower().split()), "#" + values.get("id", "").lower()):
                if key in self._rules:
                    style = _merge(style, self._rules[key])
        if tag == "font":
            style = _merge(style, (False, None, _color(values.get("color", "")), None))
        style = _merge(style, (False, None, None, _color(values.get("bgcolor", ""))))
        if "style" in values:
            style = _merge(style, _style(values["style"]))
        if style[0] or tag in self.SKIP or "hidden" in values or values.get("aria-hidden", "").lower() == "true":
            self._hidden_tag, self._hidden_depth = tag, 1
        else:
            self._stack.append((tag, style))
            self._open[tag] += 1

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        # <div/> is an open <div> in HTML: what follows is its content. <svg/> and <math/> close themselves.
        self.handle_starttag(tag, attrs)
        if tag in ("svg", "math"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BREAK:
            self.parts.append("\n")
        if self._hidden_depth:
            self._hidden_depth -= tag == self._hidden_tag
        elif self._open[tag]:  # an end tag without a start tag is ignored
            closed = ""
            while closed != tag:
                closed = self._stack.pop()[0]
                self._open[closed] -= 1

    def _add_rules(self, css: str) -> None:
        """The top level rules of a <style> block. Rules in @media apply only sometimes, typically the mobile or desktop
        version of a newsletter: a client shows that text."""
        text, selectors, depth = "", "", 0
        for token in re.split(r"([{}])", _COMMENT.sub("", css)):
            if token == "{":
                selectors = text if depth == 0 else selectors
                depth += 1
            elif token == "}":
                if depth == 1:
                    self._add_rule(selectors.rpartition(";")[2].lower(), _style(text))  # after @import ...;
                depth = max(0, depth - 1)
            text = token if token not in ("{", "}") else ""

    def _add_rule(self, selectors: str, style: Style) -> None:
        if selectors.lstrip().startswith("@") or style == (False, None, None, None):
            return
        for selector in selectors.split(","):
            # Only the last part counts, without its context. [class=x] stands for .x
            last = (re.sub(r"\[class~?=[\"']?([\w-]+)[\"']?\]", r".\1", selector).split() or [""])[-1].rpartition(">")[2]
            if "[" not in last and not re.search(r":(?:hover|focus|active|visited|:)", last):
                last = last.partition(":")[0]
                for key in re.findall(r"[.#][\w-]+", last) or [last]:
                    self.rules[key] = _merge(self.rules.get(key, (False, None, None, None)), style)

    def handle_data(self, data: str) -> None:
        if self._hidden_depth:
            if self._hidden_tag == "style":
                self._add_rules(data[: self._css_left])
                self._css_left = max(0, self._css_left - len(data))
            elif data.strip() and self._hidden_tag not in ("script", "title"):
                self.hidden_parts += 1
            return
        _, tiny, color, background = self._stack[-1][1]
        if tiny or _same(color, background):  # type: ignore[arg-type]
            self.hidden_parts += bool(data.strip())
        else:
            self.parts.append(data)


_INLINE_DATA = re.compile(r"""(?<=["'])data:[\w/+.-]{1,60};base64,[^"'<>]*""")  # images, often larger than all of the text
MAX_INPUT = 2_000_000


def html_to_text_details(markup: str) -> tuple[str, int, bool]:
    """Visible text of the HTML, the number of hidden text parts left out, and whether the end was cut off"""
    markup = _INLINE_DATA.sub("", markup)
    parser = _TextExtractor()
    parser.feed(markup[:MAX_INPUT])
    parser.close()
    if parser.rules:  # again with them: a rule also applies to what comes before it
        parser = _TextExtractor(parser.rules)
        parser.feed(markup[:MAX_INPUT])
        parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r" ?\n[ \n]*\n+", "\n\n", text).strip(), parser.hidden_parts, len(markup) > MAX_INPUT
