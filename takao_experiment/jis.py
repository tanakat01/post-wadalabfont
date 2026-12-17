"""Record JIS example-glyph changes separately from added character codes."""

import argparse
from html import unescape
import json
from pathlib import Path
import re


SOURCES = {
    "overview": "https://www.asahi-net.or.jp/~ax2s-kmtn/ref/jisrev.html",
    "jis2004": "https://www.asahi-net.or.jp/~ax2s-kmtn/ref/jis2000-2004.html",
    "restored": "https://www.asahi-net.or.jp/~ax2s-kmtn/ref/jis_restore.html",
    "ipa": "https://moji.or.jp/ipafont/fontspec/",
}
CATALOG = Path(__file__).with_name("jis_reference.json")


def cells(path):
    content = path.read_text(encoding="utf-8")
    for row in re.findall(r"<tr(?:\s[^>]*)?>(.*?)</tr>", content, re.S):
        yield [unescape(re.sub(r"<[^>]*>", "", value)).strip()
               for value in re.findall(r"<t[hd](?:\s[^>]*)?>(.*?)</t[hd]>", row, re.S)]


def codepoint(character):
    return f"U+{ord(character):04X}"


def check_allocation(allocation, character):
    plane, row, cell = map(int, allocation.split("-"))
    prefix = b"\x8f" if plane == 2 else b""
    try:
        mapped = (prefix + bytes((row + 0xA0, cell + 0xA0))).decode("euc_jis_2004")
    except UnicodeDecodeError:
        return "unmapped_in_python_codec"
    return "matched" if mapped == character else f"different_codec_mapping:{'+'.join(map(codepoint, mapped))}"


def build(reference_2004, reference_restored):
    changed = {}
    additions = []
    restored = []
    for row in cells(reference_2004):
        if len(row) not in {8, 9} or not re.fullmatch(r"[12]-\d+-\d+", row[0]):
            continue
        if len(row) == 8 and re.fullmatch(r"[12]-\d+-\d+", row[4]):
            previous, new = row[3], row[7]
            assert ord(previous) == int(row[2], 16) and ord(new) == int(row[6], 16)
            additions.append({"existing_character": previous, "existing_codepoint": codepoint(previous),
                              "existing_position": row[0], "added_character": new, "added_codepoint": codepoint(new),
                              "added_position": row[4], "position_check": check_allocation(row[4], new)})
        else:
            position, js, character = row[:3]
            assert len(character) == 1
            record = {"codepoint": codepoint(character), "position": position, "jis": js,
                      "position_check": check_allocation(position, character)}
            if record["position_check"] != "matched" and re.fullmatch(r"[0-9A-F]{4}", js):
                plane = position.split("-")[0]
                jis_position = f"{plane}-{int(js[:2], 16) - 0x20:02d}-{int(js[2:], 16) - 0x20:02d}"
                if check_allocation(jis_position, character) == "matched":
                    record.update(position=jis_position, position_check="reconciled_from_jis_hex_and_unicode",
                                  source_printed_position=position)
            changed[character] = record
    for row in cells(reference_restored):
        if len(row) != 6 or not re.fullmatch(r"[0-9A-F]{4}", row[0]) or row[4] == "-":
            continue
        assert len(row[1]) == len(row[2]) == 1 and ord(row[2]) == int(row[5], 16)
        restored.append({"existing_character": row[1], "existing_codepoint": codepoint(row[1]), "existing_jis": row[0],
                         "restored_character": row[2], "restored_codepoint": codepoint(row[2]), "jis_0213": row[4]})
    if (len(changed), len(additions), len(restored)) != (168, 10, 29):
        raise ValueError(f"Unexpected tables: {len(changed)} example changes, {len(additions)} additions, {len(restored)} restorations")
    return {"sources": SOURCES, "example_glyph_changes_2004": changed,
            "separately_added_2004": additions, "separately_restored_2000": restored}


def catalog():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def index(mapping):
    by_character = {character: {"class": "jis2004-example-change", **record}
                    for character, record in mapping["example_glyph_changes_2004"].items()}

    def note(character, event, record):
        item = {"class": event, **record}
        if character in by_character:
            by_character[character].setdefault("additional_history", []).append(item)
        else:
            by_character[character] = item

    for row in mapping["separately_restored_2000"]:
        note(row["existing_character"], "jis1997-disunified-base", row)
        note(row["restored_character"], "jis2000-separate-restoration", row)
    for row in mapping["separately_added_2004"]:
        note(row["existing_character"], "jis2004-separate-base", row)
        note(row["added_character"], "jis2004-separate-addition", row)
    return by_character


EXCLUDED_CLASSES = {"jis2004-example-change", "jis2000-separate-restoration", "jis2004-separate-addition"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference_2004", type=Path)
    parser.add_argument("reference_restored", type=Path)
    parser.add_argument("--out", type=Path, default=CATALOG)
    args = parser.parse_args()
    args.out.write_text(json.dumps(build(args.reference_2004, args.reference_restored), ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
