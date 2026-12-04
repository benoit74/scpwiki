#!/usr/bin/env python3
"""Unwrap hard-wrapped Markdown for a GitHub comment body.

GFM renders a single newline as a hard break in issue/PR/review bodies, so a
file wrapped at 90 columns -- which renders as paragraphs in a repository --
comes out with a <br> at every wrap. Join each paragraph onto one line and let
GitHub do the wrapping. Code fences, headings, tables and list structure are
left alone.
"""

import re
import sys
from pathlib import Path

STANDALONE = re.compile(r"^(#{1,6} |\||[-*] |\d+\. |> |\s*$)")


def unwrap(text: str) -> str:
    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence or STANDALONE.match(line):
            out.append(line)
            continue
        # a continuation of the previous line, unless that line was standalone
        if out and out[-1] and not STANDALONE.match(out[-1]):
            out[-1] = f"{out[-1].rstrip()} {line.strip()}"
        elif out and re.match(r"^([-*] |\d+\. |> )", out[-1] or ""):
            # continuation of a list item or quote
            out[-1] = f"{out[-1].rstrip()} {line.strip()}"
        else:
            out.append(line)
    return "\n".join(out)


if __name__ == "__main__":
    body = Path(sys.argv[1]).read_text()
    # drop the H1: the title is passed separately to `gh`
    if body.startswith("# "):
        body = body.split("\n", 1)[1].lstrip("\n")
    # drop a leading "> Filed as <url>" annotation, which is repo-only bookkeeping
    while body.startswith("> "):
        body = body.split("\n", 1)[1].lstrip("\n")
    sys.stdout.write(unwrap(body))
