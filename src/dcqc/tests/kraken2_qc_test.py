import shlex

from dcqc.target import BaseTarget
from dcqc.tests.base_test import ExternalBaseTest, Process, TestTier
from dcqc.tests.constants import KRAKEN2_QC_CONTAINER


class Kraken2QcTest(ExternalBaseTest[BaseTarget]):
    """Tests the raw reads of FASTQ files, using Kraken2.

    The test accepts any target, so it runs on one FASTQ file or on a pair.
    The entry file of the container gets all the files in one call. It runs
    Kraken2 on each file, against the Standard-8 database in the image. The
    species that Kraken2 finds are only metrics, so they cannot make the
    test fail. The entry file decompresses a .gz file with gzip and sends
    the reads to Kraken2, because Kraken2 alone does not find a truncated
    gzip: it classifies the reads before the break and passes. The entry
    file checks every file before it sets the exit code, so an error on one
    file does not hide a FAIL on the other file.

    Exit codes:
        0: Kraken2 classified every file. The results are only metrics.
        1: On one or more files, Kraken2 or gzip could not process a file
            that can be read (for example, a truncated gzip or a FASTQ file
            that is not correct). FqLintTest and FastqcTest give the same
            result for that file.
        2: The check could not run. For example, Kraken2 or its database is
            not installed, a file is missing or cannot be read, the target
            has more than two files, or Kraken2 was stopped (by a signal, or
            because it ran out of memory). Code 2 is neither pass_code nor
            fail_code, so the status is error. The reason also lists each
            FAIL that was found on the other files.

    For exit codes 0 and 1, the container writes one JSON object on stdout,
    and the test saves it in metrics, under the kraken2_qc key. After an
    error, the test saves no metrics. The object has one key:

        files: A list with one item for each file. Each item has fname,
            n_reads, classified_pct and unclassified_pct, and top_species:
            the five largest species, each with its name and its pct. A
            file that Kraken2 or gzip could not process has fname and error
            only. The entry file can also report the percentage of one
            expected species, but only with the --expected-species option.
            py-dcqc does not supply that option, so the items have no
            expected_species and no expected_species_pct.

    Kraken2 loads its database (about 8 GB) into memory, and the entry file
    uses 4 threads by default. Thus the process asks for more CPUs and
    memory than the defaults of Process: 4 CPUs and 16 GB.

    nf-dcqc gives the 16 GB only if it includes nf-dcqc PR #36. Older
    versions read the value as 16 bytes. nf-dcqc also lowers the request to
    its max_memory parameter. If the memory that Kraken2 gets is less than
    the size of the database, Kraken2 can run out of memory. The status is
    then error, and the suite of the FASTQ row becomes GREY.
    """

    tier = TestTier.SUBJECTIVE_CONFORMANCE
    pass_code = 0
    fail_code = 1
    failure_reason_location = "std_err"
    metrics_key = "kraken2_qc"

    def generate_process(self) -> Process:
        paths = [file.stage() for file in self.target.files]

        command_args = [
            "python3",
            "/app/run.py",
            *(shlex.quote(path.name) for path in paths),
        ]
        process = Process(
            container=KRAKEN2_QC_CONTAINER,
            command_args=command_args,
            cpus=4,
            memory=16,
        )
        return process
