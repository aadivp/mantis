"""Load the savings knowledge base (config/knowledge/*.md) and split it into chunks.

Each file starts with YAML front matter:

    ---
    title: No Surprises Act
    source: https://www.cms.gov/nosurprises
    applies_to: [uninsured]        # optional: state codes or coverage types
    ---

and each `## Heading` section becomes one retrievable chunk.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Chunk:
    doc: str
    title: str
    source_url: str | None
    text: str
    applies_to: list[str] = field(default_factory=list)

    def embedding_text(self) -> str:
        return f"{self.title}\n{self.text}"


def parse_doc(name: str, raw: str) -> list[Chunk]:
    if not raw.startswith("---"):
        raise ValueError(f"{name}: missing front matter")
    _, front, body = raw.split("---", 2)
    meta = yaml.safe_load(front) or {}
    doc_title = meta["title"]
    source = meta.get("source")
    applies = [str(a) for a in meta.get("applies_to", [])]

    chunks: list[Chunk] = []
    heading, lines = None, []

    def flush():
        text = "\n".join(lines).strip()
        if heading and text:
            chunks.append(Chunk(name, f"{doc_title}: {heading}", source, text, applies))

    for line in body.splitlines():
        if line.startswith("## "):
            flush()
            heading, lines = line[3:].strip(), []
        else:
            lines.append(line)
    flush()
    return chunks


def load_knowledge(folder: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(folder.glob("*.md")):
        chunks.extend(parse_doc(path.stem, path.read_text()))
    return chunks
