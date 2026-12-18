# CLAUDE.md — `src/dcqc/suites`

One suite class per file type. `suite_abc.py` holds the base class and the registry; `suites.py` holds the concrete suites.

## `add_tests` is additive across the MRO, not an override

`list_test_classes` (`suite_abc.py:154-169`) walks `reversed(cls.__mro__)` and unions each class's `add_tests`. So `JsonLdSuite` yields `FileExtensionTest`, `Md5ChecksumTest`, `JsonLoadTest` **and** `JsonLdLoadTest`.

The union is a `set`, so the result is sorted by class name before it is returned (`suite_abc.py:169`). That order is the one that reaches `init_test_classes`, the `"tests"` array of a serialized suite, and `dcqc list-tests`. Do not drop the sort. Without it, the order changes between runs. The cause is not `PYTHONHASHSEED`: a class hashes by `id()`, so the order changes with the memory layout, for example when a different module is imported first.

Suites compose by inheritance. To make a subtype inherit a parent's checks, subclass it — `H5ADSuite(HDF5Suite)`, `OmeTiffSuite(TiffSuite)`, `JsonLdSuite(JsonSuite)`. Writing `add_tests = (...)` expecting to replace the parent's list is wrong.

`del_tests` exists but is never assigned anywhere in `src/`, and for good reason: the loop uses `hasattr`, so a subclass that does not declare its own `del_tests` still re-applies an ancestor's deletion at its own MRO position, which can silently wipe that subclass's `add_tests`. Restructure the hierarchy instead of using it.

## Adding a suite

1. Define the class in `src/dcqc/suites/suites.py`. `src/dcqc/suites/__init__.py` is empty and imports nothing — registration works only because `src/dcqc/__init__.py:19-21` imports this module. A **new** suites module would have to be added there too.
2. Set `file_type = FileType.get_file_type("<NAME>")`, which resolves against the eager `FileType` registry at class-definition time. Register the file type in `src/dcqc/file.py` first if it does not exist.
3. Do not give a target class. A suite accepts a target of any class, and it has no `target_cls` attribute. Each test gives the target class that it needs (`BaseTest.target_cls`), and `SuiteABC.list_test_classes_for_target` keeps a test only if the target is an instance of it. `__init__`, `init_test_classes` and `_default_required_tests` all use that method, so a test that does not accept the target is not made, not required and not skipped. Suites are not generic: `SuiteABC` and `FileSuite` have no `Generic[Target]` base, so `FileSuite[PairedTarget]` raises `TypeError` at class definition. (Tests are different. `BaseTest` stays generic, because test methods use `self.target`; see `src/dcqc/tests/CLAUDE.md`.)
4. Optionally set `add_tests`. Several suites omit it (`TSVSuite`, `BAMSuite`, `TXTSuite`, `CSVSuite`, `HDF5Suite`) and just inherit `FileSuite`.
   A suite can mix tests with different target classes, as `FastqSuite` does: `FileExtensionTest`, `Md5ChecksumTest`, `FqLintTest`, `FastqcTest` and `Kraken2QcTest` (`BaseTarget`) run on every FASTQ target, and `PairedFastqParityTest` (`PairedTarget`) runs only on a pair. The suite does not check the target class. An ungrouped FASTQ row is not an error and quietly gets fewer tests. A grouped TIFF pair is rejected earlier, by `dcqc.parsers._check_suite_has_paired_test` (called from `build_targets`), because `TiffSuite` has no test that needs a `PairedTarget`; a `PairedTarget` made directly in code still gets a `TiffSuite` with only the `BaseTarget` tests. `list_test_classes` (and thus `dcqc list-tests`) still lists every test of the suite, for any target.
5. A new suites *module* also needs its own `[[tool.mypy.overrides]]` block in pyproject.toml with `disable_error_code = "assignment"`, because subclasses reassign inherited `ClassVar`s.

`SuiteABC` has **no abstract methods** — the contract is class attributes only, so nothing warns you at class definition. Omitting `file_type` is the worst case. In a direct `SuiteABC` subclass it raises inside `get_subclass_by_file_type` and `list_test_classes_by_file_type`, which **breaks the registry for every other suite** and breaks `dcqc list-tests`. In a `FileSuite` subclass (the normal case) it fails silently: the class inherits `file_type` `"*"` and replaces `FileSuite` as the generic fallback (see the collision below).

Class naming is genuinely inconsistent — ALL-CAPS acronyms (`TSVSuite`, `BAMSuite`, `TXTSuite`, `CSVSuite`, `HDF5Suite`, `H5ADSuite`) sit next to PascalCase (`JsonSuite`, `JsonLdSuite`, `TiffSuite`, `OmeTiffSuite`, `FastqSuite`, `CellRangerMatrixSuite`). Check `suites.py` and match its neighbours; there is no rule to derive.

