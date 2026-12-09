# py-dcqc

<!--
[![ReadTheDocs](https://readthedocs.org/projects/dcqc/badge/?version=latest)](https://sage-bionetworks-workflows.github.io/dcqc/)
-->
[![PyPI-Server](https://img.shields.io/pypi/v/dcqc.svg)](https://pypi.org/project/dcqc/)
[![codecov](https://codecov.io/gh/Sage-Bionetworks-Workflows/py-dcqc/branch/main/graph/badge.svg?token=OCC4MOUG5P)](https://codecov.io/gh/Sage-Bionetworks-Workflows/py-dcqc)
[![Project generated with PyScaffold](https://img.shields.io/badge/-PyScaffold-005CA0?logo=pyscaffold)](#pyscaffold)

> Python package for performing quality control (QC) for data coordination (DC)

## Table of Contents

- [Intended Audience](#intended-audience)
- [Purpose](#purpose)
- [Core Concepts](#core-concepts)
  - [Files and FileTypes](#files-and-filetypes)
  - [Targets](#targets)
  - [Tests](#tests)
  - [Suites](#suites)
  - [Reports](#reports)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
  - [Docker](#docker)
- [Command Line Interface](#command-line-interface)
  - [Common options](#common-options)
- [Input](#input)
  - [Grouping files into one target](#grouping-files-into-one-target)
- [Output](#output)
- [Getting Started](#getting-started)
  - [Tutorials](#tutorials)
    - [Listing Available Tests](#listing-available-tests)
    - [Basic File QC](#basic-file-qc)
    - [Internal Test by Hand](#internal-test-by-hand)
    - [External Test by Hand](#external-test-by-hand)
    - [Internal Test in the py-dcqc Docker Image](#internal-test-in-the-py-dcqc-docker-image)
- [Integration with nf-dcqc](#integration-with-nf-dcqc)
- [PyScaffold](#pyscaffold)

## Intended Audience

This package is designed to be used by [nf-dcqc](https://github.com/Sage-Bionetworks-Workflows/nf-dcqc), the Nextflow workflow that runs the QC steps in parallel. It is not intended for direct use by end users. The CLI is deliberately split into many small commands that read and write JSON so that _nf-dcqc_ can distribute the steps.

## Purpose

This Python package provides a framework for performing quality control (QC) on data files. Quality control can range from low-level integrity checks (_e.g._ MD5 checksum, file extension) to high-level checks such as conformance to a format specification and consistency with associated metadata.

The tool is designed to be flexible and extensible, allowing for:

- File integrity validation
- Format specification conformance
- Metadata consistency checks
- Custom test suite creation
- Integration with external QC tools
- Batch processing of multiple files
- Comprehensive reporting in JSON format

## Core Concepts

### Files and FileTypes

A `File` represents a local or remote file along with its metadata. Each file has an associated `FileType` that bundles information about:

- Valid file extensions
- EDAM format ontology identifiers
- File type-specific validation rules

Built-in file types include:

- TXT
- JSON
- JSON-LD
- TIFF
- OME-TIFF
- TSV
- CSV
- BAM
- FASTQ
- HDF5
- H5AD
- CELLRANGER-MATRIX (a CellRanger count matrix packed into one `.tar.gz`, `.tgz` or `.tar` archive)

### Targets

A target is one unit of QC: the file, or the pair of files, that `dcqc` judges together and reports on as a single row. Its `id` is what ties its scattered test results back into one verdict.

#### The two types of targets

There are two types of targets:

- `SingleTarget`: exactly one file.
- `PairedTarget`: exactly two related files, such as paired-end sequencing data.

Each test gives the type of target that it needs. A suite accepts both types of target, but it runs only the tests that accept the target. For example, the FASTQ suite runs its paired test, `PairedFastqParityTest`, only on a `PairedTarget`. For a FASTQ `SingleTarget`, it runs all its other tests, which accept any target. In a manifest, a row becomes a `SingleTarget` by default. To make a `PairedTarget`, give two rows the same `dcqc_grouping` value. A group is accepted only if its suite has a test that needs a `PairedTarget`, as the FASTQ suite does. See [Input](#input).

#### Why targets exist

**Some checks need more than one file at a time.** A test has exactly one target, not a list of files. When a `PairedTarget` counts the lines of read 1 and read 2 and compares the two counts, it can see both files only because both are in one target. Without targets, each test would have to invent its own way to group files.

**A target is also the identity that survives the fan-out.** This is the reason that matters even for single-file QC. The CLI divides QC into small steps so that _nf-dcqc_ can run them at the same time on different machines. The tests of one target are therefore scattered across separate JSON files. The target is what puts them back together: `create-tests` names every file it writes after the target, and `create-suite` refuses a set of tests that do not all share one target. Without that identity, nothing would say which results belong to the same file.

### Tests

Tests are individual validation checks that can be run on targets. There are two types of tests:

1. **Internal Tests**: The check is Python code in this package, so `dcqc` runs it and returns a status immediately.
   - MD5 checksum verification (`Md5ChecksumTest`)
   - File extension validation (`FileExtensionTest`)
   - JSON and JSON-LD load checks (`JsonLoadTest`, `JsonLdLoadTest`)
   - Consistency between paired FASTQ files (`PairedFastqParityTest`)

2. **External Tests**: The check is a command-line tool in a Docker container. `dcqc` cannot run it. The test only describes the container image and the command to run, and the [nf-dcqc](https://github.com/Sage-Bionetworks-Workflows/nf-dcqc) workflow runs that container. The result comes back through `compute-test`.
   - TIFF and OME-TIFF format validation (`LibTiffInfoTest`, `BioFormatsInfoTest`, `OmeXmlSchemaTest`)
   - Date and time metadata checks (`GrepDateTest`, `TiffDateTimeTest`, `TiffTag306DateTimeTest`)
   - HTAN H5AD conformance (`H5adHtanValidatorTest`)
   - FASTQ structure, read quality and taxonomic classification (`FqLintTest`, `FastqcTest`, `Kraken2QcTest`)
   - CellRanger count matrix content (`MatrixContentQcTest`)

The last column of `dcqc list-tests` shows whether each test is internal or external. Because `dcqc` cannot run external tests on its own, `dcqc qc-file` skips all of them.

Tests are further organized into four tiers. The tier decides whether a test is required: by default, tier-1 and tier-2 tests must pass for a suite to be GREEN, while tier-3 and tier-4 tests are optional.

The list below gives the intended scope of each tier, then the tests that exist today. Tiers 1 and 2 are well covered. Tier 3 has no tests yet, and tier 4 has only date and time checks and the FASTQ metrics of `FastqcTest` and `Kraken2QcTest`, so the remaining items describe the intended design rather than current behavior.

- Tier 1 - File Integrity: Checking that the file is whole and "available". These tests verify basic file integrity and usually require additional information, including:
  - MD5 checksum verification
  - Expected file extension checks
  - Format-specific checks (e.g., first/last bytes)
  - Decompression checks if applicable

  Implemented: `Md5ChecksumTest`, `FileExtensionTest`

- Tier 2 - Internal Conformance: Checking that the file is internally consistent and compliant with its stated format. These tests only need the files themselves and their format specification:
  - File format validation using available tools
  - Internal metadata validation against schema (e.g., OME XML)
  - Additional checks on internal metadata

  Implemented: `JsonLoadTest`, `JsonLdLoadTest`, `PairedFastqParityTest`, `LibTiffInfoTest`, `BioFormatsInfoTest`, `OmeXmlSchemaTest`, `H5adHtanValidatorTest`, `FqLintTest`, `MatrixContentQcTest`

- Tier 3 - External Conformance: Checking that file features are consistent with separately submitted metadata. These tests use additional information but remain objective/quantitative:
  - Channel count consistency
  - File/image size consistency
  - Antibody nomenclature conformance
  - Secondary file presence (e.g., CRAI file for CRAM)

  Implemented: none yet. All four items above are planned.

- Tier 4 - Subjective Conformance: Checking files against qualitative criteria that may need expert review. These tests often involve metrics, heuristics, or sophisticated models:
  - Sample swap detection
  - PHI detection in images and metadata
  - Outlier detection using metrics (e.g., file size)

  Implemented: `TiffDateTimeTest`, `TiffTag306DateTimeTest`. Both look for date and time metadata, which is one narrow form of the PHI detection listed above. `GrepDateTest` does the same for text files, but no suite includes it, so the CLI pipeline never makes it. You can make its process descriptor only from the library. `FastqcTest` and `Kraken2QcTest` report read quality and the species found in FASTQ files as metrics. FastQC fails a file if one of its modules reports FAIL, or if FastQC cannot process the file. Kraken2 fails a file only if Kraken2 or gzip cannot process it (for example, a truncated gzip); the species results never make it fail. A file that is missing or cannot be read gives `error` for both tests. Sample swap detection and outlier detection do not exist.

To see the tier of every test per file type, run `dcqc list-tests` and read the `test_tier` column.

### Suites

A `Suite` is a collection of tests that are specific to a particular file type (e.g., FASTQ, BAM, CSV). Each file type has its own suite of tests that are appropriate for that format. Suites:
- Group tests together based on the target file type
- Can specify required vs optional tests:
  - By default, Tier 1 (File Integrity) and Tier 2 (Internal Conformance) tests are required
  - Users can explicitly specify which tests are required by name
- Allow tests to be skipped if specified in the suite
- Provide overall validation status:
  - GREEN: No test failed or errored (skipped tests are allowed)
  - RED: One or more required tests failed
  - AMBER: All required tests passed, but optional tests failed
  - GREY: Error occurred during testing

### Reports

Reports provide structured output of test results in various formats:
- JSON reports for machine readability
- CSV updates for batch processing
- Detailed test status and error messages
- Aggregated results across multiple suites

## Prerequisites

See [Prerequisites in CONTRIBUTING.md](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/CONTRIBUTING.md#prerequisites) for the tools you need (pipenv, tox) and the full setup.

## Installation

You can install py-dcqc directly from PyPI:

```bash
pip install 'dcqc[all]'
```

The `all` extra adds `rdflib`, which `JsonLdLoadTest` needs to parse JSON-LD files. Without it, that one test raises `ModuleNotFoundError` when you compute its status, while every other test continues to work. The published Docker image installs this extra. If you know you will never check JSON-LD files, plain `pip install dcqc` is enough.

For development installation from source, use pipenv. [`Pipfile.lock`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/Pipfile.lock) is committed and the rest of the repo assumes that environment:

```bash
git clone https://github.com/Sage-Bionetworks-Workflows/py-dcqc.git
cd py-dcqc
pipenv install --dev
```

Installing into a virtualenv of your own with `pip install -e '.[all,testing,dev]'` is an equivalent fallback. See [CONTRIBUTING.md](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/CONTRIBUTING.md) for the full setup.

### Docker

You can also use the official Docker container:

```bash
docker pull ghcr.io/sage-bionetworks-workflows/py-dcqc:main
```

**Use the `main` tag** to try the code in this repository. It is built from the
default branch on every push, so it can change at any time.

**Use a version tag, e.g., `1.8.0`, when you need results you can reproduce.**
Each release tag `vX.Y.Z` publishes the image as `X.Y.Z`, `X.Y` and `X`. See the
[package page](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/pkgs/container/py-dcqc)
for all available tags.


To run commands using the Docker container:

```bash
docker run ghcr.io/sage-bionetworks-workflows/py-dcqc:main dcqc --help
```

For processing local files, remember to mount your data directory:

```bash
docker run -v /path/to/your/data:/data ghcr.io/sage-bionetworks-workflows/py-dcqc:main \
  dcqc qc-file /data/myfile.csv --file-type csv \
  --metadata '{"md5_checksum": "my_files_checksum"}'
```

`Md5ChecksumTest` compares the file against an expected checksum, which it reads
from the `md5_checksum` key in the file metadata. `qc-file` reads no manifest, so
that value can only come from `--metadata`. If the key is missing, the command
stops with a `KeyError` instead of reporting a test result. When you do not have a
checksum for the file, skip that one test:

```bash
docker run -v /path/to/your/data:/data ghcr.io/sage-bionetworks-workflows/py-dcqc:main \
  dcqc qc-file /data/myfile.csv --file-type csv --skipped-tests Md5ChecksumTest
```

## Command Line Interface

To see all available commands and their options:

```bash
dcqc --help
```

To print the installed version:

```bash
dcqc --version
```

If the `dcqc` console script is not on your PATH, you can call the same interface as a module:

```bash
python -m dcqc --help
```

Main commands include:

- `create-targets`: Create target JSON files from a targets CSV file
- `create-tests`: Create test JSON files from a target JSON file (a `SingleTarget` or a `PairedTarget`)
- `create-process`: Create external process JSON file from a test JSON file
- `compute-test`: Compute the test status from a test JSON file
- `create-suite`: Create a suite from a set of test JSON files sharing the same target
- `combine-suites`: Combine several suite JSON files into a single JSON report
- `list-tests`: List the tests available for each file type
- `qc-file`: Run QC tests on a single file (external tests are skipped)
- `update-csv`: Update the input CSV file with the six `dcqc_` result columns

### Common options

Several commands share the same options:

| Option | Short | Description | Accepted by |
|---|---|---|---|
| `--overwrite` | `-f` | Ignore existing files | `create-targets`, `create-tests`, `create-process`, `compute-test`, `create-suite`, `combine-suites` |
| `--required-tests` | `-r` | Tests that must pass for the suite to be GREEN. Repeat the option for each test. Defaults to all tier-1 and tier-2 tests | `create-tests`, `create-suite`, `qc-file` |
| `--skipped-tests` | `-s` | Tests that should not be evaluated. Repeat the option for each test | `create-tests`, `create-suite`, `qc-file` |
| `--file-type` | `-t` | File type, such as TXT or TIFF. Required | `qc-file` |
| `--metadata` | `-m` | File metadata as a JSON string. Defaults to `{}` | `qc-file` |

Test names for `--required-tests` and `--skipped-tests` are the test class names that `dcqc list-tests` prints, for example `Md5ChecksumTest`.

For detailed help on any command:

```bash
dcqc <command> --help
```


## Input

The input is a tabular file that contains a list of the file targets to run through dcqc

- Here is a single file target input file example, also at [`examples/example_manifest_single.csv`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/example_manifest_single.csv)

  | url               | file_type | md5_checksum                     |
  |-------------------|-----------|----------------------------------|
  | syn://syn41864974 | TXT       | 38b86a456d1f441008986c6f798d5ef9 |

- Here is an input file example with several targets, also at [`examples/example_manifest_multiple.csv`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/example_manifest_multiple.csv). This manifest has no `dcqc_grouping` column, so every row becomes its own single-file target, and the rows are checked independently of one another.

  | url               | file_type | md5_checksum                     |
  |-------------------|----------|----------------------------------|
  | syn://syn41864974 | TXT      | 38b86a456d1f441008986c6f798d5ef9 |
  | syn://syn41864977 | TXT      | make-status-red                  |
  | syn://syn43716055 | TIFF     | 38b86a456d1f441008986c6f798d5ef9 |
  | syn://syn43716711 | TIFF     | a542e9b744bedcfd874129ab0f98c4ff |

### Grouping files into one target

The optional `dcqc_grouping` column tells which rows go into one target:

- A row with an empty value, or a manifest with no `dcqc_grouping` column, gives a `SingleTarget`.
- Two rows with the same value give one `PairedTarget`. The two rows must have the same file type. They do not have to be next to each other.
- Spaces at the start and end of a value are removed. Values are case-sensitive, so `A` and `a` are two different groups.

To check paired FASTQ files together, put them in one group. Here is an example with two FASTQ files in one group and one TXT file alone (the URLs are examples only):

  | url               | file_type | md5_checksum                     | dcqc_grouping |
  |-------------------|-----------|----------------------------------|---------------|
  | sample1_R1.fastq  | FASTQ     | cb7f5e5c765b1fc78547062ee6770596 | sample1       |
  | sample1_R2.fastq  | FASTQ     | 5c113614144e63fe01c6b1ea38d2f1a1 | sample1       |
  | notes.txt         | TXT       | 14758f1afd44c09b7992073ccf00b43d |               |

`create-targets` stops with a `ValueError` if a row has an unknown file type, if a group does not have exactly two rows, if a file in a group has an unknown file type, if the two files in a group have different file types, or if the suite of the group has no test that needs a `PairedTarget`. Only the FASTQ suite has such a test, so for example a group of two TIFF rows is an error. It checks all rows before it writes a target, so when one row or group is bad, no target file is written. One error message lists every bad row and group.

Any file type can be a single row. A FASTQ row with no grouping value is not an error. Its suite runs `FqLintTest`, `FastqcTest` and `Kraken2QcTest` on the one file, but it does not run `PairedFastqParityTest`. To check that two FASTQ files have the same number of reads, give them the same `dcqc_grouping` value.

## Output

The output is a tabular file with your original targets files but additional columns including `dcqc_status`.

- Here is an example of the output of a single file target that ran through dcqc:

  | url               | file_type | md5_checksum                     | dcqc_status | dcqc_required_tests                | dcqc_skipped_tests | dcqc_failed_tests | dcqc_errored_tests | dcqc_metrics |
  |-------------------|----------|----------------------------------|-------------|------------------------------------|--------------------|-------------------|--------------------|--------------|
  | syn://syn41864974 | TXT      | 38b86a456d1f441008986c6f798d5ef9 | GREEN       | Md5ChecksumTest,FileExtensionTest |                    |                   |                    | {}           |

- Here is an example of the output of a manifest with several single-file targets that ran through dcqc:

  | url               | file_type | md5_checksum                     | dcqc_status | dcqc_required_tests                                 | dcqc_skipped_tests | dcqc_failed_tests                 | dcqc_errored_tests     | dcqc_metrics                                        |
  |-------------------|----------|----------------------------------|-------------|-----------------------------------------------------|--------------------|-----------------------------------|------------------------|-----------------------------------------------------|
  | syn://syn41864974 | TXT      | 38b86a456d1f441008986c6f798d5ef9 | GREEN       | Md5ChecksumTest,FileExtensionTest                   |                    |                                   |                        | {}                                                  |
  | syn://syn41864977 | TXT      | make-status-red                  | RED         | Md5ChecksumTest,FileExtensionTest                   |                    | Md5ChecksumTest                   |                        | {"Md5ChecksumTest": {"md5_checksum": {"syn://syn41864977": "<computed>"}}} |
  | syn://syn43716055 | TIFF     | 38b86a456d1f441008986c6f798d5ef9 | GREY        | Md5ChecksumTest,FileExtensionTest,LibTiffInfoTest   |                    | FileExtensionTest,LibTiffInfoTest | TiffTag306DateTimeTest | {}                                                  |
  | syn://syn43716711 | TIFF     | a542e9b744bedcfd874129ab0f98c4ff | GREY        | Md5ChecksumTest,FileExtensionTest,LibTiffInfoTest   |                    | FileExtensionTest,LibTiffInfoTest | TiffTag306DateTimeTest | {}                                                  |

The two rows of a `PairedTarget` get the same results in all six `dcqc_` columns, because the suite checks the two files together. If the input has a `dcqc_grouping` column, the output keeps it unchanged.

`dcqc_required_tests` holds the required set of the suite. Both tables above use the default, which is every tier-1 and tier-2 test of the file type.

Pass `--required-tests` to `create-tests`, `create-suite` or `qc-file` to replace that default set with your own choice of tests. For example, to require only `Md5ChecksumTest` for a TXT file (dropping the default `FileExtensionTest` requirement), so the suite status ignores a failing `FileExtensionTest`:

```bash
dcqc qc-file example.txt --file-type TXT --required-tests Md5ChecksumTest
```

Repeat `--required-tests` for each test to require, for example `--required-tests Md5ChecksumTest --required-tests FileExtensionTest`. Any test not listed is still run and reported in `dcqc_failed_tests`/`dcqc_errored_tests` if it fails, but it can no longer turn the suite status RED.

The last column, `dcqc_metrics`, holds a JSON object keyed by test name, with the extra values that each test recorded. Tests that recorded no metrics are left out, so a row where no test recorded metrics holds `{}`. For example, when `Md5ChecksumTest` fails, it records the MD5 checksum that it computed for each file that does not match, keyed by file URL:

```json
{"Md5ChecksumTest": {"md5_checksum": {"<file URL>": "<computed MD5 checksum>"}}}
```

**The order of the names inside a cell is not stable.** This applies to the four list columns — `dcqc_required_tests`, `dcqc_skipped_tests`, `dcqc_failed_tests`, and `dcqc_errored_tests` — `dcqc_required_tests` and `dcqc_skipped_tests` come from Python sets, so the same input can give the same names in a different order on the next run. `dcqc_failed_tests` and `dcqc_errored_tests` follow the order of the tests in the suite, which for `create-suite` is the order of its input JSON files. Compare the set of names, not the text of the cell, and do not use these cells in a byte comparison against an expected file.

## Getting Started

### Tutorials

Three of the sections below are also runnable scripts, so that you can see a whole pipeline work before you read it step by step. All three take their input from `examples/`, write every artifact to a directory of their own, and need `SYNAPSE_AUTH_TOKEN` in your environment.

| Script | Section | Writes |
|---|---|---|
| [`examples/internal.sh`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/internal.sh) | [Internal Test by Hand](#internal-test-by-hand) | `internal_example/results.csv` |
| [`examples/external.sh`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/external.sh) | [External Test by Hand](#external-test-by-hand) | `external_example/results.csv` |
| [`examples/docker.sh`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/docker.sh) | [Internal Test in the py-dcqc Docker Image](#internal-test-in-the-py-dcqc-docker-image) | `docker_example/results.csv` |

`examples/docker.sh` needs only `docker`, because it runs `dcqc` in the published image. `examples/internal.sh` needs `dcqc` itself, so activate the project environment first with `source "$(pipenv --venv)/bin/activate"`. `examples/external.sh` needs that same activated environment plus `docker`, `jq` and the `synapse` CLI on your PATH, because it runs each external test's container by hand.

#### Listing Available Tests

To see all available tests for different file types:

Command(s) to Run:

```bash
dcqc list-tests
```

#### Basic File QC

Run QC on a single file:

Command(s) to Run:

```bash
dcqc qc-file examples/data.csv --file-type csv \
  --metadata '{"md5_checksum": "52f81b43ac7bde58d3c97184588fba07"}'
```

To run without a checksum, skip that test instead:

Command(s) to Run:

```bash
dcqc qc-file examples/data.csv --file-type csv --skipped-tests Md5ChecksumTest
```

#### Internal Test by Hand

Walks the full internal pipeline — `create-targets` → `create-tests` → `compute-test` → `create-suite` → `combine-suites` → `update-csv` — command by command in a local Python environment. The manifest is [`examples/internal_target.csv`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/internal_target.csv), the single TXT row from [Input](#input), so every test in its suite is internal and no container is needed. The commands must run in this order, because each one validates the type of the JSON it is given.

Command(s) to Run:

```bash
export SYNAPSE_AUTH_TOKEN=<your personal access token>
bash examples/internal.sh
```

`examples/internal.sh` runs the pipeline itself; read it for the commands and the reasoning behind each one. It refuses to run if `internal_example/` already exists, and writes its result to `internal_example/results.csv`, in the shape shown in [Output](#output).

The [Internal Test in the py-dcqc Docker Image](#internal-test-in-the-py-dcqc-docker-image) section below runs this same pipeline in the published image instead, with no local install.

#### External Test by Hand

*nf-dcqc* is the supported way to run external tests, and the only practical way to run a manifest of them. `examples/external.sh` does the same work by hand with `docker run`, so you can see what *nf-dcqc* does for you. The manifest is [`examples/external_target.csv`](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/examples/external_target.csv), the first TIFF row (`syn://syn43716055`) of the multi-target example in [Input](#input); a TIFF suite has three external tests — `LibTiffInfoTest`, `TiffDateTimeTest` and `TiffTag306DateTimeTest` — each needing its own container run, plus the same two internal tests as above.

Command(s) to Run:

```bash
export SYNAPSE_AUTH_TOKEN=<your personal access token>
bash examples/external.sh
```

It also needs `docker`, `jq` and the `synapse` CLI on your PATH. Read `examples/external.sh` for the commands, including why each `docker run` flag is there and why the container's output files must be deleted between tests.

It refuses to run if `external_example/` already exists, and writes its result to `external_example/results.csv`. Expect `GREY`, not `GREEN`: the file behind `syn://syn43716055` is actually a TXT file that the manifest deliberately mis-declares as TIFF, so `FileExtensionTest` and `LibTiffInfoTest` fail and `TiffTag306DateTimeTest` errors outright — see [Output](#output) for what each column means. `all_suites.json`, written partway through the script, holds the `status_reason` of every test if the CSV alone does not tell you enough, for example `new line.txt: Not a TIFF or MDI file, bad magic number 28267` for `LibTiffInfoTest`.

#### Internal Test in the py-dcqc Docker Image

Runs the same pipeline as [Internal Test by Hand](#internal-test-by-hand) inside the published image, so only `docker` is needed — no local Python install, and no environment to activate.

Command(s) to Run:

```bash
export SYNAPSE_AUTH_TOKEN=<your personal access token>
bash examples/docker.sh
```

Read `examples/docker.sh` for the commands. The `dcqc_docker` wrapper it defines carries the mount, working directory, user and `HOME` flags that let a container behave like a local install across every step; a bare `docker run` cannot do this, because a container gets a fresh filesystem and exits after one command. It refuses to run if `docker_example/` already exists, and writes its result to `docker_example/results.csv` — the same content as `internal_example/results.csv` above.

If `docker` needs `sudo` on your machine, pass the token through explicitly, because `sudo` strips the environment it does not know about:

```bash
sudo SYNAPSE_AUTH_TOKEN="$SYNAPSE_AUTH_TOKEN" bash examples/docker.sh
```

The script checks for the token before it makes any directory, so a plain `sudo bash examples/docker.sh` fails at once with that same reminder rather than part way through. Under `sudo`, `id -u` also reports `0`, so the container maps to `root` and the output files come back root-owned; replace `--user "$(id -u):$(id -g)"` in the wrapper in the script with `--user "$SUDO_UID:$SUDO_GID"` to keep them owned by you.

## Integration with nf-dcqc

Early versions of this package were developed to be used by its sibling, the [nf-dcqc](https://github.com/Sage-Bionetworks-Workflows/nf-dcqc) Nextflow workflow. The initial command-line interface was developed with nf-dcqc in mind, favoring smaller steps to enable parallelism in Nextflow.

nf-dcqc pins the `py-dcqc` container to one version tag in the `withLabel:dcqc` block of its `conf/base.config`. A new `py-dcqc` release does not change the workflow until that tag is updated, which is the last step of a release. See "Releases" in [CONTRIBUTING.md](https://github.com/Sage-Bionetworks-Workflows/py-dcqc/blob/main/CONTRIBUTING.md).

# PyScaffold

This project has been set up using PyScaffold 4.3. For details and usage
information on PyScaffold see https://pyscaffold.org/.

```console
putup --name dcqc --markdown --github-actions --pre-commit --license Apache-2.0 py-dcqc
```
