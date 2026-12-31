"""BRS gözden geçirme.

1. Kod: "shall", yer tutucu, belirsiz ifade, TBD, tekrar eden numara ve madde; kart yüklüyse kartta olmayan parça/sinyal.
2. Model: her maddeye Excel'deki kurallar eşlenir; madde "BRS Check Requirement" ile kontrol edilir.
3. Kart yüklüyse "BRS Check Design": model şematik ve datasheet verisiyle karşılaştırır, kod dayanağın gerçek olduğunu denetler;
   karşılığı kartta olup BRS'de hiç geçmeyen kurallar ve konnektör hatları listelenir.

Belge değiştirilmez; bulgular ve önerilen metin ayrı listelenir.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import prompts
from .board import Board
from .brs_html import BrsDocument, BrsItem
from .checks import CheckSheet
from .examples import ExampleSheet, fold
from .limits import near_duplicates
from .llm.json_call import Cancelled
from .outline import build_outline
from .quantity import find_quantities, known, pool_of
from .requirements import Requirement
from .writer import _ALTERNATIVE, _MUST_TR, _PLACEHOLDER, _RANGE, _VAGUE, Writer, _Job, _tr

ERROR, WARNING, INFO = "error", "warning", "info"
SEVERITY = {ERROR: "Hata", WARNING: "Uyarı", INFO: "Bilgi"}
CLASSIFY_BATCH, CHECK_BATCH, DESIGN_BATCH = 15, 5, 5
RULES_PER_ITEM = 5                   # bir maddeye eşlenen en çok kural (kullanıcı onayı)


@dataclass
class Finding:
    kind: str                        # "Yazım" | "Kural" | "Tasarım" | "Belge"
    severity: str
    problem: str
    rule: str = ""                   # "R12"
    basis: str = ""


@dataclass
class Reviewed:
    item: BrsItem
    findings: list[Finding] = field(default_factory=list)
    suggestion: str = ""
    rules: list[str] = field(default_factory=list)
    design: str = ""                 # "" | compliant | mismatch | not_verifiable
    checked: bool = False            # modelle kontrol edildi

    @property
    def severity(self) -> str:
        return next((s for s in (ERROR, WARNING, INFO) if any(f.severity == s for f in self.findings)), "")


@dataclass
class ReviewResult:
    items: list[Reviewed] = field(default_factory=list)
    document: list[Finding] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cancelled: bool = False
    topics: dict[str, str] = field(default_factory=dict)      # "R12" -> kuralın konusu


def document_from_requirements(outline, requirements) -> BrsDocument:
    """Uygulamada yazılan BRS'yi, dosyaya yazılacağı numaralarla gözden geçirme girdisine çevirir."""
    from .export import build_document
    doc, section = BrsDocument(columns={"id"}), ""
    for i in build_document("", outline, requirements).items:
        if i.kind == "Heading":
            section = i.text
            doc.sections.append(section)
        elif i.kind == "Requirement" and not i.table:
            doc.items.append(BrsItem(i.text, i.req_id, section))
    return doc


