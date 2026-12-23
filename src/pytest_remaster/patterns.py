"""Structural patterns: expectations written like a ``case`` of ``match``."""

from __future__ import annotations

import ast
import builtins as builtins_module
import copy
import dataclasses
import enum
import math
import types
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, NamedTuple, TypeVar

_T = TypeVar("_T")

# The text of a pattern is only ever parsed inside ``_PARSED``, never run:
# the pattern node, once checked, is moved into the fixed code of ``_RUN``.
_PARSED = "match _:\n    case {pattern}:\n        pass\n"
_RUN = """\
def __matches__(__subject__):
    match __subject__:
        case _:
            return True
    return False
"""
_NUMBERS = (int, float, complex)
# Everything a pattern is made of. No call, no f-string, no operator on
# names: a node of any other type is refused, whatever the grammar allows.
_PATTERN_NODES = (
    ast.MatchValue,
    ast.MatchSingleton,
    ast.MatchSequence,
    ast.MatchMapping,
    ast.MatchClass,
    ast.MatchStar,
    ast.MatchAs,
    ast.MatchOr,
    ast.Constant,
    ast.Name,
    ast.Attribute,
    ast.UnaryOp,
    ast.BinOp,
    ast.USub,
    ast.Add,
    ast.Sub,
    ast.Load,
)


def _is_literal_number(node: ast.AST) -> bool:
    """Whether *node* is a number literal, with or without a minus sign."""
    if isinstance(node, ast.UnaryOp):
        node = node.operand
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, _NUMBERS)
        and not isinstance(node.value, bool)
    )


def _capture(node: ast.AST) -> str | None:
    """Return the name *node* would bind, if any."""
    if isinstance(node, (ast.MatchAs, ast.MatchStar)):
        return node.name
    return node.rest if isinstance(node, ast.MatchMapping) else None


def _refused(node: ast.AST) -> str | None:
    """Return why *node* cannot be part of a pattern, None when it can."""
    reason = None
    name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")
    if not isinstance(node, _PATTERN_NODES):
        reason = f"not a pattern: {type(node).__name__} is not allowed"
    elif isinstance(node, ast.Constant) and not isinstance(
        node.value, (*_NUMBERS, str, bytes)
    ):
        reason = f"not a pattern: {node.value!r} is not allowed"
    elif isinstance(node, ast.UnaryOp) and not _is_literal_number(node.operand):
        reason = "not a pattern: a minus sign goes before a number"
    elif isinstance(node, ast.BinOp) and not (
        _is_literal_number(node.left) and _is_literal_number(node.right)
    ):
        reason = "not a pattern: + and - only build a complex number"
    elif name.startswith("__"):
        reason = f"not a pattern: the name {name!r} is not allowed"
    elif (name := _capture(node)) is not None:
        reason = (
            f"the bare name {name!r} would match anything:"
            " write a value with a dot or a class with (), or _ for anything"
        )
    return reason


def _parse_pattern(text: str) -> ast.pattern:
    """Return *text* parsed as one pattern, made of allowed nodes only."""
    try:
        tree = ast.parse(_PARSED.format(pattern=text))
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        reason = getattr(error, "msg", None) or str(error) or type(error).__name__
        raise AssertionError(f"not a pattern: {reason}") from None
    match tree.body:
        case [ast.Match(cases=[ast.match_case(guard=None, body=[ast.Pass()]) as case])]:
            pattern = case.pattern
        case _:
            msg = "not a pattern: it must be a single pattern, without guard"
            raise AssertionError(msg)
    for node in ast.walk(pattern):
        if (reason := _refused(node)) is not None:
            raise AssertionError(reason)
    return pattern


_RUN_TREE = ast.parse(_RUN)


