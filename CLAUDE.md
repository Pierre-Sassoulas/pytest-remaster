# pytest-remaster

Pytest plugin for golden master (characterisation) testing with automatic expected file
regeneration.

## Project structure

- `src/pytest_remaster/plugin.py` — Pytest plugin: `--remaster`/`--no-remaster` options,
  `remaster`, `remaster_split` and `golden_master` fixtures
- `src/pytest_remaster/comparison.py` — `Comparison`
- `src/pytest_remaster/discovery.py` — `CaseData`, `discover_test_cases`,
  `discover_test_files`
- `src/pytest_remaster/golden_master.py` — `GoldenMaster`, `MalformedTestCase`, `Output`
- `src/pytest_remaster/serializers.py` — `json_serializer`, `mock_calls_serializer`,
  `json_normalizer`, `whitespace_normalizer`
- `src/pytest_remaster/reporting.py` — `Report`: failure messages, `collecting()` state,
  list of updated files
- `src/pytest_remaster/pinning.py` — `Pin`: whether the running check may write, and why
  not (`remaster=False`, `xfail`)
- `src/pytest_remaster/inline.py` — `InlineLine`, parsing and rewriting of
  `# key: value` expectation comments
- `src/pytest_remaster/placement.py` — `remaster_comments`: what remaster writes for
  `check_inline`, where each comment goes when `max_width=` is set, and the renumbering
  of `# +1:` pointers
- `src/pytest_remaster/matchers.py` — `tolerance_matcher`
- `src/pytest_remaster/patterns.py` — `pattern_matcher`, `pattern_serializer`,
  `pattern_namespace`, `any_order`
- `src/pytest_remaster/pandas_io.py` — `dataframe_serializer`, `dataframe_deserializer`
  (requires the `pandas` extra; lazily exported via `__getattr__` in `__init__.py` so
  the core package stays stdlib-pure)
- `src/pytest_remaster/factory.py` — `golden_case_test`
- `src/pytest_remaster/patching.py` — `PatchRegistry`
- `tests/test_plugin.py` — Tests for plugin options and fixtures (via pytester)
- `tests/test_golden_master.py` — Tests for GoldenMaster (via pytester)
- `tests/test_dimensions.py` — Tests for override_path/dimensions resolution and
  remaster targets (via pytester)
- `tests/test_discovery.py` — Tests for discovery (via pytester)
- `tests/test_patching.py` — Tests for PatchRegistry (via pytester)
- `tests/test_comparison.py` — Tests for Comparison and the fixture default (direct
  calls and pytester)
- `tests/test_matcher.py` — Tests for matcher/deserializer hooks (via pytester)
- `tests/test_collecting.py` — Tests for collecting() failure aggregation (via pytester)
- `tests/test_factory.py` — Tests for golden_case_test (via pytester)
- `tests/test_output_spec.py` — Tests for the Output spec in check_each (via pytester)
- `tests/test_inline.py` — Tests for check_inline (via pytester)
- `tests/test_inline_matcher.py` — Tests for check_inline(matcher=) and pattern_matcher
- `tests/test_placement.py` — Tests for check_inline(max_width=) (via pytester)
- `tests/test_placeholders.py` — Tests for placeholders= (via pytester)
- `tests/test_pinned.py` — Tests for remaster=False on one check call (via pytester)
- `tests/test_pandas_io.py` — Tests for pandas helpers (importorskip pandas)
- `tests/test_tolerance_matcher.py` — Tests for tolerance_matcher (direct calls; it is a
  pure function, pytester only for the fixture integration test)
- `tests/demo/` — Demo chatbot app exercising the framework end-to-end
- `tests/demo_subprocess/` — Demo CLI app with capsys/caplog capture
- `tests/demo_astroid/` — Demo astroid functional tests: inferred type/value written in
  comments of the analysed `.py` files (`check_inline`)

## Public API

- `GoldenMaster` — fixture, `check()` for single file, `check_all()` for directory,
  `check_each()` for named outputs (runner + extractors)
  - `request=` — the pytest request, given by the fixture: take anything new from it
    rather than adding a constructor argument. `config=` is deprecated, removed in 1.0
  - `comparison=Comparison(...)` — on `check`, `check_all`, `check_each` and
    `golden_case_test`: how the actual value is compared with the file. Resolution:
    `Output.comparison`, then the call's `comparison=`, then `golden_master.comparison`
    (text equality unless a `conftest.py` overrides the fixture to set it)
- `Comparison(normalizers=, deserializer=, matcher=, roundtrip=)` — frozen dataclass,
  invalid combinations raise ValueError at construction; `Comparison()` is strict text
  equality
  - `normalizers` — list of functions applied in order to both texts before comparing;
    excludes `matcher`
  - `matcher` + `deserializer` — pluggable comparison on deserialized values (e.g.
    numeric tolerance); matcher may raise AssertionError for rich failure detail
  - `roundtrip` — matcher receives `deserializer(serializer(actual))` so both sides
    carry storage precision; identical serialized content matches without the matcher
