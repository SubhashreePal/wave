"""Bounded static inventory. Repository modules are never loaded or evaluated."""
import ast
import io
import tokenize
import warnings
from bisect import bisect_right
from dataclasses import dataclass, field

from .sources import StoredSource


@dataclass(frozen=True)
class Symbol:
    qualified_name: str
    kind: str
    start_line: int
    end_line: int
    signature: str = field(repr=False)
    decorators: tuple[str, ...] = field(repr=False)
    docstring: str | None = field(repr=False)


@dataclass(frozen=True)
class Import:
    module: str
    name: str | None
    alias: str | None
    line: int
    scope: str


@dataclass(frozen=True)
class Structure:
    status: str
    symbols: tuple[Symbol, ...] = ()
    imports: tuple[Import, ...] = ()
    statements: tuple[int, ...] = ()
    docstring: str | None = field(default=None, repr=False)


Definition = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def signature(node: Definition) -> str:
    # Unparse only the header, never the full body or an executable code object.
    stub = type(node)(**{key: value for key, value in ast.iter_fields(node)
                         if key not in ("body", "decorator_list")},
                      body=[ast.Pass()], decorator_list=[])
    return ast.unparse(ast.copy_location(stub, node)).splitlines()[0]


class ParseLimit(Exception):
    pass


def inventory(tree: ast.Module, decorators: list[int]) -> Structure:
    definitions, imports, statements = [], [], set()
    pending = [(tree, "", False, 0)]
    visited = 0
    while pending:
        node, scope, inside_class, depth = pending.pop()
        visited += 1
        if depth > 80 or visited > 20000:
            raise ParseLimit
        if isinstance(node, ast.stmt):
            statements.add(node.lineno)
        if isinstance(node, Definition):
            if len(definitions) >= 1000:
                raise ParseLimit
            kind = "method" if inside_class else "function"
            if isinstance(node, ast.AsyncFunctionDef):
                kind = "async_" + kind
            inside_class = isinstance(node, ast.ClassDef)
            scope = f"{scope}.{node.name}" if scope else node.name
            start = node.lineno
            if node.decorator_list:
                # AST expressions can begin below the @ in a parenthesized decorator.
                start = decorators[bisect_right(decorators, node.decorator_list[0].lineno) - 1]
            definitions.append(Symbol(scope, "class" if inside_class else kind, start, node.end_lineno,
                                      signature(node), tuple(map(ast.unparse, node.decorator_list)),
                                      ast.get_docstring(node, clean=False)))
        elif isinstance(node, ast.Import):
            imports.extend(Import(n.name, None, n.asname, node.lineno, scope) for n in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            imports.extend(Import(module, n.name, n.asname, node.lineno, scope) for n in node.names)
        pending.extend((child, scope, inside_class, depth + 1)
                       for child in reversed(list(ast.iter_child_nodes(node))))
    return Structure("parsed", tuple(definitions), tuple(imports), tuple(sorted(statements)),
                     ast.get_docstring(tree, clean=False))


def inspect_source(source: StoredSource) -> Structure:
    if source.language != "Python":
        return Structure("text")
    text = source.content.replace("\r\n", "\n").replace("\r", "\n")
    try:
        # Bound parser work before building the tree, including long operator chains.
        operators = 0
        decorators = []
        at_start = True
        for count, token in enumerate(tokenize.generate_tokens(io.StringIO(text).readline), 1):
            if token.type == tokenize.NEWLINE:
                operators = 0
                at_start = True
            elif token.type not in (tokenize.INDENT, tokenize.DEDENT, tokenize.NL, tokenize.COMMENT):
                if at_start and token.string == "@":
                    decorators.append(token.start[0])
                at_start = False
                if token.type in (tokenize.OP, tokenize.NAME):
                    operators += 1
            if count > 16000 or operators > 512:
                raise ParseLimit
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return inventory(ast.parse(text, filename="<screened>"), decorators)
    except (ParseLimit, RecursionError, MemoryError, OverflowError):
        return Structure("resource_limit")
    except (SyntaxError, tokenize.TokenError, ValueError):
        return Structure("syntax_error")
