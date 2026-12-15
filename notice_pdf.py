"""Isolated parser process for text-based, public PDFs."""
import sys
from io import BytesIO
import re

_EVIDENCE = re.compile(
    r"scope of work|statement of work|technical specifications|contact (?:person|details|officer)"
    r"|tender inviting authority|procurement (?:officer|contact)|for (?:technical|tender) queries"
    r"|e-?mail\s*:|(?:phone|telephone|mobile)\s*:", re.I,
)


def extract_text(data):
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        return ""
    count = len(reader.pages)
    indexes = range(count) if count <= 60 else [*range(45), *range(count - 15, count)]
    front, evidence, tail = [], [], ""
    front_left, evidence_left = 55_000, 30_000
    for index in indexes:
        text = (reader.pages[index].extract_text() or "").strip()
        if not text:
            continue
        if front_left:
            segment = text[:front_left]
            front.append(segment)
            front_left -= len(segment)
            text = text[len(segment):]
        if text:
            tail = (tail + "\n\n" + text)[-12000:]
        end = 0
        for match in _EVIDENCE.finditer(text):
            if not evidence_left:
                break
            if match.start() < end:
                continue
            start = max(end, match.start() - 300)
            end = min(len(text), match.end() + 2000, start + evidence_left)
            evidence.append(text[start:end])
            evidence_left -= end - start
    return "\n\n".join([*front, *evidence, tail]).strip()


def main():
    if sys.platform != "win32":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (240 * 1024 * 1024, 240 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_CPU, (7, 8))
    text = extract_text(sys.stdin.buffer.read(5 * 1024 * 1024 + 1))
    sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))


if __name__ == "__main__":
    main()