## Silent failure modes

- **An unrecognized file type *name* silently falls back to the `"*"` suite.** `get_subclass_by_file_type` takes a `FileType` or a name; given a name it catches the `ValueError` from `FileType.get_file_type` and substitutes `"*"` (`suite_abc.py:230-234`), so the caller asked for one suite and gets a generic `FileSuite`. **This is not reachable from the CLI**, because a typo'd file type raises when the target is built, before any suite lookup. `qc-file` builds `SingleTarget([file])` (`main.py:196`), and `__post_init__` → `validate_files` → `_check_file_types` (`target.py:59`, `:89`, `:126`) calls `File.get_file_type` (`file.py:332`), which exits with `ValueError: File type (...) not among available options` from `file.py:138`. `create-targets` catches the same error in `dcqc.parsers._check_rows` and reports `Row N has an unknown file type.` `SuiteABC.from_target` also passes a `FileType` object, not a name (`suite_abc.py:108`). Only a library caller that passes a name reaches the fallback. Do not confuse it with the second fallback in the same method (`suite_abc.py:238-241`), which returns `registry["*"]` for a file type that *is* registered but that no suite claims; that one is correct and is covered by `test_that_the_generic_file_suite_is_retrieved_for_an_unpaired_file_type`. The current behaviour is pinned by `test_that_the_generic_file_suite_is_retrieved_for_a_random_file_type` (`tests/test_suites.py:182-184`), so removing the `except` means deleting that test. Whether to remove it is an open decision, not a settled fix.
- **Two suites claiming the same `file_type` collide silently.** The registry is a dict keyed by `file_type.name` (`suite_abc.py:237`); the last one wins, with no warning.
- **Unknown names in `required_tests` / `skipped_tests` are silently dropped,** because the sets are computed with `.intersection(test_names)`. A typo'd `--required-tests` is not rejected.

## Serializing a suite runs QC

`SuiteABC.to_dict()` calls `compute_status()` on its first line (`suite_abc.py:275-276`), which calls `compute_tests()`, which calls `self.target.stage()` and then every test. **Serializing a suite downloads files and executes checks.** There is no side-effect-free way to serialize one, and staging happens on every call even when all statuses are already terminal.

Related asymmetries with `BaseTest`, worth knowing before you copy a pattern across:

- `BaseTest.get_status(compute_ok=True)` takes a flag; `SuiteABC.get_status()` takes none (`suite_abc.py:333-337`), so a suite still at `SuiteStatus.NONE` cannot be read without triggering computation. A suite already carrying a terminal status returns it untouched — and so does `to_dict()`, which still re-runs `compute_tests()` and re-stages the target, but returns the memoized status unchanged.
- `SuiteABC.compute_status` memoizes internally, but the memo check (`suite_abc.py:257`) sits *below* the `compute_tests()` call (`:256`), so staging escapes it while the status derivation at `:259-273` does not. `BaseTest.compute_status` does not memoize at all; `BaseTest.get_status` guards it instead (`base_test.py:152`), so terminal tests never re-run their check.
- `list_test_classes()` returns a tuple, but `list_test_classes_by_file_type()` returns dict values that are lists.
- `init_test_classes()` returns test **instances** despite the name.

## Status derivation

`compute_status` (`suite_abc.py:254-273`) returns on the **first** `TestStatus.ERROR` with `GREY`, so remaining tests are never evaluated and `RED`/`AMBER` are never reported for that suite. Otherwise `RED` (a required test failed) takes precedence over `AMBER` (only optional tests failed).

By default the required set is every test with `tier.value <= 2`, i.e. `FILE_INTEGRITY` and `INTERNAL_CONFORMANCE` only (`suite_abc.py:210`). Tier 3 and 4 checks — including all the PHI-detection tests — are optional unless named explicitly, so they can only produce `AMBER`.

## Skipping is persisted, not re-derived

`skipped_tests` is honoured when `init_test_classes` constructs the tests, and then discarded: `from_dict` rebuilds the test list from JSON and overwrites `suite.tests` (`suite_abc.py:319-324`). A skip survives round-tripping only through the persisted `"status": "skipped"` value.

Likewise, a deserialized test whose JSON already records a terminal status **never re-runs** — only `"pending"` triggers recomputation. Do not expect `compute-test` to refresh a completed result.

`from_tests` requires every test to share one target, of any target class, and it builds a test list via `from_target` only to immediately replace it (`suite_abc.py:112-152`).