def _run_tree(pattern: ast.pattern) -> ast.Module:
    """Return the code of ``_RUN`` with *pattern* as its only case.

    The parsed code is shared and never changed: only the nodes on the way
    down to the pattern are copied.
    """
    module = copy.copy(_RUN_TREE)
    function = copy.copy(module.body[0])
    assert isinstance(function, ast.FunctionDef)
    statement = copy.copy(function.body[0])
    assert isinstance(statement, ast.Match)
    case = copy.copy(statement.cases[0])
    case.pattern = pattern
    statement.cases = [case]
    function.body = [statement, *function.body[1:]]
    module.body = [function]
    return module


class _AnyOrder(list[_T]):
    """A list whose order means nothing, see :func:`any_order`."""


def any_order(values: Iterable[_T]) -> list[_T]:
    """Return *values* as a list that patterns match in any order.

    For values without a stable order (a set, results gathered from
    several sources), given to :func:`pattern_matcher`::

        def fruits(line):
            return any_order(basket(line))

    The comment stays a plain list, ``[Fruit('apple'), Fruit('banana')]``:
    each pattern needs an item of its own, wherever it is, and ``*_``
    allows more items. It also works deeper in the value, as an attribute
    or an item. :func:`pattern_serializer` writes the items sorted by
    their text, so what remaster writes does not depend on the order.
    """
    return _AnyOrder(values)


def _is_sequence(value: object) -> bool:
    """Whether a sequence pattern can match *value*."""
    match value:
        case [*_]:
            return True
    return False


def _is_mapping(value: object) -> bool:
    """Whether a mapping pattern can match *value*."""
    match value:
        case {}:
            return True
    return False


def _shell(node: ast.pattern) -> ast.pattern:
    """Return *node* with ``_`` for every pattern inside it.

    It matches what has the right shape, whatever the content: the class
    and its attributes, the keys, the number of items.
    """
    shell = copy.copy(node)
    anything = ast.copy_location(ast.MatchAs(), node)
    if isinstance(shell, (ast.MatchSequence, ast.MatchMapping, ast.MatchClass)):
        shell.patterns = [
            part if isinstance(part, ast.MatchStar) else anything
            for part in shell.patterns
        ]
    if isinstance(shell, ast.MatchClass):
        shell.kwd_patterns = [anything for _ in shell.kwd_patterns]
    return shell


class _Mismatch(NamedTuple):
    """The part of a pattern that a value does not match."""

    path: str
    """Where it is in the value: ``fruits[1].color``."""
    node: ast.pattern
    value: Any
    """The part of the value found there."""
    reason: Callable[[], str]
    """Says why, only called for the mismatch that is reported."""


