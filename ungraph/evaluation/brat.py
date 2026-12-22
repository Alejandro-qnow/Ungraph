"""
Cargador del formato standoff de BRAT (``.txt`` + ``.ann``) para
``ungraph.evaluation.extraction_metrics``.

Lee entidades ``T`` (también con fragmentos discontinuos, ``ini fin;ini fin``),
relaciones ``R`` y equivalencias ``*`` (p. ej. ``same-as``), que agrupan menciones en una
sola entidad. Ignora atributos, eventos y notas. Con ``split_lines=True`` cada línea del
texto es un documento (así se distribuyen corpus como eHealth-KD); los anotados sin
ninguna entidad se pueden descartar con ``only_annotated``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple, Union

from ungraph.evaluation.extraction_metrics import GoldDocument, GoldEntity, GoldRelation


def _parse_ann(ann: str):
    ents: Dict[str, Tuple[str, List[Tuple[int, int]], str]] = {}
    rels: List[Tuple[str, str, str]] = []
    same: List[List[str]] = []
    for line in ann.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag.startswith("T") and len(parts) >= 3:
            etype, *spans = parts[1].replace(";", " ").split(" ")
            nums = [int(x) for x in spans if x]
            ents[tag] = (etype, list(zip(nums[0::2], nums[1::2])), parts[2])
        elif tag.startswith("R") and len(parts) >= 2:
            rtype, a1, a2 = parts[1].split()[:3]
            rels.append((rtype, a1.split(":", 1)[1], a2.split(":", 1)[1]))
        elif tag == "*" and len(parts) >= 2:
            same.append(parts[1].split()[1:])
    return ents, rels, same


def load_brat(
    txt_path: Union[str, Path],
    ann_path: Union[str, Path, None] = None,
    *,
    split_lines: bool = True,
    only_annotated: bool = True,
    doc_prefix: str = "",
) -> List[GoldDocument]:
    txt_path = Path(txt_path)
    ann_path = Path(ann_path) if ann_path else txt_path.with_suffix(".ann")
    text = txt_path.read_text(encoding="utf-8")
    ents, rels, same = _parse_ann(ann_path.read_text(encoding="utf-8"))

    # grupos de equivalencia: todas las T de un grupo son la misma entidad
    root = {t: t for t in ents}

    def find(t: str) -> str:
        while root[t] != t:
            t = root[t]
        return t

    for group in same:
        group = [t for t in group if t in root]
        for t in group[1:]:
            root[find(t)] = find(group[0])

    if split_lines:
        bounds, pos = [], 0
        for line in text.split("\n"):
            bounds.append((pos, pos + len(line)))
            pos += len(line) + 1
    else:
        bounds = [(0, len(text))]

    def doc_of(t: str) -> int:
        start = ents[t][1][0][0]
        for i, (a, b) in enumerate(bounds):
            if a <= start <= b:
                return i
        return -1

    docs: Dict[int, Dict[str, list]] = {}
    for t in ents:
        docs.setdefault(doc_of(t), {"ents": [], "rels": []})["ents"].append(t)
    for rtype, a1, a2 in rels:
        if a1 in ents and a2 in ents:
            docs.setdefault(doc_of(a1), {"ents": [], "rels": []})["rels"].append((rtype, a1, a2))

    out: List[GoldDocument] = []
    for i, (a, b) in enumerate(bounds):
        d = docs.get(i)
        if (d is None and only_annotated) or not text[a:b].strip():
            continue
        d = d or {"ents": [], "rels": []}
        did = f"{doc_prefix}{i}"
        groups: Dict[str, List[str]] = {}
        for t in d["ents"]:
            groups.setdefault(find(t), []).append(t)
        entities = [
            GoldEntity(
                id=f"{did}:{g}",
                mentions=tuple(dict.fromkeys(ents[t][2] for t in members)),
                type=ents[g][0],
            )
            for g, members in groups.items()
        ]
        relations = [
            GoldRelation(head=f"{did}:{find(a1)}", tail=f"{did}:{find(a2)}", type=rtype)
            for rtype, a1, a2 in d["rels"]
        ]
        out.append(GoldDocument(doc_id=did, text=text[a:b], entities=entities, relations=relations))
    return out
