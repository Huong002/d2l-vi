#!/usr/bin/env python3
"""Generate clean mdBook Markdown source in mdbook_src/ from d2l-vi v0.15 files."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "mdbook_src"

COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
FENCE_OPEN_RE = re.compile(r"^([`~]{3,})(.*)$")
TOC_BLOCK_RE = re.compile(r"```toc\n(.*?)```", re.S)
EVAL_RST_RE = re.compile(r"```eval_rst\n(.*?)```", re.S)
LABEL_RE = re.compile(r":(?:eq)?label:\s*`([^`]+)`")
REF_RE = re.compile(r":(numref|ref|eqref):\s*`([^`]+)`")
CITE_RE = re.compile(r":cite:\s*`([^`]+)`")
BEGIN_TAB_RE = re.compile(r":begin_tab:\s*`([^`]+)`")
END_TAB_RE = re.compile(r":end_tab:")
WIDTH_RE = re.compile(r":width:\s*`[^`]+`")
IMG_MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
DISPLAY_MATH_RE = re.compile(r"\$\$(.+?)\$\$", re.S)
INLINE_CODE_SPLIT_RE = re.compile(r"(`+[^`]*?`+)")
# Opening `$` must not be followed by whitespace and the closing `$` must not be
# preceded by whitespace, which already rules out currency-like text. Pure-number
# math such as $1$, $0.5$, $3\times 3$ must be converted too.
INLINE_MATH_RE = re.compile(r"(?<![\\$])\$(?![\s$])((?:\\\$|[^\n$])+?)\s*\$(?!\$)")
LATEX_HINT_RE = re.compile(r"[\\^_{}=]")


def strip_comments(text: str) -> str:
    return COMMENT_RE.sub("", text)


def parse_toc_entries(md_text: str) -> list[list[str]]:
    """Return list of toc sections, each containing ordered relative stems."""
    sections: list[list[str]] = []
    cleaned = strip_comments(md_text)
    for m in TOC_BLOCK_RE.finditer(cleaned):
        entries: list[str] = []
        for raw_line in m.group(1).splitlines():
            line = raw_line.strip()
            if not line or line.startswith(":"):
                continue
            entries.append(line)
        if entries:
            sections.append(entries)
    return sections


def extract_title(rel_path: str, text: str) -> str:
    cleaned = strip_comments(text)
    for line in cleaned.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    for line in cleaned.splitlines():
        s = line.strip()
        if s.startswith("## "):
            return s[3:].strip()
    return Path(rel_path).stem


def parse_bib(bib_path: Path) -> tuple[str, dict[str, str]]:
    """Parse d2l.bib into Markdown page content and key->label dict."""
    raw = bib_path.read_text(encoding="utf-8", errors="ignore")
    entries: list[tuple[str, dict[str, str]]] = []
    cur_key: str | None = None
    cur_fields: dict[str, str] = {}

    entry_start = re.compile(r"^@\w+\{\s*([^,\s]+)\s*,", re.M)
    pos = 0
    matches = list(entry_start.finditer(raw))
    for i, m in enumerate(matches):
        key = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(raw)
        body = raw[start:end]
        fields: dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*\{((?:[^{}]|\{[^{}]*\})*)\}", body, re.S):
            fk = fm.group(1).lower()
            fv = re.sub(r"\s+", " ", fm.group(2)).strip()
            fv = fv.replace("{", "").replace("}", "")
            fields[fk] = fv
        entries.append((key, fields))

    lines = ["# Tài liệu tham khảo", ""]
    labels: dict[str, str] = {}
    for key, f in sorted(entries, key=lambda x: x[0].lower()):
        author = f.get("author", "")
        year = f.get("year", "")
        title = f.get("title", key)
        venue = f.get("booktitle") or f.get("journal") or f.get("publisher") or ""
        short_author = author.split(",")[0].split(" and ")[0].strip() if author else key
        labels[key] = f"{short_author} ({year})" if year else short_author
        parts = [p for p in [author, f"({year})" if year else "", f"*{title}*", venue] if p]
        lines.append(f'<a id="cite-{key}"></a>')
        lines.append(f"- **[{key}]** " + ". ".join(parts) + ".")
        lines.append("")
    return "\n".join(lines), labels


def collect_book_structure() -> tuple[list[tuple[str, str | None]], set[str]]:
    """Collect ordered (rel_path, parent_chapter_rel_or_None) from index.md."""
    root_idx = (ROOT / "index.md").read_text(encoding="utf-8")
    sections = parse_toc_entries(root_idx)

    # sections[0]: intro_vn, preface, install, notation (unnumbered front)
    # sections[1]: numbered chapters
    # sections[2]: references, ACKNOWLEDGEMENT, glossary (unnumbered back)
    ordered: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    def add_file(rel: str, parent: str | None) -> None:
        if rel not in seen and (ROOT / rel).exists():
            seen.add(rel)
            ordered.append((rel, parent))

    for sec in sections:
        for stem in sec:
            rel = f"{stem}.md"
            add_file(rel, None)
            if (ROOT / rel).exists() and stem.endswith("/index_vn"):
                ch_dir = str(Path(rel).parent)
                sub_secs = parse_toc_entries((ROOT / rel).read_text(encoding="utf-8"))
                for sub_sec in sub_secs:
                    for sub_stem in sub_sec:
                        sub_rel = f"{ch_dir}/{sub_stem}.md"
                        add_file(sub_rel, rel)

    return ordered, seen


def escape_inline_math_for_cmark(tex: str) -> str:
    # Escape backslashes, underscores, asterisks, and angle brackets so pulldown-cmark
    # and the HTML parser preserve exact LaTeX for MathJax 3.
    out = tex.replace("\\", "\\\\")
    out = out.replace("_", "\\_")
    out = out.replace("*", "\\*")
    out = out.replace("<", "&lt;").replace(">", "&gt;")
    return f"\\\\({out}\\\\)"


def replace_inline_math(m: re.Match[str]) -> str:
    inner = m.group(1)
    whole = m.group(0)
    # A space before the closing `$` is tolerated only for LaTeX-looking content,
    # otherwise leave text like "$5 va $10" untouched.
    if whole[:-1].endswith((" ", "\t")) and not LATEX_HINT_RE.search(inner):
        return whole
    return escape_inline_math_for_cmark(inner)


def format_display_math_html(tex: str) -> str:
    # Remove blank lines inside $$...$$ so pulldown-cmark keeps the entire
    # <div class="math-display">...</div> as one contiguous HTML block.
    lines = [ln for ln in tex.strip().splitlines() if ln.strip() != ""]
    inner = "\n".join(lines).replace("<", "&lt;").replace(">", "&gt;")
    return f'\n<div class="math-display">\n$$\n{inner}\n$$\n</div>\n'


def transform_prose_chunk(
    chunk: str,
    rel_path: str,
    label_map: dict[str, tuple[str, str]],
    bib_keys: set[str],
) -> str:
    cur_dir = Path(rel_path).parent

    def rel_link(target_rel: str, anchor: str = "") -> str:
        rel = os.path.relpath(target_rel, start=str(cur_dir) if str(cur_dir) != "." else ".")
        rel = rel.replace(os.sep, "/")
        return f"{rel}#{anchor}" if anchor else rel

    # Remove :width:`...`
    chunk = WIDTH_RE.sub("", chunk)

    # Tabs
    chunk = BEGIN_TAB_RE.sub(
        lambda m: f'\n<div class="d2l-tab-badge">Framework: <code>{m.group(1)}</code></div>\n',
        chunk,
    )
    chunk = END_TAB_RE.sub("", chunk)

    # Labels -> <a id="..."></a>
    chunk = LABEL_RE.sub(lambda m: f'<a id="{m.group(1)}"></a>', chunk)

    # Cross-references -> Markdown links
    def replace_ref(m: re.Match[str]) -> str:
        kind, target = m.group(1), m.group(2).strip()
        if target in label_map:
            t_rel, t_title = label_map[target]
            href = rel_link(t_rel, target)
            if kind == "eqref":
                return f"[({target})]({href})"
            return f"[{t_title}]({href})"
        return f"`{target}`"

    chunk = REF_RE.sub(replace_ref, chunk)

    # Citations -> links to chapter_references/zreferences.md
    def replace_cite(m: re.Match[str]) -> str:
        keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
        links = []
        for k in keys:
            if k in bib_keys:
                href = rel_link("chapter_references/zreferences.md", f"cite-{k}")
                links.append(f"[{k}]({href})")
            else:
                links.append(f"[{k}]")
        return "[" + ", ".join(links) + "]"

    chunk = CITE_RE.sub(replace_cite, chunk)

    # Fix image paths relative to mdbook_src/<rel_path>
    def replace_img(m: re.Match[str]) -> str:
        alt, src = m.group(1), m.group(2).strip()
        # Clean inline math inside alt text so Markdown alt doesn't break
        alt_clean = alt.replace("\n", " ").replace("$", "")
        if src.startswith(("http://", "https://")):
            return f"![{alt_clean}]({src})"
        norm = src.lstrip("./")
        while norm.startswith("../"):
            norm = norm[3:]
        if not norm.startswith("img/") and (ROOT / "img" / Path(norm).name).exists():
            norm = f"img/{Path(norm).name}"
        if (ROOT / norm).exists():
            target = rel_link(norm)
            return f"![{alt_clean}]({target})"
        return f"![{alt_clean}]({src})"

    chunk = IMG_MD_RE.sub(replace_img, chunk)

    # Protect display math $$...$$ using placeholders BEFORE inline math runs
    display_placeholders: list[str] = []

    def stash_display_math(m: re.Match[str]) -> str:
        idx = len(display_placeholders)
        display_placeholders.append(format_display_math_html(m.group(1)))
        return f"@@DISPLAY_MATH_{idx}@@"

    chunk = DISPLAY_MATH_RE.sub(stash_display_math, chunk)

    # Protect inline math $...$ outside inline code spans and image alt attributes
    parts = INLINE_CODE_SPLIT_RE.split(chunk)
    rebuilt: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            rebuilt.append(part)  # inline code untouched
        else:
            # Split out ![...](...) so we don't mutate alt text into backslash noise
            subparts = re.split(r"(!\[[^\]]*\]\([^)]+\))", part)
            for s_idx, sp in enumerate(subparts):
                if s_idx % 2 == 1:
                    rebuilt.append(sp)
                else:
                    rebuilt.append(
                        INLINE_MATH_RE.sub(replace_inline_math, sp)
                    )
    out_chunk = "".join(rebuilt)
    for idx, html_block in enumerate(display_placeholders):
        out_chunk = out_chunk.replace(f"@@DISPLAY_MATH_{idx}@@", html_block)
    return out_chunk


def transform_markdown(
    rel_path: str,
    raw_text: str,
    label_map: dict[str, tuple[str, str]],
    bib_keys: set[str],
    bib_page_md: str,
) -> str:
    if rel_path == "chapter_references/zreferences.md":
        return bib_page_md

    # Strip HTML comments first (removes hidden English source lines & comment dividers)
    text = strip_comments(raw_text)
    # Remove toc & eval_rst fenced blocks
    text = TOC_BLOCK_RE.sub("", text)
    text = EVAL_RST_RE.sub("", text)

    # Split cleanly by fenced code blocks
    lines = text.splitlines()
    segments: list[tuple[bool, str, str]] = []  # (is_fence, info, body)
    in_fence = False
    fence_char = ""
    fence_len = 0
    cur_info = ""
    buf: list[str] = []

    for line in lines:
        s = line.lstrip()
        if not in_fence:
            m = FENCE_OPEN_RE.match(s)
            if m and len(line) - len(s) <= 3 and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                if buf:
                    segments.append((False, "", "\n".join(buf)))
                    buf = []
                in_fence = True
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                cur_info = m.group(2).strip()
                continue
            buf.append(line)
        else:
            if (
                len(line) - len(s) <= 3
                and s.startswith(fence_char * fence_len)
                and s.strip(fence_char).strip() == ""
            ):
                segments.append((True, cur_info, "\n".join(buf)))
                buf = []
                in_fence = False
            else:
                buf.append(line)
    if buf:
        segments.append((in_fence, cur_info, "\n".join(buf)))

    out_parts: list[str] = []
    for is_fence, info, body in segments:
        if not is_fence:
            out_parts.append(transform_prose_chunk(body, rel_path, label_map, bib_keys))
        else:
            norm_info = info
            if info.startswith("{.python"):
                norm_info = "python"
            elif info.startswith("{.json") or info.startswith("{.output") or info.startswith("{"):
                norm_info = "text"
            out_parts.append(f"```{norm_info}\n{body}\n```")

    result = "\n".join(out_parts)
    # Collapse excessive blank lines
    result = re.sub(r"\n{4,}", "\n\n\n", result).strip() + "\n"
    if rel_path == "intro_vn.md" and not result.lstrip().startswith("# "):
        result = "# Giới thiệu\n\n" + result
    return result


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    # Copy images into mdbook_src/img
    if (ROOT / "img").exists():
        shutil.copytree(ROOT / "img", OUT / "img")

    bib_page_md, bib_labels = parse_bib(ROOT / "d2l.bib")
    bib_keys = set(bib_labels.keys())

    ordered, _ = collect_book_structure()

    # Pass 1: collect titles and labels
    titles: dict[str, str] = {}
    label_map: dict[str, tuple[str, str]] = {}
    raw_cache: dict[str, str] = {}

    for rel, _ in ordered:
        raw = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        raw_cache[rel] = raw
        title = "Tài liệu tham khảo" if rel == "chapter_references/zreferences.md" else extract_title(rel, raw)
        titles[rel] = title
        cleaned = strip_comments(raw)
        for lm in LABEL_RE.finditer(cleaned):
            lbl = lm.group(1).strip()
            label_map[lbl] = (rel, title)

    # Pass 2: transform and write files
    for rel, _ in ordered:
        out_file = OUT / rel
        out_file.parent.mkdir(parents=True, exist_ok=True)
        transformed = transform_markdown(rel, raw_cache[rel], label_map, bib_keys, bib_page_md)
        out_file.write_text(transformed, encoding="utf-8")

    # Build SUMMARY.md from root index.md toc sections
    root_idx = (ROOT / "index.md").read_text(encoding="utf-8")
    sections = parse_toc_entries(root_idx)
    summary_lines = ["# Mục lục — Đắm mình vào Học Sâu", ""]

    for s_idx, sec in enumerate(sections):
        if s_idx == 1:
            summary_lines.append("# Nội dung chính")
            summary_lines.append("")
        elif s_idx == 2:
            summary_lines.append("---")
            summary_lines.append("")
        for stem in sec:
            rel = f"{stem}.md"
            if rel not in titles:
                continue
            summary_lines.append(f"- [{titles[rel]}]({rel})")
            if stem.endswith("/index_vn"):
                ch_dir = str(Path(rel).parent)
                for sub_sec in parse_toc_entries(raw_cache[rel]):
                    for sub_stem in sub_sec:
                        sub_rel = f"{ch_dir}/{sub_stem}.md"
                        if sub_rel in titles:
                            summary_lines.append(f"  - [{titles[sub_rel]}]({sub_rel})")
        summary_lines.append("")

    (OUT / "SUMMARY.md").write_text("\n".join(summary_lines), encoding="utf-8")
    print(f"Generated {len(ordered)} pages in {OUT} and SUMMARY.md ({len(label_map)} labels, {len(bib_keys)} bib keys).")


if __name__ == "__main__":
    main()