class _Pattern:
    """A compiled pattern, able to say which part of it does not match.

    The whole pattern is tried first, as one ``match`` statement: that is
    all a match costs. Only when it fails are its parts tried one by one,
    to find the first that does not match. Every part is still judged by a
    ``match`` statement, except the items of :func:`any_order`, which none
    can express: a list that only matches in another order is accepted
    there.
    """

    def __init__(self, text: str, scope: dict[str, Any]) -> None:
        self._text = text
        self._scope = scope
        self._compiled: dict[tuple[ast.pattern, bool], Callable[[Any], bool]] = {}
        self._root = _parse_pattern(text)
        self._matches(self._root)

    def _matches(
        self, node: ast.pattern, *, shell: bool = False
    ) -> Callable[[Any], bool]:
        """Return the function matching a value against *node*, or its shell."""
        if (matches := self._compiled.get((node, shell))) is None:
            tree = _run_tree(_shell(node) if shell else node)
            try:
                code = compile(tree, "<pattern>", "exec")
            except (SyntaxError, ValueError, RecursionError) as error:
                raise AssertionError(f"not a pattern: {error}") from None
            exec(code, self._scope)  # noqa: S102  # pylint: disable=exec-used
            matches = self._compiled[node, shell] = self._scope["__matches__"]
        return matches

    def __call__(self, value: Any) -> bool:
        """Whether *value* matches.

        Raises:
            AssertionError: It does not, and a part of the pattern is to
                blame.

        """
        if (mismatch := self.mismatch(self._root, value, "")) is None:
            return True
        if not mismatch.path and not self._has_parts(self._root):
            return False  # the whole pattern differs from the whole value
        path, reason = mismatch.path.removeprefix("."), mismatch.reason()
        raise AssertionError(f"{path}: {reason}" if path else reason)

    def updated(self, value: Any, serializer: Callable[[Any], str]) -> str | None:
        """Return the text with the first part that differs written anew.

        None when nothing differs. The rest of the text is kept to the
        letter.
        """
        if (mismatch := self.mismatch(self._root, value, "")) is None:
            return None
        node = mismatch.node
        # The positions of a node are in bytes, in the line it was parsed in.
        prefix = _PARSED.partition("{pattern}")[0].rpartition("\n")[2]
        raw = f"{prefix}{self._text}".encode()
        written = serializer(mismatch.value).strip().encode()
        updated = raw[: node.col_offset] + written + raw[node.end_col_offset :]
        return updated.decode().removeprefix(prefix)

    @staticmethod
    def _has_parts(node: ast.pattern) -> bool:
        return isinstance(node, (ast.MatchSequence, ast.MatchMapping, ast.MatchClass))

    def mismatch(self, node: ast.pattern, value: Any, path: str) -> _Mismatch | None:
        """Return the first part of *node* that *value* does not match."""
        if self._matches(node)(value) or (
            isinstance(node, ast.MatchOr)
            and any(self.mismatch(part, value, path) is None for part in node.patterns)
        ):
            return None
        if not self._has_parts(node):
            return _Mismatch(
                path,
                node,
                value,
                lambda: f"expected {ast.unparse(node)}, got {value!r}",
            )
        if not self._matches(node, shell=True)(value):
            return _Mismatch(path, node, value, lambda: self._wrong_shape(node, value))
        if isinstance(node, ast.MatchSequence) and isinstance(value, _AnyOrder):
            return self._unordered_mismatch(node, value, path)
        for step, part, item in self._parts(node, value):
            if (mismatch := self.mismatch(part, item, path + step)) is not None:
                return mismatch
        return None

    def _unordered_mismatch(
        self, node: ast.MatchSequence, items: list[Any], path: str
    ) -> _Mismatch | None:
        """Give each pattern of *node* an item of its own, in any order.

        A pattern may take the item of another one that can move to a
        different item: ``[Fruit(), Fruit('apple')]`` matches whichever
        fruit comes first.
        """
        patterns = [
            part for part in node.patterns if not isinstance(part, ast.MatchStar)
        ]
        fits = [
            [
                index
                for index, item in enumerate(items)
                if self.mismatch(pattern, item, "") is None
            ]
            for pattern in patterns
        ]
        owners: dict[int, int] = {}

        def settle(pattern: int, tried: set[int]) -> bool:
            for index in fits[pattern]:
                if index in tried:
                    continue
                tried.add(index)
                if index not in owners or settle(owners[index], tried):
                    owners[index] = pattern
                    return True
            return False

        if not (lost := [n for n in range(len(patterns)) if not settle(n, set())]):
            return None
        pattern = patterns[lost[0]]
        spare = [index for index in range(len(items)) if index not in owners]
        if len(lost) == len(spare) == 1:
            # Everything else is paired: these two were meant for each other.
            return self.mismatch(pattern, items[spare[0]], f"{path}[{spare[0]}]")
        return _Mismatch(
            path, node, items, lambda: f"no item left for {ast.unparse(pattern)}"
        )

    def _parts(
        self, node: ast.pattern, value: Any
    ) -> Iterator[tuple[str, ast.pattern, Any]]:
        """Yield the patterns inside *node*, each with its path and its value.

        *value* already has the shape of *node*.
        """
        if isinstance(node, ast.MatchSequence):
            shift = 0
            for index, part in enumerate(node.patterns):
                if isinstance(part, ast.MatchStar):
                    shift = len(value) - len(node.patterns)
                else:
                    yield f"[{index + shift}]", part, value[index + shift]
        elif isinstance(node, ast.MatchMapping):
            for key_node, part in zip(node.keys, node.patterns, strict=True):
                key = self._lookup(key_node)
                yield f"[{key!r}]", part, value.get(key)
        elif isinstance(node, ast.MatchClass):
            names = self._attributes(node)
            for name, part in zip(
                names, node.patterns + node.kwd_patterns, strict=True
            ):
                if name is None:
                    yield "", part, value
                else:
                    yield f".{name}", part, getattr(value, name)

    def _attributes(self, node: ast.MatchClass) -> list[str | None]:
        """Return the attribute each pattern of *node* is about, in order.

        None is the value itself: ``int(5)``, like the other builtin
        classes without ``__match_args__``.
        """
        names = getattr(self._lookup(node.cls), "__match_args__", (None,))
        return [*names[: len(node.patterns)], *node.kwd_attrs]

    def _lookup(self, node: ast.expr) -> Any:
        """Return the value of a class name or of a key, without running it."""
        if isinstance(node, ast.Name):
            return self._scope[node.id]
        if isinstance(node, ast.Attribute):
            return getattr(self._lookup(node.value), node.attr)
        return ast.literal_eval(node)

    def _wrong_shape(self, node: ast.pattern, value: Any) -> str:
        """Say why *value* does not even have the shape of *node*."""
        kind = type(value).__name__
        if isinstance(node, ast.MatchSequence):
            if not _is_sequence(value):
                return f"expected a list, got {kind}"
            stars = sum(isinstance(part, ast.MatchStar) for part in node.patterns)
            count = len(node.patterns) - stars
            return (
                f"expected {'at least ' if stars else ''}{count}"
                f" item{'' if count == 1 else 's'}, got {len(value)}"
            )
        if isinstance(node, ast.MatchMapping):
            if not _is_mapping(value):
                return f"expected a dict, got {kind}"
            keys = [self._lookup(key) for key in node.keys]
            return f"no key {next(key for key in keys if key not in value)!r}"
        assert isinstance(node, ast.MatchClass)
        if not isinstance(value, self._lookup(node.cls)):
            return f"expected {ast.unparse(node.cls)}, got {kind}"
        missing = (
            name
            for name in self._attributes(node)
            if name is not None and not hasattr(value, name)
        )
        return f"{kind} has no attribute {next(missing)!r}"


