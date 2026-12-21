"""Untrusted HTML mail to text: only what a mail client shows its reader, without invisible characters."""

from __future__ import annotations

import html.parser
import re
import sys
import unicodedata
from typing import Any

# Characters that render as nothing or reorder text: Unicode tags ("ASCII smuggling"), bidi controls, zero-width
# characters and every other format character (category Cf). Mail can carry text the agent reads and the user never
# sees, so all of them are removed, also where they only shape visible text (emoji sequences, Persian, Indic scripts).
_INVISIBLE = re.compile("[" + "".join(re.escape(chr(c)) for c in range(sys.maxunicode + 1)
                                      if unicodedata.category(chr(c)) == "Cf") + "]")
# Removed without counting: common in ordinary mail and hiding nothing (soft hyphen, byte order mark, joiners)
_HARMLESS_INVISIBLE = "\u00ad\ufeff\u200c\u200d"


def strip_invisible(text: str) -> tuple[str, int]:
    """text without invisible format characters, and how many were removed (harmless ones not counted)"""
    cleaned = _INVISIBLE.sub("", text)
    removed = len(text) - len(cleaned)
    if removed:
        removed -= sum(text.count(c) for c in _HARMLESS_INVISIBLE)
    return cleaned, removed


# Control characters but tab and line breaks (terminal escapes, NUL, C1 controls)
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


# Hidden text in HTML mail. read_email leaves out text a mail client might not show, read coarsely and rather too
# often than too rarely: hiding inline styles and <style> rules (matched by class, id or tag only, no cascade, rules
# inside @media count too), inherited font size, text colour against the background colour (background images are
# not assumed to load). Everything is bounded: one pass over the markup, no backtracking expressions.

def _strip_css_comments(css: str) -> str:
    out, i = [], 0
    while True:
        j = css.find("/*", i)
        if j < 0:
            out.append(css[i:])
            return "".join(out)
        out.append(css[i:j])
        k = css.find("*/", j + 2)
        if k < 0:
            return "".join(out)
        i = k + 2


_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\r\n\f]?|(.))", re.S)


def _css_unescape(value: str) -> str:
    def char(m: re.Match[str]) -> str:
        if m.group(1) is None:
            return m.group(2)
        cp = int(m.group(1), 16)
        return chr(cp) if 0 < cp <= sys.maxunicode and not 0xD800 <= cp <= 0xDFFF else "\ufffd"
    return _CSS_ESCAPE.sub(char, value)


# The properties that decide whether text shows; others are not kept
_HIDING_VALUES = {"display": "none", "visibility": ("hidden", "collapse"), "mso-hide": "all", "content-visibility": "hidden"}
_ANY_VALUE_HIDES = ("clip", "clip-path", "transform")
_NEGATIVE_HIDES = ("text-indent", "margin", "margin-left", "margin-top", "margin-right")
_SMALL_HIDES = ("height", "max-height", "width", "max-width")
_PROPERTIES = frozenset([*_HIDING_VALUES, *_ANY_VALUE_HIDES, *_NEGATIVE_HIDES, *_SMALL_HIDES, "opacity", "filter",
                         "position", "font-size", "color", "background", "background-color"])


def _declarations(block: str) -> dict[str, str]:
    """The relevant declarations of a style attribute or rule: lower case, comments and escapes resolved"""
    result: dict[str, str] = {}
    for part in _strip_css_comments(block[:20_000]).split(";"):
        name, sep, value = part.partition(":")
        if not sep:
            continue
        name = _css_unescape(name).strip().lower()
        if name in _PROPERTIES:
            value = " ".join(_css_unescape(value).lower().split())
            head = value[:-9].rstrip() if value.endswith("important") else ""
            result[name] = head[:-1].rstrip() if head.endswith("!") else value
    return result


_LENGTH = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+))(px|pt|em|rem|%)?")


def _length(value: str, font: float = 16.0) -> float | None:
    """A CSS length in px (em and % of the font size); None for anything else"""
    m = _LENGTH.fullmatch(value)
    if not m:
        return None
    number, unit = float(m.group(1)), m.group(2)
    if unit in ("em", "%"):
        return number * font / (100 if unit == "%" else 1)
    return number * {"pt": 4 / 3, "rem": 16.0}.get(unit or "px", 1.0)


