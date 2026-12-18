import shlex

from dcqc.target import BaseTarget
from dcqc.tests.base_test import ExternalBaseTest, Process, TestTier
from dcqc.tests.constants import FASTQC_CONTAINER


class FastqcTest(ExternalBaseTest[BaseTarget]):
    """Tests the read quality of FASTQ files, using FastQC.

    The test accepts any target, so it runs on one FASTQ file or on a pair.
    The entry file of the container gets all the files in one call. It runs
    FastQC on each file, compares the read counts of R1 and R2 (for a pair
    only), and runs MultiQC on the FastQC output of the files. The entry
    file checks every file before it sets the exit code, so an error on one
    file does not hide a FAIL on the other file.

    Exit codes:
        0: FastQC ran on every file, and no FastQC module reported FAIL. A
            WARN result passes.
        1: On one or more files, a FastQC module reported FAIL, or FastQC
            could not process the file (for example, a truncated gzip or a
            FASTQ file that is not correct).
        2: The check could not run. For example, FastQC is not installed, a
            file is missing or cannot be read, or FastQC was stopped (by a
            signal, a timeout, or Java out of memory). Code 2 is neither
            pass_code nor fail_code, so the status is error. The reason also
            lists each FAIL that was found on the other files.

    For exit codes 0 and 1, the container writes one JSON object on stdout,
    and the test saves it in metrics, under the fastqc key. After an error,
    the test saves no metrics. The object has these keys:

        files: A list with one item for each file. Each item has fname,
            total_sequences, sequence_length and pct_gc from FastQC, and
            modules, which maps each FastQC module to PASS, WARN or FAIL.
            It also has n_overrepresented_sequences and
            overrepresented_sequences: the first 20 sequences, each with
            its count, its percentage and the possible source that FastQC
            gives. A file that FastQC could not process has fname and error
            only.
        aggregate: The comparison of the R1 and R2 read counts
            (paired_fastq_parity), and ena_comparison. The comparisons with
            the ENA registry are always skipped, because they need the
            --ena-metadata-json option and py-dcqc cannot supply that file.
            Thus ena_comparison holds a "skipped" message.
        multiqc: All the data in the MultiQC report: each table, the
            meaning of each General Statistics column, the data of each
            plot, the data that is only in the HTML report (for example,
            the per-base sequence content of FastQC), and each section with
            its data or its note (for example, "No samples found with any
            adapter contamination > 0.1%"). nf-dcqc keeps only the exit
            code, stdout and stderr, so it does not keep the HTML report.
            These metrics are the only record of it. If MultiQC fails, this
            key holds error, and the exit code does not change.
    """

    tier = TestTier.SUBJECTIVE_CONFORMANCE
    pass_code = 0
    fail_code = 1
    failure_reason_location = "std_err"
    metrics_key = "fastqc"

    def generate_process(self) -> Process:
        paths = [file.stage() for file in self.target.files]

        command_args = [
            "python3",
            "/app/run.py",
            *(shlex.quote(path.name) for path in paths),
        ]
        process = Process(
            container=FASTQC_CONTAINER,
            command_args=command_args,
        )
        return process