def _compile_pattern(text: str, scope: dict[str, Any]) -> _Pattern:
    """Return the pattern *text*, ready to be matched against values.

    *scope* holds the globals of the function: the names a pattern can use.
    """
    return _Pattern(text, scope)


class _PatternMatcher:
    """What :func:`pattern_matcher` returns."""

    def __init__(self, namespace: Mapping[str, Any]) -> None:
        self._compiled: dict[str, _Pattern] = {}
        # The names of the caller and nothing else: no builtins. One copy
        # for every pattern: copying a large namespace per comment would
        # cost more than compiling it.
        self._scope: dict[str, Any] = {**namespace, "__builtins__": {}}

    def _pattern(self, text: str) -> _Pattern:
        if (pattern := self._compiled.get(text)) is None:
            pattern = self._compiled[text] = _compile_pattern(text, self._scope)
        return pattern

    def __call__(self, expected: str, actual: Any) -> bool:
        """Whether *actual* matches the pattern *expected*."""
        pattern = self._pattern(expected)
        try:
            return pattern(actual)
        except (NameError, AttributeError, TypeError) as error:
            # An unknown name, or a class that does not take these arguments.
            raise AssertionError(f"not a usable pattern: {error}") from None

    def update(
        self, expected: str, actual: Any, serializer: Callable[[Any], str]
    ) -> str | None:
        """Return *expected* with only the parts that differ written anew.

        None when it cannot be done: *expected* is not a usable pattern,
        or what *serializer* writes does not match.
        """
        text = expected
        # Each turn settles one part, so there are fewer turns than letters.
        for _ in expected:
            try:
                updated = self._pattern(text).updated(actual, serializer)
            except (AssertionError, NameError, AttributeError, TypeError):
                return None
            if updated is None:
                return text
            text = updated
        return None


