"""Render an 8x16 console font from a TrueType font, and check the table BICKIRON carries.

    py tools\\mkfont.py --check                      compare kernel/font8x16.c with a fresh render
    py tools\\mkfont.py --emit kernel/font8x16.c     write the C table
    py tools\\mkfont.py --preview font.png           draw a sample line, to look at it

The kernel needs a font before it can draw anything, and it cannot carry someone
else's: an IBM ROM font is not ours to redistribute, while a bitmap derived from a
permissively licensed TrueType font is (DejaVu/Bitstream Vera allows derived bitmaps
and asks only for the notice that is in the generated header).

Exit codes, because "it printed something" is not a result:

    0   the render succeeded and, with --check, agrees with the table
    1   the render succeeded and the table DIFFERS (the table is the authority: a
        difference means the recipe or the font file changed, and one of them is wrong)
    2   nothing could be rendered - no Pillow, or no font file; the table was not checked

WHY THIS FILE EXISTS, AND WHAT IT DOES NOT PROVE
------------------------------------------------
The table in kernel/font8x16.c was first produced by a run of this recipe that was
done out of the tree, and the font file that run used is not on this machine. So
--check cannot confirm the table *here* today: it exits 2 and says so, rather than
reporting a false pass or a false failure. The table is the authority until a machine
with the font file re-runs --check and agrees. Treat a disagreement as a fault to be
recorded in D:\\AOS\\SYMPTOMS.md, not as noise to be silenced by regenerating.

THE RECIPE (all of it, so a re-run is a re-run and not a guess)
---------------------------------------------------------------
* a 8 x 16 cell per glyph, drawn at pixel offset (--dx, --dy) inside the cell;
* the TrueType font at --size pixels;
* a pixel is ON when Pillow's coverage is >= --threshold (128 by default), which
  makes the result stable across FreeType versions instead of depending on grays;
* one byte per row, most significant bit leftmost, rows 0..15 top to bottom;
* ASCII 32..126 in code order, 95 glyphs, no kerning, no antialiasing kept.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

CELL_W, CELL_H = 8, 16
FIRST, LAST = 32, 126

# Where a DejaVu Sans Mono might reasonably be. --font overrides; --font default
# uses Pillow's own bundled font, which is for testing this file, not for the kernel.
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\DejaVuSansMono.ttf",
    r"C:\Users\Public\Documents\DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/local/share/fonts/DejaVuSansMono.ttf",
    "/Library/Fonts/DejaVuSansMono.ttf",
)

HEADER = """\
/* font8x16.c - an 8x16 bitmap for printable ASCII, GENERATED not copied.
 *
 * tools/mkfont.py renders each character from a permissively licensed TrueType
 * console font (DejaVu Sans Mono: the Bitstream Vera licence allows derived
 * bitmaps, and asks for this notice) into eight pixels by sixteen rows. Nothing
 * here came out of a firmware ROM: a kernel that carried IBM's font would be
 * carrying someone else's data, and this project cannot check a licence it did
 * not choose.
 *
 * One byte per row, most significant bit leftmost. 95 glyphs, ASCII 32..126.
 *
 * The table is the authority. tools/mkfont.py --check re-renders and compares;
 * it needs the font file, and says so (exit 2) when there is not one instead of
 * pretending the table has been verified.
 */
