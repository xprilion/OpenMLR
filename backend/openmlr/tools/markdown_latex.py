"""Small Markdown-to-LaTeX converter for manuscript prose, math and result tables."""

import re


def escape_text(text: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(c, c) for c in text)


def inline(text: str) -> str:
    saved = []

    def hold(value):
        saved.append(value)
        return f"OMLRPLACEHOLDER{len(saved) - 1}END"

    text = re.sub(r"\$\$[\s\S]*?\$\$|(?<!\\)\$[^$\n]+\$", lambda m: hold(m[0]), text)
    text = re.sub(r"`([^`]+)`", lambda m: hold(r"\texttt{" + escape_text(m[1]) + "}"), text)
    text = re.sub(
        r"\[([^\]\n]*@[A-Za-z0-9_][^\]\n]*)\]",
        lambda m: hold(r"\cite{" + ",".join(re.findall(r"@([A-Za-z0-9_:.\-]+)", m[1])) + "}"),
        text,
    )
    text = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)",
        lambda m: hold(r"\includegraphics[width=\linewidth]{\detokenize{" + m[2] + "}}"),
        text,
    )
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        lambda m: hold(r"\href{\detokenize{" + m[2] + "}}{" + escape_text(m[1]) + "}"),
        text,
    )
    text = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})*", lambda m: hold(m[0]), text)
    text = escape_text(text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\\textbf{\1}", text)
    text = re.sub(r"\*([^*]+)\*", r"\\textit{\1}", text)
    for i, value in enumerate(saved):
        text = text.replace(f"OMLRPLACEHOLDER{i}END", value)
    return text


def markdown_body(markdown: str) -> str:
    lines = markdown.splitlines()
    result = []
    list_kind = None
    in_code = False
    in_math = False
    raw_environment = None
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if line.startswith("```"):
            if list_kind:
                result.append(f"\\end{{{list_kind}}}")
                list_kind = None
            result.append(r"\end{verbatim}" if in_code else r"\begin{verbatim}")
            in_code = not in_code
            continue
        if in_code:
            result.append(lines[i - 1])
            continue
        if raw_environment:
            result.append(lines[i - 1])
            if f"\\end{{{raw_environment}}}" in line:
                raw_environment = None
            continue
        env = re.match(r"\\begin\{([^}]+)\}", line)
        if env:
            result.append(lines[i - 1])
            raw_environment = env[1] if f"\\end{{{env[1]}}}" not in line else None
            continue
        if line.startswith("$$") or in_math:
            result.append(line)
            if line.count("$$") % 2:
                in_math = not in_math
            continue
        item = re.match(r"(?:([-+*])\s+|(\d+)\.\s+)(.*)", line)
        kind = ("enumerate" if item[2] else "itemize") if item else None
        if list_kind and list_kind != kind:
            result.append(f"\\end{{{list_kind}}}")
            list_kind = None
        if item:
            if not list_kind:
                list_kind = kind
                result.append(f"\\begin{{{kind}}}")
            result.append(r"\item " + inline(item[3]))
            continue
        if (
            i < len(lines)
            and "|" in line
            and re.fullmatch(r"\s*\|?\s*:?-+[:\s\-|]*\|?\s*", lines[i])
        ):

            def cells(row):
                return [cell.strip() for cell in row.strip().strip("|").split("|")]

            header = cells(line)
            result.extend(
                [
                    r"\begin{center}",
                    r"\begin{tabular}{" + "l" * len(header) + "}",
                    r"\toprule",
                    " & ".join(inline(c) for c in header) + r" \\",
                    r"\midrule",
                ]
            )
            i += 1
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                row = cells(lines[i])
                i += 1
                result.append(" & ".join(inline(c) for c in row) + r" \\")
            result.extend([r"\bottomrule", r"\end{tabular}", r"\end{center}"])
            continue
        heading = re.match(r"(#{1,4})\s+(.*)", line)
        if heading:
            if len(heading[1]) > 1:
                command = {2: "section", 3: "subsection", 4: "subsubsection"}[len(heading[1])]
                result.append(f"\\{command}{{{inline(heading[2])}}}")
        elif line in ("---", "***"):
            result.append(r"\medskip")
        else:
            result.append(inline(lines[i - 1]))
    if list_kind:
        result.append(f"\\end{{{list_kind}}}")
    if in_code:
        result.append(r"\end{verbatim}")
    return "\n".join(result).strip()