def pattern_matcher(namespace: Mapping[str, Any]) -> _PatternMatcher:
    """Return a matcher reading the expected text as a ``case`` pattern.

    For :meth:`GoldenMaster.check_inline`: the comment holds what would
    follow ``case`` in a ``match`` statement, and says as much or as
    little as needed about the actual value::

        cat = Cat("Felix")  # animal: Cat(name="Felix")
        kittens = cat.kittens()  # animal: [Cat(), Cat(), *_]

    ::

        golden_master.check_inline(
            path,
            {"animal": animal},
            serializer=repr,
            matcher=pattern_matcher({"Cat": Cat}),
        )

    A pattern that matches is left alone by remaster. In one that does
    not, only the parts that differ are rewritten with the serializer,
    which should write a pattern too: ``Cat(name='Tom', age=_)`` becomes
    ``Cat(name='Felix', age=_)``. A part is rewritten whole when its class,
    its keys or its number of items differ.

    Args:
        namespace: The names the patterns can use, usually classes
            (``{"Cat": Cat}``) and modules for values with a dot
            (``{"Color": Color}`` for ``Color.RED``).

    A pattern cannot bind names (``case cat:`` would match anything) and
    cannot have a guard. A text that is not a valid pattern, or uses an
    unknown name, does not match: the failure says why.

    On a mismatch, the matcher raises ``AssertionError`` naming the first
    part that differs, ``fruits[1].color: expected 'green', got 'yellow'``.
    It returns False when that would be the whole value.

    A list is matched in order, unless the value comes from
    :func:`any_order`.

    The text of a comment is never run as code. It is parsed, and refused
    unless it is one pattern made of literals, names and the pattern
    forms, without any call, f-string or name starting with ``__``. Its
    names are looked up in *namespace* only: the builtins are not there
    (``int()`` needs ``{"int": int}``). Matching reads attributes of the
    value and of the *namespace* objects, and compares them: nothing more.

    """
    return _PatternMatcher(namespace)


def pattern_namespace(
    *modules: types.ModuleType, builtins: bool = True, **names: Any
) -> dict[str, Any]:
    """Return the names patterns can use, for :func:`pattern_matcher`.

    Args:
        *modules: Every public class defined in the package of one of these
            modules, and found in it, gets its own name. A later module
            wins when two classes share a name.
        builtins: Add the builtin classes (``int``, ``ValueError``...),
            with ``NoneType``, ``EllipsisType`` and ``NotImplementedType``.
        **names: More names, as they are: a class under another name, or
            a module or an enum for values with a dot (``Color.RED``).

    """
    namespace: dict[str, Any] = {}
    if builtins:
        namespace |= {
            name: item
            for name, item in vars(builtins_module).items()
            if isinstance(item, type) and not name.startswith("_")
        }
        # Their own ``__name__`` is not always the one ``types`` gives them.
        namespace["NoneType"] = types.NoneType
        namespace["EllipsisType"] = types.EllipsisType
        namespace["NotImplementedType"] = types.NotImplementedType
    for module in modules:
        package = module.__name__.split(".", maxsplit=1)[0]
        namespace |= {
            name: item
            for name, item in vars(module).items()
            if isinstance(item, type)
            and not name.startswith("_")
            and item.__module__.split(".", maxsplit=1)[0] == package
        }
    return namespace | names


_LITERALS = (str, bytes, int, float, complex)
Custom = Callable[[Any, Callable[[Any], str]], "str | None"]


