"""Write reversible signal IDs that fit CARLA 0.9.15 actor snapshots."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import xml.etree.ElementTree as ET

from _opendrive_io import opendrive_elements, rewrite_opendrive
from _output import write_json


# CARLA's 32-byte sign_id field must also have room for the null terminator.
MAX_RUNTIME_ID_BYTES = 31


def signal_fields(element):
    if element.tag == "road":
        for node in element.findall("signals/*"):
            if node.tag in {"signal", "signalReference"}:
                yield node, "id"
            if node.tag == "signal":
                for dep in node.findall("dependency"):
                    yield dep, "id"
                for ref in node.findall("reference[@elementType='signal']"):
                    yield ref, "elementId"
    elif element.tag == "controller":
        for control in element.findall("control"):
            yield control, "signalId"


def definitions(source):
    identities = Counter(signal.get("id") for road in opendrive_elements(source)
                         if road.tag == "road" for signal in road.findall("signals/signal"))
    if not identities or any(not identity or count != 1 for identity, count in identities.items()):
        raise ValueError("Expected unique, nonempty OpenDRIVE signal IDs.")
    return set(identities)


def aliases_for(identities):
    aliases = {identity: "mapo_" + sha256(identity.encode()).hexdigest()[:24]
               for identity in sorted(identities) if len(identity.encode()) > MAX_RUNTIME_ID_BYTES}
    if len(set(aliases.values())) != len(aliases) or identities.intersection(aliases.values()):
        raise ValueError("The signal aliases must be unique across the map.")
    return aliases


def edit_signals(element, identities, counts):
    for node, field in signal_fields(element):
        if (replacement := identities.get(node.get(field))) is not None:
            node.set(field, replacement)
            counts[f"{node.tag}.{field}"] += 1


def structural_digest(source, reverse, counts):
    digest = sha256()
    elements = opendrive_elements(source)
    root = next(elements)
    digest.update(ET.canonicalize(ET.tostring(ET.Element(root.tag, root.attrib), encoding="unicode")).encode())
    for element in elements:
        edit_signals(element, reverse, counts)
        canonical = ET.canonicalize(ET.tostring(element, encoding="unicode"), strip_text=True)
        digest.update(canonical.encode())
        digest.update(b"\n")
    return digest.hexdigest()


def normalize(source, destination):
    identities = definitions(source)
    aliases = aliases_for(identities)
    counts = Counter()

    def edit(element):
        edit_signals(element, aliases, counts)

    digest = rewrite_opendrive(source, destination, edit, "Runtime traffic-light IDs fit CARLA actor snapshots.")
    reverse = {alias: identity for identity, alias in aliases.items()}
    reversed_counts = Counter()
    canonical = structural_digest(source, {}, Counter())
    if structural_digest(destination, reverse, reversed_counts) != canonical or counts != reversed_counts:
        raise ValueError("Reversing the aliases did not restore every original OpenDRIVE field.")
    resulting_ids = definitions(destination)
    if resulting_ids != {aliases.get(identity, identity) for identity in identities}:
        raise ValueError("The runtime definitions differ from the declared aliases.")
    with destination.open("rb") as file:
        runtime = sha256()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            runtime.update(chunk)
    return {"source_sha256": digest, "runtime_sha256": runtime.hexdigest(),
            "source_signal_count": len(identities), "runtime_signal_count": len(resulting_ids),
            "source_max_id_bytes": max(len(value.encode()) for value in identities),
            "runtime_max_id_bytes": max(len(value.encode()) for value in resulting_ids),
            "rewritten_fields": dict(counts), "reverse_structural_sha256": canonical,
            "source_id_to_runtime_id": aliases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opendrive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        parser.error("Choose new runtime and report paths so the original files can be retained.")
    result = normalize(args.opendrive, args.output)
    write_json(args.report, result)
    print(f"Assigned {len(result['source_id_to_runtime_id'])} runtime aliases among {result['runtime_signal_count']} signals.")


if __name__ == "__main__":
    main()