def _hides(d: dict[str, str]) -> bool:
    """The declarations may hide the content of their element (rather too often than too rarely)"""
    if any(d.get(name, "").startswith(values) for name, values in _HIDING_VALUES.items()):
        return True
    if any(d.get(name, "none") not in ("none", "auto", "") for name in _ANY_VALUE_HIDES):
        return True
    if d.get("position") in ("absolute", "fixed") or "opacity" in d.get("filter", "") or "alpha" in d.get("filter", ""):
        return True
    opacity = _LENGTH.fullmatch(d.get("opacity", "1"))
    if opacity and float(opacity.group(1)) / (100 if opacity.group(2) == "%" else 1) < 0.5:
        return True
    for name in _NEGATIVE_HIDES:
        if any((px := _length(token)) is not None and px <= -50 for token in d.get(name, "").split()):
            return True
    return any((px := _length(d.get(name, ""))) is not None and px <= 2 and not d[name].endswith("%")
               for name in _SMALL_HIDES)


Color = tuple[float, float, float, float]
# CSS named colours, and windowtext (Outlook)
_NAMED_COLORS = dict(item.split(":") for item in """aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4
    azure:f0ffff beige:f5f5dc bisque:ffe4c4 black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a
    burlywood:deb887 cadetblue:5f9ea0 chartreuse:7fff00 chocolate:d2691e coral:ff7f50 cornflowerblue:6495ed cornsilk:fff8dc
    crimson:dc143c cyan:00ffff darkblue:00008b darkcyan:008b8b darkgoldenrod:b8860b darkgray:a9a9a9 darkgreen:006400
    darkgrey:a9a9a9 darkkhaki:bdb76b darkmagenta:8b008b darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc
    darkred:8b0000 darksalmon:e9967a darkseagreen:8fbc8f darkslateblue:483d8b darkslategray:2f4f4f darkslategrey:2f4f4f
    darkturquoise:00ced1 darkviolet:9400d3 deeppink:ff1493 deepskyblue:00bfff dimgray:696969 dimgrey:696969
    dodgerblue:1e90ff firebrick:b22222 floralwhite:fffaf0 forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc
    ghostwhite:f8f8ff gold:ffd700 goldenrod:daa520 gray:808080 green:008000 greenyellow:adff2f grey:808080 honeydew:f0fff0
    hotpink:ff69b4 indianred:cd5c5c indigo:4b0082 ivory:fffff0 khaki:f0e68c lavender:e6e6fa lavenderblush:fff0f5
    lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 lightcoral:f08080 lightcyan:e0ffff lightgoldenrodyellow:fafad2
    lightgray:d3d3d3 lightgreen:90ee90 lightgrey:d3d3d3 lightpink:ffb6c1 lightsalmon:ffa07a lightseagreen:20b2aa
    lightskyblue:87cefa lightslategray:778899 lightslategrey:778899 lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00
    limegreen:32cd32 linen:faf0e6 magenta:ff00ff maroon:800000 mediumaquamarine:66cdaa mediumblue:0000cd
    mediumorchid:ba55d3 mediumpurple:9370db mediumseagreen:3cb371 mediumslateblue:7b68ee mediumspringgreen:00fa9a
    mediumturquoise:48d1cc mediumvioletred:c71585 midnightblue:191970 mintcream:f5fffa mistyrose:ffe4e1 moccasin:ffe4b5
    navajowhite:ffdead navy:000080 oldlace:fdf5e6 olive:808000 olivedrab:6b8e23 orange:ffa500 orangered:ff4500
    orchid:da70d6 palegoldenrod:eee8aa palegreen:98fb98 paleturquoise:afeeee palevioletred:db7093 papayawhip:ffefd5
    peachpuff:ffdab9 peru:cd853f pink:ffc0cb plum:dda0dd powderblue:b0e0e6 purple:800080 rebeccapurple:663399 red:ff0000
    rosybrown:bc8f8f royalblue:4169e1 saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee
    sienna:a0522d silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 slategrey:708090 snow:fffafa
    springgreen:00ff7f steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347 turquoise:40e0d0
    violet:ee82ee wheat:f5deb3 white:ffffff whitesmoke:f5f5f5 yellow:ffff00 yellowgreen:9acd32 windowtext:000000""".split())