class Reviewer(Writer):
    """Yazımın iş yürütme, saklama ve kart özeti altyapısını kullanır."""

    def __init__(self, document: BrsDocument, sheet: CheckSheet | None, board: Board | None, datasheets: dict | None, client,
                 design: bool = True, **kw) -> None:
        empty = Board(Path("-"), {"blocks": [], "components": [], "meta": {"board_name": "-"}})
        rules = ExampleSheet(sheet.rules if sheet else [])
        super().__init__(board or empty, datasheets, rules, build_outline(board) if board else [], client, document.lang, **kw)
        self.document, self.has_board = document, board is not None
        self.design = design and self.has_board
        self.review = ReviewResult([Reviewed(i) for i in document.items], topics={r.id: r.example.topic for r in self.rules})
        self.by_id = {f"M{n}": r for n, r in enumerate(self.review.items, 1)}
        self.rule = {r.id: r for r in self.rules}
        self.failed_ids: set[str] = set()
        self._part_texts: str | None = None

    # --- çalıştırma --------------------------------------------------------
    def run(self, model: bool = True) -> ReviewResult:
        self.code_checks()
        if model and self.review.items:
            try:
                ids = list(self.by_id)
                self._run_jobs(self._classify_jobs(ids) if self.rules else [])
                self._run_jobs(self._batches("Madde kontrolü", ids, CHECK_BATCH, self._check))
                if self.design:
                    self._run_jobs(self._batches("Kartla karşılaştırma", ids, DESIGN_BATCH, self._compare))
                    self._missing_rules()
            except Cancelled:
                self.review.cancelled = True
        self.review.failures = self.result.failures
        self.review.notes += self.result.notes
        for r in self.review.items:                               # önemli bulgu önce
            r.findings.sort(key=lambda f: list(SEVERITY).index(f.severity))
        return self.review

    def _batches(self, name: str, ids: list[str], size: int, work) -> list[_Job]:
        groups: dict[str, list[str]] = defaultdict(list)            # aynı bölümün maddeleri birlikte
        for i in ids:
            groups[self.by_id[i].item.section].append(i)

        def job(part: list[str]) -> _Job:
            half = len(part) // 2
            label = self.by_id[part[0]].item.id or part[0]
            return _Job(f"{name} {label}" + (f" (+{len(part) - 1})" if len(part) > 1 else ""), lambda: work(part),
                        lambda: [job(part[:half]), job(part[half:])] if half else [])
        return [job(g[i:i + size]) for g in groups.values() for i in range(0, len(g), size)]

    # --- 1. kod --------------------------------------------------------------
    def code_checks(self) -> None:
        doc, out = self.document, self.review.document
        ids = Counter(i.id for i in doc.items if i.id)
        texts: dict[str, str] = {}
        board_pool = None
        for n, r in enumerate(self.review.items, 1):
            i, add = r.item, r.findings.append
            text = i.text
            if not re.search(r"\bshall\b", text, re.I) and not _MUST_TR.search(text):
                add(Finding("Yazım", ERROR, "Gereksinim kipi yok (\"shall\" / \"-malıdır\")."))
            for m in _PLACEHOLDER.finditer(text):
                add(Finding("Yazım", ERROR, f"Yer tutucu kalmış: {m.group(0)}"))
            if re.search(r"\bTB[DCR]\b", text):
                add(Finding("Yazım", WARNING, "TBD kalmış, değer tamamlanmalı."))
            for word in dict.fromkeys(w.lower() for w in _VAGUE.findall(text)):
                add(Finding("Yazım", WARNING, f"Belirsiz ifade: {word}"))
            for m in _ALTERNATIVE.finditer(text):
                add(Finding("Yazım", WARNING, f"İki anlamlı eylem: {m.group(0)}"))
            if re.search(r"\band/or\b|\bve/veya\b", text, re.I):
                add(Finding("Yazım", WARNING, "\"and/or\" tek anlamlı değil."))
            if len(re.findall(r"\bshall\b", text, re.I)) > 2:
                add(Finding("Yazım", INFO, "Tek maddede birden çok gereksinim olabilir; bölmeyi değerlendirin."))
            if i.id and ids[i.id] > 1:
                add(Finding("Yazım", ERROR, f"Madde numarası {ids[i.id]} kez kullanılmış."))
            name, key = i.id or f"{n}. madde", fold(text)
            if key in texts:
                add(Finding("Yazım", ERROR, f"{texts[key]} ile aynı metin."))
            texts.setdefault(key, name)
            if self.has_board:
                if board_pool is None:
                    board_pool = pool_of(json.dumps([self.overview(), [[self.facts.sheet(p), self.facts.computed(p)] for p in self.facts.parts],
                                                     [self.facts.resistors(x) for x in self.facts.nets]], ensure_ascii=False))
                self._board_checks(r, board_pool)
        like = [Requirement(i.section, i.text) for i in doc.items]
        for a, b in near_duplicates(like):
            if fold(doc.items[a].text) != fold(doc.items[b].text):
                self.review.items[b].findings.append(Finding("Yazım", WARNING, f"{doc.items[a].id or f'{a + 1}. madde'} ile çok benzer."))
        out += [Finding("Belge", WARNING, w) for w in doc.warnings]
        for name, label in (("method", "Doğrulama yöntemi"), ("criteria", "Kabul ölçütü")):
            if name in doc.columns:
                blank = [r for r in self.review.items if (r.item.fields.get(name) or "TBD").strip().upper() in ("TBD", "-", "N/A")]
                for r in blank:
                    r.findings.append(Finding("Yazım", WARNING, f"{label} boş."))
        if self.has_board:
            for ref, nets in self.limits.uncovered([Requirement(i.section, i.text) for i in doc.items]).items():
                out.append(Finding("Belge", INFO, f"{ref} konnektöründe olup hiçbir maddede geçmeyen hatlar: {', '.join(nets)}"))

    def _board_checks(self, r: Reviewed, pool) -> None:
        text = r.item.text
        for name, a, b in _RANGE.findall(text):
            if not all(any(re.match(rf"{re.escape(name)}{i}(?!\d)", n) for n in self.net_names) for i in (int(a), int(b))):
                r.findings.append(Finding("Tasarım", WARNING, f"Sinyal aralığı kartta bulunamadı: {name}[{a}:{b}]"))
        signals = {w for w in re.findall(r"(?<![\w\-$/])[A-Z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?![\w\[])", text)}
        if signals and self._part_texts is None:                  # parça ya da konnektör adı da olabilir
            self._part_texts = json.dumps([self.board.blocks, [{k: v for k, v in c.items() if k != "pins"} for c in self.board.components]],
                                          ensure_ascii=False)
        unknown = sorted(w for w in signals if w not in self.net_names and w not in self.board.name and w not in self._part_texts
                         and not any(n.startswith(w) for n in self.net_names))
        if unknown:
            r.findings.append(Finding("Tasarım", WARNING, f"Kartta bu adla bulunamadı: {', '.join(unknown[:6])}"))
        for p in self.limits.withstand_problems(text):
            r.findings.append(Finding("Tasarım", ERROR, _tr(p)))
        values = [raw for q, raw, _a in find_quantities(text) if q[0] and q[1] not in ("s", "°C", "%") and not known(q, pool)]
        if values:
            r.findings.append(Finding("Tasarım", INFO, f"Kart verisinde geçmeyen değer: {', '.join(dict.fromkeys(values))}"))

    # --- 2. kural eşleme ve madde kontrolü ------------------------------------
    def _classify_jobs(self, ids: list[str]) -> list[_Job]:
        """Kural listesi isteğe sığmıyorsa parçalara bölünür; sonuçlar birleşir."""
        brief = [{k: v for k, v in (("id", r.id), ("interface", r.example.interface), ("topic", r.example.section),
                                    ("example", (r.example.good or r.example.bad)[:220])) if v} for r in self.rules]
        chunks, now = [], []
        for b in brief:
            if now and not self._fits([now, b, [self.by_id[i].item.text for i in ids[:CLASSIFY_BATCH]]]):
                chunks.append(now)
                now = []
            now.append(b)
        chunks.append(now)

        def job(part: list[str], rules: list[dict], n: int) -> _Job:
            def run():
                names = {r["id"] for r in rules}

                def check(a):
                    return self._same_ids(a, part) + [f"{x.get('id')}: unknown rule '{q}'" for x in a["items"] for q in x.get("rules") or []
                                                      if q not in names]
                answer, _e = self._ask(prompts.REVIEW_CLASSIFY, {"rules": rules, "requirements": [self._brief(i) for i in part]}, check)
                for x in answer["items"]:
                    if x.get("id") in part:
                        have = self.by_id[x["id"]].rules
                        have += [q for q in (x.get("rules") or [])[:RULES_PER_ITEM] if q in names and q not in have]
            half = len(part) // 2
            return _Job(f"Kural eşleme {part[0]}-{part[-1]}" + (f" / {n}" if len(chunks) > 1 else ""), run,
                        lambda: [job(part[:half], rules, n), job(part[half:], rules, n)] if half else [])
        return [job(ids[i:i + CLASSIFY_BATCH], c, n) for i in range(0, len(ids), CLASSIFY_BATCH) for n, c in enumerate(chunks, 1)]

    def _brief(self, mid: str) -> dict:
        i = self.by_id[mid].item
        return {k: v for k, v in (("id", mid), ("section", i.section), ("text", i.text), ("method", i.fields.get("method")),
                                  ("criteria", i.fields.get("criteria"))) if v}

    @staticmethod
    def _same_ids(answer: dict, part: list[str]) -> list[str]:
        if not isinstance(answer.get("items"), list):
            raise TypeError('"items" list is missing')
        got = [str(x.get("id")) for x in answer["items"]]
        return [f"{i} is missing" for i in part if i not in got] + [f"unknown id {i}" for i in got if i not in part]

    def _check(self, part: list[str]) -> None:
        used = list(dict.fromkeys(q for i in part for q in self.by_id[i].rules))
        rules = []
        for q in used:
            e = self.rule[q].example
            rules.append({k: v for k, v in (("id", q), ("topic", e.topic), ("good_example", e.good), ("bad_example", e.bad), ("check", e.check),
                                            ("extra_info", e.info), ("verification_method", e.method), ("verification_criteria", e.criteria)) if v})
        section = self.by_id[part[0]].item.section
        payload = {"rules": rules, "general_style": self.style, "requirements": [{**self._brief(i), "rules": self.by_id[i].rules} for i in part]}
        if len(part) > 1 and not self._fits(payload):             # çok kurallı maddeler küçük pencereye sığmıyorsa bölünür
            half = len(part) // 2
            self._check(part[:half])
            self._check(part[half:])
            return
        if self.has_board:
            rails = {r["net"]: r["role"] for r in self.facts.rail_facts()}
            nets = list(dict.fromkeys(n for i in part for n in self._refs_in(self.by_id[i].item.text) if n in self.facts.nets))
            payload["signals"] = {n: {"connector_pins": self.facts.external.get(n, [])[:4], **({"role": rails[n]} if n in rails else {})} for n in nets}
            text = " ".join(self.by_id[i].item.text for i in part)
            payload["signals"] |= {n: {**g, "role": "ground"} for n, g in self.facts.ground_facts().items() if n in self.limits._nets_in(text)}
        others = [{"id": i, "text": r.item.text} for i, r in self.by_id.items() if r.item.section == section and i not in part]
        while others and not self._fits([payload, others]):
            others = others[:len(others) // 2]
        payload["section_requirements"] = others

        def check(a):
            errors = self._same_ids(a, part)
            for x in a["items"]:
                mine = self.by_id.get(str(x.get("id")))
                if mine is None:
                    continue
                for f in x.get("findings") or []:
                    if f.get("severity") not in SEVERITY or not str(f.get("problem") or "").strip():
                        errors.append(f"{x['id']}: finding needs severity (error, warning, info) and problem")
                    if f.get("rule") and f["rule"] not in used:
                        errors.append(f"{x['id']}: unknown rule '{f['rule']}'")
                errors += [f"{x['id']}: suggestion adds {v}, which is not in the original; write TBD"
                           for v in self._new_values(mine, str(x.get("suggestion") or ""))]
            return errors
        answer, _e = self._ask(prompts.REVIEW_CHECK, payload, check)
        for x in answer["items"]:
            r = self.by_id.get(str(x.get("id")))
            if r is None or str(x["id"]) not in part:
                continue
            r.checked = True
            for f in x.get("findings") or []:
                if isinstance(f, dict) and str(f.get("problem") or "").strip():
                    r.findings.append(Finding("Kural", f.get("severity") if f.get("severity") in SEVERITY else WARNING, str(f["problem"]).strip(),
                                              str(f.get("rule") or "") if f.get("rule") in used else ""))
            text = " ".join(str(x.get("suggestion") or "").split())
            if text and fold(text) != fold(r.item.text):
                r.suggestion = text
                new = self._new_values(r, text)
                if new:
                    r.findings.append(Finding("Kural", WARNING, f"Öneride dayanağı olmayan değer var, kontrol edin: {', '.join(new)}"))
        for i in part:
            if not self.by_id[i].checked:
                self.failed_ids.add(i)

    def _new_values(self, r: Reviewed, text: str) -> list[str]:
        have = pool_of(r.item.text)
        return list(dict.fromkeys(raw for q, raw, _a in find_quantities(text) if q[0] and not known(q, have)))

    # --- 3. kartla karşılaştırma ----------------------------------------------
    def _refs_in(self, text: str) -> list[str]:
        nets = self.limits._nets_in(re.sub(r"\[(\d+):\d+\]", r"\1", text))[:12]
        return [n for n in nets if n not in self.facts.grounds] + [w for w in dict.fromkeys(re.findall(r"(?<![\w\-])[A-Z]{1,4}\d+(?!\w)", text)) if w in self.facts.parts]

    def _blocks_for(self, part: list[str], refs: list[str]) -> list[str]:
        title = fold(re.sub(r"^[\d.]+\s*", "", self.by_id[part[0]].item.section))
        found = [str(b.get("block_id")) for b in self.board.blocks if title and fold(str(b.get("name"))) in (title, title.removesuffix(" block"))]
        for ref in refs:                                          # adı geçen hatlardaki entegrelerin blokları
            for p in ([ref] if ref in self.facts.parts else [x for x, _pin in self.facts.net_pins.get(ref, [])]):
                c = self.facts.parts[p]
                if c.get("category") == "ic" and c.get("block_id") and ref not in self.facts.rails:
                    found.append(str(c["block_id"]))
        return list(dict.fromkeys(found))[:4]

    def _compare(self, part: list[str]) -> None:
        refs = list(dict.fromkeys(x for i in part for x in self._refs_in(self.by_id[i].item.text)))
        blocks = self._blocks_for(part, refs)
        ics = [str(c) for b in self.board.blocks if str(b.get("block_id")) in blocks for c in b.get("components") or []
               if self.facts.parts.get(str(c), {}).get("category") == "ic"]
        items = []
        for i in part:
            checks = [{"rule": q, "check": self.rule[q].example.design} for q in self.by_id[i].rules if self.rule[q].example.design]
            items.append({**self._brief(i), **({"design_checks": checks} if checks else {})})
        extra = {"section": self.by_id[part[0]].item.section, "requirements": items}
        for i in part:                                            # hat adı geçmeyen madde: kuralının arayüzündeki parçalar
            if not self._refs_in(self.by_id[i].item.text):
                ics += [p for q in self.by_id[i].rules for p in self._family_parts(self.rule[q]) if p not in ics]
        if len(part) > 1 and not self._fits([self._context([*refs, *ics[:12]], blocks, 0), extra]):      # kısaltmak yerine bölünür
            half = len(part) // 2
            self._compare(part[:half])
            self._compare(part[half:])
            return
        data = self._detail([*refs, *ics[:12]], blocks, extra) if refs or blocks or ics else self._overview_fitting(extra)

        def check(a):
            errors = self._same_ids(a, part)
            for x in a["items"]:
                if x.get("status") not in ("compliant", "mismatch", "not_verifiable"):
                    errors.append(f"{x.get('id')}: status must be compliant, mismatch or not_verifiable")
                basis = [str(b) for b in x.get("basis") or []]
                errors += [f"{x.get('id')}: basis '{b}' does not exist on the board" for b in basis if not self.facts.exists(b)]
                if x.get("status") in ("compliant", "mismatch") and not basis:
                    errors.append(f"{x.get('id')}: basis is empty")
                if x.get("status") != "compliant" and not str(x.get("reason") or "").strip():
                    errors.append(f"{x.get('id')}: reason is empty")
            return errors
        answer, _e = self._ask(prompts.REVIEW_DESIGN, {**extra, "board_data": data}, check)
        for x in answer["items"]:
            r = self.by_id.get(str(x.get("id")))
            if r is None or str(x["id"]) not in part:
                continue
            basis = [str(b) for b in x.get("basis") or [] if self.facts.exists(str(b))]
            status, reason = x.get("status"), str(x.get("reason") or "").strip()
            if status in ("compliant", "mismatch") and not basis:
                status, reason = "not_verifiable", f"Model dayanak gösteremedi. {reason}"
            r.design = status if status in ("compliant", "mismatch") else "not_verifiable"
            rule = next((q for q in r.rules if self.rule[q].example.design), "")
            if r.design == "mismatch":
                r.findings.append(Finding("Tasarım", ERROR, f"Tasarımla uyuşmuyor: {reason}", rule, ", ".join(basis)))
            elif r.design == "not_verifiable":
                r.findings.append(Finding("Tasarım", INFO, f"Kart verisiyle doğrulanamadı: {reason}", rule, ", ".join(basis)))

    def _missing_rules(self) -> None:
        """Hiçbir maddeye eşlenmeyen kuralların kartta karşılığı var mı: olası eksik gereksinimler."""
        if self.result.failures:                                  # eşleme eksikken "maddesi yok" denemez
            self.review.notes.append("Bazı işler başarısız olduğu için eksik gereksinim araması yapılmadı.")
            return
        used = {q for r in self.review.items for q in r.rules}
        rules, self.rules = self.rules, [r for r in self.rules if r.id not in used and (r.example.good or r.example.guidance)]
        try:
            if self.rules:
                self._run_jobs(self._match_jobs())
                self._run_jobs(self._second_look_jobs())
            for r in self.rules:
                if self.targets.get(r.id):
                    subjects = ", ".join(dict.fromkeys(str(t.get("subject") or "") for t in self.targets[r.id]))
                    self.review.document.append(Finding("Belge", WARNING, f"Eksik gereksinim olabilir ({r.example.topic}; {subjects}): "
                                                        f"{self.reasons.get(r.id, '')}", r.id, ", ".join(
                                                            dict.fromkeys(x for t in self.targets[r.id] for x in self._refs(t)))))
        finally:
            self.rules = rules
