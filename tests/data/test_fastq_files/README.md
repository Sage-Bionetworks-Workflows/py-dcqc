# Sample FASTQ files

Valid FASTQ files for the tests that run FastQC and the other FASTQ tools.
The FASTQ files in `tests/data` (`fastq1.fastq`, `fastq2.fastq.gz`) hold
only line numbers, so FastQC cannot process them.

Each read is 100 random bases with random Phred+33 quality scores from `?`
to `I` (Q30 to Q40). Do not make every score `I`: FastQC then reads the
file as Phred+64 and fails the quality modules.

| File | Reads | Seed | `fastqc` container result |
|---|---|---|---|
| `good_R1.fastq` | 1000 | 1 | exit 0, no WARN or FAIL |
| `good_R2.fastq` | 1000 | 2 | exit 0, no WARN or FAIL. A pair with `good_R1.fastq` passes |
| `good_R1.fastq.gz` | 1000 | 1 | exit 0. The same reads as `good_R1.fastq`, gzipped |
| `fewer_reads_R2.fastq` | 500 | 6 | exit 0, WARN on Overrepresented sequences. With `good_R1.fastq`, the read counts are different (1000 and 500) |
| `failed_modules.fastq` | 1000 | 4 | exit 1. Every read is 100 `A` bases, so 4 modules FAIL |

FastQC gives WARN on Overrepresented sequences when one sequence is more
than 0.1% of the reads, so a file with random reads needs at least 1000
reads to have no WARN.

To make the files again, run this script in this directory:

```python
import gzip
import random


def reads(n, seed, sequence=""):
    rng = random.Random(seed)
    for i in range(n):
        seq = sequence or "".join(rng.choice("ACGT") for _ in range(100))
        qual = "".join(rng.choice("?@ABCDEFGHI") for _ in range(len(seq)))
        yield f"@read{i}\n{seq}\n+\n{qual}\n"


def write(name, lines):
    with open(name, "w") as f:
        f.writelines(lines)


write("good_R1.fastq", reads(1000, 1))
write("good_R2.fastq", reads(1000, 2))
write("fewer_reads_R2.fastq", reads(500, 6))
write("failed_modules.fastq", reads(1000, 4, "A" * 100))
# mtime=0 makes the gzip bytes the same each time.
with open("good_R1.fastq", "rb") as src, open("good_R1.fastq.gz", "wb") as raw:
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz:
        gz.write(src.read())
```
