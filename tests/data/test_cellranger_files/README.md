# Sample CellRanger matrix archives

Tar archives for the tests that run `MatrixContentQcTest` in the
`matrix_content_qc` container. Each archive holds a small count matrix as
text members.

The good matrix has three features (the third, `MT-CO1`, is a
mitochondrial gene) and three barcodes. The first barcode has counts on
all three features (10 in total, 2 of them from `MT-CO1`). The second
barcode has 4 counts on `GENE1` only. The third barcode has no counts.

| File | Members | `matrix_content_qc` result |
|---|---|---|
| `good.tar.gz` | the good matrix, at the top level | exit 0. Median UMI 7, median genes 2, median mito fraction 0.1, 1 of 3 barcodes empty |
| `good_v2_gzipped_members.tar` | the good matrix in `filtered/`, gzipped, with the CellRanger v2 name `genes.tsv`. The archive itself is not compressed | exit 0 |
| `no_mito_gene.tar.gz` | the good matrix, with `MT-CO1` renamed to `GENE3` | exit 0. The median mito fraction is null |
| `missing_matrix.tar.gz` | no `matrix.mtx` | exit 1. Not a usable archive, so stdout is empty |
| `raw_and_filtered.tar.gz` | the good matrix in both `raw/` and `filtered/` | exit 1. More than one file for each member, so stdout is empty |
| `unparseable_matrix.tar.gz` | `matrix.mtx` is not a Matrix Market file | exit 1. stdout is an empty object |
| `no_counts.tar.gz` | the same shape, with no entries | exit 1. No barcode has counts. The metrics are written |

To make the files again, run this script in this directory:

```python
import gzip
import io
import tarfile

FEATURES = (
    "ENSG01\tGENE1\tGene Expression\n"
    "ENSG02\tGENE2\tGene Expression\n"
    "ENSG03\tMT-CO1\tGene Expression\n"
)
BARCODES = "AAAC-1\nAAAG-1\nAAAT-1\n"
MATRIX = (
    "%%MatrixMarket matrix coordinate integer general\n"
    "3 3 4\n"
    "1 1 5\n"
    "2 1 3\n"
    "3 1 2\n"
    "1 2 4\n"
)
EMPTY_MATRIX = "%%MatrixMarket matrix coordinate integer general\n3 3 0\n"
GOOD = {"barcodes.tsv": BARCODES, "features.tsv": FEATURES, "matrix.mtx": MATRIX}


def write(name, members, compress=True):
    # mtime=0 in gzip and in each TarInfo makes the bytes the same each time.
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for member_name, text in members.items():
            data = text.encode()
            if member_name.endswith(".gz"):
                data = gzip.compress(data, mtime=0)
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    data = buffer.getvalue()
    with open(name, "wb") as raw:
        if not compress:
            raw.write(data)
            return
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz:
            gz.write(data)


write("good.tar.gz", GOOD)
write(
    "good_v2_gzipped_members.tar",
    {
        "filtered/barcodes.tsv.gz": BARCODES,
        "filtered/genes.tsv.gz": FEATURES,
        "filtered/matrix.mtx.gz": MATRIX,
    },
    compress=False,
)
write("no_mito_gene.tar.gz", {**GOOD, "features.tsv": FEATURES.replace("MT-CO1", "GENE3")})
write("missing_matrix.tar.gz", {"barcodes.tsv": BARCODES, "features.tsv": FEATURES})
write(
    "raw_and_filtered.tar.gz",
    {f"{folder}/{name}": text for folder in ("raw", "filtered") for name, text in GOOD.items()},
)
write("unparseable_matrix.tar.gz", {**GOOD, "matrix.mtx": "not a matrix\n"})
write("no_counts.tar.gz", {**GOOD, "matrix.mtx": EMPTY_MATRIX})
```
