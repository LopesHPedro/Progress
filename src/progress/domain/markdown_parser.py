"""Parser Markdown passivo e seguro para visualização formatada sem HTML arbitrário."""

from __future__ import annotations

import re
from dataclasses import dataclass

_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")


@dataclass(frozen=True)
class MarkdownBlock:
    kind: str       # "h1", "h2", "h3", "code", "checklist", "bullet", "paragraph"
    text: str
    checked: bool = False
    links: tuple[tuple[str, str], ...] = ()


def parse_markdown_blocks(source: str) -> list[MarkdownBlock]:
    """Analisa Markdown em blocos simples preservando o texto original intacto no banco."""
    lines = source.splitlines()
    blocks: list[MarkdownBlock] = []
    in_code = False
    code_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                blocks.append(MarkdownBlock(kind="code", text="\n".join(code_lines)))
                code_lines.clear()
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code_lines.append(line)
            continue

        if not stripped:
            continue

        links = tuple(_LINK_RE.findall(line))
        if stripped.startswith("### "):
            blocks.append(MarkdownBlock(kind="h3", text=stripped[4:], links=links))
        elif stripped.startswith("## "):
            blocks.append(MarkdownBlock(kind="h2", text=stripped[3:], links=links))
        elif stripped.startswith("# "):
            blocks.append(MarkdownBlock(kind="h1", text=stripped[2:], links=links))
        elif stripped.startswith("- [x] ") or stripped.startswith("- [X] "):
            blocks.append(MarkdownBlock(kind="checklist", text=stripped[6:], checked=True, links=links))
        elif stripped.startswith("- [ ] "):
            blocks.append(MarkdownBlock(kind="checklist", text=stripped[6:], checked=False, links=links))
        elif stripped.startswith("- ") or stripped.startswith("* "):
            blocks.append(MarkdownBlock(kind="bullet", text=stripped[2:], links=links))
        else:
            blocks.append(MarkdownBlock(kind="paragraph", text=line, links=links))

    if in_code and code_lines:
        blocks.append(MarkdownBlock(kind="code", text="\n".join(code_lines)))
    return blocks


def extract_external_links(source: str) -> list[tuple[str, str]]:
    return _LINK_RE.findall(source)


def strip_inline_markup_preview(text: str) -> str:
    """Limpa marcadores simples para preview em texto plano preservando links legíveis."""
    out = _LINK_RE.sub(r"\1 (\2)", text)
    out = _BOLD_RE.sub(r"\1", out)
    out = _INLINE_CODE_RE.sub(r"\1", out)
    return out
