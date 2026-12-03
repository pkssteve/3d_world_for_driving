"""Select C-ITS junctions and time windows from an official Seoul SPaT ZIP stream."""

import argparse
from collections import Counter
from contextlib import nullcontext
import csv
import gzip
import io
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import struct
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
import zlib

from _mapo_spat import sample_digest
from _output import write_json

DOWNLOAD = "https://t-data.seoul.go.kr/dataprovide/download.do?id="
KST = timezone(timedelta(hours=9))
CHUNK = 1024 * 1024
CSV_ENTRIES = ("signalPhaseTimeFusion.csv", "signalPhase.csv")


def local_timestamp(value):
    time = datetime.fromisoformat(value)
    if time.tzinfo is not None:
        raise ValueError("Use local Korean timestamps without a UTC offset.")
    return int(time.replace(tzinfo=KST).timestamp() * 1000)


def directory_entry(directory):
    checksum, _, uncompressed = struct.unpack_from("<3I", directory, 16)
    if uncompressed == 0xffffffff:
        name_length, extra_length = struct.unpack_from("<2H", directory, 28)
        extra_start = 46 + name_length
        fields = directory[extra_start:extra_start + extra_length]
        while fields:
            identifier, size = struct.unpack_from("<2H", fields)
            if identifier == 1 and size >= 8:
                return checksum, struct.unpack_from("<Q", fields, 4)[0]
            fields = fields[4 + size:]
        raise ValueError("The ZIP64 CSV size is missing.")
    return checksum, uncompressed


