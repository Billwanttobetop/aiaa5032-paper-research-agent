"""Prepare public papers and a separate project; never copy personal chat histories."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / "team" if (ROOT / "team" / "module_a").is_dir() else ROOT
sys.path.insert(0, str(TEAM))
from module_a import build_store


def prepare():
    folder = Path(__file__).parent / "课堂项目" / "papers"
    folder.mkdir(parents=True, exist_ok=True)
    store = build_store({"provider":"module_a_full10"})
    audit = []
    for pid in ("arxiv_2109_01134", "arxiv_2205_14865"):
        bundle = store.get_paper(pid)
        pdf = folder / (pid + ".pdf")
        if not pdf.exists():
            raise RuntimeError(f"Download public PDF first: {pdf.name}")
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        if "sha256:" + sha != bundle.card["source_version"]:
            raise RuntimeError(f"PDF differs from teammate A's exact source version: {pid}")
        data = {"bundle":{"card":bundle.card,"rows":bundle.rows,"evidence_ids":bundle.evidence_ids},
                "evidence":[store.get_evidence(e) for e in bundle.evidence_ids]}
        (folder / (pid + ".json")).write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
        audit.append({"paper_id":pid,"sha256":sha,"matches_A":True})
    # This public survey was already downloaded by the existing application.
    for suffix in (".pdf", ".json"):
        source = TEAM / "data/library" / ("lib-w4389984066" + suffix)
        if source.exists(): shutil.copy2(source, folder / source.name)
    (Path(__file__).parent / "source_verification.json").write_text(
        json.dumps(audit,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Prepared: {folder.parent}")


if __name__ == "__main__": prepare()