_NUM = r"(\d+\.?\d*|\.\d+)"
_FUNCTION = re.compile(rf"(rgba?|hsla?)\(\s*{_NUM}(%|deg)?[\s,]+{_NUM}%?[\s,]+{_NUM}%?(?:[\s,/]+{_NUM}(%)?)?\s*\)")


def _color(value: str, legacy: bool = False) -> Color | None:
    """A colour as r, g, b (0-255), alpha (0-1); None if unknown. legacy: an HTML attribute (bgcolor="ffffff")"""
    v = value.strip().lower()
    if v == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    v = "#" + _NAMED_COLORS[v] if v in _NAMED_COLORS else "#" + v if legacy and len(v) == 6 else v
    if re.fullmatch(r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", v):
        h = v[1:] if len(v) > 5 else "".join(c * 2 for c in v[1:])
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16) / 255 if len(h) == 8 else 1.0)
    m = _FUNCTION.fullmatch(v)
    if not m:
        return None
    kind, a, unit, b, c = m.group(1), float(m.group(2)), m.group(3), float(m.group(4)), float(m.group(5))
    alpha = 1.0 if m.group(6) is None else min(1.0, float(m.group(6)) / (100 if m.group(7) else 1))
    if kind.startswith("rgb"):
        scale = 2.55 if unit == "%" else 1.0
        return (min(255.0, a * scale), min(255.0, b * scale), min(255.0, c * scale), alpha)
    light, sat = min(c, 100) / 100, min(b, 100) / 100
    chroma = (1 - abs(2 * light - 1)) * sat
    def channel(n: int) -> float:
        k = (n + a / 30) % 12
        return 255 * (light - chroma / 2 * max(-1.0, min(k - 3, 9 - k, 1.0)))
    return (channel(0), channel(8), channel(4), alpha)


def _luminance(c: Color) -> float:
    def lin(x: float) -> float:
        x /= 255
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])


def _readable(fg: Color, bg: Color) -> bool:
    """Contrast ratio of the text colour (blended by its alpha) on the background of at least 1.5"""
    shown = (*(fg[i] * fg[3] + bg[i] * (1 - fg[3]) for i in range(3)), 1.0)
    light, dark = sorted((_luminance(shown), _luminance(bg)), reverse=True)  # type: ignore[arg-type]
    return (light + 0.05) / (dark + 0.05) >= 1.5


class _State:
    """What an element passes on to its content"""
    __slots__ = ("removed", "font", "fg", "bg", "shows_text")

    def __init__(self, removed: bool, font: float, fg: Color, bg: Color):
        self.removed, self.font, self.fg, self.bg = removed, font, fg, bg
        self.shows_text = not removed and font >= 6 and _readable(fg, bg)


_ROOT = _State(False, 16.0, (0.0, 0.0, 0.0, 1.0), (255.0, 255.0, 255.0, 1.0))
_INTERACTIVE = (":hover", ":focus", ":active", ":visited", "::")


