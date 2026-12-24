"""Human-readable Markdown rendering of parsed blocks for the DB-free preview CLI."""

from __future__ import annotations

from collections.abc import Sequence

from rag.parsing.schemas import BlockType, NormalizedBlock


def render_markdown(blocks: Sequence[NormalizedBlock]) -> str:
    """Render normalized blocks as Markdown, keeping tables verbatim and images inline."""
    parts: list[str] = []
    for block in blocks:
        if block.block_type in (BlockType.TABLE, BlockType.CODE):
            text = block.raw_text.strip()
        else:
            text = block.normalized_text.strip()

        if block.block_type == BlockType.HEADING:
            parts.append(f"## {text}")
        elif block.block_type == BlockType.LIST_ITEM:
            parts.append(f"- {text}")
        elif block.block_type == BlockType.CODE:
            parts.append(f"```\n{text}\n```")
        elif block.block_type == BlockType.IMAGE:
            status = block.metadata.get("visual_status", "not_applicable")
            header = f"<!-- image {block.source_ref} status={status} -->"
            quoted = "\n".join(f"> {line}" for line in text.splitlines())
            parts.append(f"{header}\n{quoted}" if quoted else header)
        elif text:
            parts.append(text)
    return "\n\n".join(parts) + "\n"
