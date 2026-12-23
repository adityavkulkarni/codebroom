"""Text helpers."""
import re
import unicodedata

NON_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(value):
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return NON_SLUG.sub("-", value.lower()).strip("-")


def normalize_v1(name):  # expect: dead chain
    return " ".join(name.split()).upper()


def wrap(text, width=72):
    def _split_long(word):  # expect: dead
        return [word[i:i + width] for i in range(0, len(word), width)]

    lines, current = [], ""
    for word in text.split():
        if current and len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return lines + [current] if current else lines
