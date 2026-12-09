"""Container images used by the external QC tests."""

# docker containers for external tests
BFTOOLS_CONTAINER = "quay.io/sagebionetworks/bftools:latest"
COREUTILS_CONTAINER = "quay.io/biocontainers/coreutils:9.3"
FASTQC_CONTAINER = "ghcr.io/sage-bionetworks/namhub_qc_scripts/fastqc:0.0.3"
FQ_LINT_CONTAINER = "ghcr.io/sage-bionetworks/namhub_qc_scripts/fq_lint:0.0.3"
HTAN_H5AD_VALIDATOR_CONTAINER = (
    "ghcr.io/sage-bionetworks-workflows/htan-h5ad-validator:0.1.1"
)
KRAKEN2_QC_CONTAINER = "ghcr.io/sage-bionetworks/namhub_qc_scripts/kraken2_qc:0.0.3"
LIBTIFF_CONTAINER = "quay.io/sagebionetworks/libtiff:2.0"
MATRIX_CONTENT_QC_CONTAINER = (
    "ghcr.io/sage-bionetworks/namhub_qc_scripts/matrix_content_qc:0.0.3"
)
TIFFTOOLS_CONTAINER = "ghcr.io/sage-bionetworks-workflows/tifftools:latest"