class _PatternWriter:
    """Write the pattern describing a value, with the names of a namespace."""

    def __init__(self, namespace: Mapping[str, Any], custom: Custom | None) -> None:
        self._custom = custom
        # The first name of a class is the one written.
        self._names: dict[type, str] = {}
        for name, item in namespace.items():
            if isinstance(item, type) and not name.startswith("__"):
                self._names.setdefault(item, name)

    def class_name(self, value: object) -> str:
        """Return the name of the closest class of *value* a pattern can use."""
        for cls in type(value).__mro__:
            if (name := self._names.get(cls)) is not None:
                return name
        msg = (
            f"no pattern for {value!r}: neither {type(value).__name__}"
            " nor one of its base classes is in the namespace"
        )
        raise ValueError(msg)

    def _literal(self, value: object) -> str | None:
        """Return the literal or value pattern of *value*, if it has one."""
        if isinstance(value, enum.Enum):
            named = value.name is not None and type(value) in self._names
            return f"{self._names[type(value)]}.{value.name}" if named else None
        if value is None or isinstance(value, bool):
            return repr(value)
        if type(value) not in _LITERALS:
            return None  # a subclass may not print as a literal
        if isinstance(value, (float, complex)) and not math.isfinite(abs(value)):
            return None  # ``nan`` and ``inf`` alone would be names
        return repr(value)

    def _mapping(self, value: Mapping[Any, Any]) -> str | None:
        keys = [self._literal(key) for key in value]
        if None in keys:
            return None
        items = zip(keys, value.values(), strict=True)
        return "{" + ", ".join(f"{key}: {self(item)}" for key, item in items) + "}"

    def _plain(self, value: Any) -> str | None:
        """Return the pattern of a literal, a sequence or a mapping."""
        if isinstance(value, (list, tuple)):
            items = [self(item) for item in value]
            if isinstance(value, _AnyOrder):
                items.sort()
            return "[" + ", ".join(items) + "]"
        if isinstance(value, dict):
            return self._mapping(value)
        return self._literal(value)

    def __call__(self, value: Any) -> str:
        """Return the pattern describing *value*."""
        if self._custom is not None and (own := self._custom(value, self)) is not None:
            return own
        if (pattern := self._plain(value)) is not None:
            return pattern
        keywords = ""
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            keywords = ", ".join(
                f"{field.name}={self(getattr(value, field.name))}"
                for field in dataclasses.fields(value)
                if field.repr
            )
        return f"{self.class_name(value)}({keywords})"


def pattern_serializer(
    namespace: Mapping[str, Any], custom: Custom | None = None
) -> Callable[[Any], str]:
    """Return a serializer writing a value as a ``case`` pattern.

    What remaster writes in a comment read by :func:`pattern_matcher`,
    given the same *namespace*::

        Fruit(name='apple', size=5)
        [Color.RED, 3, None]
        {'apple': Fruit(name='apple', size=5)}
        ValueError()

    - ``None``, booleans, numbers, text and bytes are written as they are,
      a member of an enum of the namespace with its name;
    - a list or a tuple with every item (sorted by their text when it comes
      from :func:`any_order`), a dict with every key and value
      (a mapping pattern still matches when the value has more keys);
    - an instance of a dataclass with its fields;
    - anything else as its class, or the closest base class the namespace
      has, without anything about its content: ``ValueError()``, ``set()``.

    ``repr`` is not a safe choice: ``nan`` or ``Ellipsis`` would be a bare
    name, which :func:`pattern_matcher` refuses.

    Args:
        namespace: The names the patterns can use. See
            :func:`pattern_namespace`.
        custom: ``custom(value, serialize) -> str | None``, asked first
            for every value: the pattern of a value of your own types, or
            None to leave it to the rules above. ``serialize`` writes the
            pattern of a part of the value.

    Raises:
        ValueError: A value has no class in the namespace to be written
            with (when called).

    """
    return _PatternWriter(namespace, custom)