"""


def glyph_names():
    names = {32: "space"}
    for code in range(33, LAST + 1):
        ch = chr(code)
        names[code] = {"'": "\\'", "\\": "\\\\"}.get(ch, ch)
    return names


def font_from_args(args):
    """Return (font, description). Raises SystemExit(2) when nothing can be rendered."""
    try:
        from PIL import ImageFont
    except ImportError:
        sys.stderr.write("mkfont: Pillow is not installed, so nothing can be rendered "
                         "(pip install pillow)\n")
        raise SystemExit(2)

    if args.font == "default":
        try:
            font = ImageFont.load_default(size=args.size)
        except TypeError:                      # Pillow < 10.1 has no size argument
            font = ImageFont.load_default()
        return font, "Pillow's bundled font (self-test only, not the kernel's font)"

    path = args.font
    if path is None:
        for candidate in FONT_CANDIDATES:
            if os.path.exists(candidate):
                path = candidate
                break
    if path is None or not os.path.exists(path):
        sys.stderr.write(
            "mkfont: no font file found, so the table cannot be checked or re-rendered.\n"
            "        looked in:\n" +
            "".join("          %s\n" % c for c in FONT_CANDIDATES) +
            "        pass --font PATH, or --font default to exercise this file itself.\n")
        raise SystemExit(2)
    return ImageFont.truetype(path, args.size), path


def render(font, dx: int, dy: int, threshold: int):
    """Return {code: [16 bytes]} for ASCII 32..126."""
    from PIL import Image, ImageDraw

    out = {}
    for code in range(FIRST, LAST + 1):
        image = Image.new("L", (CELL_W, CELL_H), 0)
        ImageDraw.Draw(image).text((dx, dy), chr(code), fill=255, font=font)
        rows = []
        for y in range(CELL_H):
            bits = 0
            for x in range(CELL_W):
                if image.getpixel((x, y)) >= threshold:
                    bits |= 0x80 >> x
            rows.append(bits)
        out[code] = rows
    return out


ROW_RE = re.compile(r"\{\s*((?:0x[0-9a-fA-F]{2},\s*){15}0x[0-9a-fA-F]{2})\s*\},"
                    r"\s*/\*\s*(\d+)\s+\S+\s*\*/")


def parse_table(path: str):
    """Read the table back out of the C file: {code: [16 bytes]}."""
    try:
        with open(path, errors="replace") as handle:
            text = handle.read()
    except OSError as exc:
        sys.stderr.write("mkfont: cannot read %s (%s)\n" % (path, exc))
        raise SystemExit(2)
    table = {}
    for match in ROW_RE.finditer(text):
        values = [int(v, 16) for v in re.findall(r"0x[0-9a-fA-F]{2}", match.group(1))]
        table[int(match.group(2))] = values
    return table


def c_table(glyphs, indent: str = "    ") -> str:
    names = glyph_names()
    lines = ["const unsigned char font8x16[95][16] = {"]
    for code in range(FIRST, LAST + 1):
        rows = ", ".join("0x%02x" % value for value in glyphs[code])
        lines.append("%s{ %s },   /* %d '%s' */" % (indent, rows, code, names[code]))
    lines.append("};")
    return "\n".join(lines) + "\n"


def ascii_art(rows) -> str:
    return "\n".join("".join("#" if row & (0x80 >> x) else "." for x in range(CELL_W))
                     for row in rows)


def line_ending(path: str) -> str:
    """Keep the ending the file already has; CRLF for a new file, as the tree is."""
    try:
        with open(path, "rb") as handle:
            return "\r\n" if b"\r\n" in handle.read(4096) else "\n"
    except OSError:
        return "\r\n"


def cmd_emit(args, glyphs) -> int:
    body = HEADER + "\n" + c_table(glyphs)
    # Rewriting a file with the other line ending would make every later diff of it
    # look like a whole-file change - a fault this project has already recorded.
    with open(args.emit, "wb") as handle:
        handle.write(body.replace("\n", line_ending(args.emit)).encode())
    print("[mkfont] wrote %s (95 glyphs, %dx%d)" % (args.emit, CELL_W, CELL_H))
    return 0


def cmd_check(args, glyphs, font_note: str) -> int:
    table = parse_table(args.check)
    if not table:
        sys.stderr.write("mkfont: no glyphs parsed out of %s - is it the table?\n" % args.check)
        return 2
    missing = [c for c in range(FIRST, LAST + 1) if c not in table]
    if missing:
        sys.stderr.write("mkfont: %s is missing %d glyph(s), first code %d\n"
                         % (args.check, len(missing), missing[0]))
        return 1

    differing = [code for code in range(FIRST, LAST + 1) if table[code] != glyphs[code]]
    print("[mkfont] font : %s" % font_note)
    print("[mkfont] recipe: %dx%d cell, size %d, offset (%d,%d), threshold %d"
          % (CELL_W, CELL_H, args.size, args.dx, args.dy, args.threshold))
    print("[mkfont] table : %s" % args.check)
    if not differing:
        print("[mkfont] %d/%d glyphs match the fresh render"
              % (LAST - FIRST + 1, LAST - FIRST + 1))
        print("RESULT: PASS - the table is what this recipe produces")
        return 0

    print("[mkfont] %d of %d glyphs differ from the fresh render"
          % (len(differing), LAST - FIRST + 1))
    for code in differing[:8]:
        print("  code %d '%s'" % (code, glyph_names()[code]))
        print("    table:\n" + "\n".join("      " + line
                                         for line in ascii_art(table[code]).splitlines()))
        print("    fresh:\n" + "\n".join("      " + line
                                         for line in ascii_art(glyphs[code]).splitlines()))
    if len(differing) > 8:
        print("  ... and %d more" % (len(differing) - 8))
    print("RESULT: FAIL - the table and this recipe disagree; the table is the authority")
    return 1


def cmd_preview(args, glyphs) -> int:
    from PIL import Image

    text = args.text or "BICKIRON KERNEL ONLINE 0123456789"
    scale = max(1, args.scale)
    width = CELL_W * scale * len(text) + 8
    height = CELL_H * scale + 8
    image = Image.new("L", (width, height), 0)
    for index, ch in enumerate(text):
        code = ord(ch)
        if not FIRST <= code <= LAST:
            code = ord("?")
        for y, row in enumerate(glyphs[code]):
            for x in range(CELL_W):
                if row & (0x80 >> x):
                    for sy in range(scale):
                        for sx in range(scale):
                            image.putpixel((4 + (index * CELL_W + x) * scale + sx,
                                            4 + y * scale + sy), 255)
    image.save(args.preview)
    print("[mkfont] wrote %s (%dx%d), text %r" % (args.preview, width, height, text))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="render/check BICKIRON's 8x16 console font")
    parser.add_argument("--check", metavar="C_FILE",
                        help="compare this table with a fresh render")
    parser.add_argument("--emit", metavar="C_FILE", help="write the C table here")
    parser.add_argument("--preview", metavar="PNG", help="draw a sample line to this PNG")
    parser.add_argument("--font", help="TrueType path, or 'default' for Pillow's own")
    parser.add_argument("--size", type=int, default=14, help="font size in pixels (14)")
    parser.add_argument("--dx", type=int, default=0, help="x offset inside the cell (0)")
    parser.add_argument("--dy", type=int, default=2, help="y offset inside the cell (2)")
    parser.add_argument("--threshold", type=int, default=128,
                        help="coverage that counts as a lit pixel (128)")
    parser.add_argument("--text", help="--preview text")
    parser.add_argument("--scale", type=int, default=4, help="--preview magnification (4)")
    args = parser.parse_args()

    if not (args.check or args.emit or args.preview):
        parser.error("nothing to do: give --check, --emit or --preview")

    font, note = font_from_args(args)
    glyphs = render(font, args.dx, args.dy, args.threshold)

    status = 0
    if args.preview:
        status |= cmd_preview(args, glyphs)
    if args.emit:
        status |= cmd_emit(args, glyphs)
    if args.check:
        status |= cmd_check(args, glyphs, note)
    return status


if __name__ == "__main__":
    sys.exit(main())
