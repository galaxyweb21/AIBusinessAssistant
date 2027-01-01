"""Merges translated chunk files into translations/<lang>.json, checking placeholders.
Usage: python scripts/i18n_merge.py <folder-with-chunks>   (files named <lang>_chunk<N>.json)
Existing entries are kept unless a chunk provides a better (valid) one."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PH = re.compile(r"\{\d+\}")


def main(folder):
    en = json.loads((ROOT / "translations" / "en.json").read_text(encoding="utf-8"))
    known = set(en)
    langs = sorted({p.name.split("_chunk")[0] for p in Path(folder).glob("*_chunk*.json")})
    for lang in langs:
        out_path = ROOT / "translations" / (lang + ".json")
        data = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
        bad = added = 0
        for p in sorted(Path(folder).glob(lang + "_chunk*.json")):
            for k, v in json.loads(p.read_text(encoding="utf-8")).items():
                if k not in known or not isinstance(v, str) or not v.strip():
                    bad += 1
                    continue
                if sorted(PH.findall(k)) != sorted(PH.findall(v)):
                    bad += 1
                    continue
                if v != k:
                    added += 1
                data[k] = v
        out_path.write_text(json.dumps(dict(sorted(data.items())), indent=1, ensure_ascii=False), encoding="utf-8")
        print("%s: %d entries (%d/%d of the text), %d skipped" % (lang, len(data), len(data), len(en), bad))


if __name__ == "__main__":
    main(sys.argv[1])