class _TextExtractor(html.parser.HTMLParser):
    """HTML to text in one pass. Text a mail client might not show is left out and counted in hidden_parts."""
    SKIP = {"script", "style", "head", "title", "noscript", "template", "svg", "math"}
    BREAK = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "pre", "hr"}
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    MAX_CSS = 200_000

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_parts = 0
        self._stack: list[tuple[str, _State]] = []  # open elements
        self._css: list[str] = []
        self._css_size = 0
        # <style> rules by key (("t", tag), ("c", class), ("i", id), "*"): declarations merged in order, hides
        self._rules: dict[Any, tuple[dict[str, str], bool]] = {}

    def _add_rule(self, selectors: str, block: str) -> None:
        decls = _declarations(block)
        if not decls:
            return
        hides = _hides(decls)
        for selector in _css_unescape(selectors).lower().split(","):
            # [class=x] and [class~=x] stand for .x; other attribute selectors are not matched
            selector = re.sub(r"\[class~?=[\"']?([\w-]+)[\"']?\]", r".\1", selector)
            last = re.split(r"[\s>+~]+", selector.strip())[-1]
            if not last or "[" in last or "]" in last or any(p in last for p in _INTERACTIVE):
                continue  # other attribute selectors, styles shown only on interaction, pseudo elements
            last = last.split(":")[0]
            keys = ([("c", c) for c in re.findall(r"\.([\w-]+)", last)] + [("i", i) for i in re.findall(r"#([\w-]+)", last)]
                    or [("t", m.group()) if (m := re.match(r"[a-z][a-z0-9-]*", last)) else "*"])
            for key in keys:
                merged, hid = self._rules.get(key, ({}, False))
                self._rules[key] = ({**merged, **decls}, hid or hides)

    def _state(self, tag: str, values: dict[str, str]) -> _State:
        parent = self._stack[-1][1] if self._stack else _ROOT
        removed = parent.removed or tag in self.SKIP or "hidden" in values or "true" in values.get("aria-hidden", "")
        decls: dict[str, str] = {}
        if self._rules:
            keys = ["*", ("t", tag), *(("c", c) for c in values.get("class", "").lower().split()),
                    ("i", values.get("id", "").lower())]
            for key in keys:
                if key in self._rules:
                    rule, hides = self._rules[key]
                    decls.update(rule)
                    removed = removed or hides
        inline = _declarations(values.get("style", ""))
        decls.update(inline)
        removed = removed or _hides(inline)

        font = parent.font
        size = _LENGTH.fullmatch(decls.get("font-size", ""))
        if size:
            font = max(0.0, _length(size.group(), parent.font) or 0.0)
        fg = parent.fg
        for value in (values.get("color", "") if tag == "font" else "", decls.get("color", "")):
            fg = _color(value, legacy=True) or fg
        bg = parent.bg
        background = decls.get("background", "").split()
        for value, legacy in ((values.get("bgcolor", ""), True), (background[0] if background else "", False),
                              (decls.get("background-color", ""), False)):
            color = _color(value, legacy) if value else None
            if color is not None and color[3] >= 0.9:
                bg = color
        return _State(removed, font, fg, bg)

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.BREAK:
            self.parts.append("\n")
        if tag not in self.VOID:
            values = {name.lower(): (value or "") for name, value in attrs}
            self._stack.append((tag, self._state(tag, values)))

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        # <div/> is an open <div> in HTML: what follows is its content. <svg/> and <math/> close themselves.
        self.handle_starttag(tag, attrs)
        if tag in ("svg", "math"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BREAK:
            self.parts.append("\n")
        if tag == "style" and self._css:
            self._parse_css("".join(self._css))
            self._css = []
        # close up to the matching element; an end tag without a start tag is ignored
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                return

    def _parse_css(self, css: str) -> None:
        """The top level rules of a <style> block ("selectors { declarations }"). Rules in @media and other at-rules
        apply only sometimes, typically the mobile or desktop version of a newsletter: a client shows that text."""
        text, selectors, depth = "", "", 0
        for token in re.split(r"([{}])", _strip_css_comments(css)):
            if token == "{":
                if depth == 0:
                    selectors = text
                depth += 1
            elif token == "}":
                if depth == 1 and selectors and not selectors.lstrip().startswith("@"):
                    self._add_rule(selectors, text)
                depth = max(0, depth - 1)
            text = token if token not in ("{", "}") else ""

    def handle_data(self, data: str) -> None:
        top = self._stack[-1] if self._stack else None
        if top is not None and top[0] == "style":
            if self._css_size < self.MAX_CSS:
                self._css.append(data[: self.MAX_CSS - self._css_size])
                self._css_size += len(data)
            return
        if top is None or top[1].shows_text:
            self.parts.append(data)
        elif data.strip() and top[0] not in self.SKIP:
            self.hidden_parts += 1


def html_to_text_details(markup: str, max_input: int = 2_000_000) -> tuple[str, int]:
    """Visible text of the HTML and the number of hidden text parts left out"""
    parser = _TextExtractor()
    parser.feed(markup[:max_input])
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r" ?\n[ \n]*\n+", "\n\n", text).strip(), parser.hidden_parts
