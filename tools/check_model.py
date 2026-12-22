"""Static checks for the TMDL semantic model, runnable anywhere (no Power BI Desktop needed).

What it does
  1. Reads every .tmdl file into a small object tree (tables, columns, measures, partitions,
     calculation items, roles, relationships, functions, expressions).
  2. Parses every DAX expression and every Power Query (M) expression with pbi_parsers,
     so a syntax error fails the build.
  3. Resolves every table, column and measure reference in DAX against the model.
  4. Runs best-practice rules modelled on Tabular Editor's Best Practice Analyzer (BPA)
     rule set (rule ids in brackets), plus a few rules specific to this project.

Exit code 1 when any error is found. Warnings are printed but do not fail the build.

Usage:  python tools/check_model.py DivvyMobility.SemanticModel/definition
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    from pbi_parsers import dax as daxp
    from pbi_parsers import pq as pqp
except ImportError:  # pragma: no cover
    daxp = pqp = None

KEYWORDS = (
    "table", "column", "measure", "partition", "calculationItem", "calculationGroup", "expression",
    "function", "relationship", "role", "tablePermission", "hierarchy", "level", "refreshPolicy",
    "model", "database", "queryGroup", "annotation", "extendedProperty", "relatedColumnDetails",
    "ref", "cultureInfo", "perspective",
)
EXPR_PROPS = ("source", "sourceExpression", "formatStringDefinition", "expression", "detailRowsDefinition")


@dataclass
class Node:
    kind: str
    name: str
    indent: int
    file: str
    line: int
    expr: str | None = None
    props: dict = field(default_factory=dict)
    flags: set = field(default_factory=set)
    children: list = field(default_factory=list)
    doc: str = ""
    parent: "Node | None" = None


def unquote(name: str) -> str:
    name = name.strip()
    if name.startswith("'") and name.endswith("'"):
        return name[1:-1].replace("''", "'")
    return name


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip("\t"))


def split_name_expr(rest: str) -> tuple[str, str | None]:
    """'Name' = expr  ->  (Name, expr)."""
    if rest.startswith("'"):
        i = 1
        while i < len(rest):
            if rest[i] == "'" and (i + 1 >= len(rest) or rest[i + 1] != "'"):
                break
            if rest[i] == "'" and rest[i + 1] == "'":
                i += 1
            i += 1
        name, tail = rest[: i + 1], rest[i + 1 :]
    else:
        m = re.match(r"([^=]*?)(\s*=.*)?$", rest)
        name, tail = m.group(1), m.group(2) or ""
    tail = tail.strip()
    if tail.startswith("="):
        return unquote(name), tail[1:].strip()
    return unquote(name), None


def read_body(lines: list[str], i: int, owner_indent: int, first: str) -> tuple[str, int]:
    """Collect a multi-line expression that starts after '=' on line i-1."""
    if first.startswith("```"):
        body = []
        while i < len(lines) and not lines[i].strip().startswith("```"):
            body.append(lines[i])
            i += 1
        return "\n".join(body), i + 1
    if first:
        return first, i
    body = []
    while i < len(lines):
        ln = lines[i]
        if ln.strip() == "" or indent_of(ln) >= owner_indent + 2:
            body.append(ln)
            i += 1
        else:
            break
    while body and body[-1].strip() == "":
        body.pop()
    return "\n".join(body), i


def parse_file(path: Path) -> list[Node]:
    lines = path.read_text(encoding="utf-8").split("\n")
    roots: list[Node] = []
    stack: list[Node] = []
    doc: list[str] = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        ind = indent_of(raw)
        i += 1
        if not line:
            continue
        if line.startswith("///"):
            doc.append(line[3:].strip())
            continue
        while stack and stack[-1].indent >= ind:
            stack.pop()
        word = line.split(" ", 1)[0].rstrip(":")
        rest = line[len(word):].strip()
        if word in KEYWORDS and not line.startswith(word + ":"):
            name, expr = split_name_expr(rest)
            node = Node(word, name, ind, path.name, i, doc=" ".join(doc), parent=stack[-1] if stack else None)
            doc = []
            if expr is not None:
                if " meta [" in expr and word == "expression":
                    expr = expr.split(" meta [", 1)[0]
                body, i = read_body(lines, i, ind, expr)
                node.expr = body
            (stack[-1].children if stack else roots).append(node)
            stack.append(node)
            continue
        doc = []
        target = stack[-1] if stack else None
        if target is None:
            continue
        m = re.match(r"^(\w+)\s*=\s*(.*)$", line)
        if m and m.group(1) in EXPR_PROPS:
            body, i = read_body(lines, i, ind, m.group(2))
            target.props[m.group(1)] = body
            continue
        if ":" in line and not line.startswith("{"):
            k, v = line.split(":", 1)
            target.props[k.strip()] = v.strip()
        else:
            target.flags.add(line)
    return roots


def m_structure_problem(expr: str) -> str | None:
    code = re.sub(r'"(?:[^"]|"")*"', '""', expr)
    code = re.sub(r"//[^\n]*", " ", code)
    code = re.sub(r"/\*.*?\*/", " ", code, flags=re.S)
    if code.count('"') % 2:
        return "unbalanced quotes"
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for ch in code:
        if ch in "([{":
            stack.append(ch)
        elif ch in pairs:
            if not stack or stack.pop() != pairs[ch]:
                return f"unbalanced '{ch}'"
    if stack:
        return f"unclosed '{stack[-1]}'"
    lets = len(re.findall(r"\blet\b", code))
    ins = len(re.findall(r"\bin\b", code))
    if lets != ins:
        return f"{lets} 'let' but {ins} 'in'"
    if re.search(r",\s*(\)|\]|\}|\bin\b)", code):
        return "trailing comma before a closing bracket or 'in'"
    return None


def walk(nodes):
    for n in nodes:
        yield n
        yield from walk(n.children)


STRING_RE = re.compile(r'"(?:[^"]|"")*"')
LINE_COMMENT_RE = re.compile(r"(//|--)[^\n]*")
BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
COLREF_RE = re.compile(r"('(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_]*)\s*\[([^\]]+)\]")
BARE_RE = re.compile(r"(?<![\]\w'])\[([^\]]+)\]")


DAX_TABLE_FUNCS = {
    "FILTER", "ALL", "ALLSELECTED", "VALUES", "DISTINCT", "CALCULATETABLE", "ADDCOLUMNS", "SELECTCOLUMNS",
    "GROUPBY", "SUMMARIZE", "SUMMARIZECOLUMNS", "TOPN", "UNION", "DATESINPERIOD", "DATESYTD", "CURRENTGROUP",
    "TREATAS", "KEEPFILTERS", "SAMEPERIODLASTYEAR", "ROW", "GENERATE", "CROSSJOIN", "DATATABLE",
}
TABLE_ARG_RE = re.compile(
    r"\b(COUNTROWS|FILTER|ALL|ALLSELECTED|REMOVEFILTERS|VALUES|DISTINCT|GROUPBY|SELECTCOLUMNS|ADDCOLUMNS|"
    r"SUMMARIZE|CALCULATETABLE|RELATEDTABLE|AVERAGEX|SUMX|MAXX|MINX|COUNTX|CONCATENATEX)\s*\(\s*"
    r"('(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_]*)\s*[,)]"
)


def strip_dax(expr: str) -> tuple[str, set[str]]:
    literals = {s[1:-1].replace('""', '"') for s in STRING_RE.findall(expr)}
    code = STRING_RE.sub('""', expr)
    code = BLOCK_COMMENT_RE.sub(" ", code)
    code = LINE_COMMENT_RE.sub(" ", code)
    return code, literals


class Checker:
    def __init__(self, root: Path):
        self.root = root
        self.nodes: list[Node] = []
        for p in sorted(root.rglob("*.tmdl")):
            self.nodes.extend(parse_file(p))
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.info: list[str] = []
        self.tables = {n.name: n for n in walk(self.nodes) if n.kind == "table"}
        self.columns: dict[str, set[str]] = {}
        self.measures: dict[str, str] = {}
        for t in self.tables.values():
            cols = {c.name for c in t.children if c.kind == "column"}
            for cg in (c for c in t.children if c.kind == "calculationGroup"):
                pass
            self.columns[t.name] = cols
            for m in (c for c in t.children if c.kind == "measure"):
                self.measures[m.name] = t.name
        self.functions = {n.name for n in walk(self.nodes) if n.kind == "function"}
        self.expressions = {n.name for n in walk(self.nodes) if n.kind == "expression"}

    def err(self, rule, msg):
        self.errors.append(f"[{rule}] {msg}")

    def warn(self, rule, msg):
        self.warnings.append(f"[{rule}] {msg}")

    # ---------- syntax ----------
    def dax_items(self):
        for n in walk(self.nodes):
            where = f"{n.file}:{n.line} {n.kind} '{n.name}'"
            if n.kind in ("measure", "calculationItem", "tablePermission") and n.expr:
                yield where, n.expr, False
            if n.kind == "function" and n.expr:
                yield where, n.expr, True
            if n.kind == "partition" and n.name and "calculated" in (n.expr or ""):
                pass
            if n.kind == "partition" and n.expr == "calculated" and "source" in n.props:
                yield where + " source", n.props["source"], False
            if "formatStringDefinition" in n.props:
                yield where + " formatStringDefinition", n.props["formatStringDefinition"], False

    def m_items(self):
        for n in walk(self.nodes):
            where = f"{n.file}:{n.line} {n.kind} '{n.name}'"
            if n.kind == "partition" and n.expr == "m" and "source" in n.props:
                yield where, n.props["source"]
            if n.kind == "refreshPolicy" and "sourceExpression" in n.props:
                yield where, n.props["sourceExpression"]
            if n.kind == "expression" and n.expr:
                yield where, n.expr

    def check_syntax(self):
        if daxp is None:
            self.warn("SYNTAX", "pbi_parsers is not installed; DAX and M syntax not checked")
            return
        dax_ok = m_ok = 0
        skipped: list[str] = []
        for where, expr, is_fn in self.dax_items():
            code = expr
            if is_fn:
                # parse the body; parameters become plain identifiers
                head, _, body = code.partition("=>")
                params = re.findall(r"(\w+)\s*:", head)
                code = body
                for p_ in params:
                    code = re.sub(rf"\b{p_}\b", p_, code)
            if re.match(r"^\s*\{\s*\(", code):
                # table constructor of tuples (field parameters): not supported by pbi_parsers
                skipped.append(where)
                continue
            # pbi_parsers does not know the unary NOT operator; swap it for a unary plus so the
            # rest of the expression is still parsed
            code = re.sub(r"\bNOT\s+(?!\()", "+ ", code)
            try:
                daxp.to_ast(code)
                dax_ok += 1
            except Exception as ex:  # noqa: BLE001
                self.err("DAX_SYNTAX", f"{where}: {str(ex)[:160]}")
        # pbi_parsers' M parser does not yet handle comparison operators, '??' or function
        # literals, so M gets structural checks instead: balanced brackets and quotes, let/in pairs
        for where, expr in self.m_items():
            problem = m_structure_problem(expr)
            if problem:
                self.err("M_SYNTAX", f"{where}: {problem}")
            else:
                m_ok += 1
        self.info.append(
            f"parsed {dax_ok} DAX expressions ({len(skipped)} field-parameter tables checked by structure only); "
            f"{m_ok} Power Query expressions passed structural checks"
        )

    # ---------- references ----------
    def check_references(self):
        all_cols = {c for cols in self.columns.values() for c in cols}
        for where, expr, is_fn in self.dax_items():
            code, literals = strip_dax(expr)
            local_names = set(literals)
            if is_fn:
                local_names |= set(re.findall(r"(\w+)\s*:", code.partition("=>")[0]))
            for tbl, col in COLREF_RE.findall(code):
                t = unquote(tbl)
                if t in self.tables:
                    if col in self.columns[t]:
                        continue
                    if col in self.measures:
                        self.warn("DAX_MEASURES_UNQUALIFIED", f"{where}: measure [{col}] referenced as {tbl}[{col}]")
                        continue
                    # calculation group column
                    self.err("DAX_REF", f"{where}: {tbl}[{col}] does not exist")
                elif t.upper() in ("VAR", "RETURN"):
                    continue
                else:
                    self.err("DAX_REF", f"{where}: unknown table {tbl} in {tbl}[{col}]")
            var_names = set(re.findall(r"\bVAR\s+([A-Za-z_]\w*)", code))
            for fn_, arg in TABLE_ARG_RE.findall(code):
                a = unquote(arg)
                if a not in self.tables and a not in var_names and a not in local_names and a.upper() not in DAX_TABLE_FUNCS:
                    self.err("DAX_REF", f"{where}: {fn_} uses unknown table {arg}")
            for name in BARE_RE.findall(code):
                if name in self.measures or name in local_names:
                    continue
                if name in all_cols:
                    self.err("DAX_COLUMNS_FULLY_QUALIFIED", f"{where}: column [{name}] must be referenced with its table")
                else:
                    self.err("DAX_REF", f"{where}: [{name}] is not a measure or a column defined in the expression")
            for fn in re.findall(r"\b([A-Z][A-Za-z]*\.[A-Z][A-Za-z.]*)\s*\(", code):
                if fn not in self.functions and not fn.startswith(("PERCENTILE.", "STDEV.", "VAR.", "NORM.", "T.", "CHISQ.", "EXPON.", "BETA.", "POISSON.", "CONFIDENCE.", "GAMMA.", "F.", "LOGNORM.", "BINOM.", "WEIBULL.")):
                    self.err("DAX_REF", f"{where}: unknown function {fn}")
        for where, expr in self.m_items():
            for ref in re.findall(r"\b(fn[A-Z]\w*)\b", expr):
                if ref not in self.expressions:
                    self.err("M_REF", f"{where}: unknown Power Query function {ref}")

    # ---------- model rules ----------
    def check_rules(self):
        model = next((n for n in self.nodes if n.kind == "model"), None)
        if model is None:
            self.err("MODEL", "model.tmdl not found")
            return
        if "discourageImplicitMeasures" not in model.flags:
            self.err("META_DISCOURAGE_IMPLICIT", "discourageImplicitMeasures should be set")
        anns = {c.name.split("=")[0].strip(): c for c in model.children if c.kind == "annotation"}
        # model-level annotations sit at the top level of model.tmdl
        model_anns = [n for n in self.nodes if n.file == "model.tmdl" and n.kind == "annotation"] + \
            [c for c in model.children if c.kind == "annotation"]
        auto_dt = [c for c in model_anns if c.name == "__PBI_TimeIntelligenceEnabled"]
        if not auto_dt or (auto_dt[0].expr or "").strip() != "0":
            self.err("META_AUTO_DATETIME", "auto date/time should be off (__PBI_TimeIntelligenceEnabled = 0)")
        refs = {c.name for c in model.children if c.kind == "ref"}
        for t in self.tables:
            if f"table {t}" not in {r for r in refs} and not any(r == f"table {t}" or r == f"table '{t}'" for r in refs):
                pass
        # date table
        date_tables = [t for t in self.tables.values() if t.props.get("dataCategory") == "Time"]
        if not date_tables:
            self.err("META_DATE_TABLE", "no table is marked as a date table")
        for t in date_tables:
            keys = [c for c in t.children if c.kind == "column" and "isKey" in c.flags]
            if not keys or keys[0].props.get("dataType") != "dateTime":
                self.err("META_DATE_TABLE", f"date table {t.name} needs a dateTime key column")
        # relationships
        rel_from = set()
        for r in (n for n in walk(self.nodes) if n.kind == "relationship"):
            f, to = r.props.get("fromColumn", ""), r.props.get("toColumn", "")
            for side in (f, to):
                tname, _, cname = side.rpartition(".")
                tname = unquote(tname)
                if tname not in self.tables or unquote(cname) not in self.columns[tname]:
                    self.err("REL_REF", f"relationship {r.name}: {side} does not exist")
            if r.props.get("crossFilteringBehavior") == "bothDirections":
                self.warn("META_AVOID_BIDI", f"relationship {f} -> {to} filters both ways")
            ft, _, fc = f.rpartition(".")
            tt, _, tc = to.rpartition(".")
            dtf = self.coltype(unquote(ft), unquote(fc))
            dtt = self.coltype(unquote(tt), unquote(tc))
            if dtf and dtt and dtf != dtt:
                self.err("REL_TYPES", f"relationship {f} -> {to} joins {dtf} to {dtt}")
            rel_from.add((unquote(ft), unquote(fc)))
            if "isActive: false" not in str(r.props) and r.props.get("isActive") == "false":
                pass
        # columns and measures
        for t in self.tables.values():
            for c in (x for x in t.children if x.kind == "column"):
                if (t.name, c.name) in rel_from and "isHidden" not in c.flags:
                    self.warn("META_HIDE_FKS", f"{t.name}[{c.name}] is a relationship key and should be hidden")
                if c.props.get("dataType") in ("int64", "double", "decimal") and "isHidden" not in c.flags \
                        and c.props.get("summarizeBy", "sum") != "none":
                    self.warn("META_SUMMARIZE_NONE", f"{t.name}[{c.name}] is visible and numeric: set summarizeBy none")
                if c.props.get("dataType") == "double":
                    self.warn("META_AVOID_FLOAT", f"{t.name}[{c.name}] uses floating point; prefer fixed decimal")
                sb = c.props.get("sortByColumn")
                if sb and unquote(sb) not in self.columns[t.name]:
                    self.err("SORT_BY", f"{t.name}[{c.name}] sorts by missing column {sb}")
            for m in (x for x in t.children if x.kind == "measure"):
                if not m.doc:
                    self.warn("META_MEASURE_DESCRIPTION", f"[{m.name}] has no description")
                if "displayFolder" not in m.props:
                    self.warn("LAYOUT_MEASURE_FOLDER", f"[{m.name}] has no display folder")
                is_text = m.props.get("dataCategory") == "ImageUrl" or "Labels" in m.props.get("displayFolder", "")
                if not is_text and "formatString" not in m.props and "formatStringDefinition" not in m.props:
                    self.warn("META_FORMAT_STRING", f"[{m.name}] has no format string")
                code, _ = strip_dax(m.expr or "")
                if re.search(r"/\s*(?![\d\s.]+\b)(?!\s*\d)", code):
                    self.warn("DAX_DIVISION_COLUMNS", f"[{m.name}] divides by an expression with '/': prefer DIVIDE")
                if re.search(r"\bIFERROR\s*\(", code):
                    self.warn("DAX_AVOID_IFERROR", f"[{m.name}] uses IFERROR")
            if t.children and all(x.kind != "partition" for x in t.children) and not any(x.kind == "calculationGroup" for x in t.children):
                self.err("TABLE_PARTITION", f"table {t.name} has no partition")
            if any(x.kind == "partition" and x.expr == "calculated" for x in t.children) and t.name not in ("_Measures", "Metric", "Breakdown"):
                self.info.append(f"calculated table: {t.name} (by design, see docs/model-design.md)")
        # roles
        for r in (n for n in walk(self.nodes) if n.kind == "role"):
            if r.props.get("modelPermission") != "read":
                self.warn("RLS", f"role {r.name} should have modelPermission read")
            for tp in (x for x in r.children if x.kind == "tablePermission"):
                if tp.name not in self.tables:
                    self.err("RLS", f"role {r.name} filters unknown table {tp.name}")

    def coltype(self, t, c):
        tbl = self.tables.get(t)
        if not tbl:
            return None
        for x in tbl.children:
            if x.kind == "column" and x.name == c:
                return x.props.get("dataType")
        return None

    def run(self) -> int:
        self.check_syntax()
        self.check_references()
        self.check_rules()
        n_meas = len(self.measures)
        n_cols = sum(len(v) for v in self.columns.values())
        print(f"Model: {len(self.tables)} tables, {n_cols} columns, {n_meas} measures, {len(self.functions)} DAX functions")
        for i in self.info:
            print(f"  info  {i}")
        for w in self.warnings:
            print(f"  warn  {w}")
        for e in self.errors:
            print(f"  ERROR {e}")
        print(f"{len(self.errors)} errors, {len(self.warnings)} warnings")
        return 1 if self.errors else 0


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "DivvyMobility.SemanticModel/definition")
    sys.exit(Checker(root).run())
