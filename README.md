[![PyPI version](https://badge.fury.io/py/pytest-remaster.svg)](https://badge.fury.io/py/pytest-remaster)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/pytest-remaster)](https://pypi.org/project/pytest-remaster/)
[![PyPI - License](https://img.shields.io/pypi/l/pytest-remaster)](https://pypi.org/project/pytest-remaster/)

# pytest-remaster

Pytest plugin for golden master (characterization) testing with automatic expected file
regeneration.

## Installation

```bash
pip install pytest-remaster
```

## Configuration

```toml
[tool.pytest.ini_options]
remaster-by-default = false  # default: true
```

Remaster mode resolves per test: explicit `--remaster`/`--no-remaster` on the command
line, then the `@pytest.mark.remaster` marker, then `remaster-by-default`. The marker
overrides the project default for one test or class — `@pytest.mark.remaster(False)`
pins a fragile golden strict even when the project remasters by default — while the CLI
wins over the marker, so a deliberate run can always move (or freeze) every baseline.
For a whole directory, override the `remaster` fixture in its `conftest.py`; for both
modes inside one test body, construct `GoldenMaster(remaster=..., request=request)`
directly.

## Example 1: directory per test case

`discover_test_cases(base_dir)` finds leaf directories and returns `CaseData` with
`.input` pointing to each directory. Each test case has input files and numbered
expected outputs:

```
tests/cases/
  greet/hello/
    command             # input
    expected_0.txt      # first expected output
  help/unknown/
    command
    expected_0.txt
    expected_1.txt      # multiple outputs supported
```

```python
import pytest
from pathlib import Path
from pytest_remaster import CaseData, GoldenMaster, discover_test_cases

CASES_DIR = Path(__file__).parent / "cases"


@pytest.mark.parametrize("case", discover_test_cases(CASES_DIR))
def test_command(case: CaseData, golden_master: GoldenMaster) -> None:
    cmd = (case.input / "command").read_text().strip()
    golden_master.check_all(lambda: my_app(cmd), case.input, suffix=".txt")
```

## Example 2: one file per test case

`discover_test_files(base_dir, pattern)` finds files matching a glob and returns
`CaseData` with `.input` pointing to each file. Expected output is derived from the
filename:

```
tests/functional/
  arguments.py          # input (source to lint)
  arguments.txt         # expected output
  anomalous.py
  anomalous.txt
```

```python
import pytest
from pathlib import Path
from pytest_remaster import CaseData, GoldenMaster, discover_test_files

from my_linter import lint

FUNC_DIR = Path(__file__).parent / "functional"


@pytest.mark.parametrize("case", discover_test_files(FUNC_DIR, "*.py"))
def test_lint(case: CaseData, golden_master: GoldenMaster) -> None:
    golden_master.check(lambda: lint(case.input), case.expected(suffix=".txt"))
```

## Example 3: capture stdout and stderr

Run a CLI in-process and golden-master each output stream with `check_each`:

```
tests/cases/
  greet/
    command             # input: "greet Alice"
    expected.stdout     # expected stdout
  divide-by-zero/
    command
    expected.stderr     # only present when stderr is non-empty
```

```python
import pytest
from pathlib import Path

from my_app import main

from pytest_remaster import CaseData, GoldenMaster, discover_test_cases

CASES_DIR = Path(__file__).parent / "cases"


@pytest.mark.parametrize("case", discover_test_cases(CASES_DIR))
def test_cli(
    case: CaseData, golden_master: GoldenMaster, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(case: CaseData) -> pytest.CaptureResult[str]:
        cmd = (case.input / "command").read_text().strip()
        main(cmd)
        return capsys.readouterr()

    golden_master.check_each(
        case,
        runner=run,
        extractors={".stdout": lambda r: r.out, ".stderr": lambda r: r.err},
    )
```

## Example 4: expectations inside the input file

When each line of an input has its own small answer, a separate expected file makes you
jump between two files. `check_inline` keeps the answer in a comment at the end of the
line it is about:

```
tests/sums.txt
```

```
2 + 3  # total: 5
4 + 4  # total: 8
```

```python
from pathlib import Path

from pytest_remaster import GoldenMaster, InlineLine

SUMS = Path(__file__).parent / "sums.txt"


def total(line: InlineLine) -> int:
    # line.code is the text before the comment: "2 + 3"
    return sum(int(number) for number in line.code.split("+"))


def test_sums(golden_master: GoldenMaster) -> None:
    golden_master.check_inline(SUMS, {"total": total})
```

Each key of the mapping is a comment to look for (`# total:`), and its function returns
the actual value for one line. A wrong comment fails the test, and `--remaster` rewrites
it in place. To add a new line, write the comment without a value (`6 + 1  # total:`)
and run the tests: the answer is filled in for you to review.

A line can carry several keys, and `runner=` computes something once per line for all of
them:

```
apple  # size: 5  # shout: APPLE
```

```python
golden_master.check_inline(
    WORDS,
    {"size": len, "shout": str.upper},
    runner=lambda line: line.code,  # every function receives what the runner returns
)
```

A key can take an argument between parentheses. The function receives it, as text, in a
second parameter:

```
banana  # count(a): 3  # count(n): 2
```

```python
def count(line: InlineLine, letter: str) -> int:
    return line.code.count(letter)


golden_master.check_inline(FRUITS, {"count": count})
```

When the keys cannot be listed in advance — a path into a result, like `leaves[0].color`
— give one function and say what a key looks like with `key_pattern=` (a regular
expression). The function receives the key:

```
apple  # color: red  # leaves[0].color: green
```

```python
golden_master.check_inline(TREE, follow, key_pattern=r"[a-z]+[a-z0-9.\[\]]*")
```

With a pattern, a comment only counts after some code on the same line, so an ordinary
`# note: ...` on its own line is left alone.

`InlineLine` has the `path`, the `lineno` (starting at 1), the `code` before the
comments and the `expected` values by key. Other options: `serializer=` (default `str`;
the result must fit on one line) and `comment=` for files that do not use `#` (e.g.
`comment="//"`). A file without any expectation raises `MalformedTestCase`, so a test
never passes by checking nothing.

A comment does not have to say everything. With `matcher=`, a function decides whether
the comment still describes the actual value, and a comment that does is left alone,
even by `--remaster`. `pattern_matcher` reads the comment like what follows `case` in a
`match` statement:

```
apple  # fruit: Fruit(name='apple', size=5)
kiwi  # fruit: Fruit(size=4)
banana  # fruit: Fruit()
```

```python
from pytest_remaster import pattern_matcher, pattern_namespace, pattern_serializer


@dataclass
class Fruit:
    name: str
    size: int


def fruit(line: InlineLine) -> Fruit:
    return Fruit(line.code, len(line.code))


NAMES = pattern_namespace(Fruit=Fruit)  # the names a pattern can use

golden_master.check_inline(
    FRUITS,
    {"fruit": fruit},
    serializer=pattern_serializer(NAMES),  # what --remaster writes
    matcher=pattern_matcher(NAMES),
)
```

A pattern that stops matching fails the test, and `--remaster` rewrites only the parts
that differ: `Fruit(name=_, size=4)` becomes `Fruit(name=_, size=5)`. A part with
another class, other keys or another number of items is replaced whole with what the
serializer writes. A pattern cannot have a bare name (`case fruit:` would match
anything) nor a guard; use `_` for "anything".

The failure starts with the first part that differs, then shows both texts:

```
fruits.txt:1: fruit: size: expected 4, got 5
  expected: Fruit(size=4)
  got:      Fruit(size=5)
```

A list is matched in order. When the order means nothing, as for a set, return
`any_order(...)`:

```python
from pytest_remaster import any_order


def basket(line: InlineLine) -> list[str]:
    return any_order({"apple", "banana"})
```

The comment stays a plain list, and `['apple', 'banana']` matches whichever fruit comes
first. `--remaster` writes the list sorted.

- `pattern_namespace(*modules, **names)` gathers the builtin classes (`int`,
  `ValueError`), the classes of the modules you give, and your own names.
- `pattern_serializer(names, custom=)` writes numbers, text, lists, dicts, enum members
  and dataclasses in full, and anything else as its class (`ValueError()`). `custom`
  writes your own types: `custom(value, serialize)` returns a pattern, or `None` to
  leave the value to the default rules. Prefer it to `repr`, which writes `nan` or
  `<Color.RED: 1>`: not patterns.

The comment is never run as code: it is parsed and refused unless it is one pattern,
without any call or f-string, and it only sees the names you gave. A comment that
matches costs one match and no serialization. Your own matcher is any
`matcher(expected_text, actual_value) -> bool`; it can raise `AssertionError` to explain
a refusal (`pattern_matcher` does), and must accept what the serializer writes.

An expectation can depend on the Python version, with a condition before the key (`>`,
`<`, `>=` or `<=`):

```
2 + 3  # <3.14: total: 5  # >=3.14: total: 6
```

Only the expectations whose condition holds for the running interpreter are checked, and
`--remaster` only rewrites those: it never touches a value it could not verify. Pass
`version=` to compare against something else than `sys.version_info`. A condition is as
precise as it is written: `3.14` is about every 3.14.x, so `<=3.14` holds on 3.14.2.

A comment can be about another line than its own, with the line before the key: `+1` is
the next line, `-1` the line above, a bare number is that line of the file. A long list
of expectations then fits above its line:

```
# +2: leaves[0].color: green
# +1: leaves[1].color: brown
apple  # color: red
```

`--remaster` leaves every comment where it is, however long the line gets. With
`max_width=88`, a comment it rewrites goes at the end of its line of code when the line
stays within 88 characters, else on a `# +1:` line above. The comments that still match
do not move, and the line numbers written before a key (`# +1:`) are kept right. A value
can be a line number itself (`# fruit: Fruit(line=3)`), so when lines moved the file is
checked a second time and these numbers are corrected. For that the runner must read the
file again: parse `line.path` inside it, not before `check_inline`. When the second
check cannot be trusted, nothing more is written and the report asks to run `--remaster`
once more.

`tests/demo_astroid/` uses this for functional tests of a type inference engine: the
runner finds the syntax node on the line, and the comments say what must be inferred for
it (`Cat().speak()  # inferred: Const('meow')`).

All examples auto-update expected files on mismatch. Review the diff in git, rerun. Pass
`--no-remaster` for strict comparison.

## Choosing how files are compared with `Comparison`

With nothing else said, the text of the actual value must be equal to the text of the
expected file. A `Comparison` says otherwise. Its `normalizers` are functions that clean
both texts before they are compared, applied in order:

```python
from pytest_remaster import Comparison, whitespace_normalizer


def test_fruit_salad(golden_master, tmp_path):
    golden_master.check(
        "apple  \nbanana\n",
        tmp_path / "salad.txt",
        comparison=Comparison(normalizers=[whitespace_normalizer, str.lower]),
    )
```

`whitespace_normalizer` ignores spaces at the end of a line and the kind of line ending;
`json_normalizer` ignores how a JSON file is laid out. Any function taking a text and
returning a text works.

Most projects want the same comparison everywhere. Say it once for all the tests of a
directory by overriding the `golden_master` fixture in a `conftest.py`:

```python
import pytest

from pytest_remaster import Comparison, whitespace_normalizer


@pytest.fixture
def golden_master(golden_master):
    golden_master.comparison = Comparison(normalizers=[whitespace_normalizer])
    return golden_master
```

Every `check()`, `check_all()`, `check_each()` and `golden_case_test()` below that file
now ignores whitespace. A `comparison=` on one call replaces the one of the fixture for
that call, so `comparison=Comparison()` is how one file goes back to strict equality.

### Numeric tolerance

When outputs contain floats, exact string comparison churns the golden files on every
solver/float noise. Replace string equality with a comparison on deserialized values,
described by a `Comparison`:

- `serializer` still controls what is written to the golden file (e.g. fixed `%.6g`
  precision, human-reviewable);
- `deserializer` parses the golden file text back into a value;
- `matcher(actual_value, expected_value)` decides equality — e.g. `np.isclose` with a
  per-quantity tolerance. Within tolerance, the golden file is never rewritten, even in
  remaster mode. Beyond tolerance, `--remaster` re-blesses the golden as usual.

A matcher may raise `AssertionError` instead of returning `False`; its message replaces
the string diff in the failure output (e.g. to report exactly which column/row moved and
by how much).

The built-in `tolerance_matcher` covers the common case — per-key absolute tolerances
with `fnmatch` patterns, recursing through mappings and sequences (e.g. column →
series), reporting every value beyond tolerance:

```python
from pytest_remaster import Comparison, GoldenMaster, tolerance_matcher

TOLERANCES = {"hz": 1e-3, "*_kw": 0.5, "*_kvar": 1.0, "soc_pct": 0.1}
JSON_COMPARISON = Comparison(
    deserializer=json.loads, matcher=tolerance_matcher(TOLERANCES), roundtrip=True
)


def test_metrics(golden_master: GoldenMaster) -> None:
    metrics = run_simulation()
    golden_master.check(
        metrics,
        Path(__file__).parent / "goldens" / "nominal.metrics.json",
        serializer=json_serializer(),  # indent=2, sort_keys=True
        comparison=JSON_COMPARISON,
    )
```

A `Comparison` never changes once built, so name it once and reuse it: in every test of
the file, in an `Output`, or from another test file with an import. The examples below
reuse `JSON_COMPARISON`.

Keys resolve exact-match first, then `fnmatch` patterns in declaration order, then
`default` (0.0 — exact). A table value is an absolute tolerance, or a
`Tolerance(atol=..., rtol=...)` when a wide-range quantity needs a relative tolerance
alongside purely absolute keys (e.g.
`{"soc_pct": 0.1, "*_kw": Tolerance(atol=0.5, rtol=1e-3)}`). `Tolerance` is a
`NamedTuple`, so a bare `(atol, rtol)` pair is accepted too; `rel=` sets the relative
tolerance for bare-float entries (a `Tolerance`/pair opts out of it — its `rtol` is
exactly what it says). Non-numeric values compare with equality. Failures read
`key[row]: golden=… actual=… |Δ|=… tol=…`, capped per sequence by `report_limit=5` and
overall by `total_limit=` (unlimited by default). NaN compares equal to NaN by default
(a reproduced gap in a time series is a match) and never equal to a number; pass
`nan_equal=False` for raw `math.isclose` behavior.

Two mechanisms keep storage precision out of the tolerance table (no `rtol` fudge factor
needed to absorb the write→parse rounding of the golden file):

- If the serialized actual equals the golden file text, the values match without
  consulting the matcher — an unchanged run can never trip a tight tolerance.
- `roundtrip=True` passes `deserializer(serializer(actual))` to the matcher instead of
  the raw value, so both sides carry the storage precision and a reported failure can be
  reproduced from the committed golden plus the printed actual alone.

`matcher` is mutually exclusive with `normalizers` (they are alternative comparison
strategies), `deserializer` requires `matcher`, and `roundtrip` requires both: a
`Comparison` that breaks one of these rules raises `ValueError` where it is written.

### DataFrame goldens with the `pandas` extra

`pip install pytest-remaster[pandas]` adds the serializer/deserializer pair every
numeric consumer otherwise rewrites — CSV at fixed precision out, column → series
mapping back in (the shape `tolerance_matcher` recurses natively):

```python
from pytest_remaster import Comparison, dataframe_deserializer, dataframe_serializer

CSV_COMPARISON = Comparison(
    deserializer=dataframe_deserializer(),  # read_csv → to_dict("list")
    matcher=tolerance_matcher(TOLERANCES),
    roundtrip=True,
)

golden_master.check(
    df,  # pandas DataFrame
    golden_dir / "nominal.csv",
    serializer=dataframe_serializer(),  # to_csv, float_format="%.6g"
    comparison=CSV_COMPARISON,
)
```

`dataframe_serializer(float_format=...)` and `dataframe_deserializer(index_col=...)`
parametrize precision and index handling. The core package stays stdlib-pure: the
helpers import pandas only when first used.

For the common simulation shape — a runner returning `{case_name: (df, metrics)}` —
`scenario_outputs` bundles both files' specs, so a whole golden test is:

```python
from pytest_remaster import golden_case_test, scenario_outputs, tolerance_matcher

test_scenarios = golden_case_test(
    Path(__file__).parent / "scenarios",
    run_simulation,  # () -> {name: (df, metrics)}
    extractors=scenario_outputs(tolerance_matcher({"hz": 1e-3, "*_kw": 0.5})),
)
```

Goldens land inside each case directory as `<case>.csv` and `<case>.metrics.json`
(suffixes configurable via `df_suffix=` / `metrics_suffix=`), both compared `roundtrip`
through the given matcher.

**Index footgun:** with the default `index_col=0` the index is _excluded_ from
comparison — a time axis that shifts while values stay identical passes silently. To
compare it, name the index (`df.index.name = "t_s"`) and pass
`dataframe_deserializer(index_col=None)`: the index then round-trips as a regular `t_s`
column and gets its own tolerance key. An unnamed index under `index_col=None` appears
as an `Unnamed: 0` column with the default tolerance — name it instead.

### Heterogeneous outputs with `Output`

When one run produces outputs needing different serialization — a CSV time series next
to JSON metrics — give `check_each` a per-suffix `Output` spec instead of a bare
extractor:

```python
from pytest_remaster import Output, json_serializer

golden_master.check_each(
    case,
    runner=run_scenario,
    extractors={
        ".csv": Output(
            lambda r: r.df,
            serializer=dataframe_serializer(),
            comparison=CSV_COMPARISON,
            name=lambda case: f"{case.input.name}.csv",  # default: expected.csv
        ),
        ".metrics.json": Output(
            lambda r: r.metrics,
            serializer=json_serializer(),
            comparison=JSON_COMPARISON,
        ),
        ".stdout": lambda r: r.out,  # bare callables still work
    },
)
```

`serializer`, `comparison` and `name` each fall back to the shared keyword argument when
left out. A `Comparison` is one decision: an `Output` with its own never mixes it with
the shared one.

### Ready-made scenario tests with `golden_case_test`

For the full convention — one directory per scenario, one expensive computation shared
by all of them — `golden_case_test` builds the parametrized test:

```python
from pytest_remaster import golden_case_test

test_scenarios = golden_case_test(
    Path(__file__).parent / "scenarios",
    run_validation_notebook,  # () -> {scenario_name: result}, runs once per process
    extractors={
        ".csv": Output(
            lambda r: r.df,
            serializer=dataframe_serializer(),
            comparison=CSV_COMPARISON,
            name=lambda case: f"{case.input.name}.csv",
        ),
        ".metrics.json": Output(
            lambda r: r.metrics,
            serializer=json_serializer(),
            comparison=JSON_COMPARISON,
        ),
    },
)
```

Each leaf directory under `scenarios/` is one pytest node — a drifting scenario never
hides failures in the others, and adding a scenario is adding a directory. The runner
executes at most once per process; a directory the runner did not produce a result for
fails naming what it did produce. Within a scenario, all files are checked before one
aggregated failure.

## Collecting failures across multiple checks

Without `--remaster`, the first mismatching `check()` fails the test immediately and
hides the remaining comparisons. When one expensive run produces many files to check,
wrap the checks in `collecting()` to run them all and get a single failure listing every
mismatch:

```python
def test_scenarios(golden_master: GoldenMaster) -> None:
    results = run_expensive_simulation()
    with golden_master.collecting():
        for name, (df, metrics) in results.items():
            golden_master.check(df, GOLDEN_DIR / f"{name}.csv", ...)
            golden_master.check(metrics, GOLDEN_DIR / f"{name}.metrics.json", ...)
```

Remaster mode is unaffected: it already aggregates, updating every file and reporting
them all at fixture teardown.

## Values that change between machines with `placeholders`

Some outputs contain a value that is different on every machine or every run: a
temporary directory, a home directory. Written as it is, the expected file would only
pass where it was made. Give the value a name, and it is stored as `{{ name }}`:

```python
def test_basket(golden_master: GoldenMaster, tmp_path: Path) -> None:
    golden_master.check(
        f"apples are in {tmp_path}/basket",
        Path(__file__).parent / "expected.txt",
        placeholders={"tmp": str(tmp_path)},
    )
```

```
apples are in {{ tmp }}/basket
```

When reading the file, `{{ tmp }}` stands for the current value, so the same file passes
everywhere. With several placeholders, the longest value is replaced first, so a
directory inside another one keeps its own name. `placeholders=` is accepted by
`check()`, `check_all()`, `check_each()` and `check_inline()`; a `matcher` receives the
expected value with the current values put back.

## Known bugs: expected files that keep the right answer

Sometimes an expected file holds the right answer and the code is still wrong, for
example while a bug is open. Mark the test `xfail`: a test expected to fail never writes
its expected files, even under `--remaster`, so the right answer is never replaced by
the wrong one.

```python
@pytest.mark.xfail(reason="the monkey eats the banana", strict=True)
def test_monkey(golden_master: GoldenMaster) -> None:
    golden_master.check(what_the_monkey_leaves(), Path(__file__).parent / "banana.txt")
```

With `strict=True`, the test starts failing the day the bug is fixed: remove the marker
then. An `xfail` added while the test runs (`request.applymarker`) counts too.

With discovered cases, let each case say it is a known bug. `marks=` receives the path
of every case and returns its pytest marks, so the test itself stays a plain loop:

```python
def known_bug(path: Path) -> pytest.MarkDecorator | tuple[()]:
    reason = path / "known_bug.txt"
    if not reason.exists():
        return ()
    return pytest.mark.xfail(reason=reason.read_text(), strict=True)


@pytest.mark.parametrize("case", discover_test_cases(CASES_DIR, marks=known_bug))
def test_fruit(case: CaseData, golden_master: GoldenMaster) -> None:
    golden_master.check(eat(case.input), case.expected(suffix=".txt"))
```

`marks=` is accepted by `discover_test_cases()`, `discover_test_files()` and
`golden_case_test()`.

To keep a single file as it is without marking the whole test, pass `remaster=False`:
that call never writes, and the other checks of the test still follow `--remaster`.
`remaster=` is accepted by `check()`, `check_all()`, `check_each()` and
`check_inline()`.

## Version-specific expected files with `dimensions`

When expected output varies by Python version, platform, or implementation, use
`dimensions` to let pytest-remaster resolve the right file automatically.

### How it works

Given a base file and a set of dimensions, `check()` generates a priority-ordered chain
of override paths and uses the most specific existing file for comparison. Remastering
rewrites that same file, so every environment reading it stays in sync. Redundant
overrides (identical to a less specific file) are deleted automatically.

```
tests/functional/
  arguments.py                # source to lint
  arguments.txt               # generic expected output
  arguments.312.txt           # Python 3.12 override
  arguments.312.linux.txt     # Python 3.12 on Linux
```

The resolution chain for `dimensions={"version": "312", "platform": "linux"}`:

1. `arguments.312.linux.txt` (most specific)
2. `arguments.312.txt` (version only)
3. `arguments.linux.txt` (platform only)
4. `arguments.txt` (generic base)

The first existing file is used for comparison. If none match, the base is used.

### Example: linter with version-dependent output

```python
import sys

import pytest
from pathlib import Path

from my_linter import lint

from pytest_remaster import CaseData, GoldenMaster, discover_test_files

FUNC_DIR = Path(__file__).parent / "functional"


@pytest.mark.parametrize("case", discover_test_files(FUNC_DIR, "*.py"))
def test_lint(case: CaseData, golden_master: GoldenMaster) -> None:
    actual = lint(case.input)
    golden_master.check(
        actual,
        case.expected(suffix=".txt"),
        dimensions={
            "version": f"{sys.version_info[0]}{sys.version_info[1]}",
            "platform": sys.platform,
        },
    )
```

On mismatch, `--remaster` rewrites the file that was compared: `arguments.txt` when no
override exists yet, or the existing override (e.g. `arguments.312.txt`). If the
rewritten override is identical to a less specific file, it is removed as redundant.

When the output of one test truly differs in one environment, split it into a new
override by naming the dimensions it differs on with the `remaster` marker:

```python
@pytest.mark.remaster(split=["platform"])  # arguments.linux.txt
def test_lint_on_linux(golden_master): ...
```

`split=["version", "platform"]` writes `arguments.312.linux.txt`, and `split="all"`
writes the most specific override. The new override keeps the dimensions of the file it
was compared with: splitting `arguments.312.txt` on `platform` writes
`arguments.312.linux.txt`, which wins over `arguments.312.txt` on the next run. A split
name missing from the check's dimensions raises `ValueError`, so a typo never passes
silently.

`remaster(split=...)` only picks the file; it does not turn remastering on. Combine it
as `@pytest.mark.remaster(True, split=["platform"])` to do both.

Splitting only matters once: when the override exists, a plain `--remaster` keeps
rewriting it. The marker may stay, but then every environment gets its own override on
its next change, and the base file is no longer read by any of them.

### Input file resolution with `resolve_with_override`

`resolve_with_override(base, override)` returns `override` if it exists on disk,
otherwise `base`. Useful for resolving input files (e.g. config files) that follow the
same override pattern but are never remastered:

```python
from pytest_remaster import resolve_with_override

rc_file = resolve_with_override("test.rc", override="test.312.rc")
```

### Patching with `PatchRegistry`

Load fixture files and set up mock patches:

```python
import pytest
from pathlib import Path

from my_app import run_command

from pytest_remaster import PatchRegistry, discover_test_cases

CASES_DIR = Path(__file__).parent / "cases"

patcher = PatchRegistry()
patcher.add_file_patch("command", loader=str.strip)
patcher.add_file_patch(
    "salt.json", target="pepper.Pepper", attr="return_value.low.side_effect"
)
patcher.add_file_patch("user.json", default={"name": "default"})
patcher.add_patch("subprocess.run")


@pytest.mark.parametrize("case", discover_test_cases(CASES_DIR))
def test_command(case, golden_master):
    with patcher.mock(case) as ctx:
        events = run_command(ctx["command"], ctx["user.json"])
        golden_master.check_all(events, case.input)
```

`add_file_patch(filename)`: load a file from the case directory, optionally patch a
target. Options: `target`, `attr="return_value"`, `loader=json.loads`, `default=None`.

`add_patch(target)`: patch a target without loading a file. The mock object is available
in the context dict. Options: `name` (dict key, defaults to target), `**kwargs` passed
to `unittest.mock.patch`.