def extract(stream, compressed_size, wanted, windows, output, max_bytes, columns=(), expected_entry=CSV_ENTRIES[0]):
    archive_hash = sha256()
    downloaded = 0

    def read(size):
        nonlocal downloaded
        data = stream.read(size)
        boundary = downloaded // (128 * CHUNK)
        downloaded += len(data)
        if downloaded > max_bytes:
            raise ValueError("The archive exceeded the compressed-byte limit.")
        archive_hash.update(data)
        if downloaded // (128 * CHUNK) > boundary:
            print(f"Processed {downloaded:,}/{compressed_size:,} compressed bytes.", file=sys.stderr)
        return data

    magic, _, flags, method, _, _, _, _, _, name_length, extra_length = struct.unpack(
        "<4s5H3I2H", read(30))
    name = read(name_length).decode("utf-8")
    read(extra_length)
    if magic != b"PK\x03\x04" or flags & 1 or method != 8 or name != expected_entry:
        raise ValueError(f"Expected an unencrypted Seoul SPaT ZIP archive with {expected_entry}.")
    decoder = zlib.decompressobj(-15)
    checksum = uncompressed = total = 0
    source_counts, selected_counts = Counter(), Counter()
    first = True
    indices = ()
    pending = b""
    tail = b""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")

    def write_columns(values):
        buffer.seek(0)
        buffer.truncate(0)
        writer.writerow(values[index] for index in indices)
        output.write(buffer.getvalue().encode("utf-8"))

    while not decoder.eof:
        data = read(CHUNK)
        if not data:
            raise EOFError("SPaT CSV ended before the advertised ZIP stream.")
        while data:
            plain = decoder.decompress(data, max_length=4 * CHUNK)
            data = decoder.unconsumed_tail
            uncompressed += len(plain)
            checksum = zlib.crc32(plain, checksum)
            rows = (pending + plain).split(b"\n")
            pending = rows.pop()
            if len(pending) > CHUNK:
                raise ValueError("Unexpectedly large SPaT line.")
            for row in rows:
                row = row.rstrip(b"\r")
                if first:
                    fields = next(csv.reader([row.decode("utf-8-sig")]))
                    if len(fields) <= 8 or fields[1] != "TRSM_UTC_TIME" or fields[8] != "ITST_ID":
                        raise ValueError("SPaT timestamp and junction columns changed.")
                    indices = tuple(fields.index(name) for name in columns)
                    if indices:
                        write_columns(fields)
                    else:
                        output.write(row + b"\n")
                    first = False
                    continue
                total += 1
                prefix = row.split(b",", 9)
                if len(prefix) != 10 or not prefix[8].isdigit() or not prefix[1].isdigit():
                    raise ValueError(f"Unexpected SPaT timestamp or junction ID on source line {total + 1}.")
                junction = prefix[8]
                if junction not in wanted:
                    continue
                source_counts[junction.decode()] += 1
                timestamp = int(prefix[1])
                if any(start <= timestamp < end for start, end in windows):
                    if indices:
                        write_columns(next(csv.reader([row.decode("utf-8")])))
                    else:
                        output.write(row + b"\n")
                    selected_counts[junction.decode()] += 1
            if decoder.eof:
                tail = decoder.unused_data
                break
    if pending.strip():
        raise ValueError("The source CSV omitted a final row separator.")
    # Only a data descriptor and ZIP directory should follow this single CSV entry.
    while data := read(64 * 1024):
        tail += data
        if len(tail) > CHUNK:
            raise ValueError("Unexpected additional ZIP content after the SPaT CSV.")
    end_signature = b"PK\x05\x06"
    end_offset = tail.rfind(end_signature)
    if end_offset < 0:
        raise ValueError("The ZIP directory is missing.")
    _, disk, directory_disk, disk_entries, entries, _, _, comments = struct.unpack_from("<4s4H2IH", tail, end_offset)
    directory = tail.find(b"PK\x01\x02")
    if (disk or directory_disk or disk_entries != 1 or entries != 1 or directory < 0
            or end_offset + 22 + comments != len(tail) or downloaded != compressed_size):
        raise ValueError("Unexpected ZIP directory or truncated HTTP response.")
    recorded_checksum, recorded_uncompressed = directory_entry(tail[directory:])
    if (checksum, uncompressed) != (recorded_checksum, recorded_uncompressed):
        raise ValueError(f"ZIP directory size/CRC {(recorded_uncompressed, hex(recorded_checksum))} "
                         f"disagrees with decompressed CSV {(uncompressed, hex(checksum))}.")
    return {"archive_bytes": downloaded, "archive_sha256": archive_hash.hexdigest(), "csv_entry": name,
            "csv_crc32": f"{checksum:08x}", "csv_uncompressed_bytes": uncompressed,
            "source_rows": total, "source_rows_per_requested_junction": dict(source_counts),
            "sample_rows_per_junction": dict(selected_counts), "selected_windows_utc_ms": windows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-id", required=True)
    parser.add_argument("--csv-entry", choices=CSV_ENTRIES, default=CSV_ENTRIES[0],
                        help="Declared CSV entry of the combined or signal-only Seoul archive.")
    parser.add_argument("--junction", action="append", required=True)
    parser.add_argument("--kst-window", nargs=2, metavar=("START", "END"), action="append", required=True)
    parser.add_argument("--column", action="append", default=[], help="Retain only the named columns in the sample, in the given order.")
    parser.add_argument("--output", type=Path, required=True, help="Sample CSV. A .gz suffix compresses the sample.")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=2 * 1024 ** 3)
    args = parser.parse_args()
    if not args.download_id.isascii() or not args.download_id.isdecimal():
        parser.error("Specify a numeric public Seoul T-DATA download ID.")
    if not all(identity.isascii() and identity.isdecimal() for identity in args.junction):
        parser.error("Specify numeric Seoul C-ITS intersection IDs.")
    if len(set(args.column)) != len(args.column):
        parser.error("Choose distinct sample columns.")
    windows = [(local_timestamp(start), local_timestamp(end)) for start, end in args.kst_window]
    if any(not start < end for start, end in windows):
        parser.error("Each KST window needs an increasing start and end time.")
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Choose new SPaT sample and report paths.")
    url = DOWNLOAD + args.download_id
    selected = {identity.encode("ascii") for identity in args.junction}
    with urlopen(url, timeout=45) as response, NamedTemporaryFile("wb", dir=args.output.parent) as sample:
        length = int(response.headers["Content-Length"])
        if length > args.max_bytes:
            raise ValueError(f"The {length}-byte archive exceeds the compressed-byte limit.")
        compressed = args.output.suffix == ".gz"
        sample_writer = gzip.GzipFile(filename="", fileobj=sample, mode="wb", mtime=0) if compressed else nullcontext(sample)
        with sample_writer as output:
            report = extract(response, length, selected, windows, output, args.max_bytes, args.column, args.csv_entry)
        sample.flush()
        # Preserve an existing sample if another process created the target while reading.
        os.link(sample.name, args.output)
    report.update(source_url=url, selected_window_labels_kst=args.kst_window,
                  source_filename=response.headers.get("Content-Disposition"),
                  licence="Seoul T-DATA, attribution required (BY)")
    if args.column:
        report["selected_columns"] = args.column
    if compressed:
        report["sample_compression"] = "gzip"
    if args.column or compressed:
        report["sample_sha256"] = sample_digest(args.output)
    write_json(args.report, report)


if __name__ == "__main__":
    main()