- `tolerance_matcher(tolerances, rel=, default=, report_limit=, nan_equal=, total_limit=)`
  — built-in matcher: per-key tolerances (exact key, then fnmatch patterns, then
  default), table values are atol floats or `(atol, rtol)` pairs, recurses
  mappings/sequences, raises AssertionError listing values beyond tolerance; NaN == NaN
  by default
  - `collecting()` — context manager deferring strict-mode failures; reports all
    mismatches in one failure at the outermost exit (re-entrant)
  - `check_inline(path, extractors, key_pattern=, runner=, serializer=, comment=, version=)`
    — expectations stored in the input file as `# key: value` comments; each extractor
    returns the actual value for an `InlineLine` (or for the runner's result); remaster
    rewrites the comments in place, an empty `# key:` gets filled
    - `# key(argument): value` — the extractor receives the argument (text) as a second
      positional parameter
    - `key_pattern=` + one `(result, key)` function instead of a mapping — open keys
      (paths); comments then only count after code on the same line
    - `# >=3.14: key: value` — per-line version condition (`>`, `<`, `>=`, `<=` against
      `version=`, default `sys.version_info`); other versions' values are never checked
      nor rewritten
    - `# +1: key: value` — the comment is about another line (`+n`/`-n` relative, bare
      number absolute), as in pylint's functional tests
    - `max_width=` — where remaster puts a comment it rewrites: after its code when the
      line fits, else on a `# +1:` line above; off by default. Matching comments never
      move, pointers (`+n`, absolute) follow the lines, and a move that would change
      python code (inside a string, after a backslash) is not made. After a move the
      file is checked again (`_remaster_inline`) and values that are line numbers are
      corrected, only if every change is a number following its line (`only_follows`): a
      runner that parsed the file beforehand gives stale values
    - `matcher=` — `matcher(expected_text, actual_value) -> bool`: a comment that still
      describes the value is kept, even under remaster; otherwise it is rewritten with
      the serializer. May raise AssertionError to say why. Not called for an empty
      comment. Matched before serializing: a green run never calls the serializer. What
      the serializer writes must match too, else ValueError
  - `placeholders={"name": value}` — on every check method: a machine-dependent value is
    written as `{{ name }}` and read back as the current value (longest value first)
  - `remaster=False` — on every check method: that call never writes its files, even
    under `--remaster`; a mismatch fails with the fixture's diff settings
  - A test marked `xfail` (static, run-time or condition true) never writes any file,
    even under `--remaster`: the golden keeps the right answer to the known bug
- `pattern_matcher(namespace)` — matcher for `check_inline`: the comment is a `case`
  pattern of a `match` statement, evaluated with the names of `namespace`; no capture
  (bare name), no guard. The text is never compiled as written: it is parsed, every node
  is checked against a whitelist (`_PATTERN_NODES`, `_refused`), then the pattern node
  alone is moved into fixed code run without builtins. Keep it that way: a new node type
  must be argued for, and `test_pattern_matcher_never_runs_what_a_pattern_says` gets a
  case
  - a mismatch raises AssertionError naming the first part that differs
    (`fruits[1].color: expected 'green', got 'yellow'`); parts are only looked at once
    the whole pattern failed, so a green run costs one `match`
  - `matcher.update(expected, actual, serializer)` — the text with only the parts that
    differ written anew, None if impossible. `check_inline` uses it when the matcher has
    one; a function wrapping the matcher loses it and the comment is rewritten whole
- `any_order(values)` — list that `pattern_matcher` matches in any order (one item per
  pattern) and `pattern_serializer` writes sorted by text
- `pattern_serializer(namespace, custom=)` — serializer writing a value as a pattern:
  literals, sequences, mappings, enum members, dataclasses in full; anything else as its
  closest class of the namespace; `custom(value, serialize)` first, for own types
- `pattern_namespace(*modules, builtins=True, **names)` — builtin classes + public
  classes defined in the package of each module + extra names
- `Output` — per-suffix spec for `check_each()`: extract + own `serializer`,
  `comparison` and `name` override (str or callable receiving CaseData); each falls back
  to the shared kwarg when left out
- `dataframe_serializer(float_format=)` / `dataframe_deserializer(index_col=)` — CSV at
  fixed precision out, column → series mapping back in (`pandas` extra)
- `CaseData` — returned by discovery, `.input` path + `.expected(index, suffix)` helper
  - `expected(index=, suffix=)` — directory mode: `expected_{index}{suffix}`
  - `expected(suffix=)` — directory mode: `expected{suffix}`, file mode: replaces
    extension
- `PatchRegistry` — `add_file_patch()` for file→mock mappings, `add_patch()` for plain
  mocks, `patcher.mock()` context manager yields dict with loaded data + mock objects
- `golden_case_test(cases_dir, runner, extractors=, marks=, ...)` — ready-made
  parametrized test factory: leaf dirs → nodes, cached zero-arg runner keyed by case
  name, collecting() per case, clear failure for missing results
- `discover_test_cases(base_dir, is_case=, marks=)` — leaf directories → `CaseData`;
  `marks(path)` returns the case's pytest marks (e.g. xfail read from a case file)
- `discover_test_files(base_dir, pattern, marks=)` — files by glob → `CaseData`
- `json_normalizer`, `whitespace_normalizer` — opt-in normalizers for
  `Comparison(normalizers=[...])`
- `json_serializer(indent=, sort_keys=, ensure_ascii=)` — JSON serializer factory
- `mock_calls_serializer(name)` — serializer for `mock.call_args_list`

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Always lint and format through pre-commit, not by invoking tools directly:

```bash
export PATH="$(pwd)/.venv/bin:$PATH"
pre-commit run --all-files
```

## Testing notes

- All tests use `pytester` (subprocess-based) for proper pytest plugin testing
- Write an inner test with the `inner_test` fixture (`tests/helpers.py`):
  `inner_test("""...""").run("--remaster", passed=1, errors=1)` instead of
  `makepyfile` + `runpytest` + `assert_outcomes`. Keep the string as the only argument:
  pylint's `duplicate-code` otherwise sees every test as the same lines
- Coverage shows ~65% because imports and def/class lines execute at plugin load time
  before coverage starts — function bodies are fully covered
- `plugin.py` keeps `pragma: no cover` since it's loaded before coverage and fully
  tested via pytester
- Do not add `Co-Authored-By` in commit messages
