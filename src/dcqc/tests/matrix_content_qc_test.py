import shlex

from dcqc.target import SingleTarget
from dcqc.tests.base_test import ExternalBaseTest, Process, TestTier
from dcqc.tests.constants import MATRIX_CONTENT_QC_CONTAINER


class MatrixContentQcTest(ExternalBaseTest[SingleTarget]):
    """Tests a single-cell count matrix that is packed into one tar archive.

    The test accepts a single target only, because the matrix is one file.
    The archive (.tar.gz, .tgz or .tar) holds barcodes.tsv, features.tsv
    (or genes.tsv for CellRanger v2) and matrix.mtx, gzipped or not, at any
    depth. An example is the GEO file
    <sample>_filtered_feature_bc_matrix.tar.gz. The entry file of the
    container finds the three files by name, extracts only those three into
    a temporary directory, reads the barcodes and features files, parses the
    matrix with scipy, and computes the metrics.

    Exit codes:
        0: The matrix was parsed, and one or more barcodes have counts.
        1: The file is not correct. The archive cannot be read, or it does
            not hold exactly one barcodes, one features and one matrix file
            (for example, it holds both a raw and a filtered matrix). Or a
            file in it cannot be read or parsed, or no barcode has counts.
        2: The check could not run. For example, the file is missing, or
            the container got the wrong number of arguments. Code 2 is
            neither pass_code nor fail_code, so the status is error. If the
            mitochondrial fraction cannot be computed, the exit code does
            not change, because all the other checks have passed.

    For exit codes 0 and 1, the container can write one JSON object on
    stdout, and the test saves it in metrics, under the matrix_content_qc
    key. After an error, the test saves no metrics. If the archive cannot
    be used, the container writes nothing on stdout. If a file in it cannot
    be read or parsed, the container writes an empty object. In these two
    cases, the test saves no metrics. If no barcode has counts, the test
    saves all the metrics. The object has these keys:

        n_barcodes, n_features: The number of lines in the barcodes file
            and in the features file.
        shape, nnz: The shape of the matrix, as [features, barcodes], and
            the number of entries that are not zero, from the header of
            matrix.mtx.
        n_nonempty_barcodes, n_empty_barcodes, frac_empty: The number of
            barcodes with counts, the number of barcodes with no counts,
            and the fraction of barcodes with no counts. The test does not
            fail on frac_empty, because the expected value is different for
            a raw and a filtered matrix.
        median_umi_per_cell, median_genes_per_cell: The median UMI count
            and the median number of genes with counts, over the barcodes
            that have counts.
        median_mito_fraction: The median fraction of the counts that comes
            from MT- genes, over the barcodes that have counts. It is null
            if the features file has no MT- gene.
        mito_fraction_error: The error message, only if the mitochondrial
            fraction could not be computed.
    """

    tier = TestTier.INTERNAL_CONFORMANCE
    pass_code = 0
    fail_code = 1
    failure_reason_location = "std_err"
    metrics_key = "matrix_content_qc"

    def generate_process(self) -> Process:
        path = self.target.file.stage()

        command_args = [
            "python3",
            "/app/run.py",
            shlex.quote(path.name),
        ]
        process = Process(
            container=MATRIX_CONTENT_QC_CONTAINER,
            command_args=command_args,
        )
        return process
