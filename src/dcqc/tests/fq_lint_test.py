import shlex

from dcqc.target import BaseTarget
from dcqc.tests.base_test import ExternalBaseTest, Process, TestTier
from dcqc.tests.constants import FQ_LINT_CONTAINER


class FqLintTest(ExternalBaseTest[BaseTarget]):
    """Tests if each FASTQ file is valid, using fq lint.

    The test accepts any target, so it runs on one FASTQ file or on a pair.
    The entry file of the container runs fq lint on each file on its own, in
    log mode, so fq lint reports all the problems in a file and does not
    stop at the first problem. fq lint checks each read (name, alphabet,
    plus line, and sequence and quality lengths). Because each file is
    checked on its own, the check that the read names of the two files of a
    pair match (P001) is not done. The entry file checks every file before
    it sets the exit code, so an error on one file does not hide a FAIL on
    the other file.

    Exit codes:
        0: fq lint found no problems in any file.
        1: fq lint found one or more problems in a file, or fq lint could
            not parse a file (for example, a truncated gzip).
        2: The check could not run. For example, fq is not installed or
            cannot start, a file is missing or cannot be read, the target
            has more than two files, or fq lint was stopped by a signal
            (out of memory or a timeout). Code 2 is neither pass_code nor
            fail_code, so the status is error. Code 2 has priority over
            code 1, and the reason also lists each FAIL that was found on
            the other files.

    For exit codes 0 and 1, the container writes one JSON object on stdout,
    and the test saves it in metrics, under the fq_lint key. After an error,
    the test saves no metrics. The object has this key:

        files: A list with one item for each file. Each item has fname,
            status ("pass" or "fail"), records (the number of reads that
            fq lint read, or null if fq lint did not get to its summary),
            n_errors, n_warnings, and errors, which holds the first 10
            ERROR lines from fq lint.
    """

    tier = TestTier.INTERNAL_CONFORMANCE
    pass_code = 0
    fail_code = 1
    failure_reason_location = "std_err"
    metrics_key = "fq_lint"

    def generate_process(self) -> Process:
        paths = [file.stage() for file in self.target.files]

        command_args = [
            "python3",
            "/app/run.py",
            *(shlex.quote(path.name) for path in paths),
        ]
        process = Process(
            container=FQ_LINT_CONTAINER,
            command_args=command_args,
        )
        return process
